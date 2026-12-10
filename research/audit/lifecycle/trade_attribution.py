# -*- coding: utf-8 -*-
"""LC-3: per-trade three-ledger attribution, window classes, signal contamination and the
P/C calibration statistics (pre-registered spec v1.1 §3.2-§4).

Pure functions over trade rows as written by ``book_core.PositionEngine`` (fields ``entry``,
``exit``, ``stop``, ``lots``, ``direction``, ``entry_orig``, ``roll_events``). No cache reads,
no file writes.

Three-ledger identity (§3.3). For a trade with shifted rolls, with ``start_0 = entry_orig`` and
``start_k = new_open_k`` (the leg opens on the new contract):

* old-contract leg points  = sum_k (old_open_k - start_{k-1}) * sign
* new-contract leg points  = (exit - start_K) * sign
* ``shift_k = new_open_k - old_open_k`` is a price translation only and is never booked.

Then ``old + new = (exit - entry_orig - sum shift) * sign``, which equals the engine's own gross
P&L because the engine translates ``entry`` by each shift. Ledgers:

* ``ledger_old``  = old-leg points x mult x lots  - entry fill cost        (旧合约段)
* ``ledger_new``  = new-leg points x mult x lots  - exit fill cost         (新合约段)
* ``ledger_roll`` = -(both fills of every roll)                            (换月账)

``ledger_old + ledger_new + ledger_roll`` must equal the net P&L recomputed independently from the
row's own ``entry`` / ``exit`` (residual <= 1e-6 yuan). A trade with any roll event that is not
``shifted`` (``unpriced_cont``) is placed in the abnormal bucket and not split.

The fill cost function is injected (``cost_fn(price, lots) -> yuan``). The default is the
engine's own ``path_a_filters.fill_cost`` with the base-scenario slippage.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Sequence

from research.audit.lifecycle.contract_lifecycle import main_runs

RECONCILE_TOL = 1e-6
WINDOW_BEFORE = 5  # class A: entry in [r-5, r-1]
WINDOW_AFTER = 5  # class C: entry in [r, r+5]
CONTAM_SESSIONS = 3  # signal-contamination check: entry within [r-3, r+3]
SIGNAL_LOOKBACK = (20, 60)

# pre-registered calibration thresholds (§4)
BIAS_USABLE_MAX = 0.02
BIAS_UNUSABLE_MIN = 0.05
OVERLAP_USABLE_MIN = 0.90
OVERLAP_UNUSABLE_BELOW = 0.80


@dataclass(frozen=True)
class TradeLegs:
    code: str
    direction: str
    bucket: str  # "main" or "abnormal"
    reason: str | None
    rolled_n: int
    old_leg_points: float | None
    new_leg_points: float | None
    shift_memo: float | None
    roll_fill_cost: float | None
    entry_cost: float | None
    exit_cost: float | None
    ledger_old: float | None
    ledger_new: float | None
    ledger_roll: float | None
    net_pnl: float | None
    independent_net: float | None
    reconcile_residual: float | None
    r_gross: float | None


def _sign(direction: str) -> float:
    return 1.0 if str(direction) == "多" else -1.0


def _default_cost_fn(meta: dict[str, Any]) -> Callable[[float, int], float]:
    from path_a_filters import fill_cost, load_slippage_ticks

    slip = load_slippage_ticks()

    def _cost(px: float, lots: int) -> float:
        return fill_cost(meta, px, lots, slippage_ticks=slip)

    return _cost


def _abnormal(row: dict[str, Any], reason: str, rolled_n: int) -> TradeLegs:
    return TradeLegs(
        code=str(row.get("code")), direction=str(row.get("direction")), bucket="abnormal",
        reason=reason, rolled_n=rolled_n, old_leg_points=None, new_leg_points=None,
        shift_memo=None, roll_fill_cost=None, entry_cost=None, exit_cost=None,
        ledger_old=None, ledger_new=None, ledger_roll=None, net_pnl=None,
        independent_net=None, reconcile_residual=None, r_gross=None,
    )


def price_r(row: dict[str, Any]) -> float | None:
    """Gross R on the trade's own (roll-shifted) entry and stop: (exit - entry) * sign / |entry - stop|."""
    try:
        entry = float(row["entry"])
        exit_px = float(row["exit"])
        stop = float(row["stop"])
    except (KeyError, TypeError, ValueError):
        return None
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    return (exit_px - entry) * _sign(row.get("direction")) / risk


def decompose_trade(
    row: dict[str, Any],
    meta: dict[str, Any],
    *,
    cost_fn: Callable[[float, int], float] | None = None,
) -> TradeLegs:
    events = list(row.get("roll_events") or [])
    rolled = [e for e in events if str(e.get("status")) == "shifted"]
    if any(str(e.get("status")) != "shifted" for e in events):
        return _abnormal(row, "unpriced_roll", len(rolled))

    cost = cost_fn if cost_fn is not None else _default_cost_fn(meta)
    lots = abs(int(row["lots"]))
    sign = _sign(row["direction"])
    mult = float(meta["mult"])
    entry = float(row["entry"])
    exit_px = float(row["exit"])
    entry_orig = float(row["entry_orig"]) if events and row.get("entry_orig") is not None else entry

    start = entry_orig
    old_pts = 0.0
    shift_memo = 0.0
    roll_cost = 0.0
    for e in rolled:
        oo = float(e["old_open"])
        no = float(e["new_open"])
        old_pts += (oo - start) * sign
        start = no
        shift_memo += float(e.get("shift", no - oo))
        roll_cost += cost(oo, lots) + cost(no, lots)
    new_pts = (exit_px - start) * sign

    entry_cost = cost(entry_orig, lots)
    exit_cost = cost(exit_px, lots)
    ledger_old = old_pts * mult * lots - entry_cost
    ledger_new = new_pts * mult * lots - exit_cost
    ledger_roll = -roll_cost
    net = ledger_old + ledger_new + ledger_roll

    gross_indep = (exit_px - entry) * sign * mult * lots
    independent = gross_indep - entry_cost - exit_cost - roll_cost
    risk_yuan = abs(entry - float(row["stop"])) * mult * lots if row.get("stop") is not None else 0.0
    r_gross = gross_indep / risk_yuan if risk_yuan > 0 else None

    return TradeLegs(
        code=str(row.get("code")), direction=str(row.get("direction")), bucket="main", reason=None,
        rolled_n=len(rolled), old_leg_points=old_pts, new_leg_points=new_pts,
        shift_memo=shift_memo, roll_fill_cost=roll_cost, entry_cost=entry_cost, exit_cost=exit_cost,
        ledger_old=ledger_old, ledger_new=ledger_new, ledger_roll=ledger_roll, net_pnl=net,
        independent_net=independent, reconcile_residual=net - independent, r_gross=r_gross,
    )


# ───────────────────────── window classes (§3.2) ─────────────────────────


def roll_indices(mains: Sequence[str | None]) -> list[int]:
    """Session index where each main change lands (first session of the new main)."""
    return [first for _c, first, _last in main_runs(mains)[1:]]


def window_class(entry_idx: int, roll_idxs: Sequence[int], rolled_n: int) -> str:
    """A/B/C/D classification of an entry against its nearest roll day ``r``.

    B: the trade crosses a roll (``rolled_n >= 1``). A: entry in [r-5, r-1] and no roll crossed.
    C: entry in [r, r+5]. D: everything else (control).
    """
    if rolled_n >= 1:
        return "B"
    if not roll_idxs:
        return "D"
    r = min(roll_idxs, key=lambda x: abs(entry_idx - x))
    k = entry_idx - r
    if -WINDOW_BEFORE <= k <= -1:
        return "A"
    if 0 <= k <= WINDOW_AFTER:
        return "C"
    return "D"


def near_roll(entry_idx: int, roll_idxs: Sequence[int], k: int = CONTAM_SESSIONS) -> bool:
    return any(abs(entry_idx - r) <= k for r in roll_idxs)


# ───────────────────────── signal contamination (§3.2) ─────────────────────────


def signal_exit(direction: str, r20: float | None, r60: float | None) -> bool:
    """Engine trend-exit condition: long exits unless r20>0 and r60>0; short exits unless both <0."""
    if r20 is None or r60 is None:
        return False
    if str(direction) == "多":
        return not (r20 > 0 and r60 > 0)
    return not (r20 < 0 and r60 < 0)


def signal_contaminated(
    direction: str,
    *,
    raw_r20: float | None,
    raw_r60: float | None,
    adj_r20: float | None,
    adj_r60: float | None,
) -> bool:
    """True only when the raw continuous series triggers the signal exit and the roll-free series does not."""
    return signal_exit(direction, raw_r20, raw_r60) and not signal_exit(direction, adj_r20, adj_r60)


# ───────────────────────── P/C calibration (§4) ─────────────────────────


STRATEGY_TAG = "path_a_base"  # pre-registered pairing key component (spec §11.2)
BOOTSTRAP_SEED = 20261210  # pre-registered seed for the bootstrap CI (spec §11.3)
BOOTSTRAP_RESAMPLES = 2000


def _key(row: dict[str, Any], strategy: str) -> tuple[str, str, str, str]:
    """Pre-registered pairing key: (code, direction, signal_date, strategy).

    ``signal_date`` is the session before the T+1 fill (``row['signal_date']`` when the runner
    supplies it, else the entry date). Keys are fixed before any result is seen (spec §11.2).
    """
    sig = row.get("signal_date") or str(row["entry_date"])[:10]
    return (str(row["code"]), str(row["direction"]), str(sig)[:10], str(strategy))


def _entry_orig(row: dict[str, Any]) -> float:
    return float(row.get("entry_orig") if row.get("entry_orig") is not None else row["entry"])


def pair_common(
    p_rows: Sequence[dict[str, Any]],
    c_rows: Sequence[dict[str, Any]],
    *,
    strategy: str = STRATEGY_TAG,
) -> tuple[list[dict[str, Any]], int, int]:
    """Common sample on the fixed key. Duplicate keys are refused, never silently merged."""
    p_map: dict[tuple, dict] = {}
    for r in p_rows:
        k = _key(r, strategy)
        if k in p_map:
            raise ValueError(f"duplicate P trade key {k}")
        p_map[k] = r
    c_map: dict[tuple, dict] = {}
    for r in c_rows:
        k = _key(r, strategy)
        if k in c_map:
            raise ValueError(f"duplicate C trade key {k}")
        c_map[k] = r
    pairs: list[dict[str, Any]] = []
    for k in sorted(set(p_map) & set(c_map)):
        p, c = p_map[k], c_map[k]
        rp, rc = price_r(p), price_r(c)
        if rp is None or rc is None:
            continue
        pairs.append(
            {
                "key": k,
                "r_p": rp,
                "r_c": rc,
                "r_gap": rp - rc,
                "entry_gap": _entry_orig(p) - _entry_orig(c),
            }
        )
    only_p = len(set(p_map) - set(c_map))
    only_c = len(set(c_map) - set(p_map))
    return pairs, only_p, only_c


def calibration_stats(
    values: Sequence[float],
    *,
    seed: int = BOOTSTRAP_SEED,
    n_boot: int = BOOTSTRAP_RESAMPLES,
) -> dict[str, Any]:
    """Mean / median / quartiles plus a 95% percentile-bootstrap CI of the mean.

    Bootstrap is over paired trades with a fixed seed so the CI is reproducible. The CI is
    ``None`` for fewer than two observations.
    """
    import numpy as np

    vals = [float(v) for v in values]
    if not vals:
        return {"n": 0, "mean": None, "median": None, "q1": None, "q3": None,
                "p5": None, "p95": None, "ci95": None}
    arr = np.asarray(vals, dtype=float)
    ci = None
    if len(arr) >= 2:
        rng = np.random.default_rng(seed)
        idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
        means = arr[idx].mean(axis=1)
        ci = [float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))]
    return {
        "n": len(vals),
        "mean": float(arr.mean()),
        "median": float(np.median(arr)),
        "q1": float(np.percentile(arr, 25)),
        "q3": float(np.percentile(arr, 75)),
        "p5": float(np.percentile(arr, 5)),
        "p95": float(np.percentile(arr, 95)),
        "ci95": ci,
    }


def overlap_ratio(n_common: int, n_p: int, n_c: int) -> float:
    """Entry overlap, conservative: min(common / P, common / C).

    The spec does not fix the denominator. The lower of the two shares is used so a one-sided
    overlap cannot pass the 90% bar.
    """
    if n_p <= 0 or n_c <= 0:
        return 0.0
    return min(n_common / n_p, n_common / n_c)


def verdict(bias: float, overlap: float) -> str:
    """Pre-registered reading of the common-sample bias and entry overlap."""
    b = abs(float(bias))
    if b > BIAS_UNUSABLE_MIN or overlap < OVERLAP_UNUSABLE_BELOW:
        return "unusable"
    if b < BIAS_USABLE_MAX and overlap >= OVERLAP_USABLE_MIN:
        return "usable"
    return "degraded"
