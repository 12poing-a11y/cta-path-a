# -*- coding: utf-8 -*-
"""TDD tests for Task B: Read-only raw bar loader (preserving open) and
Cross-Sectional Reversal minimum life-or-death test (exp_xs_reversal_life_death_v1).
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.audit.factor.xs_reversal_life_death import (
    EXPERIMENT_ID,
    FROZEN_SIX_MEMBERS,
    compute_per_symbol_one_way_bps,
    evaluate_200k_tradability,
    run_xs_reversal_engine_on_panel,
    run_xs_reversal_life_death,
)
from research.audit.raw_bars import (
    load_core_20_codes,
    load_offline_sina_carry,
    load_raw_history_bars,
)


def test_raw_bars_preserves_open_for_all_20_core_codes():
    codes = load_core_20_codes(ROOT)
    assert len(codes) == 20
    for code in codes:
        bars, audit = load_raw_history_bars(ROOT, code, start="2015-01-01", end="2026-10-22")
        assert len(bars) >= 1600, f"{code} too few bars"
        assert audit["missing_weekday_open"] == 0, f"{code} missing weekday open"
        assert all(b["open"] > 0 and b["close"] > 0 for b in bars)


def test_offline_sina_carry_reports_exact_coverage_without_network():
    codes = load_core_20_codes(ROOT)
    carry_map, cov = load_offline_sina_carry(ROOT, codes)
    assert set(carry_map.keys()) == set(codes)
    # In this audit clone, pre-2025 delivery contracts are absent locally
    assert cov["pre_2025_contract_files"] == 0
    assert cov["earliest_carry_date"] >= "2023-01-01"


def test_per_symbol_three_tier_cost_monotonic():
    uni = json.loads((ROOT / "universe.json").read_text(encoding="utf-8"))
    rc = json.loads((ROOT / "research_cost.json").read_text(encoding="utf-8"))
    sym_map = {str(s["code"]).upper(): s for s in uni["symbols"]}
    b = compute_per_symbol_one_way_bps(sym_map["RB"], 3000.0, rc["scenarios"]["base"])
    s = compute_per_symbol_one_way_bps(sym_map["RB"], 3000.0, rc["scenarios"]["stress"])
    e = compute_per_symbol_one_way_bps(sym_map["RB"], 3000.0, rc["scenarios"]["extreme"])
    assert 0 < b < s < e


def test_200k_tradability_flags_8_leg_xs_untradable():
    codes = load_core_20_codes(ROOT)
    uni = json.loads((ROOT / "universe.json").read_text(encoding="utf-8"))
    sym_map = {str(s["code"]).upper(): s for s in uni["symbols"]}
    latest_closes = {}
    for code in codes:
        bars, _ = load_raw_history_bars(ROOT, code)
        latest_closes[code] = bars[-1]["close"]
    trad = evaluate_200k_tradability(
        codes=codes,
        sym_map=sym_map,
        latest_closes=latest_closes,
        top_frac=0.2,
        account_yuan=200_000.0,
        max_gross_exposure_pct=float(uni.get("max_gross_exposure_pct") or 50.0),
    )
    assert trad["tradable_for_account"] is False
    assert trad["legs_count"] == 8
    assert trad["min_account_yuan_for_exposure_cap_median"] > 200_000.0
    assert trad["min_account_yuan_for_equal_weight_worst"] > 1_000_000.0


def _build_synthetic_panel(n_days: int = 260) -> tuple[list[dict], dict[str, dict], dict]:
    """Build deterministic 15-code panel spanning late 2021 through 2022 to test
    T+1_open timing, overnight separation, embargo=5, and 3-tier multi-leg cost."""
    from datetime import date, timedelta

    dates = []
    d = date(2021, 10, 1)
    while len(dates) < n_days:
        if d.weekday() < 5:
            dates.append(d.isoformat())
        d += timedelta(days=1)

    codes = [f"C{i:02d}" for i in range(15)]
    sym_map = {
        c: {"code": c, "mult": 10, "tick": 1.0, "fee_yuan": 0.0, "fee_rate": 0.0005}
        for c in codes
    }
    rc_scenarios = {
        "base": {"slippage_ticks_mult": 1.0, "fee_mult": 1.0},
        "stress": {"slippage_ticks_mult": 2.0, "fee_mult": 1.25},
        "extreme": {"slippage_ticks_mult": 4.0, "fee_mult": 1.5},
    }
    rows: list[dict] = []
    for idx_c, c in enumerate(codes):
        # Deterministic prices with positive overnight jump on high-score codes,
        # flat open-to-open return so c2c > 0 while o2o ≈ 0!
        phase = idx_c - 7
        for i, day in enumerate(dates):
            base_px = 3000.0 + 50.0 * math.sin(0.1 * i + idx_c)
            # Make next-bar open jump correlate with signal (-mom_20)
            sig = float(phase)
            open_px = base_px
            close_px = base_px * (1.0 - 0.002 * (1 if sig > 0 else -1))
            rows.append(
                {
                    "date": day,
                    "code": c,
                    "open": open_px,
                    "close": close_px,
                    "mom_20": -sig,
                    "mom_60": -sig,
                    "vol_ratio_sl": sig,
                    "carry_gap_pct": sig,
                    "skew_60": -sig,
                    "mom_vol_20": -sig,
                }
            )
    return rows, sym_map, rc_scenarios


def test_engine_enforces_embargo_5_t1_open_and_three_tier_costs():
    rows, sym_map, rc_scenarios = _build_synthetic_panel(260)
    res = run_xs_reversal_engine_on_panel(
        rows=rows,
        sym_map=sym_map,
        cost_scenarios=rc_scenarios,
        members=FROZEN_SIX_MEMBERS,
        top_frac=0.2,
        embargo_days=5,
        is_end="2021-12-31",
        oos_start="2022-01-01",
    )
    # First 5 trading days of 2022 must be excluded from 2022+ window
    dates_2022 = sorted({r["date"] for r in rows if r["date"] >= "2022-01-01"})
    assert res["oos_2022_plus"]["embargo_days_applied"] == 5
    assert res["oos_2022_plus"]["start"] >= dates_2022[5]
    # Extreme cost reduces annualized return more than Stress, more than Base
    ann_b = res["oos_2022_plus"]["tiers"]["base"]["ann_pct"]
    ann_s = res["oos_2022_plus"]["tiers"]["stress"]["ann_pct"]
    ann_e = res["oos_2022_plus"]["tiers"]["extreme"]["ann_pct"]
    assert ann_b >= ann_s >= ann_e
    assert "overnight_contribution" in res["oos_2022_plus"]
    assert "psr_stress" in res["oos_2022_plus"]
    assert "yearly" in res["oos_2022_plus"]


def test_real_repo_life_death_stops_fail_closed_on_missing_carry_contracts(tmp_path: Path):
    out_dir = tmp_path / "factor_audit"
    rep = run_xs_reversal_life_death(root=ROOT, out_dir=out_dir)
    assert rep["experiment_id"] == EXPERIMENT_ID
    assert rep["n_trials"] == 2
    assert ">=16" in rep["historical_unregistered_iterations"]
    assert "描述性重估" in rep["evaluation_nature"]
    assert "不是样本外证据" in rep["evaluation_nature"]
    # Stop rule MUST trigger because pre-2025 single-month contracts are absent -> carry_gap_pct cannot be reproduced
    assert rep["verdict"] == "REJECT"
    assert rep["rebuild_check"]["ok"] is False
    assert rep["baseline_reproduction"]["ok"] is False
    # 5-factor price-only LOO control MUST reproduce +65.607% / Sharpe 0.596 precisely!
    loo5 = rep["baseline_reproduction"]["five_factor_no_carry_control"]
    assert abs(loo5["ret_pct"] - 65.607) <= 0.05
    assert abs(loo5["sharpe"] - 0.596) <= 0.005
    # Isolated ledger registered, lab/data untouched
    assert (out_dir / "experiment_ledger.jsonl").is_file()
    assert rep["tradability_200k"]["tradable_for_account"] is False
    assert rep["gate_tiers"]["highest_tier"] == "L0"
    assert rep["live_trading"] is False
    assert rep["auto_promote"] is False
