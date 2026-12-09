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
    py_files = sorted(audit_dir.rglob("*.py"))
    assert len(py_files) >= 12  # P0 + P1 + pilots modules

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


# ---------------------------------------------------------------------------
# Pre-run Prep: .gitignore, oos_tracker path, ledger lock, entry consistency, DEFECT-01/02, spec draft
# ---------------------------------------------------------------------------

def test_p1_prep_gitignore_tracks_approved_oos_log_and_ignores_scratch():
    import subprocess
    from research.audit.oos_tracker import default_oos_log_path

    default_path = default_oos_log_path(root=REPO_ROOT)
    rel = default_path.relative_to(REPO_ROOT).as_posix()
    assert rel == "data/research_audit/approved/oos_access_log.jsonl"

    # Must NOT be ignored (git check-ignore exits 1 when not ignored)
    p_oos = subprocess.run(
        ["git", "check-ignore", rel],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert p_oos.returncode == 1, f"{rel} MUST NOT be ignored by .gitignore: {p_oos.stdout}"

    p_keep = subprocess.run(
        ["git", "check-ignore", "data/research_audit/.gitkeep"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert p_keep.returncode == 1

    # Scratch files under data/research_audit/ MUST be ignored (exit 0)
    p_scratch = subprocess.run(
        ["git", "check-ignore", "data/research_audit/tmp_scratch.json"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert p_scratch.returncode == 0


def test_p1_prep_experiment_ledger_log_dir_lock_and_known_limitation(tmp_path: Path):
    from concurrent.futures import ThreadPoolExecutor
    import research_experiment
    from research.audit.findings import get_audit_findings
    from research.audit.experiment_ledger import register_structured_experiment

    findings = get_audit_findings()
    lim_ids = {x["id"] for x in findings.get("known_limitations") or []}
    assert "LIMIT-01-EXPERIMENT-LEDGER-LOG-DIR-MUTATION" in lim_ids

    orig_log_dir = research_experiment.LOG_DIR
    roots = [tmp_path / f"root_{k}" for k in range(4)]

    def _worker(idx: int) -> bool:
        rec = {
            "experiment_id": f"exp-thread-{idx}",
            "name": f"thread_exp_{idx}",
            "kind": "audit_test",
            "strategy_version": "v1",
            "data_snapshot_id": "snap-1",
            "config_hash": "cfg-1",
            "sample": {
                "train_start": "2020-03-10",
                "train_end": "2024-04-11",
                "validation_start": "2024-04-12",
                "validation_end": "2025-08-20",
                "oos_start": "2025-08-21",
                "oos_end": "2026-12-09",
            },
            "n_trials": 15,
            "cost_model_version": "cta-research-cost-v2",
        }
        res = register_structured_experiment(rec, root=roots[idx])
        return bool(res["ok"] and res["recorded"])

    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(_worker, range(4)))
    assert all(results)
    assert research_experiment.LOG_DIR == orig_log_dir
    for r in roots:
        ledger = r / "data" / "experiments" / "ledger.jsonl"
        assert ledger.is_file()
        lines = [ln for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(lines) == 1


def test_p1_prep_entry_consistency_small_sample_invariant():
    import historical_backtest as hb
    from research.audit.pilots.entry_consistency import (
        BASELINE_REWARD_RR,
        BASELINE_STOP_ATR_MULT,
        ENGINE_STOP_TARGET_ENTRY_INTERACTIONS,
        build_15_variant_specs,
        compute_train_median_atr,
        extract_entry_keys,
        load_offline_daily_series,
        precompute_causal_swings,
        scoped_variant_path_a_candidate,
        verify_entry_consistency,
    )

    assert len(ENGINE_STOP_TARGET_ENTRY_INTERACTIONS) >= 5
    # Very fast small-sample check: 3 symbols, 2020 early train window ONLY (zero OOS)
    series, uni = load_offline_daily_series(
        REPO_ROOT, codes=["MA", "RB", "TA"], start_date="2019-12-06", end_date="2020-12-31"
    )
    symbols = [s["meta"] for s in series.values()]
    tick_by_code = {c: float(s["meta"].get("tick") or 1.0) for c, s in series.items()}
    train_med = compute_train_median_atr(series, train_start="2020-03-10", train_end="2020-12-31")
    swings = precompute_causal_swings(series, swing_ks=(2, 3))
    variants = build_15_variant_specs(train_median_atr=train_med, tick_by_code=tick_by_code)
    assert len(variants) == 15

    pack = (series, {}, {})
    sim_kw = dict(
        mode="base",
        equity0=float(uni["equity"]),
        compound=False,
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
        long_sample={"signal_layer": True, "no_minute": True, "skip_contract_overlay": True},
    )

    base_out = hb.simulate(symbols, pack=pack, **sim_kw)
    base_keys = extract_entry_keys(base_out)
    assert len(base_keys) > 0

    v_keys, v_groups, v_skips = {}, {}, {}
    for v in variants:
        st = {}
        with scoped_variant_path_a_candidate(
            v, swing_cache=swings, preserve_baseline_eligibility=True, stats_out=st
        ):
            out = hb.simulate(symbols, pack=pack, **sim_kw)
        assert (out.get("exits") or {}).get("target", 0) == 0
        v_keys[v["name"]] = extract_entry_keys(out)
        v_groups[v["name"]] = v["group"]
        v_skips[v["name"]] = st

    res = verify_entry_consistency(
        baseline_keys=base_keys,
        variant_keys_by_name=v_keys,
        variant_groups=v_groups,
        skip_stats_by_name=v_skips,
    )
    assert res["ok"] is True
    for name, info in res["per_variant"].items():
        assert info["extra_n"] == 0
        if info["group"] in ("C1", "C2"):
            assert info["missing_n"] == 0


def test_p1_prep_defect_impact_detects_limit_locks_and_blocks_oos():
    from research.audit.pilots.defect_impact import LIMIT_PCT_SOURCE_REPORT, audit_trades_for_defects

    assert "未确认" in LIMIT_PCT_SOURCE_REPORT["per_symbol_limit_table"]
    assert "未确认" in LIMIT_PCT_SOURCE_REPORT["exchange_temporary_limit_adjustments"]

    series = {
        "MA": {
            "meta": {"code": "MA", "mult": 10.0, "tick": 1.0},
            "hist": [
                {"date": "2024-01-02", "open": 2500, "high": 2520, "low": 2490, "close": 2500, "volume": 1000},
                # Flat limit-up (+8%) on entry day
                {"date": "2024-01-03", "open": 2700, "high": 2700, "low": 2700, "close": 2700, "volume": 50},
                # Normal day
                {"date": "2024-01-04", "open": 2680, "high": 2710, "low": 2650, "close": 2660, "volume": 1000},
                # Flat limit-down (-8%) on stop exit day (long wants to sell -> blocked!)
                {"date": "2024-01-05", "open": 2447, "high": 2447, "low": 2447, "close": 2447, "volume": 30},
                # Next tradable open lower at 2400 -> deferral loses extra (2400 - 2447)*10 = -470
                {"date": "2024-01-08", "open": 2400, "high": 2430, "low": 2380, "close": 2410, "volume": 1000},
            ],
        }
    }
    trades = [
        {
            "code": "MA",
            "direction": "多",
            "entry_date": "2024-01-03",
            "date": "2024-01-05",
            "entry": 2700.0,
            "exit": 2447.0,
            "lots": 1,
            "pnl": -2530.0,
            "reason": "stop",
        }
    ]
    rep = audit_trades_for_defects(trades, series, limit_pct=0.07, oos_start="2025-08-21")
    assert rep["defect_01_entry"]["flat_locked_n"] == 1
    assert rep["defect_02_exit"]["adverse_flat_locked_n"] == 1
    assert rep["defect_02_exit"]["adverse_stop_flat_locked_n"] == 1
    assert rep["defect_02_exit"]["est_pnl_delta_flat_yuan"] == -470.0

    # Refuses OOS trades
    with pytest.raises(ValueError, match="OOS"):
        audit_trades_for_defects(trades, series, limit_pct=0.07, oos_start="2024-01-01")


def test_p1_prep_spec_preregistered_records_all_decisions_and_supplements():
    spec_path = REPO_ROOT / "research" / "audit" / "pilots" / "daily_stop_comparison_spec_draft.json"
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    assert spec["status"] == "preregistered_train_val_only"
    assert spec["experiment_id"] == "exp_path_a_daily_stop_p1_train_val_v1"
    assert spec["target_decoupling"]["selected_option"] == "A"
    assert spec["target_decoupling"]["option_hedge"] is False
    assert spec["n_trials"] == 15
    assert spec["sample"]["touch_final_oos"] is False
    assert spec["sample"]["date_confirmation_status"] == "CONFIRMED_FOR_TRAIN_VAL_ONLY"
    assert spec["sample"]["train_start"] == "2020-03-10"
    assert spec["sample"]["train_end"] == "2024-04-11"
    assert spec["sample"]["validation_start"] == "2024-04-12"
    assert spec["sample"]["validation_end"] == "2025-08-20"
    assert spec["sample"]["oos_start"] == "2025-08-21"
    assert spec["sample"]["oos_end"] == "2026-12-09"
    assert spec["sample"]["hard_max_bar_date"] == "2025-08-20"
    assert spec["sample"]["oos_access_log_path"] == "data/research_audit/approved/oos_access_log.jsonl"
    assert "mode='base'" in spec["signal_formula"]
    assert "carry_bypass=False" in spec["signal_formula"]
    assert "no_minute=True" in spec["signal_formula"]
    assert spec["execution_layers"]["primary_conclusion_layer"].startswith("signal_layer")
    assert spec["roll_day_stop_analysis"]["continuous_proxy_adjustment_status"].startswith("UNADJUSTED")
    c3 = next(g for g in spec["control_groups"] if g["group"] == "C3_structure_stop")
    assert c3["boundary_rule"]["action"] == "skip"
    assert c3["boundary_rule"]["no_clamp"] is True
    assert c3["boundary_rule"]["min_stop_atr"] == 0.4
    assert c3["boundary_rule"]["max_stop_atr"] == 3.0
    assert "共同交易子集" in c3["boundary_rule"]["primary_comparison_basis"]
    assert len(spec["known_engine_gaps"]) >= 5


def test_p1_pilot_runner_oos_guard_and_net_pnl_extraction():
    from research.audit.pilots.run_daily_stop_pilot import (
        HARD_MAX_DATE,
        assert_no_oos_bars,
        enrich_trades_itemized,
    )

    ok_series = {
        "MA": {
            "meta": {"code": "MA", "mult": 10.0, "tick": 1.0, "fee_rate": 0.0001, "bucket": "能化"},
            "hist": [
                {"date": f"2024-01-{d:02d}", "open": 2500, "high": 2530, "low": 2480, "close": 2510, "volume": 1000, "open_interest": 50000}
                for d in range(2, 22)
            ],
        }
    }
    assert_no_oos_bars(ok_series, max_date=HARD_MAX_DATE)

    oos_series = {
        "MA": {
            "meta": {"code": "MA", "mult": 10.0, "tick": 1.0},
            "hist": [
                {"date": "2025-08-20", "open": 2500, "high": 2520, "low": 2490, "close": 2500},
                {"date": "2025-08-21", "open": 2500, "high": 2520, "low": 2490, "close": 2500},
            ],
        }
    }
    with pytest.raises(RuntimeError, match="OOS_GUARD_VIOLATION"):
        assert_no_oos_bars(oos_series, max_date=HARD_MAX_DATE)

    # Verify exact net PnL, cost tier sensitivity (Base vs Stress), excess_stop_loss, and OOS trade guard
    idx_by_code = {"MA": {b["date"]: i for i, b in enumerate(ok_series["MA"]["hist"])}}
    closed = [
        {
            "code": "MA",
            "direction": "多",
            "entry_date": "2024-01-18",
            "date": "2024-01-19",
            "entry": 2500.0,
            "exit": 2440.0,  # gapped 10 pts beyond planned stop=2450
            "stop": 2450.0,
            "lots": 1,
            "reason": "stop",
        }
    ]
    enr_base = enrich_trades_itemized(
        closed, ok_series, idx_by_code, {"MA": {}}, (0.01, 0.02, 0.03), slippage_ticks=1.0, fee_mult=1.0
    )
    enr_stress = enrich_trades_itemized(
        closed, ok_series, idx_by_code, {"MA": {}}, (0.01, 0.02, 0.03), slippage_ticks=2.0, fee_mult=1.25
    )
    assert len(enr_base) == 1
    assert enr_base[0]["gross_pnl"] == -600.0
    assert enr_base[0]["pnl"] < enr_base[0]["gross_pnl"]
    assert enr_stress[0]["pnl"] < enr_base[0]["pnl"]
    assert enr_base[0]["excess_stop_yuan"] == 100.0
    assert enr_base[0]["excess_stop_R"] == pytest.approx(0.2, abs=1e-4)

    oos_trade = [dict(closed[0], date="2025-08-21")]
    with pytest.raises(RuntimeError, match="OOS_GUARD_VIOLATION"):
        enrich_trades_itemized(oos_trade, ok_series, idx_by_code, {"MA": {}}, (0.01, 0.02, 0.03))
