# -*- coding: utf-8 -*-
"""LC-4 acceptance gate: three-level reconciliation of attribution vs engine ledger (spec §11.4).

Pure functions. The runner feeds them the engine-side hooked increments (``engine_ledger``), the
engine's own per-day equity (``state_log``), and the row-level three-ledger decomposition
(``trade_attribution``). Nothing here estimates a missing value. A residual above tolerance, an
unattributed increment or an unhooked booking makes the whole run ``FAIL``, and a ``FAIL`` run may
not carry a performance conclusion.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from research.audit.lifecycle.trade_attribution import TradeLegs

TOL_TRADE_YUAN = 1e-6  # level 1: per trade, absolute (spec §11.4)
TOL_DAY_YUAN = 0.005  # level 2: per trade day, pre-registered (engine output precision class)
TOL_CUM_YUAN = 0.005  # level 3: cumulative
INVALID_LABEL = "invalid_for_performance_conclusion"
PASS_LABEL = "reconciled_eligible_for_conclusion"


def _sign(direction: str) -> float:
    return 1.0 if str(direction) == "多" else -1.0


def reconcile_trade(engine_realized: float, legs: TradeLegs) -> dict[str, Any]:
    """Level 1 for a priced trade: engine realized P&L vs the three-ledger sum.

    Also checks the internal identity (ledger sum vs the independent recomputation from the row).
    """
    if legs.bucket != "main":
        raise ValueError("reconcile_trade needs a main-bucket trade; use reconcile_unpriced")
    ledger_sum = float(legs.ledger_old) + float(legs.ledger_new) + float(legs.ledger_roll)
    resid = float(engine_realized) - ledger_sum
    internal = float(legs.reconcile_residual or 0.0)
    ok = abs(resid) <= TOL_TRADE_YUAN and abs(internal) <= TOL_TRADE_YUAN
    return {
        "engine_realized": float(engine_realized),
        "ledger_sum": ledger_sum,
        "residual": resid,
        "internal_residual": internal,
        "ok": bool(ok),
    }


def unpriced_identity_pnl(
    row: Mapping[str, Any],
    meta: Mapping[str, Any],
    cost_fn: Callable[[float, int], float],
) -> float:
    """Closed-form P&L an ``unpriced_cont`` trade must show in the engine.

    The engine books the continuous spread on an unpriced roll (no shift, no roll fills), so
    the identity is gross on the row's own entry/exit, less entry and exit fills, less the fills
    of any ``shifted`` rolls earlier in the same trade. No price is estimated.
    """
    lots = abs(int(row["lots"]))
    sign = _sign(row["direction"])
    mult = float(meta["mult"])
    entry = float(row["entry"])
    exit_px = float(row["exit"])
    events = list(row.get("roll_events") or [])
    entry_orig = float(row["entry_orig"]) if events and row.get("entry_orig") is not None else entry
    roll_cost = 0.0
    for e in events:
        if str(e.get("status")) == "shifted":
            roll_cost += cost_fn(float(e["old_open"]), lots) + cost_fn(float(e["new_open"]), lots)
    gross = (exit_px - entry) * sign * mult * lots
    return gross - cost_fn(entry_orig, lots) - cost_fn(exit_px, lots) - roll_cost


def reconcile_unpriced(engine_realized: float, identity: float) -> dict[str, Any]:
    resid = float(engine_realized) - float(identity)
    return {
        "engine_realized": float(engine_realized),
        "identity": float(identity),
        "residual": resid,
        "ok": bool(abs(resid) <= TOL_TRADE_YUAN),
    }


def reconcile_days(
    hooked_by_day: Mapping[str, float],
    reported_by_day: Mapping[str, float],
    *,
    tol: float = TOL_DAY_YUAN,
) -> dict[str, Any]:
    """Level 2: per-day sum of hooked engine increments vs the engine's own daily P&L."""
    days = sorted(set(hooked_by_day) | set(reported_by_day))
    failures: list[dict[str, Any]] = []
    max_abs = 0.0
    for d in days:
        h = float(hooked_by_day.get(d, 0.0))
        r = float(reported_by_day.get(d, 0.0))
        diff = h - r
        max_abs = max(max_abs, abs(diff))
        if abs(diff) > tol:
            failures.append({"date": d, "hooked": h, "reported": r, "residual": diff})
    return {"days": len(days), "max_abs_residual": max_abs, "failures": failures, "ok": not failures}


def reconcile_cumulative(
    closed_realized_total: float,
    open_mtm_total: float,
    equity0: float,
    equity_end: float,
    *,
    external_flows: float = 0.0,
    tol: float = TOL_CUM_YUAN,
) -> dict[str, Any]:
    """Level 3: closed realized + open (incl. paid entry cost and MTM) == equity change."""
    engine_total = float(closed_realized_total) + float(open_mtm_total)
    expected = float(equity_end) - float(equity0) - float(external_flows)
    resid = engine_total - expected
    return {
        "closed_realized_total": float(closed_realized_total),
        "open_mtm_total": float(open_mtm_total),
        "engine_total": engine_total,
        "equity_change": expected,
        "external_flows": float(external_flows),
        "residual": resid,
        "ok": bool(abs(resid) <= tol),
    }


def gate_verdict(
    *,
    trade_failures: int,
    unpriced_failures: int,
    day_failures: int,
    cumulative_ok: bool,
    unhooked_increments: int,
    assertion_failures: Sequence[str] = (),
) -> dict[str, Any]:
    """Overall gate. Only all three levels passing (and no unattributed / unhooked booking and no
    failed structural assertion) allows a performance conclusion."""
    failures: list[str] = []
    if trade_failures:
        failures.append(f"level1_trade_failures={trade_failures}")
    if unpriced_failures:
        failures.append(f"level1_unpriced_identity_failures={unpriced_failures}")
    if day_failures:
        failures.append(f"level2_day_failures={day_failures}")
    if not cumulative_ok:
        failures.append("level3_cumulative_failed")
    if unhooked_increments:
        failures.append(f"unhooked_or_unattributed_increments={unhooked_increments}")
    failures.extend(str(a) for a in assertion_failures)
    passed = not failures
    return {
        "status": "PASS" if passed else "FAIL",
        "label": PASS_LABEL if passed else INVALID_LABEL,
        "failures": failures,
    }


# ───────────────────────── P-version coverage (spec §11.1) ─────────────────────────


def _finite(x: Any) -> bool:
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def p_fallback_coverage(hist: Sequence[Mapping[str, Any]], adj: Any) -> dict[str, Any]:
    """Coverage of the *signal-used* sessions by the continuous fallback.

    Valid signal day j: finite close/high/low on j and j-1, ``volume > 0`` on j (suspended or
    missing sessions are excluded and counted separately), and ``ret[j]`` computable (it enters
    r20/r60). Calendar-day counts are not used.
    """
    n = len(hist)
    missing = 0
    suspended = 0
    valid = 0
    fb_valid = 0
    roll_valid = 0

    def _bar_ok(b: Mapping[str, Any]) -> bool:
        return _finite(b.get("close")) and _finite(b.get("high")) and _finite(b.get("low"))

    for j in range(n):
        if not _bar_ok(hist[j]):
            missing += 1
        elif not _finite(hist[j].get("volume")) or float(hist[j].get("volume")) <= 0:
            suspended += 1
    for j in range(1, n):
        if not (_bar_ok(hist[j]) and _bar_ok(hist[j - 1])):
            continue
        vol = hist[j].get("volume")
        if not _finite(vol) or float(vol) <= 0:
            continue
        if adj.ret[j] is None:
            continue
        valid += 1
        if bool(adj.fallback[j]):
            fb_valid += 1
        if bool(adj.roll[j]):
            roll_valid += 1
    return {
        "bars": n,
        "missing_bars": missing,
        "suspended_bars": suspended,
        "valid_signal_days": valid,
        "fallback_valid_days": fb_valid,
        "roll_valid_days": roll_valid,
        "all_valid_days_fallback": fb_valid == valid,
        "no_roll_on_valid_days": roll_valid == 0,
    }
