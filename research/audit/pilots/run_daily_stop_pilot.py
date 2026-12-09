# -*- coding: utf-8 -*-
"""Daily Path-A Stop-Loss Comparison Pilot Runner (Train + Validation ONLY).

Strict guardrails:
- Hard OOS date guard: refuses ANY bar or trade with date > 2025-08-20.
- Offline only: mode='base', carry_bypass OFF, no_minute=True, zero network calls.
- Pre-run ledger registration via `experiment_ledger.register_structured_experiment`
  into isolated `data/research_audit/pilots/daily_stop_comparison/`.
- Pre-run full-universe entry consistency gate (aborts with zero output if failed).
- Primary conclusion: Signal Layer (1-lot, signal_layer=True, compound=False) &
  15-variant Common Trade Subset for C3 vs C1/C2; Portfolio Layer as reference only.
- Zero modifications to formal engine/config/data/approved/ files.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import statistics
import time
from typing import Any

import historical_backtest as hb
from research.audit.auditor import run_readonly_audit
from research.audit.cost_stress_audit import audit_cost_stress
from research.audit.experiment_ledger import register_structured_experiment
from research.audit.multiple_testing_audit import audit_multiple_testing
from research.audit.oos_tracker import get_oos_status
from research.audit.pilots.defect_impact import (
    LIMIT_PCT_SOURCE_REPORT,
    audit_trades_for_defects,
)
from research.audit.pilots.entry_consistency import (
    BASELINE_REWARD_RR,
    BASELINE_STOP_ATR_MULT,
    build_15_variant_specs,
    compute_train_median_atr,
    extract_entry_keys,
    load_offline_daily_series,
    precompute_causal_swings,
    scoped_variant_path_a_candidate,
    verify_entry_consistency,
)
from research.audit.walk_forward_audit import audit_walk_forward_futures
from research.data_quality.main_map import build_main_map
from research.execution.cost_model import load_cost_scenario

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = Path(__file__).resolve().parent / "daily_stop_comparison_spec_draft.json"
DEFAULT_OUT_DIR = REPO_ROOT / "data" / "research_audit" / "pilots" / "daily_stop_comparison"

WARMUP_START = "2019-12-06"
WARMUP_END = "2020-03-09"
TRAIN_START = "2020-03-10"
TRAIN_END = "2024-04-11"
VAL_START = "2024-04-12"
VAL_END = "2025-08-20"
OOS_START = "2025-08-21"
OOS_END = "2026-12-09"
HARD_MAX_DATE = VAL_END

COST_SCENARIOS = ("base", "stress", "extreme")


def assert_no_oos_bars(series: dict[str, dict[str, Any]], *, max_date: str = HARD_MAX_DATE) -> None:
    """Hard OOS guard: raise immediately if ANY bar date > max_date enters computation."""
    for code, s in series.items():
        for b in s.get("hist") or []:
            d = str(b.get("date") or "")[:10]
            if d > max_date:
                raise RuntimeError(
                    f"OOS_GUARD_VIOLATION: {code} contains bar date {d} > hard_max_date {max_date}"
                )


def _sha256_obj(obj: Any) -> str:
    payload = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compute_data_snapshot_id(series: dict[str, dict[str, Any]]) -> str:
    digest_input = {
        code: [
            (b.get("date"), b.get("open"), b.get("high"), b.get("low"), b.get("close"), b.get("volume"))
            for b in (s.get("hist") or [])
        ]
        for code, s in sorted(series.items())
    }
    return f"snap-trainval-{_sha256_obj(digest_input)[:16]}"


def compute_config_hash(root: Path, spec_path: Path) -> str:
    parts = {
        "spec": _sha256_file(spec_path),
        "execution_rules": _sha256_file(root / "execution_rules.json"),
        "universe": _sha256_file(root / "universe.json"),
        "research_cost": _sha256_file(root / "research_cost.json"),
    }
    return f"cfg-{_sha256_obj(parts)[:16]}"


def build_roll_day_lookup(
    series: dict[str, dict[str, Any]],
    main_map: Any,
) -> dict[str, dict[str, str]]:
    """Map code -> {date: 'exact_main_map_roll' | 'proxy_suspected_roll'}."""
    out: dict[str, dict[str, str]] = {}
    for code, s in series.items():
        hist = s["hist"]
        mm_code = (main_map.maps.get(code) or {}) if main_map is not None else {}
        code_rolls: dict[str, str] = {}
        for i in range(15, len(hist)):
            d = str(hist[i]["date"])[:10]
            dp = str(hist[i - 1]["date"])[:10]
            c_now = mm_code.get(d)
            c_prev = mm_code.get(dp)
            if c_now and c_prev:
                if c_now != c_prev:
                    code_rolls[d] = "exact_main_map_roll"
            else:
                atr = hb.atr14(hist, i - 1)
                oi0 = float(hist[i - 1].get("open_interest") or 0.0)
                oi1 = float(hist[i].get("open_interest") or 0.0)
                if atr and atr > 0 and oi0 > 0:
                    gap_atr = abs(float(hist[i]["open"]) - float(hist[i - 1]["close"])) / float(atr)
                    oi_chg = abs(oi1 - oi0) / oi0
                    if gap_atr >= 1.0 and oi_chg >= 0.10:
                        code_rolls[d] = "proxy_suspected_roll"
        out[code] = code_rolls
    return out


def precompute_vol_regime_cutoffs(
    series: dict[str, dict[str, Any]],
    *,
    train_start: str = TRAIN_START,
    train_end: str = TRAIN_END,
) -> tuple[float, float, float]:
    """Compute Q25 / Q50 / Q75 of ATR14/Close strictly on Train bars (no lookahead)."""
    ratios: list[float] = []
    for s in series.values():
        hist = s["hist"]
        for i in range(14, len(hist)):
            d = str(hist[i]["date"])[:10]
            if d < train_start or d > train_end:
                continue
            a = hb.atr14(hist, i)
            c = float(hist[i]["close"] or 0.0)
            if a and a > 0 and c > 0:
                ratios.append(float(a) / c)
    ratios.sort()
    n = len(ratios)
    if n < 4:
        return (0.01, 0.02, 0.03)
    return (ratios[n // 4], ratios[n // 2], ratios[(3 * n) // 4])


def _vol_bucket(ratio: float | None, cutoffs: tuple[float, float, float]) -> str:
    if ratio is None:
        return "unknown"
    q25, q50, q75 = cutoffs
    if ratio <= q25:
        return "Q1_low"
    if ratio <= q50:
        return "Q2_mid"
    if ratio <= q75:
        return "Q3_high"
    return "Q4_extreme"


def enrich_trades_itemized(
    closed_pnls: list[dict[str, Any]],
    series: dict[str, dict[str, Any]],
    idx_by_code: dict[str, dict[str, int]],
    roll_lookup: dict[str, dict[str, str]],
    vol_cutoffs: tuple[float, float, float],
    *,
    slippage_ticks: float = 1.0,
    fee_mult: float = 1.0,
    max_date: str = HARD_MAX_DATE,
) -> list[dict[str, Any]]:
    """Enrich every closed trade with exact net PnL, R fields, excess_stop_loss, stop quality, roll flags, and strata."""
    enriched: list[dict[str, Any]] = []
    for t in closed_pnls:
        ed = str(t.get("entry_date") or "")[:10]
        xd = str(t.get("date") or "")[:10]
        if ed > max_date or xd > max_date:
            raise RuntimeError(f"OOS_GUARD_VIOLATION in trade: {ed} -> {xd} > {max_date}")
        code = str(t.get("code") or "")
        direction = str(t.get("direction") or "")
        reason = str(t.get("reason") or "")
        entry = float(t.get("entry") or 0.0)
        exit_px = float(t.get("exit") or 0.0)
        stop = float(t.get("stop") or 0.0)
        lots = abs(int(t.get("lots") or 1))

        s = series[code]
        hist = s["hist"]
        meta = s["meta"]
        mult = float(meta.get("mult") or 1.0)
        bucket = str(meta.get("bucket") or "unknown")
        sign = 1.0 if direction == "多" else -1.0

        # Exact trade PnL (book_core.py:486-509 omits 'pnl', storing entry/exit/lots/roll_events)
        gross_pnl = (exit_px - entry) * mult * lots * sign
        entry_px_for_fee = float(t.get("entry_orig") or entry)
        entry_cost = hb.fill_cost(meta, entry_px_for_fee, lots, slippage_ticks=slippage_ticks, fee_mult=fee_mult)
        exit_cost = hb.fill_cost(meta, exit_px, lots, slippage_ticks=slippage_ticks, fee_mult=fee_mult)
        roll_cost = 0.0
        for ev in (t.get("roll_events") or []):
            if isinstance(ev, dict):
                oo = ev.get("old_open")
                no = ev.get("new_open")
                if oo is not None:
                    roll_cost += hb.fill_cost(meta, float(oo), lots, slippage_ticks=slippage_ticks, fee_mult=fee_mult)
                if no is not None:
                    roll_cost += hb.fill_cost(meta, float(no), lots, slippage_ticks=slippage_ticks, fee_mult=fee_mult)
        total_cost = entry_cost + exit_cost + roll_cost
        pnl = gross_pnl - total_cost

        risk_dist = abs(entry - stop)
        risk_yuan = risk_dist * mult * lots if risk_dist > 0 else 1e-9
        net_r = pnl / risk_yuan if risk_yuan > 0 else 0.0
        gross_r = gross_pnl / risk_yuan if risk_yuan > 0 else 0.0

        ei = idx_by_code[code].get(ed)
        xi = idx_by_code[code].get(xd)

        # Pre-entry ATR14 / close (signal day = ei - 1)
        sig_i = (ei - 1) if (ei is not None and ei > 0) else ei
        entry_atr = hb.atr14(hist, sig_i) if (sig_i is not None and sig_i >= 14) else None
        sig_close = float(hist[sig_i]["close"]) if (sig_i is not None and sig_i >= 0) else entry
        vol_ratio = (float(entry_atr) / sig_close) if (entry_atr and sig_close > 0) else None
        vol_regime = _vol_bucket(vol_ratio, vol_cutoffs)

        # Daily OHLC approx mfe_R / mae_R
        mfe_r = 0.0
        mae_r = 0.0
        if ei is not None and xi is not None and risk_dist > 0:
            lo_i = min(ei, xi)
            hi_i = max(ei, xi)
            seg = hist[lo_i : hi_i + 1]
            max_h = max(float(b["high"]) for b in seg)
            min_l = min(float(b["low"]) for b in seg)
            if direction == "多":
                mfe_r = max(0.0, (max_h - entry) / risk_dist)
                mae_r = min(0.0, (min_l - entry) / risk_dist)
            else:
                mfe_r = max(0.0, (entry - min_l) / risk_dist)
                mae_r = min(0.0, (entry - max_h) / risk_dist)

        # Exact excess_stop_loss (gap beyond planned stop)
        excess_pts = 0.0
        excess_yuan = 0.0
        excess_r = 0.0
        if reason == "stop" and risk_dist > 0:
            if direction == "多":
                excess_pts = max(0.0, stop - exit_px)
            else:
                excess_pts = max(0.0, exit_px - stop)
            excess_yuan = excess_pts * mult * lots
            excess_r = excess_pts / risk_dist

        # Stop quality (strictly within hist <= max_date)
        cont_adv_3d = None
        cont_adv_5d = None
        rev_fav_3d = None
        rev_fav_5d = None
        noise_sweep = None
        if reason == "stop" and xi is not None:
            if xi + 3 < len(hist):
                c3 = float(hist[xi + 3]["close"])
                cont_adv_3d = (c3 < exit_px) if direction == "多" else (c3 > exit_px)
                seg3 = hist[xi + 1 : xi + 4]
                if direction == "多":
                    rev_fav_3d = any(float(b["close"]) > entry for b in seg3)
                else:
                    rev_fav_3d = any(float(b["close"]) < entry for b in seg3)
            if xi + 5 < len(hist):
                c5 = float(hist[xi + 5]["close"])
                cont_adv_5d = (c5 < exit_px) if direction == "多" else (c5 > exit_px)
                seg5 = hist[xi + 1 : xi + 6]
                if direction == "多":
                    rev_fav_5d = any(float(b["close"]) > entry for b in seg5)
                    worst_after = min(float(b["low"]) for b in seg5)
                    extra_adv = max(0.0, exit_px - worst_after)
                else:
                    rev_fav_5d = any(float(b["close"]) < entry for b in seg5)
                    worst_after = max(float(b["high"]) for b in seg5)
                    extra_adv = max(0.0, worst_after - exit_px)
                if entry_atr and entry_atr > 0:
                    noise_sweep = bool(rev_fav_5d and (extra_adv < float(entry_atr)))

        roll_kind = (roll_lookup.get(code) or {}).get(xd) if reason == "stop" else None

        enriched.append(
            {
                "entry_key": (ed, code, direction),
                "code": code,
                "bucket": bucket,
                "direction": direction,
                "entry_date": ed,
                "date": xd,
                "entry": entry,
                "exit": exit_px,
                "stop": stop,
                "lots": lots,
                "gross_pnl": round(gross_pnl, 2),
                "cost_yuan": round(total_cost, 2),
                "pnl": round(pnl, 2),
                "gross_R": round(gross_r, 5),
                "net_R": round(net_r, 5),
                "engine_R": float(t.get("R") or 0.0),
                "reason": reason,
                "initial_risk_R": 1.0,
                "mfe_R": round(mfe_r, 4),
                "mae_R": round(mae_r, 4),
                "mfe_mae_method": "daily_ohlc_approx",
                "excess_stop_pts": round(excess_pts, 4),
                "excess_stop_yuan": round(excess_yuan, 2),
                "excess_stop_R": round(excess_r, 4),
                "vol_regime": vol_regime,
                "roll_stop_kind": roll_kind,
                "cont_adv_3d": cont_adv_3d,
                "cont_adv_5d": cont_adv_5d,
                "rev_fav_3d": rev_fav_3d,
                "rev_fav_5d": rev_fav_5d,
                "noise_sweep": noise_sweep,
                "tail_excess_stop": bool(reason == "stop" and excess_r > 0.25),
            }
        )
    return enriched


def _dd_and_recovery_from_equity(curve_vals: list[float]) -> tuple[float, int]:
    """Compute max drawdown (%) and max drawdown recovery duration (in trading days)."""
    if not curve_vals:
        return 0.0, 0
    peak = curve_vals[0]
    max_dd = 0.0
    cur_underwater = 0
    max_recovery = 0
    for v in curve_vals:
        if v >= peak:
            peak = v
            if cur_underwater > max_recovery:
                max_recovery = cur_underwater
            cur_underwater = 0
        else:
            cur_underwater += 1
            if peak > 0:
                dd = (peak - v) / peak * 100.0
                if dd > max_dd:
                    max_dd = dd
    if cur_underwater > max_recovery:
        max_recovery = cur_underwater
    return round(max_dd, 3), int(max_recovery)


def build_daily_return_series_from_trades(
    trades: list[dict[str, Any]],
    dates: list[str],
    *,
    equity0: float,
) -> tuple[list[float], list[float]]:
    """Build daily simple returns and equity path (additive realized PnL on equity0) over `dates`."""
    pnl_by_day: dict[str, float] = defaultdict(float)
    for t in trades:
        xd = str(t.get("date") or "")[:10]
        if xd:
            pnl_by_day[xd] += float(t.get("pnl") or 0.0)
    eq = float(equity0)
    rets: list[float] = []
    eq_curve: list[float] = []
    for d in dates:
        dp = pnl_by_day.get(d, 0.0)
        rets.append(dp / float(equity0) if equity0 > 0 else 0.0)
        eq += dp
        eq_curve.append(eq)
    return rets, eq_curve


def summarize_trades(
    trades: list[dict[str, Any]],
    dates: list[str],
    *,
    equity0: float,
    portfolio_curve: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute all required itemized metrics (no single overall score)."""
    n = len(trades)
    if n == 0:
        return {
            "n_trades": 0,
            "total_pnl_yuan": 0.0,
            "expectancy_yuan": 0.0,
            "expectancy_R": 0.0,
            "win_rate_pct": 0.0,
            "avg_win_R": 0.0,
            "avg_loss_R": 0.0,
            "avg_win_yuan": 0.0,
            "avg_loss_yuan": 0.0,
            "max_dd_pct": 0.0,
            "dd_recovery_days": 0,
            "max_consecutive_losses": 0,
            "stop_trigger_rate_pct": 0.0,
            "mean_initial_risk_R": 1.0,
            "mean_mfe_R_daily_approx": 0.0,
            "mean_mae_R_daily_approx": 0.0,
            "excess_stop_loss": {},
            "stop_quality": {},
            "roll_day_stops": {},
        }

    pnls = [float(t["pnl"]) for t in trades]
    rs = [float(t["net_R"]) for t in trades]
    wins = [t for t in trades if float(t["pnl"]) > 0]
    losses = [t for t in trades if float(t["pnl"]) <= 0]

    # Max consecutive losses (ordered by exit date, then entry date)
    ordered = sorted(trades, key=lambda x: (x["date"], x["entry_date"], x["code"]))
    cur_l = max_l = 0
    for t in ordered:
        if float(t["pnl"]) <= 0:
            cur_l += 1
            if cur_l > max_l:
                max_l = cur_l
        else:
            cur_l = 0

    if portfolio_curve is not None:
        dset = set(dates)
        eq_vals = [float(c["equity"]) for c in portfolio_curve if str(c["date"])[:10] in dset]
        max_dd, dd_rec = _dd_and_recovery_from_equity(eq_vals)
        ret_pct = round(((eq_vals[-1] / eq_vals[0]) - 1.0) * 100.0, 3) if len(eq_vals) >= 2 and eq_vals[0] > 0 else 0.0
    else:
        _, eq_vals = build_daily_return_series_from_trades(trades, dates, equity0=equity0)
        max_dd, dd_rec = _dd_and_recovery_from_equity(eq_vals)
        ret_pct = round((sum(pnls) / float(equity0)) * 100.0, 3) if equity0 > 0 else 0.0

    stops = [t for t in trades if t["reason"] == "stop"]
    n_stops = len(stops)

    # Excess stop loss stats
    gap_stops = [t for t in stops if float(t["excess_stop_pts"]) > 0]
    tot_ex_yuan = sum(float(t["excess_stop_yuan"]) for t in stops)
    mean_ex_r = (sum(float(t["excess_stop_R"]) for t in stops) / n_stops) if n_stops else 0.0
    max_ex_r = max((float(t["excess_stop_R"]) for t in stops), default=0.0)

    # Stop quality stats
    def _rate(items: list[Any]) -> float | None:
        valid = [x for x in items if x is not None]
        return round(sum(1 for x in valid if x) / len(valid) * 100.0, 2) if valid else None

    # Roll-day stops
    exact_roll_stops = [t for t in stops if t["roll_stop_kind"] == "exact_main_map_roll"]
    proxy_roll_stops = [t for t in stops if t["roll_stop_kind"] == "proxy_suspected_roll"]
    all_roll_stops = exact_roll_stops + proxy_roll_stops

    return {
        "n_trades": n,
        "total_pnl_yuan": round(sum(pnls), 2),
        "ret_pct_on_equity0": ret_pct,
        "expectancy_yuan": round(sum(pnls) / n, 2),
        "expectancy_R": round(sum(rs) / n, 4),
        "win_rate_pct": round(len(wins) / n * 100.0, 2),
        "avg_win_R": round(sum(float(t["net_R"]) for t in wins) / len(wins), 4) if wins else 0.0,
        "avg_loss_R": round(sum(float(t["net_R"]) for t in losses) / len(losses), 4) if losses else 0.0,
        "avg_win_yuan": round(sum(float(t["pnl"]) for t in wins) / len(wins), 2) if wins else 0.0,
        "avg_loss_yuan": round(sum(float(t["pnl"]) for t in losses) / len(losses), 2) if losses else 0.0,
        "max_dd_pct": max_dd,
        "dd_recovery_days": dd_rec,
        "max_consecutive_losses": max_l,
        "stop_trigger_n": n_stops,
        "stop_trigger_rate_pct": round(n_stops / n * 100.0, 2),
        "mean_initial_risk_R": 1.0,
        "mean_mfe_R_daily_approx": round(sum(float(t["mfe_R"]) for t in trades) / n, 4),
        "mean_mae_R_daily_approx": round(sum(float(t["mae_R"]) for t in trades) / n, 4),
        "excess_stop_loss": {
            "gap_beyond_stop_n": len(gap_stops),
            "gap_beyond_stop_share_of_stops_pct": round(len(gap_stops) / n_stops * 100.0, 2) if n_stops else 0.0,
            "total_excess_yuan": round(tot_ex_yuan, 2),
            "mean_excess_R_across_stops": round(mean_ex_r, 4),
            "max_excess_R": round(max_ex_r, 4),
        },
        "stop_quality": {
            "continued_adverse_3d_pct": _rate([t["cont_adv_3d"] for t in stops]),
            "continued_adverse_5d_pct": _rate([t["cont_adv_5d"] for t in stops]),
            "reversed_favorable_3d_pct": _rate([t["rev_fav_3d"] for t in stops]),
            "reversed_favorable_5d_pct": _rate([t["rev_fav_5d"] for t in stops]),
            "normal_noise_sweep_pct": _rate([t["noise_sweep"] for t in stops]),
            "tail_excess_stop_gt_025R_pct": round(
                sum(1 for t in stops if t["tail_excess_stop"]) / n_stops * 100.0, 2
            )
            if n_stops
            else 0.0,
        },
        "roll_day_stops": {
            "total_roll_stops_n": len(all_roll_stops),
            "exact_main_map_roll_stops_n": len(exact_roll_stops),
            "proxy_suspected_roll_stops_n": len(proxy_roll_stops),
            "share_of_stops_pct": round(len(all_roll_stops) / n_stops * 100.0, 2) if n_stops else 0.0,
            "share_of_all_trades_pct": round(len(all_roll_stops) / n * 100.0, 3),
            "roll_stops_pnl_yuan": round(sum(float(t["pnl"]) for t in all_roll_stops), 2),
            "roll_stops_excess_yuan": round(sum(float(t["excess_stop_yuan"]) for t in all_roll_stops), 2),
        },
    }


def compute_stratified_summary(
    trades: list[dict[str, Any]],
    key_field: str,
) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in trades:
        groups[str(t.get(key_field) or "unknown")].append(t)
    out: dict[str, dict[str, Any]] = {}
    for k, rows in sorted(groups.items()):
        n = len(rows)
        tot = sum(float(r["pnl"]) for r in rows)
        exp_r = sum(float(r["net_R"]) for r in rows) / n if n else 0.0
        wr = sum(1 for r in rows if float(r["pnl"]) > 0) / n * 100.0 if n else 0.0
        out[k] = {
            "n_trades": n,
            "expectancy_yuan": round(tot / n, 2) if n else 0.0,
            "expectancy_R": round(exp_r, 4),
            "win_rate_pct": round(wr, 2),
            "total_pnl_yuan": round(tot, 2),
        }
    return out


def compute_c2_k_stability(variant_metrics: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Evaluate adjacent-k smoothness for C2 across k in 0.8..2.0 (not just peak)."""
    ks = [0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0]
    rows = []
    for k in ks:
        name = f"C2_k{int(round(k * 10)):02d}"
        m = variant_metrics.get(name) or {}
        rows.append(
            {
                "k": k,
                "name": name,
                "expectancy_R": float(m.get("expectancy_R") or 0.0),
                "expectancy_yuan": float(m.get("expectancy_yuan") or 0.0),
                "win_rate_pct": float(m.get("win_rate_pct") or 0.0),
                "stop_trigger_rate_pct": float(m.get("stop_trigger_rate_pct") or 0.0),
            }
        )
    exps = [r["expectancy_R"] for r in rows]
    diffs = [abs(exps[i + 1] - exps[i]) for i in range(len(exps) - 1)]
    positive_ks = [r["k"] for r in rows if r["expectancy_R"] > 0]
    # Find longest contiguous positive k plateau
    best_plateau: list[float] = []
    cur: list[float] = []
    for r in rows:
        if r["expectancy_R"] > 0:
            cur.append(r["k"])
            if len(cur) > len(best_plateau):
                best_plateau = list(cur)
        else:
            cur = []
    max_adj_jump = max(diffs) if diffs else 0.0
    mean_adj_jump = statistics.mean(diffs) if diffs else 0.0
    spread = (max(exps) - min(exps)) if exps else 0.0
    return {
        "curve": rows,
        "positive_k_values": positive_ks,
        "longest_positive_contiguous_plateau": best_plateau,
        "max_adjacent_delta_R": round(max_adj_jump, 4),
        "mean_adjacent_delta_R": round(mean_adj_jump, 4),
        "range_R": round(spread, 4),
        "smooth_monotonic_or_plateau": bool(max_adj_jump <= 0.08),
    }


def evaluate_h1_hypothesis(
    *,
    stress_enriched_by_variant: dict[str, list[dict[str, Any]]],
    common_keys_all: set[tuple[str, str, str]],
    all_trade_dates: list[str],
    representative_c2: str = "C2_k14",
    benchmark_c1: str = "C1_mid",
) -> dict[str, Any]:
    """Quantitatively test H1: under Stress cost, does C2 beat C1 in >=60% of WF windows & >=60% of symbols?"""
    # Build 5 non-overlapping chronological evaluation windows across train+validation (with 5-bar purge gaps)
    n_d = len(all_trade_dates)
    win_size = n_d // 5
    windows: list[tuple[str, str]] = []
    for w in range(5):
        lo = w * win_size + (5 if w > 0 else 0)
        hi = ((w + 1) * win_size - 1) if w < 4 else (n_d - 1)
        if lo < hi:
            windows.append((all_trade_dates[lo], all_trade_dates[hi]))

    def _eval_pair(c2_name: str, c1_name: str, subset_only: bool) -> dict[str, Any]:
        c2_rows = stress_enriched_by_variant[c2_name]
        c1_rows = stress_enriched_by_variant[c1_name]
        if subset_only:
            c2_rows = [r for r in c2_rows if r["entry_key"] in common_keys_all]
            c1_rows = [r for r in c1_rows if r["entry_key"] in common_keys_all]

        win_details = []
        win_beats = 0
        for ws, we in windows:
            r2 = [r["net_R"] for r in c2_rows if ws <= r["entry_date"] <= we]
            r1 = [r["net_R"] for r in c1_rows if ws <= r["entry_date"] <= we]
            e2 = statistics.mean(r2) if r2 else 0.0
            e1 = statistics.mean(r1) if r1 else 0.0
            beat = e2 > e1
            if beat:
                win_beats += 1
            win_details.append(
                {"start": ws, "end": we, "n2": len(r2), "n1": len(r1), "c2_exp_R": round(e2, 4), "c1_exp_R": round(e1, 4), "c2_beats_c1": beat}
            )

        syms = sorted({r["code"] for r in c2_rows} & {r["code"] for r in c1_rows})
        sym_beats = 0
        sym_details = {}
        for sym in syms:
            r2 = [r["net_R"] for r in c2_rows if r["code"] == sym]
            r1 = [r["net_R"] for r in c1_rows if r["code"] == sym]
            e2 = statistics.mean(r2)
            e1 = statistics.mean(r1)
            beat = e2 > e1
            if beat:
                sym_beats += 1
            sym_details[sym] = {"n": len(r2), "c2_exp_R": round(e2, 4), "c1_exp_R": round(e1, 4), "c2_beats_c1": beat}

        win_share = round(win_beats / len(windows) * 100.0, 1) if windows else 0.0
        sym_share = round(sym_beats / len(syms) * 100.0, 1) if syms else 0.0
        return {
            "c2_variant": c2_name,
            "c1_variant": c1_name,
            "subset": "common_subset" if subset_only else "full_sample",
            "wf_windows_total": len(windows),
            "wf_windows_c2_wins": win_beats,
            "wf_windows_win_share_pct": win_share,
            "wf_passes_60pct": win_share >= 60.0,
            "active_symbols_total": len(syms),
            "symbols_c2_wins": sym_beats,
            "symbols_win_share_pct": sym_share,
            "symbols_passes_60pct": sym_share >= 60.0,
            "h1_supported_by_window_and_symbol": bool(win_share >= 60.0 and sym_share >= 60.0),
            "window_details": win_details,
        }

    # Test representative C2_k14 AND all C2 k values vs C1_mid (plus C2_k14 vs C1_wide / C1_tight)
    by_k_common = {
        f"C2_k{int(round(k * 10)):02d}": _eval_pair(f"C2_k{int(round(k * 10)):02d}", benchmark_c1, True)
        for k in (0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0)
    }
    by_k_full = {
        f"C2_k{int(round(k * 10)):02d}": _eval_pair(f"C2_k{int(round(k * 10)):02d}", benchmark_c1, False)
        for k in (0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0)
    }
    return {
        "primary_common_subset_vs_C1_mid": by_k_common,
        "reference_full_sample_vs_C1_mid": by_k_full,
        "representative_vs_C1_wide_common": _eval_pair(representative_c2, "C1_wide", True),
        "representative_vs_C1_tight_common": _eval_pair(representative_c2, "C1_tight", True),
    }


def run_pilot(
    *,
    root: Path = REPO_ROOT,
    spec_path: Path = SPEC_PATH,
    out_dir: Path = DEFAULT_OUT_DIR,
) -> dict[str, Any]:
    t_start = time.time()
    out_dir.mkdir(parents=True, exist_ok=True)
    spec = json.loads(spec_path.read_text(encoding="utf-8"))

    # 0. Pre-flight OOS untouched verification
    oos_before = get_oos_status(
        strategy_id=spec["strategy_id"],
        oos_start=OOS_START,
        oos_end=OOS_END,
        root=root,
    )
    if oos_before["consumed"]:
        raise RuntimeError("OOS is already marked consumed before pilot start!")

    # 1. Load offline daily data STRICTLY <= 2025-08-20 and run hard OOS guard
    series, uni = load_offline_daily_series(root, start_date=WARMUP_START, end_date=HARD_MAX_DATE)
    assert_no_oos_bars(series, max_date=HARD_MAX_DATE)
    symbols = [s["meta"] for s in series.values()]
    tick_by_code = {c: float(s["meta"].get("tick") or 1.0) for c, s in series.items()}
    idx_by_code = {
        code: {str(b["date"])[:10]: i for i, b in enumerate(s["hist"])}
        for code, s in series.items()
    }

    # Build train+val trading calendar
    all_dates = sorted({str(b["date"])[:10] for s in series.values() for b in s["hist"]})
    train_dates = [d for d in all_dates if TRAIN_START <= d <= TRAIN_END]
    val_dates = [d for d in all_dates if VAL_START <= d <= VAL_END]
    train_val_dates = train_dates + val_dates
    if any(d > HARD_MAX_DATE for d in all_dates):
        raise RuntimeError("OOS_GUARD_VIOLATION in calendar dates")

    # 2. Register experiment in isolated pilot ledger BEFORE running
    data_snapshot_id = compute_data_snapshot_id(series)
    config_hash = compute_config_hash(root, spec_path)
    reg_record = {
        "experiment_id": spec["experiment_id"],
        "name": "path_a_daily_stop_comparison_p1_train_val",
        "kind": "stop_loss_comparison_pilot",
        "strategy_version": spec["strategy_version"],
        "data_snapshot_id": data_snapshot_id,
        "config_hash": config_hash,
        "sample": {
            "train_start": TRAIN_START,
            "train_end": TRAIN_END,
            "validation_start": VAL_START,
            "validation_end": VAL_END,
            "oos_start": OOS_START,
            "oos_end": OOS_END,
        },
        "n_trials": int(spec["n_trials"]),
        "cost_model_version": spec["cost_model_version"],
        "params": {
            "mode": "base",
            "carry_bypass": False,
            "no_minute": True,
            "target_decoupling": "Option_A_sentinel_1e6_ATR",
            "option_hedge": False,
            "c3_bounds_atr": [0.4, 3.0],
        },
        "notes": "Pre-registered train+validation only run; final OOS untouched.",
    }
    ledger_res = register_structured_experiment(reg_record, root=out_dir, status="Research")
    if not ledger_res["ok"] or ledger_res["status"] != "PASS":
        raise RuntimeError(f"Experiment ledger registration INCOMPLETE: {ledger_res}")

    # 3. Precompute main_map, train median ATR (strictly Train!), swings, vol cutoffs, roll lookup
    main_map = build_main_map(series, root=root, start=WARMUP_START)
    roll_lookup = build_roll_day_lookup(series, main_map)
    train_med_atr = compute_train_median_atr(series, train_start=TRAIN_START, train_end=TRAIN_END)
    swings = precompute_causal_swings(series, swing_ks=(2, 3))
    vol_cutoffs = precompute_vol_regime_cutoffs(series, train_start=TRAIN_START, train_end=TRAIN_END)
    variants = build_15_variant_specs(train_median_atr=train_med_atr, tick_by_code=tick_by_code)

    pack = (series, {}, {})
    equity0 = float(uni["equity"])
    common_sim_kw = dict(
        mode="base",
        equity0=equity0,
        risk_pct=float(uni["risk_pct"]),
        max_positions=int(uni["max_positions"]),
        max_gross_pct=float(uni["max_gross_exposure_pct"]),
        max_port_risk=float(uni["max_portfolio_risk_pct"]),
        max_per_bucket=int(uni["max_per_bucket"]),
        min_r20=float(uni["min_r20_pct"]),
        min_r60=float(uni["min_r60_pct"]),
        stop_atr_mult=BASELINE_STOP_ATR_MULT,
        reward_rr=BASELINE_REWARD_RR,
        option_hedge=False,
        carry_bypass={"enabled": False},
        vol_bypass={"enabled": False},
        fill_price="next_open",
        freeze_fix=True,
    )

    sl_ls = {"signal_layer": True, "no_minute": True, "skip_contract_overlay": True, "main_map": main_map}
    pt_ls = {"no_minute": True, "skip_contract_overlay": True, "main_map": main_map}

    # 4. Pre-run Full-Universe Entry Consistency Gate (Signal Layer Base)
    base_sl_out = hb.simulate(
        symbols, pack=pack, compound=False, cost_scenario="base", long_sample=sl_ls, **common_sim_kw
    )
    base_keys = extract_entry_keys(base_sl_out)

    sl_raw_outputs: dict[str, dict[str, Any]] = {"base": {}, "stress": {}, "extreme": {}}
    sl_skip_stats: dict[str, dict[str, Any]] = {}
    v_keys_gate: dict[str, list[tuple[str, str, str, str]]] = {}
    v_groups: dict[str, str] = {}

    for v in variants:
        st: dict[str, Any] = {}
        with scoped_variant_path_a_candidate(
            v, swing_cache=swings, preserve_baseline_eligibility=True, stats_out=st
        ):
            out = hb.simulate(
                symbols, pack=pack, compound=False, cost_scenario="base", long_sample=sl_ls, **common_sim_kw
            )
        if (out.get("exits") or {}).get("target", 0) != 0:
            raise RuntimeError(f"Option A sentinel target triggered unexpectedly on {v['name']}")
        sl_raw_outputs["base"][v["name"]] = out
        sl_skip_stats[v["name"]] = {
            "baseline_ok_n": st.get("baseline_ok_n", 0),
            "variant_ok_n": st.get("variant_ok_n", 0),
            "skipped_n": st.get("skipped_n", 0),
            "skip_reasons": dict(st.get("skip_reasons") or {}),
        }
        v_keys_gate[v["name"]] = extract_entry_keys(out)
        v_groups[v["name"]] = v["group"]

    consistency = verify_entry_consistency(
        baseline_keys=base_keys,
        variant_keys_by_name=v_keys_gate,
        variant_groups=v_groups,
        skip_stats_by_name=sl_skip_stats,
    )
    if not consistency["ok"]:
        raise RuntimeError(f"ENTRY_CONSISTENCY_GATE_FAILED: {json.dumps(consistency, ensure_ascii=False)}")

    # 5. Load cost scenario parameters from research_cost.json & run Portfolio Layer (Base/Stress/Extreme)
    cost_params: dict[str, tuple[float, float]] = {}
    for scen in COST_SCENARIOS:
        sc = load_cost_scenario(scen, root=root)
        cost_params[scen] = (float(sc["slippage_ticks"]), float(sc["fee_mult"]))

    # In signal_layer=True + compound=False, fills/exits are strictly invariant to cost tier;
    # reuse the 15 verified Base raw trade runs and apply exact hb.fill_cost per cost scenario.
    for scen in ("stress", "extreme"):
        sl_raw_outputs[scen] = sl_raw_outputs["base"]

    pt_raw_outputs: dict[str, dict[str, Any]] = {"base": {}, "stress": {}, "extreme": {}}
    pt_lots0_stats: dict[str, dict[str, int]] = {}
    for scen in COST_SCENARIOS:
        for v in variants:
            st = {}
            with scoped_variant_path_a_candidate(
                v, swing_cache=swings, preserve_baseline_eligibility=False, stats_out=st
            ):
                out = hb.simulate(
                    symbols, pack=pack, compound=True, cost_scenario=scen, long_sample=pt_ls, **common_sim_kw
                )
            pt_raw_outputs[scen][v["name"]] = out
            if scen == "base":
                pt_lots0_stats[v["name"]] = {
                    "lots0_dropped_n": int(st.get("lots0_dropped_n") or 0),
                    "c3_skipped_n": int(st.get("skipped_n") or 0),
                }

    # 6. Enrich Signal Layer trades with exact Base/Stress/Extreme costs & compute Common Trade Subsets
    sl_enriched: dict[str, dict[str, list[dict[str, Any]]]] = {sc: {} for sc in COST_SCENARIOS}
    for scen in COST_SCENARIOS:
        slip_t, fee_m = cost_params[scen]
        for v in variants:
            name = v["name"]
            sl_enriched[scen][name] = enrich_trades_itemized(
                sl_raw_outputs[scen][name].get("closed_pnls") or [],
                series,
                idx_by_code,
                roll_lookup,
                vol_cutoffs,
                slippage_ticks=slip_t,
                fee_mult=fee_m,
                max_date=HARD_MAX_DATE,
            )

    # Common trade subset keys across ALL 15 variants (using closed trades in Train and Validation)
    def _split_trades(rows: list[dict[str, Any]], start: str, end: str) -> list[dict[str, Any]]:
        return [r for r in rows if start <= r["entry_date"] <= end]

    train_common_keys: set[tuple[str, str, str]] | None = None
    val_common_keys: set[tuple[str, str, str]] | None = None
    for v in variants:
        name = v["name"]
        tk = {r["entry_key"] for r in _split_trades(sl_enriched["base"][name], TRAIN_START, TRAIN_END)}
        vk = {r["entry_key"] for r in _split_trades(sl_enriched["base"][name], VAL_START, VAL_END)}
        train_common_keys = tk if train_common_keys is None else (train_common_keys & tk)
        val_common_keys = vk if val_common_keys is None else (val_common_keys & vk)
    train_common_keys = train_common_keys or set()
    val_common_keys = val_common_keys or set()
    all_common_keys = train_common_keys | val_common_keys

    # 7. Assemble Signal Layer Reports (Common Subset PRIMARY + Full Sample REFERENCE + Roll-Excluded SENSITIVITY)
    sl_summary: dict[str, Any] = {
        "common_subset": {"train": {}, "validation": {}},
        "full_sample": {"train": {}, "validation": {}},
        "roll_excluded_common_subset": {"train": {}, "validation": {}},
        "roll_excluded_full_sample": {"train": {}, "validation": {}},
    }
    sl_stratified_stress_common: dict[str, dict[str, Any]] = {"train": {}, "validation": {}}
    sl_defect_02: dict[str, dict[str, Any]] = {"train": {}, "validation": {}}

    # Return matrices for PSR / DSR / PBO (Stress cost, common subset AND full sample)
    ret_matrix_train_common: dict[str, list[float]] = {}
    ret_matrix_val_common: dict[str, list[float]] = {}
    ret_matrix_train_full: dict[str, list[float]] = {}
    ret_matrix_val_full: dict[str, list[float]] = {}

    for scen in COST_SCENARIOS:
        for split_name, s_start, s_end, s_dates, ckeys in (
            ("train", TRAIN_START, TRAIN_END, train_dates, train_common_keys),
            ("validation", VAL_START, VAL_END, val_dates, val_common_keys),
        ):
            sl_summary["common_subset"][split_name][scen] = {}
            sl_summary["full_sample"][split_name][scen] = {}
            sl_summary["roll_excluded_common_subset"][split_name][scen] = {}
            sl_summary["roll_excluded_full_sample"][split_name][scen] = {}

            for v in variants:
                name = v["name"]
                full_rows = _split_trades(sl_enriched[scen][name], s_start, s_end)
                comm_rows = [r for r in full_rows if r["entry_key"] in ckeys]
                no_roll_full = [r for r in full_rows if r["roll_stop_kind"] is None]
                no_roll_comm = [r for r in comm_rows if r["roll_stop_kind"] is None]

                sl_summary["common_subset"][split_name][scen][name] = summarize_trades(
                    comm_rows, s_dates, equity0=equity0
                )
                sl_summary["full_sample"][split_name][scen][name] = summarize_trades(
                    full_rows, s_dates, equity0=equity0
                )
                sl_summary["roll_excluded_common_subset"][split_name][scen][name] = summarize_trades(
                    no_roll_comm, s_dates, equity0=equity0
                )
                sl_summary["roll_excluded_full_sample"][split_name][scen][name] = summarize_trades(
                    no_roll_full, s_dates, equity0=equity0
                )

                if scen == "stress":
                    r_c, _ = build_daily_return_series_from_trades(comm_rows, s_dates, equity0=equity0)
                    r_f, _ = build_daily_return_series_from_trades(full_rows, s_dates, equity0=equity0)
                    if split_name == "train":
                        ret_matrix_train_common[name] = r_c
                        ret_matrix_train_full[name] = r_f
                    else:
                        ret_matrix_val_common[name] = r_c
                        ret_matrix_val_full[name] = r_f

                    sl_stratified_stress_common[split_name][name] = {
                        "by_symbol": compute_stratified_summary(comm_rows, "code"),
                        "by_bucket": compute_stratified_summary(comm_rows, "bucket"),
                        "by_vol_regime": compute_stratified_summary(comm_rows, "vol_regime"),
                    }

                    # DEFECT-02 deferral sensitivity on Stress cost (common subset & full sample)
                    d7_c = audit_trades_for_defects(comm_rows, series, limit_pct=0.07, oos_start=OOS_START)
                    d5_c = audit_trades_for_defects(comm_rows, series, limit_pct=0.05, oos_start=OOS_START)
                    d7_f = audit_trades_for_defects(full_rows, series, limit_pct=0.07, oos_start=OOS_START)
                    d5_f = audit_trades_for_defects(full_rows, series, limit_pct=0.05, oos_start=OOS_START)
                    sl_defect_02[split_name][name] = {
                        "common_subset_7pct": d7_c["defect_02_exit"],
                        "common_subset_5pct": d5_c["defect_02_exit"],
                        "full_sample_7pct": d7_f["defect_02_exit"],
                        "full_sample_5pct": d5_f["defect_02_exit"],
                    }

    # 8. Portfolio Layer Reference Summary (Train & Validation separately, Base/Stress/Extreme)
    pt_summary: dict[str, dict[str, Any]] = {"train": {}, "validation": {}}
    for scen in COST_SCENARIOS:
        slip_t, fee_m = cost_params[scen]
        pt_summary["train"][scen] = {}
        pt_summary["validation"][scen] = {}
        for v in variants:
            name = v["name"]
            out = pt_raw_outputs[scen][name]
            enr = enrich_trades_itemized(
                out.get("closed_pnls") or [],
                series,
                idx_by_code,
                roll_lookup,
                vol_cutoffs,
                slippage_ticks=slip_t,
                fee_mult=fee_m,
                max_date=HARD_MAX_DATE,
            )
            curve = out.get("equity_curve") or []
            tr_rows = _split_trades(enr, TRAIN_START, TRAIN_END)
            va_rows = _split_trades(enr, VAL_START, VAL_END)
            pt_summary["train"][scen][name] = summarize_trades(
                tr_rows, train_dates, equity0=equity0, portfolio_curve=curve
            )
            pt_summary["validation"][scen][name] = summarize_trades(
                va_rows, val_dates, equity0=equity0, portfolio_curve=curve
            )
            pt_summary["train"][scen][name]["roll_open_gap_stops_engine_n"] = (
                out.get("roll_open_gap_stops_n") or 0
            )
            pt_summary["train"][scen][name]["lots0_dropped_total_n"] = pt_lots0_stats[name]["lots0_dropped_n"]

    # 9. C2 k-value stability (Train & Validation, Stress cost, Common Subset & Full Sample)
    c2_stability = {
        "common_subset_train_stress": compute_c2_k_stability(sl_summary["common_subset"]["train"]["stress"]),
        "common_subset_val_stress": compute_c2_k_stability(sl_summary["common_subset"]["validation"]["stress"]),
        "full_sample_train_stress": compute_c2_k_stability(sl_summary["full_sample"]["train"]["stress"]),
        "full_sample_val_stress": compute_c2_k_stability(sl_summary["full_sample"]["validation"]["stress"]),
    }

    # 10. H1 Quantitative Test (Stress cost: WF windows & active symbols >= 60%)
    h1_eval = evaluate_h1_hypothesis(
        stress_enriched_by_variant=sl_enriched["stress"],
        common_keys_all=all_common_keys,
        all_trade_dates=train_val_dates,
    )

    # 11. Walk-Forward Audit (3b.3), Multiple Testing Audit (3b.4), Cost Stress Audit (3b.5), Readonly Auditor (P0)
    # Pick representative best-on-Train C2 variant (frozen on Train, evaluated on Validation — zero Validation selection!)
    train_c2_common = {
        k: v["expectancy_R"]
        for k, v in sl_summary["common_subset"]["train"]["stress"].items()
        if k.startswith("C2_")
    }
    selected_c2_from_train = max(train_c2_common.items(), key=lambda kv: kv[1])[0]

    # Build chronological Walk-Forward folds across train+validation with purge=5, embargo=5
    wf_roll_dates = sorted({d for m in roll_lookup.values() for d in m.keys()})
    n_tv = len(train_val_dates)
    wf_folds: list[dict[str, Any]] = []
    # 4 expanding folds inside train+val (each with 10-bar purge+embargo gap and frozen params_hash)
    gap = 10  # purge=5 + embargo=5
    fold_specs = [
        (0, 480, 480 + gap, 680),
        (0, 680, 680 + gap, 880),
        (0, 880, 880 + gap, 1080),
        (0, 992, 992 + gap, n_tv - 1),
    ]
    for fid, (ts, te, os_, oe) in enumerate(fold_specs, start=1):
        if oe < n_tv and os_ < oe:
            wf_folds.append(
                {
                    "fold": fid,
                    "train_start": train_val_dates[ts],
                    "train_end": train_val_dates[te],
                    "oos_start": train_val_dates[os_],
                    "oos_end": train_val_dates[oe],
                    "params_hash_train": config_hash,
                    "params_hash_oos_by_bar": [config_hash] * (oe - os_ + 1),
                    "roll_handled": True,
                }
            )
    full_tv_rets, _ = build_daily_return_series_from_trades(
        [r for r in sl_enriched["stress"][selected_c2_from_train] if r["entry_key"] in all_common_keys],
        train_val_dates,
        equity0=equity0,
    )
    wf_audit = audit_walk_forward_futures(
        dates=train_val_dates,
        returns=full_tv_rets,
        folds=wf_folds,
        roll_dates=wf_roll_dates,
        min_purge_bars=5,
        min_embargo_bars=5,
        n_segments=5,
    )

    def _to_txk(cols_map: dict[str, list[float]]) -> list[list[float]]:
        names = sorted(cols_map.keys())
        t_len = len(cols_map[names[0]])
        return [[cols_map[nm][i] for nm in names] for i in range(t_len)]

    # Multiple testing audit on Train & Validation (Common Subset & Full Sample, Stress cost)
    mt_train_common = audit_multiple_testing(
        returns=ret_matrix_train_common[selected_c2_from_train],
        n_trials=int(spec["n_trials"]),
        trial_matrix=_to_txk(ret_matrix_train_common),
        root=root,
    )
    mt_val_common = audit_multiple_testing(
        returns=ret_matrix_val_common[selected_c2_from_train],
        n_trials=int(spec["n_trials"]),
        trial_matrix=_to_txk(ret_matrix_val_common),
        root=root,
    )
    mt_val_full = audit_multiple_testing(
        returns=ret_matrix_val_full[selected_c2_from_train],
        n_trials=int(spec["n_trials"]),
        trial_matrix=_to_txk(ret_matrix_val_full),
        root=root,
    )

    # Cost stress audit (using selected_c2_from_train on Validation & Train Common Subset)
    cs_val_common = audit_cost_stress(
        root=root,
        scenario_metrics={
            scen: {
                "expectancy_R": sl_summary["common_subset"]["validation"][scen][selected_c2_from_train]["expectancy_R"],
                "ret_pct": sl_summary["common_subset"]["validation"][scen][selected_c2_from_train]["ret_pct_on_equity0"],
                "max_dd_pct": sl_summary["common_subset"]["validation"][scen][selected_c2_from_train]["max_dd_pct"],
            }
            for scen in COST_SCENARIOS
        },
    )
    cs_train_common = audit_cost_stress(
        root=root,
        scenario_metrics={
            scen: {
                "expectancy_R": sl_summary["common_subset"]["train"][scen][selected_c2_from_train]["expectancy_R"],
                "ret_pct": sl_summary["common_subset"]["train"][scen][selected_c2_from_train]["ret_pct_on_equity0"],
                "max_dd_pct": sl_summary["common_subset"]["train"][scen][selected_c2_from_train]["max_dd_pct"],
            }
            for scen in COST_SCENARIOS
        },
    )

    # Write isolated pilot backtest metadata file for read-only auditor inspection
    pilot_bt_meta_path = out_dir / "pilot_bt_meta.json"
    pilot_bt_meta = {
        "ok": True,
        "fill_price": "next_open",
        "fill_series": "continuous_proxy",
        "start": TRAIN_START,
        "end": VAL_END,
        "n_days": len(train_val_dates),
        "closed_trades": sl_enriched["stress"][selected_c2_from_train][:50],
        "cost_scenario_contrast": {
            "ok": True,
            "rows": {
                scen: {
                    "ret_pct": sl_summary["common_subset"]["validation"][scen][selected_c2_from_train]["ret_pct_on_equity0"],
                    "expectancy_R": sl_summary["common_subset"]["validation"][scen][selected_c2_from_train]["expectancy_R"],
                    "max_dd_pct": sl_summary["common_subset"]["validation"][scen][selected_c2_from_train]["max_dd_pct"],
                }
                for scen in COST_SCENARIOS
            },
        },
    }
    pilot_bt_meta_path.write_text(json.dumps(pilot_bt_meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # Full Readonly Auditor check
    sample_bars = [
        dict(series["MA"]["hist"][-1], code="MA", price_basis="continuous", allow_continuous_fill=True)
    ]
    exec_rules_sha = _sha256_file(root / "execution_rules.json")
    backtest_rel = (
        pilot_bt_meta_path.relative_to(root).as_posix()
        if pilot_bt_meta_path.is_relative_to(root)
        else str(pilot_bt_meta_path)
    )
    auditor_input = {
        "strategy_id": spec["strategy_id"],
        "strategy_version": spec["strategy_version"],
        "experiment_id": spec["experiment_id"],
        "data_snapshot_id": data_snapshot_id,
        "config_hash": config_hash,
        "execution_rules_hash": exec_rules_sha,
        "universe_version": f"universe-27sym-{_sha256_file(root / 'universe.json')[:12]}",
        "cost_model_version": spec["cost_model_version"],
        "n_trials": int(spec["n_trials"]),
        "oos_access_count": 0,
        "sample": reg_record["sample"],
        "trades": sl_enriched["stress"][selected_c2_from_train][:20],
        "is_intraday": False,
    }
    auditor_report = run_readonly_audit(
        root=root,
        audit_input=auditor_input,
        strategy_spec=spec,
        bars_sample=sample_bars,
        expected_session=HARD_MAX_DATE,
        backtest_rel=backtest_rel,
    )

    # 12. Final OOS untouched verification
    oos_after = get_oos_status(
        strategy_id=spec["strategy_id"],
        oos_start=OOS_START,
        oos_end=OOS_END,
        root=root,
    )
    if oos_after["consumed"] or oos_after["access_count"] != 0:
        raise RuntimeError("OOS integrity violated during pilot run!")

    # 13. Persist full report under data/research_audit/pilots/daily_stop_comparison/
    report = {
        "schema": "cta-daily-stop-pilot-train-val-v1",
        "elapsed_sec": round(time.time() - t_start, 2),
        "live_trading": False,
        "auto_promote": False,
        "scope": "train_and_validation_only_oos_untouched",
        "scope_disclaimer": spec["scope_disclaimer"],
        "ledger_registration": {
            "ok": ledger_res["ok"],
            "status": ledger_res["status"],
            "experiment_id": spec["experiment_id"],
            "n_trials": int(spec["n_trials"]),
            "data_snapshot_id": data_snapshot_id,
            "config_hash": config_hash,
            "cost_model_version": spec["cost_model_version"],
            "ledger_path": str((out_dir / "data" / "experiments" / "ledger.jsonl").relative_to(root)),
        },
        "oos_guard": {
            "hard_max_date": HARD_MAX_DATE,
            "oos_locked_range": [OOS_START, OOS_END],
            "oos_consumed": oos_after["consumed"],
            "oos_access_count": oos_after["access_count"],
        },
        "entry_consistency_gate": consistency,
        "common_subset_counts": {
            "train_common_n": len(train_common_keys),
            "validation_common_n": len(val_common_keys),
            "train_baseline_n": len(_split_trades(sl_enriched["base"]["C2_k08"], TRAIN_START, TRAIN_END)),
            "validation_baseline_n": len(_split_trades(sl_enriched["base"]["C2_k08"], VAL_START, VAL_END)),
        },
        "c3_skip_summary": {
            name: sl_skip_stats[name] for name in sl_skip_stats if name.startswith("C3_")
        },
        "selected_c2_from_train_only": selected_c2_from_train,
        "signal_layer_main": sl_summary,
        "signal_layer_stratified_stress_common": sl_stratified_stress_common,
        "defect_02_sensitivity_stress": {
            "limit_pct_provenance": LIMIT_PCT_SOURCE_REPORT,
            "per_variant": sl_defect_02,
        },
        "c2_k_stability": c2_stability,
        "portfolio_layer_reference": {
            "disclaimer": "组合层入场集合非单变量对照（受 ENG-02 lots0 / ENG-03 组合帽缩放 / ENG-04 槽位路径依赖影响），仅作参考。",
            "lots0_and_c3_skips": pt_lots0_stats,
            "metrics": pt_summary,
        },
        "h1_evaluation": h1_eval,
        "walk_forward_audit": wf_audit,
        "multiple_testing_audit": {
            "selected_c2_from_train": selected_c2_from_train,
            "train_common_stress": mt_train_common,
            "validation_common_stress": mt_val_common,
            "validation_full_stress": mt_val_full,
        },
        "cost_stress_audit": {
            "train_common": cs_train_common,
            "validation_common": cs_val_common,
        },
        "auditor_report": auditor_report,
    }

    out_json = out_dir / "pilot_train_val_report.json"
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    rep = run_pilot()
    print(f"Pilot finished in {rep['elapsed_sec']}s -> {DEFAULT_OUT_DIR / 'pilot_train_val_report.json'}")
    print(f"Ledger OK={rep['ledger_registration']['ok']}, Consistency OK={rep['entry_consistency_gate']['ok']}, OOS consumed={rep['oos_guard']['oos_consumed']}")
    print(f"Auditor verdict={rep['auditor_report']['verdict']}, Selected C2 (Train)={rep['selected_c2_from_train_only']}")
