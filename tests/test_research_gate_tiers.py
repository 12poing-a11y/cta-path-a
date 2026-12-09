# -*- coding: utf-8 -*-
"""TDD tests for Four-Tier Gate (L0-L3, Spec v1.2 §5.5), Forward Shadow Ledger,
Auditor integration, and 4-candidate read-only backfill grading.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.audit.auditor import render_markdown_report, run_readonly_audit
from research.audit.backfill_tiers import backfill_four_candidates
from research.audit.gate_tiers import (
    DEFAULT_GATE_THRESHOLDS,
    GateThresholds,
    evaluate_gate_tiers,
)
from research.audit.schemas import FORBIDDEN_SCORE_KEYS
from research.audit.shadow_ledger import (
    SHADOW_ENTRY_SCHEMA,
    ShadowVersionConflictError,
    append_shadow_entry,
    make_shadow_entry,
    read_and_validate_shadow_ledger,
)


def _perfect_evidence(**overrides) -> dict:
    base = {
        "candidate_id": "cand_demo_v1",
        "account_yuan": 200_000.0,
        # L0 correctness
        "no_lookahead": True,
        "fill_timing_consistent": True,
        "base_real_cost_all_legs": True,
        "n_trials_registered": True,
        "n_trials": 4,
        # L1 correctness + stats
        "stress_cost_evaluated": True,
        "tradable_for_account": True,
        "stress_expectancy": 0.15,
        "psr_stress": 0.91,
        # Note: historical OOS / DSR NOT required for L1
        "historical_oos_passed": False,
        # L2 correctness + stats + approval
        "shadow_fill_matches_backtest": True,
        "shadow_trading_days": 65,
        "shadow_expectancy_direction_matches_backtest": True,
        "shadow_deviation_pct": 12.0,
        "shadow_deviation_tolerance_pct": 30.0,
        "human_approval": True,
        # L3 stats
        "dsr": 0.97,
        "pbo": 0.25,
        "multi_window_stable": True,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 1. Four-Tier Gate (L0-L3) Core Rules
# ---------------------------------------------------------------------------


def test_gate_tiers_reaches_l3_when_all_requirements_met():
    res = evaluate_gate_tiers(_perfect_evidence())
    assert res["highest_tier"] == "L3"
    assert res["l0_correctness_met"] is True
    assert res["correctness_defects"] == []
    for t in ("L0", "L1", "L2", "L3"):
        assert res["tiers"][t]["passed"] is True
        assert res["tiers"][t]["unmet_items"] == []
    for k in FORBIDDEN_SCORE_KEYS:
        assert k not in res
    assert res["thresholds_used"]["l1_min_psr"] == DEFAULT_GATE_THRESHOLDS.l1_min_psr
    assert res["thresholds_used"]["l2_min_shadow_trading_days"] == 60
    assert res["account_yuan"] == 200_000.0
    assert res["live_trading"] is False
    assert res["auto_promote"] is False


def test_gate_tiers_l1_does_not_require_historical_oos_or_dsr():
    ev = _perfect_evidence(
        historical_oos_passed=False,
        dsr=0.10,
        pbo=0.90,
        multi_window_stable=False,
        shadow_trading_days=0,
        shadow_fill_matches_backtest=False,
        shadow_expectancy_direction_matches_backtest=False,
        human_approval=False,
    )
    res = evaluate_gate_tiers(ev)
    assert res["highest_tier"] == "L1"
    assert res["tiers"]["L0"]["passed"] is True
    assert res["tiers"]["L1"]["passed"] is True
    assert res["tiers"]["L2"]["passed"] is False
    assert res["tiers"]["L3"]["passed"] is False
    l2_ids = {x["id"] for x in res["tiers"]["L2"]["unmet_items"]}
    assert "shadow_trading_days" in l2_ids
    assert "human_approval" in l2_ids


@pytest.mark.parametrize(
    "defect_field",
    [
        "no_lookahead",
        "fill_timing_consistent",
        "base_real_cost_all_legs",
        "n_trials_registered",
    ],
)
def test_any_l0_correctness_defect_caps_at_l0_even_with_perfect_stats(defect_field: str):
    ev = _perfect_evidence(**{defect_field: False})
    res = evaluate_gate_tiers(ev)
    assert res["highest_tier"] == "L0"
    assert res["l0_correctness_met"] is False
    assert res["tiers"]["L0"]["passed"] is False
    assert res["tiers"]["L1"]["passed"] is False
    assert res["tiers"]["L2"]["passed"] is False
    assert res["tiers"]["L3"]["passed"] is False
    defect_ids = {d["id"] for d in res["correctness_defects"]}
    assert defect_field in defect_ids


def test_l1_blocked_by_untradable_200k_account_even_with_strong_stats():
    ev = _perfect_evidence(tradable_for_account=False, account_yuan=200_000.0)
    res = evaluate_gate_tiers(ev)
    assert res["highest_tier"] == "L0"
    assert res["l0_correctness_met"] is True
    assert res["tiers"]["L0"]["passed"] is True
    assert res["tiers"]["L1"]["passed"] is False
    unmet_l1 = {x["id"] for x in res["tiers"]["L1"]["unmet_correctness"]}
    assert "tradable_for_account" in unmet_l1


def test_l1_blocked_when_stress_expectancy_non_positive_or_psr_below_threshold():
    res_neg = evaluate_gate_tiers(_perfect_evidence(stress_expectancy=0.0, psr_stress=0.95))
    assert res_neg["highest_tier"] == "L0"
    assert "stress_expectancy" in {x["id"] for x in res_neg["tiers"]["L1"]["unmet_statistical"]}

    res_psr = evaluate_gate_tiers(_perfect_evidence(stress_expectancy=0.20, psr_stress=0.79))
    assert res_psr["highest_tier"] == "L0"
    assert "psr_stress" in {x["id"] for x in res_psr["tiers"]["L1"]["unmet_statistical"]}


def test_l2_requires_60_days_tolerance_and_human_approval():
    # 59 days -> blocked at L1
    r1 = evaluate_gate_tiers(_perfect_evidence(shadow_trading_days=59))
    assert r1["highest_tier"] == "L1"
    # No human approval -> blocked at L1
    r2 = evaluate_gate_tiers(_perfect_evidence(human_approval=False))
    assert r2["highest_tier"] == "L1"
    assert "human_approval" in {x["id"] for x in r2["tiers"]["L2"]["unmet_statistical"]}
    # Deviation > Spec tolerance -> blocked at L1
    r3 = evaluate_gate_tiers(
        _perfect_evidence(shadow_deviation_pct=35.0, shadow_deviation_tolerance_pct=25.0)
    )
    assert r3["highest_tier"] == "L1"
    assert "shadow_deviation_within_tolerance" in {
        x["id"] for x in r3["tiers"]["L2"]["unmet_statistical"]
    }


def test_configurable_thresholds_are_applied_and_reported():
    custom = GateThresholds(
        l1_min_stress_expectancy=0.05,
        l1_min_psr=0.85,
        l1_default_account_yuan=500_000.0,
        l2_min_shadow_trading_days=90,
        l3_min_dsr=0.98,
        l3_max_pbo=0.40,
    )
    ev = _perfect_evidence(psr_stress=0.82, shadow_trading_days=70)
    ev.pop("account_yuan")
    res = evaluate_gate_tiers(ev, thresholds=custom)
    assert res["highest_tier"] == "L0"
    assert res["account_yuan"] == 500_000.0
    assert res["thresholds_used"]["l1_min_psr"] == 0.85
    assert res["thresholds_used"]["l2_min_shadow_trading_days"] == 90
    assert res["thresholds_used"]["l3_min_dsr"] == 0.98


# ---------------------------------------------------------------------------
# 2. Auditor Integration
# ---------------------------------------------------------------------------


def test_auditor_integrates_gate_tiers_without_composite_score(tmp_path: Path):
    # Minimal mock repo files
    (tmp_path / "execution_rules.json").write_text('{"v":1}\n', encoding="utf-8")
    (tmp_path / "universe.json").write_text('{"symbols":[]}\n', encoding="utf-8")
    (tmp_path / "research_cost.json").write_text(
        '{"schema":"cta-research-cost-v2","scenarios":{"base":{},"stress":{}}}\n',
        encoding="utf-8",
    )
    (tmp_path / "historical_backtest_latest.json").write_text(
        json.dumps(
            {
                "ok": True,
                "start": "2026-01-05",
                "end": "2026-11-25",
                "trade_days": 215,
                "fill_price": "next_open",
                "fill_series": "mixed",
                "cost_scenario_contrast": {
                    "ok": True,
                    "rows": {"base": {"ok": True, "ret_pct": 1.0}, "stress": {"ok": True, "ret_pct": 0.5}},
                },
            }
        ),
        encoding="utf-8",
    )
    import hashlib

    exec_sha = hashlib.sha256((tmp_path / "execution_rules.json").read_bytes()).hexdigest()
    audit_input = {
        "experiment_id": "exp_demo",
        "strategy_id": "strat_demo",
        "strategy_version": "v1",
        "data_snapshot_id": "snap-1",
        "config_hash": "cfg-1",
        "execution_rules_hash": exec_sha,
        "universe_version": "u1",
        "cost_model_version": "cta-research-cost-v2",
        "n_trials": 2,
        "sample": {
            "train_start": "2020-01-01",
            "train_end": "2022-12-31",
            "validation_start": "2023-01-01",
            "validation_end": "2024-12-31",
            "oos_start": "2025-01-01",
            "oos_end": "2026-01-01",
        },
    }
    spec = {
        "strategy_id": "strat_demo",
        "strategy_version": "v1",
        "hypothesis": "test",
        "universe": ["RB"],
        "signal_formula": "mom20",
        "signal_timing": "T_close",
        "fill_timing": "next_open",
        "exit_rules": "stop_2atr",
        "position_sizing": "risk_budget",
        "cost_model": "cta-research-cost-v2",
        "benchmark": "path_a",
        "invalidation_criteria": "stress_ret<=0",
    }
    report = run_readonly_audit(
        root=tmp_path,
        audit_input=audit_input,
        strategy_spec=spec,
        gate_evidence=_perfect_evidence(shadow_trading_days=0, human_approval=False),
    )
    assert "gate_tiers" in report
    assert report["gate_tiers"]["highest_tier"] == "L1"
    for k in FORBIDDEN_SCORE_KEYS:
        assert k not in report
        assert k not in report["gate_tiers"]
    md = render_markdown_report(report)
    assert "四级门禁" in md
    assert "L1" in md


# ---------------------------------------------------------------------------
# 3. Forward Shadow Ledger Spec & Version Reset Discipline
# ---------------------------------------------------------------------------


def test_shadow_ledger_append_validate_and_version_reset(tmp_path: Path):
    shadow_dir = tmp_path / "data" / "research_audit" / "shadow"

    e1 = make_shadow_entry(
        strategy_id="demo_strat",
        version_id="v1",
        params_hash="params-aaa",
        rules_hash="rules-111",
        trading_date="2026-12-10",
        shadow_day_index=1,
        fill_convention="next_open",
        backtest_ref_expectancy=0.10,
        realized_pnl_yuan=200.0,
        realized_ret_pct=0.10,
        cost_yuan=30.0,
        account_yuan=200_000.0,
        positions_summary={"RB": 1},
    )
    assert e1["schema"] == SHADOW_ENTRY_SCHEMA
    assert e1["live_trading"] is False
    assert e1["emits_signals"] is False

    append_shadow_entry(shadow_dir, e1)

    e2 = make_shadow_entry(
        strategy_id="demo_strat",
        version_id="v1",
        params_hash="params-aaa",
        rules_hash="rules-111",
        trading_date="2026-12-11",
        shadow_day_index=2,
        fill_convention="next_open",
        backtest_ref_expectancy=0.10,
        realized_pnl_yuan=220.0,
        realized_ret_pct=0.11,
        cost_yuan=30.0,
        account_yuan=200_000.0,
        positions_summary={"RB": 1},
    )
    append_shadow_entry(shadow_dir, e2)

    # Parameter/rule mutation under SAME version_id MUST fail!
    bad_mutate = make_shadow_entry(
        strategy_id="demo_strat",
        version_id="v1",
        params_hash="params-BBB-CHANGED",
        rules_hash="rules-111",
        trading_date="2026-12-14",
        shadow_day_index=3,
        fill_convention="next_open",
        backtest_ref_expectancy=0.10,
        realized_pnl_yuan=100.0,
        realized_ret_pct=0.05,
        cost_yuan=30.0,
        account_yuan=200_000.0,
        positions_summary={},
    )
    with pytest.raises(ShadowVersionConflictError):
        append_shadow_entry(shadow_dir, bad_mutate)

    # New version_id with non-reset shadow_day_index != 1 MUST fail!
    bad_reset = make_shadow_entry(
        strategy_id="demo_strat",
        version_id="v2",
        params_hash="params-BBB-CHANGED",
        rules_hash="rules-111",
        trading_date="2026-12-14",
        shadow_day_index=3,
        fill_convention="next_open",
        backtest_ref_expectancy=0.10,
        realized_pnl_yuan=100.0,
        realized_ret_pct=0.05,
        cost_yuan=30.0,
        account_yuan=200_000.0,
        positions_summary={},
    )
    with pytest.raises(ValueError):
        append_shadow_entry(shadow_dir, bad_reset)

    # New version_id starting cleanly at shadow_day_index=1 succeeds (timer reset!)
    v2_day1 = make_shadow_entry(
        strategy_id="demo_strat",
        version_id="v2",
        params_hash="params-BBB-CHANGED",
        rules_hash="rules-111",
        trading_date="2026-12-14",
        shadow_day_index=1,
        fill_convention="next_open",
        backtest_ref_expectancy=0.10,
        realized_pnl_yuan=180.0,
        realized_ret_pct=0.09,
        cost_yuan=30.0,
        account_yuan=200_000.0,
        positions_summary={"MA": 1},
    )
    append_shadow_entry(shadow_dir, v2_day1)

    summary_v1 = read_and_validate_shadow_ledger(shadow_dir, "demo_strat", version_id="v1")
    assert summary_v1["ok"] is True
    assert summary_v1["shadow_trading_days"] == 2
    assert summary_v1["direction_matches_backtest"] is True

    summary_v2 = read_and_validate_shadow_ledger(shadow_dir, "demo_strat", version_id="v2")
    assert summary_v2["ok"] is True
    assert summary_v2["shadow_trading_days"] == 1


def test_shadow_ledger_forbids_paper_book_and_live_signals(tmp_path: Path):
    paper_dir = tmp_path / "paper_book"
    e1 = make_shadow_entry(
        strategy_id="demo_strat",
        version_id="v1",
        params_hash="p1",
        rules_hash="r1",
        trading_date="2026-12-10",
        shadow_day_index=1,
        fill_convention="next_open",
        backtest_ref_expectancy=0.1,
        realized_pnl_yuan=10.0,
        realized_ret_pct=0.01,
        cost_yuan=5.0,
        account_yuan=200_000.0,
        positions_summary={},
    )
    with pytest.raises(ValueError):
        append_shadow_entry(paper_dir, e1)

    shadow_dir = tmp_path / "data" / "research_audit" / "shadow"
    bad_live = dict(e1, live_trading=True)
    with pytest.raises(ValueError):
        append_shadow_entry(shadow_dir, bad_live)
    bad_sig = dict(e1, emits_signals=True)
    with pytest.raises(ValueError):
        append_shadow_entry(shadow_dir, bad_sig)


# ---------------------------------------------------------------------------
# 4. Four-Candidate Read-Only Backfill Grading
# ---------------------------------------------------------------------------


def test_backfill_four_candidates_readonly(tmp_path: Path):
    res = backfill_four_candidates(ROOT)
    assert res["schema"] == "cta-gate-tiers-backfill-v1"
    assert res["live_trading"] is False
    assert res["auto_promote"] is False
    cands = res["candidates"]
    assert set(cands.keys()) == {
        "daily_stop_pilot",
        "formal_path_a",
        "xs_reversal_original",
        "arb_v13",
    }
    # All four must currently be L0 (none meets L1+ today!)
    for name, ev in cands.items():
        assert ev["highest_tier"] == "L0", f"{name} unexpected tier {ev['highest_tier']}"
        assert len(ev["tiers"]["L1"]["unmet_items"]) >= 1
        for k in FORBIDDEN_SCORE_KEYS:
            assert k not in ev
    # Specifically: xs_reversal_original & arb_v13 have L0 correctness defects!
    assert cands["xs_reversal_original"]["l0_correctness_met"] is False
    assert cands["arb_v13"]["l0_correctness_met"] is False
    # formal_path_a (tracked files) meets L0 correctness but fails L1 stats.
    assert cands["formal_path_a"]["l0_correctness_met"] is True
    # daily_stop_pilot report lives under git-ignored data/research_audit/pilots/.
    # Verify real artifact when present locally, and always verify grading logic
    # against a synthetic report in tmp_path so fresh CI checkouts pass too.
    pilot_report = (
        ROOT / "data" / "research_audit" / "pilots" / "daily_stop_comparison" / "pilot_train_val_report.json"
    )
    if pilot_report.is_file():
        assert cands["daily_stop_pilot"]["l0_correctness_met"] is True
    else:
        assert cands["daily_stop_pilot"]["l0_correctness_met"] is False

    syn_dir = tmp_path / "data" / "research_audit" / "pilots" / "daily_stop_comparison"
    syn_dir.mkdir(parents=True, exist_ok=True)
    syn_payload = {
        "selected_c2_from_train_only": "C2_k20",
        "entry_consistency_gate": {"ok": True},
        "cost_stress_audit": {"train_common": {"ok": True}},
        "ledger_registration": {"ok": True, "n_trials": 15},
        "portfolio_layer_reference": {"ok": True},
        "signal_layer_main": {
            "common_subset": {
                "train": {"stress": {"C2_k20": {"expectancy_yuan": -80.0}}},
                "validation": {"stress": {"C2_k20": {"expectancy_yuan": -120.0, "expectancy_R": -0.03}}},
            }
        },
        "multiple_testing_audit": {
            "validation_common_stress": {
                "psr": {"psr": 0.12},
                "dsr": {"dsr": 0.05},
                "pbo": {"pbo": 0.85},
            }
        },
    }
    (syn_dir / "pilot_train_val_report.json").write_text(json.dumps(syn_payload), encoding="utf-8")
    syn_res = backfill_four_candidates(tmp_path)
    syn_cand = syn_res["candidates"]["daily_stop_pilot"]
    assert syn_cand["l0_correctness_met"] is True
    assert syn_cand["highest_tier"] == "L0"
