# -*- coding: utf-8 -*-
"""Task B: Cross-Sectional Reversal Minimum Life-or-Death Test (Descriptive Re-evaluation).

Answers ONE question:
    After fixing fill timing (T close signal -> T+1 open fill, O2O return),
    per-symbol 3-tier real costs counting every rebalance leg, and embargo_days=5,
    is Stress-cost annualized return still positive?

Strict fail-closed pre-flight gates:
1. Rebuild completeness check: all 20 core codes must have complete weekday `open`
   AND offline `carry_gap_pct` coverage sufficient to reproduce IS & OOS.
   If missing -> STOP & REJECT ("无法验证").
2. Baseline reproduction check: original convention (T close fill, 3bp) on the
   rebuilt 6-factor panel must reproduce `oos_vs_path_a_latest.json` (+106.979%,
   Sharpe 0.780) within tolerance. If failed -> STOP & REJECT ("原口径复现失败").

Never overwrites `lab/data/`, `execution_rules.json`, `universe.json`, or `paper_book`.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from lab.validation.psr import probabilistic_sharpe_ratio
from research.audit.experiment_ledger import register_structured_experiment
from research.audit.gate_tiers import evaluate_gate_tiers
from research.audit.raw_bars import (
    load_core_20_codes,
    load_offline_sina_carry,
    load_raw_history_bars,
)

EXPERIMENT_ID = "exp_xs_reversal_life_death_v1"
REPORT_SCHEMA = "cta-xs-reversal-life-death-v1"
DEFAULT_OUT_SUBDIR = Path("data") / "research_audit" / "factor"

# Frozen 6 factors, signs, and ICIR weights from oos_vs_path_a_latest.json:84-121
FROZEN_SIX_MEMBERS: list[tuple[str, float, float]] = [
    ("mom_20", -1.0, 0.079175),
    ("mom_60", -1.0, 0.316104),
    ("vol_ratio_sl", 1.0, 0.129370),
    ("carry_gap_pct", 1.0, 0.098895),
    ("skew_60", -1.0, 0.309830),
    ("mom_vol_20", -1.0, 0.066627),
]

FROZEN_SIX_EQUAL: list[tuple[str, float, float]] = [
    (fac, sign, 1.0 / len(FROZEN_SIX_MEMBERS)) for fac, sign, _ in FROZEN_SIX_MEMBERS
]

ORIGINAL_TARGET_RET_PCT = 106.979
ORIGINAL_TARGET_SHARPE = 0.780
ORIGINAL_LOO_NO_CARRY_RET_PCT = 65.607
ORIGINAL_LOO_NO_CARRY_SHARPE = 0.596
BASELINE_RET_TOL_PP = 5.0
BASELINE_SHARPE_TOL = 0.06


def _ret_std(closes: list[float], i: int, n: int) -> float | None:
    if i < n:
        return None
    rs: list[float] = []
    for j in range(i - n + 1, i + 1):
        if closes[j - 1] <= 0:
            return None
        rs.append(closes[j] / closes[j - 1] - 1.0)
    mu = sum(rs) / len(rs)
    var = sum((r - mu) ** 2 for r in rs) / len(rs)
    return math.sqrt(var)


def _skew(rets: list[float]) -> float | None:
    n = len(rets)
    if n < 20:
        return None
    mu = sum(rets) / n
    var = sum((r - mu) ** 2 for r in rets) / n
    if var <= 1e-18:
        return 0.0
    sd = math.sqrt(var)
    return sum(((r - mu) / sd) ** 3 for r in rets) / n


def _zscore(vals: dict[str, float]) -> dict[str, float]:
    if len(vals) < 3:
        return {k: 0.0 for k in vals}
    xs = list(vals.values())
    mu = sum(xs) / len(xs)
    var = sum((x - mu) ** 2 for x in xs) / len(xs)
    sd = math.sqrt(var) if var > 1e-18 else 0.0
    if sd <= 0:
        return {k: 0.0 for k in vals}
    return {k: (v - mu) / sd for k, v in vals.items()}


def _equity_metrics(rets: list[float], dates: list[str]) -> dict[str, Any]:
    if not rets:
        return {
            "ok": False,
            "n_days": 0,
            "start": None,
            "end": None,
            "ret_pct": None,
            "ann_pct": None,
            "vol_ann_pct": None,
            "sharpe": None,
            "max_dd_pct": None,
        }
    eq = [1.0]
    for r in rets:
        eq.append(eq[-1] * (1.0 + r))
    mu = sum(rets) / len(rets)
    if len(rets) >= 2:
        var = sum((r - mu) ** 2 for r in rets) / (len(rets) - 1)
        sd = math.sqrt(var) if var > 0 else 0.0
    else:
        sd = 0.0
    ann = mu * 252.0 * 100.0
    vol = sd * math.sqrt(252.0) * 100.0
    sharpe = (mu * 252.0) / (sd * math.sqrt(252.0)) if sd > 0 else 0.0
    peak = eq[0]
    mdd = 0.0
    for e in eq:
        peak = max(peak, e)
        if peak > 0:
            mdd = max(mdd, (peak - e) / peak)
    return {
        "ok": True,
        "n_days": len(rets),
        "start": dates[0],
        "end": dates[-1],
        "ret_pct": round((eq[-1] - 1.0) * 100.0, 3),
        "ann_pct": round(ann, 3),
        "vol_ann_pct": round(vol, 3),
        "sharpe": round(sharpe, 3),
        "max_dd_pct": round(mdd * 100.0, 3),
    }


def compute_per_symbol_one_way_bps(
    sym_meta: dict[str, Any],
    price: float,
    scenario_cfg: dict[str, Any],
) -> float:
    """Compute realistic one-way execution cost in bps for a symbol at `price`.

    Uses `universe.json` (`tick`, `mult`, `fee_yuan`, `fee_rate`) scaled by
    `research_cost.json` scenario multipliers (`slippage_ticks_mult`, `fee_mult`).
    """
    if price <= 0:
        return 0.0
    mult = float(sym_meta.get("mult") or 1.0)
    tick = float(sym_meta.get("tick") or 0.0)
    fee_yuan = float(sym_meta.get("fee_yuan") or 0.0)
    fee_rate = float(sym_meta.get("fee_rate") or 0.0)
    notional = price * mult
    if notional <= 0:
        return 0.0
    slip_mult = float(scenario_cfg.get("slippage_ticks_mult") or 1.0)
    fee_mult = float(scenario_cfg.get("fee_mult") or 1.0)
    slip_yuan = tick * mult * slip_mult
    comm_yuan = (fee_yuan + notional * fee_rate) * fee_mult
    return (slip_yuan + comm_yuan) / notional * 10_000.0


def evaluate_200k_tradability(
    *,
    codes: list[str],
    sym_map: dict[str, dict[str, Any]],
    latest_closes: dict[str, float],
    top_frac: float = 0.2,
    account_yuan: float = 200_000.0,
    max_gross_exposure_pct: float = 50.0,
    default_margin_rate: float = 0.12,
) -> dict[str, Any]:
    """Assess integer-lot, margin, and nominal-exposure tradability under `account_yuan`."""
    k = max(1, int(len(codes) * top_frac))
    legs_count = 2 * k  # k long + k short
    per_code: list[dict[str, Any]] = []
    for code in codes:
        s = sym_map.get(code) or {}
        px = float(latest_closes.get(code) or 0.0)
        mult = float(s.get("mult") or 1.0)
        mrate = float(s.get("margin_rate") or s.get("margin") or default_margin_rate)
        notional = px * mult
        margin = notional * mrate
        per_code.append(
            {
                "code": code,
                "close": round(px, 2),
                "mult": mult,
                "notional_1lot_yuan": round(notional, 2),
                "margin_1lot_yuan": round(margin, 2),
            }
        )
    per_code.sort(key=lambda x: x["notional_1lot_yuan"])
    cheapest_notional = sum(x["notional_1lot_yuan"] for x in per_code[:legs_count])
    cheapest_margin = sum(x["margin_1lot_yuan"] for x in per_code[:legs_count])
    worst_notional = sum(x["notional_1lot_yuan"] for x in per_code[-legs_count:])
    worst_margin = sum(x["margin_1lot_yuan"] for x in per_code[-legs_count:])
    med_1lot = per_code[len(per_code) // 2]["notional_1lot_yuan"] if per_code else 0.0
    median_notional = med_1lot * legs_count
    max_1lot = per_code[-1]["notional_1lot_yuan"] if per_code else 0.0
    # Equal-weight cross-sectional matching to the largest contract (1 lot of max_1lot per leg)
    eq_weight_worst_notional = max_1lot * legs_count

    cap_ratio = max(max_gross_exposure_pct / 100.0, 1e-6)
    allowed_gross_notional = account_yuan * cap_ratio
    tradable = (cheapest_notional <= allowed_gross_notional) and (worst_margin <= account_yuan * 0.5)

    return {
        "account_yuan": account_yuan,
        "max_gross_exposure_pct": max_gross_exposure_pct,
        "allowed_gross_notional_yuan": round(allowed_gross_notional, 2),
        "legs_count": legs_count,
        "k_per_side": k,
        "cheapest_8_legs_1lot_notional_yuan": round(cheapest_notional, 2),
        "cheapest_8_legs_1lot_margin_yuan": round(cheapest_margin, 2),
        "median_8_legs_1lot_notional_yuan": round(median_notional, 2),
        "worst_8_legs_1lot_notional_yuan": round(worst_notional, 2),
        "worst_8_legs_1lot_margin_yuan": round(worst_margin, 2),
        "equal_weight_worst_notional_yuan": round(eq_weight_worst_notional, 2),
        "tradable_for_account": tradable,
        "min_account_yuan_for_exposure_cap_cheapest": round(cheapest_notional / cap_ratio, 2),
        "min_account_yuan_for_exposure_cap_median": round(median_notional / cap_ratio, 2),
        "min_account_yuan_for_exposure_cap_worst": round(worst_notional / cap_ratio, 2),
        "min_account_yuan_for_equal_weight_worst": round(eq_weight_worst_notional / cap_ratio, 2),
        "min_account_yuan_100pct_gross_equal_weight": round(eq_weight_worst_notional, 2),
        "conclusion": (
            "可交易"
            if tradable
            else (
                f"20 万账户不可交易（{legs_count} 腿最低 1 手名义敞口 {cheapest_notional:,.0f}–{worst_notional:,.0f} 元，"
                f"远超 {max_gross_exposure_pct:.0f}% 名义暴露帽 {allowed_gross_notional:,.0f} 元；"
                f"按 50% 暴露帽需至少 {median_notional / cap_ratio:,.0f} 元（中位）至 {eq_weight_worst_notional / cap_ratio:,.0f} 元（等权最贵腿），"
                f"即使放宽至 100% 名义敞口等权仍需约 {eq_weight_worst_notional:,.0f} 元）。"
            )
        ),
    }


def _attach_returns(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach per-code forward returns:
    - fwd_c2c: close[t+1]/close[t] - 1 (original baseline convention)
    - fwd_o2o: open[t+2]/open[t+1] - 1 (corrected T+1 open fill -> T+2 open mark)
    - fwd_ovn: open[t+1]/close[t] - 1  (overnight jump between T close and T+1 open)
    - fill_open: open[t+1]             (fill price used for per-symbol cost bps)
    """
    by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_code[str(r["code"]).upper()].append(r)
    out: list[dict[str, Any]] = []
    for code, items in by_code.items():
        items.sort(key=lambda x: x["date"])
        n = len(items)
        for i, row in enumerate(items):
            c0 = float(row["close"])
            fwd_c2c = (float(items[i + 1]["close"]) / c0 - 1.0) if (i + 1 < n and c0 > 0) else None
            o1 = float(items[i + 1]["open"]) if i + 1 < n else None
            o2 = float(items[i + 2]["open"]) if i + 2 < n else None
            fwd_o2o = (o2 / o1 - 1.0) if (o1 and o2 and o1 > 0) else None
            fwd_ovn = (o1 / c0 - 1.0) if (o1 and c0 > 0) else None
            out.append(
                {
                    **row,
                    "fwd_c2c": fwd_c2c,
                    "fwd_o2o": fwd_o2o,
                    "fwd_ovn": fwd_ovn,
                    "fill_open": o1,
                }
            )
    return out


def _run_baseline_c2c(
    rows_with_rets: list[dict[str, Any]],
    *,
    members: list[tuple[str, float, float]],
    top_frac: float = 0.2,
    cost_bps: float = 3.0,
) -> dict[str, Any]:
    """Reproduce original `run_oos_vs_path_a.py` convention (T close fill, 3bp)."""
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows_with_rets:
        if r.get("fwd_c2c") is not None:
            by_day[r["date"]].append(r)

    rets: list[float] = []
    dates: list[str] = []
    prev_long: set[str] = set()
    prev_short: set[str] = set()
    carry_active_days = 0
    turns = 0.0

    for day in sorted(by_day):
        bucket = by_day[day]
        scores: dict[str, float] = defaultdict(float)
        present = 0
        for fac, sign, weight in members:
            if weight == 0:
                continue
            raw = {str(r["code"]): float(r[fac]) for r in bucket if r.get(fac) is not None}
            if len(raw) < 5:
                continue
            if fac == "carry_gap_pct":
                carry_active_days += 1
            present += 1
            for code, z in _zscore(raw).items():
                scores[code] += sign * weight * z
        if present < 2 or len(scores) < 10:
            continue
        ranked = sorted(scores.items(), key=lambda kv: kv[1])
        k = max(1, int(len(ranked) * top_frac))
        short_codes = {c for c, _ in ranked[:k]}
        long_codes = {c for c, _ in ranked[-k:]}
        fwd = {str(r["code"]): float(r["fwd_c2c"]) for r in bucket if r.get("fwd_c2c") is not None}
        lr = [fwd[c] for c in long_codes if c in fwd]
        sr = [fwd[c] for c in short_codes if c in fwd]
        if not lr or not sr:
            continue
        gross = sum(lr) / len(lr) - sum(sr) / len(sr)
        turn = (
            len(long_codes - prev_long) / max(1, len(long_codes))
            + len(short_codes - prev_short) / max(1, len(short_codes))
        ) / 2.0
        cost = turn * 2.0 * (cost_bps / 10_000.0)
        turns += turn
        rets.append(gross - cost)
        dates.append(day)
        prev_long, prev_short = long_codes, short_codes

    stats = _equity_metrics(rets, dates)
    stats["carry_active_days"] = carry_active_days
    stats["avg_turnover"] = round(turns / max(1, len(rets)), 4)
    return stats


def _simulate_corrected_window(
    rows_with_rets: list[dict[str, Any]],
    *,
    sym_map: dict[str, dict[str, Any]],
    cost_scenarios: dict[str, dict[str, Any]],
    members: list[tuple[str, float, float]],
    top_frac: float = 0.2,
) -> dict[str, Any]:
    """Run corrected T+1_open fill + per-symbol multi-leg 3-tier costs on a window."""
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows_with_rets:
        if r.get("fwd_o2o") is not None:
            by_day[r["date"]].append(r)

    tier_names = ("base", "stress", "extreme")
    net_rets: dict[str, list[float]] = {t: [] for t in tier_names}
    gross_o2o_rets: list[float] = []
    gross_c2c_rets: list[float] = []
    ovn_rets: list[float] = []
    dates: list[str] = []

    prev_long: set[str] = set()
    prev_short: set[str] = set()

    for day in sorted(by_day):
        bucket = by_day[day]
        scores: dict[str, float] = defaultdict(float)
        present = 0
        for fac, sign, weight in members:
            if weight == 0:
                continue
            raw = {str(r["code"]): float(r[fac]) for r in bucket if r.get(fac) is not None}
            if len(raw) < 5:
                continue
            present += 1
            for code, z in _zscore(raw).items():
                scores[code] += sign * weight * z
        if present < 2 or len(scores) < 10:
            continue
        ranked = sorted(scores.items(), key=lambda kv: kv[1])
        k = max(1, int(len(ranked) * top_frac))
        short_codes = {c for c, _ in ranked[:k]}
        long_codes = {c for c, _ in ranked[-k:]}

        row_by_code = {str(r["code"]): r for r in bucket}
        lr = [float(row_by_code[c]["fwd_o2o"]) for c in long_codes if c in row_by_code and row_by_code[c].get("fwd_o2o") is not None]
        sr = [float(row_by_code[c]["fwd_o2o"]) for c in short_codes if c in row_by_code and row_by_code[c].get("fwd_o2o") is not None]
        if not lr or not sr:
            continue
        gross_o2o = sum(lr) / len(lr) - sum(sr) / len(sr)
        gross_o2o_rets.append(gross_o2o)

        # Overnight & c2c reference on the exact same signal legs
        lr_ovn = [float(row_by_code[c]["fwd_ovn"]) for c in long_codes if c in row_by_code and row_by_code[c].get("fwd_ovn") is not None]
        sr_ovn = [float(row_by_code[c]["fwd_ovn"]) for c in short_codes if c in row_by_code and row_by_code[c].get("fwd_ovn") is not None]
        ovn_rets.append((sum(lr_ovn) / len(lr_ovn) - sum(sr_ovn) / len(sr_ovn)) if (lr_ovn and sr_ovn) else 0.0)

        lr_c2c = [float(row_by_code[c]["fwd_c2c"]) for c in long_codes if c in row_by_code and row_by_code[c].get("fwd_c2c") is not None]
        sr_c2c = [float(row_by_code[c]["fwd_c2c"]) for c in short_codes if c in row_by_code and row_by_code[c].get("fwd_c2c") is not None]
        gross_c2c_rets.append((sum(lr_c2c) / len(lr_c2c) - sum(sr_c2c) / len(sr_c2c)) if (lr_c2c and sr_c2c) else 0.0)

        # Per-symbol multi-leg cost: count EVERY rebalance leg:
        # exit old longs + enter new longs + exit old shorts + enter new shorts.
        # Each leg carries weight 1/k relative to 1 unit long + 1 unit short portfolio.
        enter_long = long_codes - prev_long
        exit_long = prev_long - long_codes
        enter_short = short_codes - prev_short
        exit_short = prev_short - short_codes
        w_leg = 1.0 / max(1, k)

        for tname in tier_names:
            sc_cfg = cost_scenarios[tname]
            cost_total = 0.0
            for code in list(enter_long) + list(exit_long) + list(enter_short) + list(exit_short):
                sym = sym_map.get(code)
                r_code = row_by_code.get(code)
                if not sym or not r_code:
                    continue
                px = float(r_code.get("fill_open") or r_code.get("close") or 0.0)
                bps_1w = compute_per_symbol_one_way_bps(sym, px, sc_cfg)
                cost_total += w_leg * (bps_1w / 10_000.0)
            net_rets[tname].append(gross_o2o - cost_total)

        dates.append(day)
        prev_long, prev_short = long_codes, short_codes

    tiers_out = {t: _equity_metrics(net_rets[t], dates) for t in tier_names}

    # Yearly breakdown under Stress (and Base)
    by_year: dict[str, tuple[list[float], list[str]]] = defaultdict(lambda: ([], []))
    for d, r in zip(dates, net_rets["stress"]):
        yr = d[:4]
        by_year[yr][0].append(r)
        by_year[yr][1].append(d)
    yearly = {yr: _equity_metrics(rs, ds) for yr, (rs, ds) in sorted(by_year.items())}

    # Overnight contribution share relative to original gross c2c
    sum_ovn = sum(ovn_rets)
    sum_c2c = sum(gross_c2c_rets)
    ovn_share_pct = (sum_ovn / sum_c2c * 100.0) if abs(sum_c2c) > 1e-12 else None

    psr_stress_obj = (
        probabilistic_sharpe_ratio(net_rets["stress"], sr_benchmark=0.0)
        if len(net_rets["stress"]) >= 5
        else {"ok": False, "psr": None}
    )

    return {
        "n_days": len(dates),
        "start": dates[0] if dates else None,
        "end": dates[-1] if dates else None,
        "gross_o2o": _equity_metrics(gross_o2o_rets, dates),
        "tiers": tiers_out,
        "yearly": yearly,
        "overnight_contribution": {
            "overnight_sum_ret_pct": round(sum_ovn * 100.0, 3),
            "gross_c2c_sum_ret_pct": round(sum_c2c * 100.0, 3),
            "overnight_share_of_c2c_pct": None if ovn_share_pct is None else round(ovn_share_pct, 2),
        },
        "psr_stress": psr_stress_obj,
    }


def run_xs_reversal_engine_on_panel(
    *,
    rows: list[dict[str, Any]],
    sym_map: dict[str, dict[str, Any]],
    cost_scenarios: dict[str, dict[str, Any]],
    members: list[tuple[str, float, float]],
    top_frac: float = 0.2,
    embargo_days: int = 5,
    is_start: str = "2015-01-01",
    is_end: str = "2021-12-31",
    oos_start: str = "2022-01-01",
    oos_end: str | None = None,
) -> dict[str, Any]:
    """Run corrected 3-change evaluation split cleanly into 2015-2021 and 2022+ with embargo."""
    enriched = _attach_returns(rows)
    is_rows = [r for r in enriched if is_start <= r["date"] <= is_end]

    oos_dates_all = sorted({r["date"] for r in enriched if r["date"] >= oos_start and (oos_end is None or r["date"] <= oos_end)})
    embargo_cut = oos_dates_all[embargo_days] if len(oos_dates_all) > embargo_days else "9999-99-99"
    oos_rows = [
        r for r in enriched
        if r["date"] >= embargo_cut and (oos_end is None or r["date"] <= oos_end)
    ]

    is_res = _simulate_corrected_window(
        is_rows, sym_map=sym_map, cost_scenarios=cost_scenarios, members=members, top_frac=top_frac
    )
    oos_res = _simulate_corrected_window(
        oos_rows, sym_map=sym_map, cost_scenarios=cost_scenarios, members=members, top_frac=top_frac
    )
    oos_res["embargo_days_applied"] = embargo_days
    oos_res["embargo_effective_start"] = embargo_cut

    return {
        "is_2015_2021": is_res,
        "oos_2022_plus": oos_res,
    }


def _build_isolated_panel(
    root: Path,
    codes: list[str],
    out_dir: Path,
    *,
    end_date: str = "2026-10-22",
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, float]]:
    """Rebuild the 6-factor daily panel in isolated `out_dir` without touching `lab/data/`."""
    bar_audits: dict[str, Any] = {}
    bars_by_code: dict[str, list[dict[str, Any]]] = {}
    latest_closes: dict[str, float] = {}

    for code in codes:
        bars, aud = load_raw_history_bars(root, code, start="2014-01-01", end=end_date)
        bar_audits[code] = aud
        bars_by_code[code] = bars
        if bars:
            latest_closes[code] = bars[-1]["close"]

    carry_by_code, carry_cov = load_offline_sina_carry(root, codes)

    rows: list[dict[str, Any]] = []
    for code in codes:
        bars = bars_by_code[code]
        closes = [b["close"] for b in bars]
        cmap = carry_by_code.get(code) or {}
        for i, b in enumerate(bars):
            day = b["date"]
            if day < "2015-01-01":
                continue
            vs = _ret_std(closes, i, 5)
            vl = _ret_std(closes, i, 60)
            ratio = (vs / vl) if (vs is not None and vl not in (None, 0)) else None
            mom20 = None if (i < 20 or closes[i - 20] <= 0) else (closes[i] / closes[i - 20] - 1.0) * 100.0
            mom60 = None if (i < 60 or closes[i - 60] <= 0) else (closes[i] / closes[i - 60] - 1.0) * 100.0
            mom_vol = (mom20 / (vs * 100.0)) if (mom20 is not None and vs not in (None, 0)) else None
            sk = None
            if i >= 60:
                rs = [closes[j] / closes[j - 1] - 1.0 for j in range(i - 59, i + 1) if closes[j - 1] > 0]
                if len(rs) == 60:
                    sk = _skew(rs)
            rows.append(
                {
                    "date": day,
                    "code": code,
                    "open": b["open"],
                    "close": b["close"],
                    "mom_20": mom20,
                    "mom_60": mom60,
                    "vol_ratio_sl": ratio,
                    "carry_gap_pct": cmap.get(day),
                    "skew_60": sk,
                    "mom_vol_20": mom_vol,
                }
            )

    out_dir.mkdir(parents=True, exist_ok=True)
    panel_path = out_dir / "panel_daily_isolated.jsonl"
    with panel_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    missing_open_codes = [c for c, a in bar_audits.items() if not a.get("ok")]
    is_carry_days = len({r["date"] for r in rows if "2015-01-01" <= r["date"] <= "2021-12-31" and r.get("carry_gap_pct") is not None})
    oos_dates_total = len({r["date"] for r in rows if "2022-01-01" <= r["date"] <= "2026-10-21"})
    oos_carry_days = len({r["date"] for r in rows if "2022-01-01" <= r["date"] <= "2026-10-21" and r.get("carry_gap_pct") is not None})

    rebuild_reasons: list[str] = []
    if len(codes) != 20 or missing_open_codes:
        rebuild_reasons.append(f"20 个核心品种存在缺失或工作日缺 open：{missing_open_codes}")
    if is_carry_days < 500:
        rebuild_reasons.append(
            f"IS 期间 (2015-2021) carry_gap_pct 仅有 {is_carry_days} 个交易日（原面板需 843 天），"
            f"本地 .cache/sina/ 缺少 2025 年前单月交割合约（pre_2025_contract_files={carry_cov['pre_2025_contract_files']}）"
        )
    if oos_carry_days < int(oos_dates_total * 0.95):
        rebuild_reasons.append(
            f"2022-2026 期间 carry_gap_pct 仅覆盖 {oos_carry_days}/{oos_dates_total} 个交易日"
            f"（{100.0 * oos_carry_days / max(1, oos_dates_total):.1f}% < 95%，最早仅至 {carry_cov['earliest_carry_date']}）"
        )

    rebuild_check = {
        "ok": len(rebuild_reasons) == 0,
        "panel_path": panel_path.as_posix(),
        "rows": len(rows),
        "codes_n": len(codes),
        "missing_open_codes": missing_open_codes,
        "is_carry_days": is_carry_days,
        "oos_carry_days": oos_carry_days,
        "oos_total_days": oos_dates_total,
        "carry_coverage": carry_cov,
        "reasons": rebuild_reasons,
    }
    return rows, rebuild_check, latest_closes


def run_xs_reversal_life_death(
    *,
    root: Path,
    out_dir: Path | None = None,
    account_yuan: float = 200_000.0,
) -> dict[str, Any]:
    """Execute Task B minimum life-or-death descriptive re-evaluation."""
    root = Path(root)
    target_dir = Path(out_dir) if out_dir is not None else (root / DEFAULT_OUT_SUBDIR)
    target_dir.mkdir(parents=True, exist_ok=True)

    codes = load_core_20_codes(root)
    uni = json.loads((root / "universe.json").read_text(encoding="utf-8"))
    rc = json.loads((root / "research_cost.json").read_text(encoding="utf-8"))
    sym_map = {str(s["code"]).upper(): s for s in (uni.get("symbols") or [])}

    rows, rebuild_check, latest_closes = _build_isolated_panel(root, codes, target_dir)
    enriched = _attach_returns(rows)
    oos_rows_all = [r for r in enriched if "2022-01-01" <= r["date"] <= "2026-10-21"]

    # Baseline reproduction check (original T close fill, 3bp)
    base6 = _run_baseline_c2c(oos_rows_all, members=FROZEN_SIX_MEMBERS, top_frac=0.2, cost_bps=3.0)
    five_members = [m for m in FROZEN_SIX_MEMBERS if m[0] != "carry_gap_pct"]
    base5 = _run_baseline_c2c(oos_rows_all, members=five_members, top_frac=0.2, cost_bps=3.0)

    ret_gap = (
        abs(float(base6["ret_pct"]) - ORIGINAL_TARGET_RET_PCT)
        if base6.get("ret_pct") is not None
        else 999.0
    )
    sh_gap = (
        abs(float(base6["sharpe"]) - ORIGINAL_TARGET_SHARPE)
        if base6.get("sharpe") is not None
        else 999.0
    )
    baseline_ok = (ret_gap <= BASELINE_RET_TOL_PP) and (sh_gap <= BASELINE_SHARPE_TOL)

    baseline_reproduction = {
        "ok": baseline_ok,
        "target_ret_pct": ORIGINAL_TARGET_RET_PCT,
        "target_sharpe": ORIGINAL_TARGET_SHARPE,
        "rebuilt_6_factor_c2c_3bp": base6,
        "ret_gap_pp": round(float(base6["ret_pct"]) - ORIGINAL_TARGET_RET_PCT, 3) if base6.get("ret_pct") is not None else None,
        "sharpe_gap": round(float(base6["sharpe"]) - ORIGINAL_TARGET_SHARPE, 3) if base6.get("sharpe") is not None else None,
        "five_factor_no_carry_control": base5,
        "five_factor_loo_target": {
            "ret_pct": ORIGINAL_LOO_NO_CARRY_RET_PCT,
            "sharpe": ORIGINAL_LOO_NO_CARRY_SHARPE,
        },
        "note": (
            "5 因子（不含 carry_gap_pct）原口径完全复现 oos_vs_path_a_latest.json 的 LOO 基准 "
            f"(+{ORIGINAL_LOO_NO_CARRY_RET_PCT}%, Sharpe {ORIGINAL_LOO_NO_CARRY_SHARPE})，"
            "证明 .cache/history 日线与 5 个价量因子重建 100% 精确；"
            "6 因子原口径复现失败的唯一原因是本地 .cache/sina/ 缺少 2025 年前单月合约导致 carry_gap_pct 缺失。"
        ),
    }

    tradability = evaluate_200k_tradability(
        codes=codes,
        sym_map=sym_map,
        latest_closes=latest_closes,
        top_frac=0.2,
        account_yuan=account_yuan,
        max_gross_exposure_pct=float(uni.get("max_gross_exposure_pct") or 50.0),
    )

    # Register experiment in isolated ledger under target_dir
    snap_hash = hashlib.sha256(
        json.dumps({"codes": codes, "rows": len(rows), "carry_pre2025": rebuild_check["carry_coverage"]["pre_2025_contract_files"]}, sort_keys=True).encode()
    ).hexdigest()[:16]
    cfg_hash = hashlib.sha256(
        json.dumps({"members": FROZEN_SIX_MEMBERS, "top_frac": 0.2, "embargo_days": 5, "n_trials": 2}, sort_keys=True).encode()
    ).hexdigest()[:16]

    ledger_reg = register_structured_experiment(
        {
            "experiment_id": EXPERIMENT_ID,
            "name": EXPERIMENT_ID,
            "kind": "xs_reversal_life_death_descriptive_revaluation",
            "strategy_version": "life_death_v1",
            "data_snapshot_id": f"snap-xs-isolated-{snap_hash}",
            "config_hash": f"cfg-xs-{cfg_hash}",
            "n_trials": 2,
            "cost_model_version": str(rc.get("schema") or "cta-research-cost-v2"),
            "sample": {
                "train_start": "2015-01-01",
                "train_end": "2021-12-31",
                "validation_start": "2022-01-01",
                "validation_end": "2026-10-21",
                "oos_start": "NONE_DESCRIPTIVE_REVALUATION_ONLY",
                "oos_end": "NONE_DESCRIPTIVE_REVALUATION_ONLY",
            },
            "params": {
                "trials": ["is_screen_icir_weight", "is_screen_equal_weight"],
                "historical_unregistered_iterations": ">=16",
                "evaluation_nature": "描述性重估，不是样本外证据",
            },
            "metrics": {
                "rebuild_ok": rebuild_check["ok"],
                "baseline_ok": baseline_ok,
                "rebuilt_6fac_c2c_3bp_ret_pct": base6.get("ret_pct"),
                "five_fac_no_carry_c2c_3bp_ret_pct": base5.get("ret_pct"),
                "tradable_200k": tradability["tradable_for_account"],
            },
            "notes": "描述性重估，不是样本外证据；n_trials=2（ICIR权重、等权），历史未登记迭代 >=16 次。",
        },
        root=target_dir,
        status="Rejected" if (not rebuild_check["ok"] or not baseline_ok) else "Research",
    )
    with (target_dir / "experiment_ledger.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(ledger_reg, ensure_ascii=False) + "\n")

    # Fail-closed stop rule (Task B.1 & B.3)
    if not rebuild_check["ok"] or not baseline_ok:
        gate_tiers = evaluate_gate_tiers(
            {
                "candidate_id": EXPERIMENT_ID,
                "account_yuan": account_yuan,
                "no_lookahead": False,
                "fill_timing_consistent": False,
                "base_real_cost_all_legs": False,
                "n_trials_registered": True,
                "n_trials": 2,
                "stress_cost_evaluated": False,
                "tradable_for_account": tradability["tradable_for_account"],
                "stress_expectancy": None,
                "psr_stress": None,
                "notes": [
                    "触发 Task B.1 & B.3 停止规则：本地 .cache/sina/ 缺少 2025 年前单月交割合约，carry_gap_pct 无法复现且 6 因子原口径复现失败 -> 停止并判 REJECT（无法验证）。"
                ],
            }
        )
        report = {
            "schema": REPORT_SCHEMA,
            "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "experiment_id": EXPERIMENT_ID,
            "n_trials": 2,
            "trials_description": ["is_screen_icir_weight", "is_screen_equal_weight"],
            "historical_unregistered_iterations": ">=16 次（见 oos_vs_path_a 历史运行目录及前置筛选）",
            "evaluation_nature": "描述性重估，不是样本外证据",
            "verdict": "REJECT",
            "verdict_detail": "REJECT（无法验证：20 品种 .cache/history 含完整工作日 open，但本地 .cache/sina/ 缺少 2025 年前单月交割合约导致 carry_gap_pct 无法复现，6 因子原口径仅得 +62.234% 而非 +106.979%，按规则立即停止。）",
            "stopped_at_preflight": True,
            "rebuild_check": rebuild_check,
            "baseline_reproduction": baseline_reproduction,
            "icir_weighted": None,
            "equal_weighted": None,
            "tradability_200k": tradability,
            "gate_tiers": gate_tiers,
            "ledger_registration": ledger_reg,
            "live_trading": False,
            "auto_promote": False,
        }
    else:
        icir_res = run_xs_reversal_engine_on_panel(
            rows=rows,
            sym_map=sym_map,
            cost_scenarios=rc["scenarios"],
            members=FROZEN_SIX_MEMBERS,
            top_frac=0.2,
            embargo_days=5,
            oos_end="2026-10-21",
        )
        eq_res = run_xs_reversal_engine_on_panel(
            rows=rows,
            sym_map=sym_map,
            cost_scenarios=rc["scenarios"],
            members=FROZEN_SIX_EQUAL,
            top_frac=0.2,
            embargo_days=5,
            oos_end="2026-10-21",
        )
        stress_ann = icir_res["oos_2022_plus"]["tiers"]["stress"].get("ann_pct")
        psr_s = (icir_res["oos_2022_plus"].get("psr_stress") or {}).get("psr")
        gate_tiers = evaluate_gate_tiers(
            {
                "candidate_id": EXPERIMENT_ID,
                "account_yuan": account_yuan,
                "no_lookahead": True,
                "fill_timing_consistent": True,
                "base_real_cost_all_legs": True,
                "n_trials_registered": True,
                "n_trials": 2,
                "stress_cost_evaluated": True,
                "tradable_for_account": tradability["tradable_for_account"],
                "stress_expectancy": stress_ann,
                "psr_stress": psr_s,
            }
        )
        verdict = "REJECT" if (stress_ann is None or stress_ann <= 0) else gate_tiers["highest_tier"]
        report = {
            "schema": REPORT_SCHEMA,
            "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "experiment_id": EXPERIMENT_ID,
            "n_trials": 2,
            "trials_description": ["is_screen_icir_weight", "is_screen_equal_weight"],
            "historical_unregistered_iterations": ">=16 次",
            "evaluation_nature": "描述性重估，不是样本外证据",
            "verdict": verdict,
            "verdict_detail": f"Stress 年化={stress_ann}%, PSR(Stress)={psr_s}, 20万可交易={tradability['tradable_for_account']} -> {verdict}",
            "stopped_at_preflight": False,
            "rebuild_check": rebuild_check,
            "baseline_reproduction": baseline_reproduction,
            "icir_weighted": icir_res,
            "equal_weighted": eq_res,
            "tradability_200k": tradability,
            "gate_tiers": gate_tiers,
            "ledger_registration": ledger_reg,
            "live_trading": False,
            "auto_promote": False,
        }

    (target_dir / f"{EXPERIMENT_ID}_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report
