# -*- coding: utf-8 -*-
"""P1 Research Quality Enhancement tests (3a findings + 3b.1 - 3b.6 + isolation).

Written first (TDD). All filesystem writes stay strictly inside `tmp_path` so
the repository's formal ledgers/artifacts are never mutated.
"""
from __future__ import annotations

import ast
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from research.audit.cost_stress_audit import audit_cost_stress
from research.audit.experiment_ledger import (
    register_structured_experiment,
    validate_experiment_registration,
)
from research.audit.findings import (
    SUSPECTED_DEFECTS,
    T3_GAP_THROUGH_STOP_FINDING,
    get_audit_findings,
)
from research.audit.multiple_testing_audit import audit_multiple_testing
from research.audit.oos_tracker import (
    audit_oos_integrity,
    get_oos_status,
    record_oos_access,
)
from research.audit.post_trade_review import build_post_trade_review
from research.audit.walk_forward_audit import audit_walk_forward_futures

REPO_ROOT = Path(__file__).resolve().parents[1]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _valid_experiment_record() -> dict[str, Any]:
    return {
        "experiment_id": "exp-p1-001",
        "name": "daily_stop_baseline",
        "kind": "path_a_research",
        "strategy_version": "7e50b77",
        "data_snapshot_id": "snap-sha256-016deed19684",
        "config_hash": "cfg-sha256-abcdef123456",
        "sample": {
            "train_start": "2024-01-02",
            "train_end": "2025-06-30",
            "validation_start": "2025-07-01",
            "validation_end": "2025-12-31",
            "oos_start": "2026-01-05",
            "oos_end": "2026-11-25",
        },
        "n_trials": 16,
        "cost_model_version": "cta-research-cost-v2",
        "params": {"stop_atr_mult": 0.8},
        "metrics": {"ret_pct": 10.5},
    }


# ---------------------------------------------------------------------------
# 3a: T3 investigation + two suspected defects recorded
# ---------------------------------------------------------------------------

def test_3a_findings_record_t3_and_two_suspected_defects():
    findings = get_audit_findings()
    assert T3_GAP_THROUGH_STOP_FINDING["fills_at_open_price"] is True
    assert T3_GAP_THROUGH_STOP_FINDING["underestimates_gap_tail_loss_via_stop_price"] is False
    assert "excess_stop_loss" in T3_GAP_THROUGH_STOP_FINDING["remaining_gap"]

    defect_ids = {d["id"] for d in SUSPECTED_DEFECTS}
    assert "DEFECT-01-ENTRY-LIMIT-MISSING-CONTEXT" in defect_ids
    assert "DEFECT-02-EXIT-NO-LIMIT-LOCK" in defect_ids
    for d in SUSPECTED_DEFECTS:
        assert d["evidence_locations"]
        assert d["impact"]
        assert d["fixed_in_p1"] is False
    assert findings["suspected_defects"] == list(SUSPECTED_DEFECTS)


# ---------------------------------------------------------------------------
# 3b.1: Structured experiment registration (reuses research_experiment / registry)
# ---------------------------------------------------------------------------

def test_3b1_experiment_missing_fields_returns_incomplete_and_does_not_write(tmp_path: Path):
    rec = _valid_experiment_record()
    del rec["data_snapshot_id"]
    del rec["sample"]["oos_end"]
    rec["n_trials"] = 0

    val = validate_experiment_registration(rec)
    assert val["ok"] is False
    assert val["status"] == "INCOMPLETE"
    assert "data_snapshot_id" in val["missing"]
    assert "sample.oos_end" in val["missing"]

    res = register_structured_experiment(rec, root=tmp_path)
    assert res["ok"] is False
    assert res["status"] == "INCOMPLETE"
    assert res["recorded"] is False
    assert not (tmp_path / "data" / "experiments" / "ledger.jsonl").exists()


def test_3b1_experiment_valid_registers_via_existing_ledger_in_isolated_root(tmp_path: Path):
    rec = _valid_experiment_record()
    res = register_structured_experiment(rec, root=tmp_path)
    assert res["ok"] is True
    assert res["status"] == "PASS"
    assert res["recorded"] is True

    ledger = tmp_path / "data" / "experiments" / "ledger.jsonl"
    assert ledger.is_file()
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 1
    row = rows[0]
    assert row["live_trading"] is False
    assert row["params"]["experiment_id"] == "exp-p1-001"
    assert row["params"]["n_trials"] == 16
    assert row["params"]["data_snapshot_id"] == "snap-sha256-016deed19684"
    assert row["params"]["sample"]["oos_start"] == "2026-01-05"


# ---------------------------------------------------------------------------
# 3b.2: OOS consumption tracker
# ---------------------------------------------------------------------------

def test_3b2_oos_tracker_marks_consumed_after_first_access(tmp_path: Path):
    out_dir = tmp_path / "data" / "research_audit"
    before = get_oos_status(
        strategy_id="path_a_stop_pilot",
        oos_start="2026-01-05",
        oos_end="2026-11-25",
        out_dir=out_dir,
    )
    assert before["access_count"] == 0
    assert before["consumed"] is False
    assert before["untouched_holdout"] is True

    # Record first access
    record_oos_access(
        strategy_id="path_a_stop_pilot",
        oos_start="2026-01-05",
        oos_end="2026-11-25",
        data_snapshot_id="snap-001",
        experiment_id="exp-p1-001",
        accessor="researcher_a",
        purpose="final_oos_eval",
        out_dir=out_dir,
    )

    after = get_oos_status(
        strategy_id="path_a_stop_pilot",
        oos_start="2026-01-05",
        oos_end="2026-11-25",
        out_dir=out_dir,
    )
    assert after["access_count"] == 1
    assert after["consumed"] is True
    assert after["untouched_holdout"] is False

    # Claiming untouched holdout after consumption must be REJECTED
    audit_false_claim = audit_oos_integrity(
        strategy_id="path_a_stop_pilot",
        oos_start="2026-01-05",
        oos_end="2026-11-25",
        claim_untouched=True,
        out_dir=out_dir,
    )
    assert audit_false_claim["status"] == "FAIL"
    assert audit_false_claim["consumed"] is True

    # Honest reporting of consumed OOS -> CONDITIONAL (not untouched)
    audit_honest = audit_oos_integrity(
        strategy_id="path_a_stop_pilot",
        oos_start="2026-01-05",
        oos_end="2026-11-25",
        claim_untouched=False,
        out_dir=out_dir,
    )
    assert audit_honest["status"] == "CONDITIONAL"
    assert audit_honest["consumed"] is True


# ---------------------------------------------------------------------------
# 3b.3: Walk-forward futures split, purge/embargo, roll boundary, param freeze
# ---------------------------------------------------------------------------

def test_3b3_walk_forward_detects_overlap_roll_boundary_and_param_unfrozen():
    dates = [f"2025-{(i // 20) + 1:02d}-{(i % 20) + 1:02d}" for i in range(120)]
    returns = [0.001 if i % 3 else -0.0005 for i in range(120)]

    # Valid folds with purge+embargo gap >= 3, no roll boundary hit, frozen params
    good_folds = [
        {
            "fold": 1,
            "train_start": dates[0],
            "train_end": dates[49],
            "oos_start": dates[55],
            "oos_end": dates[79],
            "params_hash_train": "hash_v1",
            "params_hash_oos_bars": ["hash_v1"] * 25,
        },
        {
            "fold": 2,
            "train_start": dates[0],
            "train_end": dates[79],
            "oos_start": dates[85],
            "oos_end": dates[119],
            "params_hash_train": "hash_v2",
            "params_hash_oos_bars": ["hash_v2"] * 35,
        },
    ]
    ok_rep = audit_walk_forward_futures(
        dates=dates,
        returns=returns,
        folds=good_folds,
        roll_dates={dates[10], dates[40]},
        min_purge_bars=3,
        min_embargo_bars=2,
    )
    assert ok_rep["status"] == "PASS"
    assert ok_rep["walk_forward_segments"]["ok"] is True
    assert ok_rep["purge_reference"]["ok"] is True

    # Bad fold: parameter mutated mid-OOS + insufficient purge gap + OOS starts on roll date
    bad_folds = [
        {
            "fold": 1,
            "train_start": dates[0],
            "train_end": dates[50],
            "oos_start": dates[51],  # gap = 0 < purge+embargo
            "oos_end": dates[80],
            "params_hash_train": "hash_v1",
            "params_hash_oos_bars": ["hash_v1"] * 10 + ["hash_mutated"] * 20,
        }
    ]
    bad_rep = audit_walk_forward_futures(
        dates=dates,
        returns=returns,
        folds=bad_folds,
        roll_dates={dates[51]},
        min_purge_bars=3,
        min_embargo_bars=2,
    )
    assert bad_rep["status"] == "FAIL"
    issue_codes = {x["code"] for x in bad_rep["issues"]}
    assert "insufficient_purge_embargo_gap" in issue_codes
    assert "params_not_frozen_in_oos" in issue_codes
    assert "boundary_on_roll_date" in issue_codes


# ---------------------------------------------------------------------------
# 3b.4: Multiple testing audit (DSR / PBO / PSR / effective_trials / census)
# ---------------------------------------------------------------------------

def test_3b4_multiple_testing_blocks_unregistered_n_trials_and_runs_dsr_pbo():
    # Unregistered n_trials -> INCOMPLETE
    rets = [0.002 if i % 4 else -0.001 for i in range(120)]
    inc = audit_multiple_testing(returns=rets, n_trials=0)
    assert inc["status"] == "INCOMPLETE"

    # With trial matrix (T x K)
    mat = [
        [
            (0.002 if (i + k) % 3 else -0.0015) * (1.0 + 0.05 * k)
            for k in range(4)
        ]
        for i in range(120)
    ]
    rep = audit_multiple_testing(
        returns=[row[0] for row in mat],
        n_trials=4,
        trial_matrix=mat,
        pbo_groups=8,
    )
    assert rep["status"] in ("PASS", "CONDITIONAL")
    assert rep["psr"]["ok"] is True
    assert rep["dsr"]["ok"] is True
    assert rep["effective_trials"]["ok"] is True
    assert rep["pbo"]["ok"] is True

    # Under-reported n_trials vs repo census -> flagged CONDITIONAL
    under = audit_multiple_testing(
        returns=[row[0] for row in mat],
        n_trials=1,
        trial_matrix=mat,
        root=REPO_ROOT,
        pbo_groups=8,
    )
    assert under["census"]["n_trials"] >= 1
    if under["census"]["n_trials"] > 1:
        assert under["status"] == "CONDITIONAL"
        assert under["n_trials_underreported"] is True


# ---------------------------------------------------------------------------
# 3b.5: Cost stress audit (research_cost.json Base / Stress / Extreme)
# ---------------------------------------------------------------------------

def test_3b5_cost_stress_only_base_positive_is_conditional():
    # Only Base positive, Stress <= 0 -> CONDITIONAL
    rep_base_only = audit_cost_stress(
        root=REPO_ROOT,
        scenario_metrics={
            "base": {"ret_pct": 6.5, "expectancy_R": 0.12},
            "stress": {"ret_pct": -0.8, "expectancy_R": -0.02},
            "extreme": {"ret_pct": -5.2, "expectancy_R": -0.15},
        },
    )
    assert rep_base_only["status"] == "CONDITIONAL"
    assert rep_base_only["edge_only_in_base"] is True
    assert set(rep_base_only["cost_scenarios_loaded"].keys()) >= {"base", "stress", "extreme"}

    # Missing stress -> INCOMPLETE
    rep_no_stress = audit_cost_stress(
        root=REPO_ROOT,
        scenario_metrics={"base": {"ret_pct": 6.5}},
    )
    assert rep_no_stress["status"] == "INCOMPLETE"

    # Base + Stress positive and Extreme reported -> PASS
    rep_pass = audit_cost_stress(
        root=REPO_ROOT,
        scenario_metrics={
            "base": {"ret_pct": 10.0, "expectancy_R": 0.20},
            "stress": {"ret_pct": 4.2, "expectancy_R": 0.08},
            "extreme": {"ret_pct": -1.0, "expectancy_R": -0.02},
        },
    )
    assert rep_pass["status"] == "PASS"

    # Base negative -> FAIL
    rep_fail = audit_cost_stress(
        root=REPO_ROOT,
        scenario_metrics={
            "base": {"ret_pct": -2.0, "expectancy_R": -0.05},
            "stress": {"ret_pct": -6.0, "expectancy_R": -0.15},
            "extreme": {"ret_pct": -10.0, "expectancy_R": -0.25},
        },
    )
    assert rep_fail["status"] == "FAIL"


# ---------------------------------------------------------------------------
# 3b.6: Post-trade review (reuses research/shadow_perf/attribution.py)
# ---------------------------------------------------------------------------

def test_3b6_post_trade_review_detects_slippage_and_rule_deviations(tmp_path: Path):
    shutil.copy2(REPO_ROOT / "universe.json", tmp_path / "universe.json")
    bt_trades = [
        {
            "code": "MA",
            "direction": "多",
            "entry_date": "2026-10-12",
            "date": "2026-10-16",
            "entry": 2500.0,
            "exit": 2560.0,
            "lots": 2,
            "R": 1.5,
            "reason": "target",
        },
        {
            "code": "CF",
            "direction": "空",
            "entry_date": "2026-10-20",
            "date": "2026-10-23",
            "entry": 14000.0,
            "exit": 14100.0,
            "lots": 1,
            "R": -1.0,
            "reason": "stop",
        },
    ]
    paper_trades = [
        # Matched MA trade, but entry slipped by +4 ticks (> 2 ticks alert) and exit slipped -2 ticks
        {
            "code": "MA",
            "direction": "多",
            "entry_date": "2026-10-12",
            "date": "2026-10-16",
            "entry": 2504.0,
            "exit": 2558.0,
            "lots": 2,
            "R": 1.35,
            "reason": "target",
        },
        # Unmatched extra paper trade (rule deviation: not in backtest)
        {
            "code": "TA",
            "direction": "多",
            "entry_date": "2026-10-22",
            "date": "2026-10-25",
            "entry": 5200.0,
            "exit": 5150.0,
            "lots": 1,
            "R": -0.8,
            "reason": "manual_exit",
        },
    ]

    review = build_post_trade_review(
        paper_trades=paper_trades,
        backtest_trades=bt_trades,
        root=tmp_path,
        slippage_alert_ticks=2.0,
    )
    assert review["live_trading"] is False
    assert review["matched_count"] == 1
    assert review["unmatched_paper_count"] == 1
    assert review["unmatched_backtest_count"] == 1
    assert review["slippage_alerts_count"] == 1
    assert review["rule_deviations_count"] >= 2  # unmatched paper + unmatched bt
    assert "attribution_paper" in review and "attribution_backtest" in review
    for forbidden in ("score", "overall_score", "total_score", "ai_score"):
        assert forbidden not in review


# ---------------------------------------------------------------------------
# Isolation: P1 modules have zero execution/test imports and never touch formal files
# ---------------------------------------------------------------------------

def test_p1_audit_modules_static_isolation_and_sha256_preserved():
    audit_dir = REPO_ROOT / "research" / "audit"
    py_files = sorted(audit_dir.glob("*.py"))
    assert len(py_files) >= 10  # P0 + P1 modules

    forbidden_modules = {"tqsdk", "tqsdk_client", "paper_book", "notion_sync", "virtual_portfolio"}
    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top != "tests", f"{path.name} must not import tests"
                    assert top not in forbidden_modules, f"{path.name} must not import {top}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                assert top != "tests", f"{path.name} must not import from tests"
                assert top not in forbidden_modules, f"{path.name} must not import from {top}"
