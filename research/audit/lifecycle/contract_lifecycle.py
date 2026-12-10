# -*- coding: utf-8 -*-
"""LC-2: contract lifecycle, dual-gate switch dates and regime buckets.

Implements the pre-registered rules of ``lifecycle_spec_draft.md`` (prereg-v1.1) §2-§3.1, §6.
Everything here is a pure function of a per-session main-contract sequence (``main_map``) and
trade rows. It does not read the cache, does not write files, and does not touch the formal
``configs/calendar/delivery_rules.json``.

Key definitions (pre-registered, do not change after the run starts):

* A *main run* is a maximal stretch of consecutive matched sessions with the same main contract
  (sessions where ``main_map`` is ``None`` are skipped, not treated as a change).
* A *main period* is a run. Its ``start`` is the first session of the run and its ``roll_out``
  is the first session of the next run (the switch day ``r``). A period is ``complete`` only if
  both the start and the roll-out are observed (has a previous and a next run). Otherwise it is
  censored and gets no lifecycle stage.
* Stages use session counts inside the series: ``MAIN_EARLY`` = sessions 0..19 of the main life,
  ``MAIN_MID`` = session >= 20 and at least 10 sessions before ``r``, ``MAIN_LATE`` = fewer than
  10 sessions before ``r``.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Sequence

from research.data_quality.calendar import load_delivery_rules, product_rule

EARLY_SESSIONS = 20
LATE_SESSIONS = 10
COVERAGE_WINDOW = 20
COVERAGE_MIN_MATCHED = 19  # 0.95 * 20, i.e. >= 95% of the trailing 20 sessions
REGIME_BUFFER = 20

LONG_GROUP = (
    "MA", "V", "EG", "M", "FG", "EB", "TA", "SA", "PP", "L",
    "JD", "P", "RB", "FU", "CF", "BU", "RU", "AG", "SP", "SR",
)
SHORT_GROUP = ("I", "JM", "AU", "SS", "AL", "NI", "CU")

# Diagnostic-only mapping for the six SHFE products that have no ``by_product.exchange`` in the
# formal delivery rules (they silently fall back to CZCE / month_day_10). Status is unconfirmed.
SHFE_DIAG_CODES = ("FU", "BU", "SP", "AL", "NI", "SS")
DIAG_STATUS = "未确认"


@dataclass(frozen=True)
class MainPeriod:
    code: str
    contract: str
    start_idx: int
    roll_idx: int | None  # first session where the main is no longer ``contract``
    start_day: str
    roll_day: str | None
    prev_contract: str | None
    next_contract: str | None
    complete: bool


def main_runs(mains: Sequence[str | None]) -> list[tuple[str, int, int]]:
    """Maximal runs ``(contract, first_idx, last_idx)`` over the non-``None`` sessions."""
    runs: list[list] = []
    for i, c in enumerate(mains):
        if c is None:
            continue
        if runs and runs[-1][0] == c:
            runs[-1][2] = i
        else:
            runs.append([c, i, i])
    return [(c, a, b) for c, a, b in runs]


def build_periods(code: str, dates: Sequence[str], mains: Sequence[str | None]) -> list[MainPeriod]:
    if len(dates) != len(mains):
        raise ValueError("dates and mains must have the same length")
    runs = main_runs(mains)
    out: list[MainPeriod] = []
    for k, (contract, first, _last) in enumerate(runs):
        prev_c = runs[k - 1][0] if k > 0 else None
        next_run = runs[k + 1] if k + 1 < len(runs) else None
        roll_idx = next_run[1] if next_run is not None else None
        out.append(
            MainPeriod(
                code=str(code),
                contract=contract,
                start_idx=first,
                roll_idx=roll_idx,
                start_day=str(dates[first])[:10],
                roll_day=str(dates[roll_idx])[:10] if roll_idx is not None else None,
                prev_contract=prev_c,
                next_contract=next_run[0] if next_run is not None else None,
                complete=k > 0 and next_run is not None,
            )
        )
    return out


def main_days(p: MainPeriod) -> int | None:
    """Sessions from the start to the roll-out day (``r - start``)."""
    if p.roll_idx is None:
        return None
    return p.roll_idx - p.start_idx


def lifecycle_stage(p: MainPeriod, day_idx: int) -> str:
    """Stage of ``p.contract`` on session ``day_idx``.

    ``NOT_MAIN`` = outside the period on the observed side; ``CENSORED`` = no observed start or
    roll-out, so no stage can be assigned.
    """
    if not p.complete:
        return "CENSORED"
    if day_idx < p.start_idx or (p.roll_idx is not None and day_idx >= p.roll_idx):
        return "NOT_MAIN"
    k = day_idx - p.start_idx
    to_roll = p.roll_idx - day_idx
    if k < EARLY_SESSIONS:
        return "MAIN_EARLY"
    if to_roll >= LATE_SESSIONS:
        return "MAIN_MID"
    return "MAIN_LATE"


def main_position(p: MainPeriod, day_idx: int) -> float | None:
    """``(day - main_start) / main_days`` for a complete period, else ``None``."""
    days = main_days(p)
    if not p.complete or not days:
        return None
    return (day_idx - p.start_idx) / days


def gate1_switch_index(
    mains: Sequence[str | None],
    *,
    window: int = COVERAGE_WINDOW,
    min_matched: int = COVERAGE_MIN_MATCHED,
) -> int | None:
    """Gate 1 (coverage screen): first session whose trailing ``window`` sessions hold at least
    ``min_matched`` matched main contracts. ``None`` when no full window reaches the bar."""
    if window <= 0:
        raise ValueError("window must be positive")
    matched = [1 if c is not None else 0 for c in mains]
    if len(matched) < window:
        return None
    count = sum(matched[:window])
    for j in range(window - 1, len(matched)):
        if j >= window:
            count += matched[j] - matched[j - window]
        if count >= min_matched:
            return j
    return None


def regime_of(day_idx: int, switch_idx: int | None, *, buffer: int = REGIME_BUFFER) -> str:
    """Regime of a session: ``proxy`` before the buffer, ``buffer`` (excluded from both main
    conclusions) within ``buffer`` sessions of the switch day, ``contract`` after it."""
    if switch_idx is None:
        return "unassigned"
    if day_idx < switch_idx - buffer:
        return "proxy"
    if day_idx <= switch_idx + buffer:
        return "buffer"
    return "contract"


def gate2_reason(row: dict[str, Any]) -> str | None:
    """Gate 2 (formal inclusion of a trade in the contract-regime conclusion).

    ``None`` means eligible. Otherwise the reason goes to the abnormal bucket, never into the
    three-ledger main statistics.
    """
    if str(row.get("fill_price_basis") or "") != "contract":
        return "not_contract_fill"
    if not row.get("fill_contract"):
        return "no_fill_contract"
    if not row.get("held_contract"):
        return "attribution_unknown"
    for ev in row.get("roll_events") or []:
        if str(ev.get("status") or "") != "shifted":
            return "unpriced_roll"
    return None


def diagnostic_rule(code: str, rules: dict[str, Any] | None = None) -> dict[str, Any]:
    """Delivery rule for diagnostics. Formal rules are never modified.

    For the six SHFE products in ``SHFE_DIAG_CODES`` the exchange is set to SHFE in a copy, so
    the existing ``by_exchange.SHFE`` rule applies. The result is flagged ``diag_status``.
    Every other product returns exactly ``product_rule`` from the formal rules.
    """
    base = rules if rules is not None else load_delivery_rules()
    code_u = str(code or "").upper()
    if code_u not in SHFE_DIAG_CODES:
        return product_rule(code_u, base)
    patched = copy.deepcopy(base)
    patched.setdefault("by_product", {}).setdefault(code_u, {})["exchange"] = "SHFE"
    out = product_rule(code_u, patched)
    out["diag_status"] = DIAG_STATUS
    return out
