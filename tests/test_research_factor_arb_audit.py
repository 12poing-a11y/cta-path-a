# -*- coding: utf-8 -*-
"""TDD tests for Main Line (XS Reversal) & Side Line (Arb V1.3 Gate) read-only audits & draft specs.

Strictly read-only: validates pre-registration draft schemas, distinct experiment_ids,
n_trials accounting, OOS contamination disclosures, and read-only artifact inspection helpers.
Never executes backtests, never recalculates factors, never writes formal files or paper_book.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

STOP_PILOT_SPEC = REPO_ROOT / "research" / "audit" / "pilots" / "daily_stop_comparison_spec_draft.json"
XS_SPEC_JSON = REPO_ROOT / "research" / "audit" / "factor" / "xs_reversal_spec_draft.json"
XS_SPEC_MD = REPO_ROOT / "research" / "audit" / "factor" / "xs_reversal_spec_draft.md"
ARB_SPEC_JSON = REPO_ROOT / "research" / "audit" / "arb" / "v13_gate_spec_draft.json"
ARB_SPEC_MD = REPO_ROOT / "research" / "audit" / "arb" / "v13_gate_spec_draft.md"


def test_draft_spec_files_exist_and_stay_draft():
    for p in (XS_SPEC_JSON, XS_SPEC_MD, ARB_SPEC_JSON, ARB_SPEC_MD):
        assert p.is_file(), f"missing draft artifact: {p}"

    xs = json.loads(XS_SPEC_JSON.read_text(encoding="utf-8"))
    arb = json.loads(ARB_SPEC_JSON.read_text(encoding="utf-8"))
    stop = json.loads(STOP_PILOT_SPEC.read_text(encoding="utf-8"))

    # Both must stay draft, never approved, never live_trading/auto_promote
    for spec in (xs, arb):
        assert spec["status"] == "draft"
        assert spec["live_trading"] is False
        assert spec["auto_promote"] is False
        assert "approved" not in str(spec["status"]).lower()

    # Strict experiment_id isolation across all three research lines
    ids = {stop["experiment_id"], xs["experiment_id"], arb["experiment_id"]}
    assert len(ids) == 3, f"experiment_id collision across lines: {ids}"


def test_xs_reversal_draft_spec_completeness_and_guardrails():
    from research.audit.factor.spec_audit import validate_draft_spec

    xs = json.loads(XS_SPEC_JSON.read_text(encoding="utf-8"))
    val = validate_draft_spec(xs, line="xs_reversal")
    assert val["ok"] is True, f"xs_reversal spec validation failed: {val['errors']}"

    # Frozen IS-derived 6 factors (no retuning)
    frozen = xs["frozen_is_model"]["members"]
    assert [m["factor"] for m in frozen] == [
        "mom_20",
        "mom_60",
        "vol_ratio_sl",
        "carry_gap_pct",
        "skew_60",
        "mom_vol_20",
    ]
    assert xs["frozen_is_model"]["retune_allowed"] is False

    # Post-2022 contamination disclosure: descriptive re-evaluation only, NOT OOS evidence
    post2022 = xs["post_2022_contamination_disclosure"]
    assert post2022["post_2022_is_clean_oos"] is False
    assert "描述性重估" in post2022["recompute_label"]
    assert post2022["only_clean_oos_path"] == "forward_readonly_shadow_paper"

    # Forward shadow paper protocol must never write paper_book
    shadow = xs["forward_shadow_protocol"]
    assert shadow["writes_paper_book"] is False
    assert shadow["min_review_trading_days"] >= 120
    assert shadow["min_decision_trading_days"] >= 252

    # 3 cost tiers from research_cost.json + itemized metrics (no single score)
    assert xs["cost_scenarios"] == ["base", "stress", "extreme"]
    assert xs["n_trials_plan"]["historical_unregistered_runs_observed"] >= 8
    assert xs["n_trials_plan"]["planned_n_trials"] >= 1
    assert xs["metrics_policy"]["single_composite_score_forbidden"] is True


def test_arb_v13_gate_draft_spec_completeness_and_guardrails():
    from research.audit.factor.spec_audit import validate_draft_spec

    arb = json.loads(ARB_SPEC_JSON.read_text(encoding="utf-8"))
    val = validate_draft_spec(arb, line="arb_v13_gate")
    assert val["ok"] is True, f"arb_v13_gate spec validation failed: {val['errors']}"

    # Short-window guardrail: leads only, NEVER relax live/shadow gates on <1y sample
    lim = arb["short_window_limitation"]
    assert lim["can_relax_gate_from_1y_window"] is False
    assert "线索" in lim["short_window_conclusion_ceiling"]
    assert lim["observed_v12_ungated_trades_1y"] == 16

    # Controls must cover passed, all signals, and grouped by block reason
    ctrl_ids = {c["id"] for c in arb["controls"]}
    assert {"gated_pass_only", "all_signals_ungated", "grouped_by_block_reason"}.issubset(ctrl_ids)

    # Threshold scan grid & n_trials accounting
    grid = arb["threshold_scan_grid"]
    assert arb["n_trials_plan"]["planned_n_trials"] == grid["total_grid_variants"]
    assert arb["n_trials_plan"]["planned_n_trials"] >= 10
    assert arb["cost_scenarios"] == ["base", "stress", "extreme"]
    assert arb["metrics_policy"]["single_composite_score_forbidden"] is True


def test_readonly_artifact_summary_loaders_match_repo_evidence():
    from research.audit.factor.spec_audit import (
        summarize_arb_v13_artifacts_readonly,
        summarize_xs_oos_artifacts_readonly,
    )

    xs_sum = summarize_xs_oos_artifacts_readonly(REPO_ROOT)
    assert xs_sum["ok"] is True
    assert xs_sum["oos_ret_pct"] == pytest.approx(106.979, abs=1e-3)
    assert xs_sum["oos_sharpe"] == pytest.approx(0.78, abs=1e-3)
    assert xs_sum["max_dd_pct"] == pytest.approx(35.03, abs=1e-2)
    assert xs_sum["max_dd_peak_date"] == "2025-10-27"
    assert xs_sum["max_dd_trough_date"] == "2026-07-01"
    assert xs_sum["max_dd_recovered_date"] is None
    assert xs_sum["recent_193d_ret_pct"] == pytest.approx(-13.24, abs=1e-2)
    assert xs_sum["historical_oos_runs_count"] >= 7
    assert xs_sum["embargo_days_configured"] == 5
    assert xs_sum["embargo_days_enforced_in_code"] is False

    arb_sum = summarize_arb_v13_artifacts_readonly(REPO_ROOT)
    assert arb_sum["ok"] is True
    assert arb_sum["n_signal"] == 227
    assert arb_sum["n_pass"] == 6
    assert arb_sum["n_block"] == 221
    assert arb_sum["gated_pnl_sum"] == pytest.approx(-1520.0, abs=1e-2)
    assert arb_sum["blocked_cf_pnl_sum"] == pytest.approx(94680.0, abs=1e-2)
    assert arb_sum["cointegration_failed_pair_days"] == 840
    assert arb_sum["suspected_roll_or_gap_rows"] == 30
    assert arb_sum["v12_ungated_independent_trades"] == 16
    assert arb_sum["v12_ungated_net_pnl_yuan"] == pytest.approx(11266.0, abs=1e-2)


def test_validate_draft_spec_rejects_approved_or_missing_fields():
    from research.audit.factor.spec_audit import validate_draft_spec

    bad = {"status": "approved", "live_trading": True, "experiment_id": ""}
    res = validate_draft_spec(bad, line="xs_reversal")
    assert res["ok"] is False
    assert any("draft" in e for e in res["errors"])
    assert any("live_trading" in e for e in res["errors"])
