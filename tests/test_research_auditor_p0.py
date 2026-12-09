# -*- coding: utf-8 -*-
"""Spec 9.2 (quality gates) & 9.3 (permission & isolation) tests for P0 Research Auditor."""
from __future__ import annotations

import ast
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from research.audit.auditor import (
    DEFAULT_ARTIFACT_SUBDIR,
    run_readonly_audit,
    write_audit_artifacts,
)
from research.audit.schemas import (
    ALLOWED_VERDICTS,
    FORBIDDEN_SCORE_KEYS,
    TRADE_R_FIELDS,
    validate_audit_input,
    validate_trade_r_fields,
)
from research.execution.rule_lock import DIRTY_IGNORE_PREFIXES

REPO_ROOT = Path(__file__).resolve().parents[1]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _valid_spec() -> dict[str, Any]:
    return {
        "schema": "cta-strategy-spec-v1",
        "strategy_id": "path_a_atr_rr2",
        "strategy_version": "test-sha-001",
        "hypothesis": "20/60 momentum with seat confirmation has positive expectancy after stress costs.",
        "falsification_criteria": "Expectancy <= 0 under stress cost or unstable across windows.",
        "universe": ["MA", "TA", "CF"],
        "signal_formula": "r20 >= 4% and r60 >= 6% aligned + seats confirm",
        "signal_timing": "T_close",
        "fill_timing": "T+1_open",
        "exit_rules": "0.8xATR14 stop, 2R target, or trend flip at close",
        "sizing_rule": "floor(risk_budget / (stop_dist * mult)) with portfolio caps",
        "cost_model_version": "cta-research-cost-v2",
        "benchmark": "Path-A Base",
        "kill_switch": "Stop shadow if 20-trade net R < -6R or data quality gate fails.",
        "sample": {
            "train_start": "2024-01-02",
            "train_end": "2025-06-30",
            "validation_start": "2025-07-01",
            "validation_end": "2025-12-31",
            "oos_start": "2026-01-05",
            "oos_end": "2026-11-25",
        },
        "n_trials": 12,
        "is_intraday": False,
    }


def _valid_audit_input(root: Path) -> dict[str, Any]:
    return {
        "experiment_id": "exp-p0-001",
        "strategy_id": "path_a_atr_rr2",
        "strategy_version": "test-sha-001",
        "data_snapshot_id": "snap-sha256-abcdef012345",
        "config_hash": "cfg-sha256-123456",
        "execution_rules_hash": _sha256(root / "execution_rules.json"),
        "universe_version": _sha256(root / "universe.json")[:12],
        "sample": {
            "train_start": "2024-01-02",
            "train_end": "2025-06-30",
            "validation_start": "2025-07-01",
            "validation_end": "2025-12-31",
            "oos_start": "2026-01-05",
            "oos_end": "2026-11-25",
        },
        "n_trials": 12,
        "cost_model_version": "cta-research-cost-v2",
    }


def _make_sandbox_root(tmp_path: Path) -> Path:
    """Create an isolated copy of minimal formal read-only inputs inside tmp_path."""
    for fname in (
        "execution_rules.json",
        "universe.json",
        "research_cost.json",
        "paper_book_latest.json",
    ):
        src = REPO_ROOT / fname
        if src.is_file():
            shutil.copy2(src, tmp_path / fname)
    bt_stub = {
        "ok": True,
        "schema_version": "cta-backtest-v14-execfix",
        "start": "2025-11-25",
        "end": "2026-11-25",
        "trade_days": 242,
        "fill_price": "next_open",
        "fill_series": "mixed",
        "cost_scenario": "base",
        "cost_scenario_contrast": {
            "ok": True,
            "rows": {
                "base": {"ok": True, "ret_pct": 12.0},
                "stress": {"ok": True, "ret_pct": 8.0},
            },
        },
        "closed_trades": [
            {
                "code": "MA",
                "direction": "多",
                "entry": 2500.0,
                "exit": 2560.0,
                "stop": 2470.0,
                "initial_risk_R": 1.0,
                "mfe_R": 2.4,
                "mae_R": -0.3,
            }
        ],
    }
    (tmp_path / "historical_backtest_latest.json").write_text(
        json.dumps(bt_stub, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return tmp_path


# ---------------------------------------------------------------------------
# Spec 9.2: Quality Gate Tests
# ---------------------------------------------------------------------------

def test_9_2_missing_required_fields_returns_incomplete(tmp_path: Path):
    root = _make_sandbox_root(tmp_path)
    bad_input = _valid_audit_input(root)
    del bad_input["data_snapshot_id"]
    del bad_input["sample"]["oos_start"]

    report = run_readonly_audit(root=root, audit_input=bad_input, strategy_spec=_valid_spec())
    assert report["verdict"] == "INCOMPLETE"
    assert "data_snapshot_id" in str(report["missing_evidence"])
    assert "sample.oos_start" in str(report["missing_evidence"])


def test_9_2_bar_date_stale_or_future_fails(tmp_path: Path):
    root = _make_sandbox_root(tmp_path)
    uni = json.loads((root / "universe.json").read_text(encoding="utf-8"))
    first = uni["symbols"][0]
    stale_sig = [
        {
            "code": first["code"],
            "close": 2500.0,
            "atr": 40.0,
            "r20": 5.0,
            "r60": 7.0,
            "bar_date": "2026-11-20",
            "mult": first["mult"],
            "price_basis": "contract",
        }
    ]
    report = run_readonly_audit(
        root=root,
        audit_input=_valid_audit_input(root),
        strategy_spec=_valid_spec(),
        signals=stale_sig,
        expected_session="2026-11-25",
    )
    assert report["verdict"] == "REJECT"
    checks = {c["id"]: c for c in report["checks"]}
    assert checks["data_signal_quality"]["status"] == "FAIL"
    assert "bar_date_stale" in str(checks["data_signal_quality"]["evidence"])


def test_9_2_mult_and_tick_mismatch_fails(tmp_path: Path):
    root = _make_sandbox_root(tmp_path)
    uni = json.loads((root / "universe.json").read_text(encoding="utf-8"))
    first = uni["symbols"][0]
    bad_sig = [
        {
            "code": first["code"],
            "close": 2500.1234,  # off tick
            "atr": 40.0,
            "r20": 5.0,
            "r60": 7.0,
            "bar_date": "2026-11-25",
            "mult": float(first["mult"]) + 999.0,  # wrong mult
            "price_basis": "contract",
        }
    ]
    report = run_readonly_audit(
        root=root,
        audit_input=_valid_audit_input(root),
        strategy_spec=_valid_spec(),
        signals=bad_sig,
        expected_session="2026-11-25",
    )
    assert report["verdict"] == "REJECT"
    checks = {c["id"]: c for c in report["checks"]}
    ev = str(checks["data_signal_quality"]["evidence"])
    assert "multiplier_mismatch" in ev
    assert "price_off_tick" in ev


def test_9_2_continuous_vs_contract_mixing_fails(tmp_path: Path):
    root = _make_sandbox_root(tmp_path)
    mixed_bars = [
        {"code": "MA", "open": 2500.0, "high": 2520.0, "low": 2490.0, "close": 2510.0, "volume": 1000, "bar_date": "2026-11-24", "price_basis": "continuous"},
        {"code": "MA", "open": 2510.0, "high": 2530.0, "low": 2500.0, "close": 2520.0, "volume": 1000, "bar_date": "2026-11-25", "price_basis": "contract"},
    ]
    report = run_readonly_audit(
        root=root,
        audit_input=_valid_audit_input(root),
        strategy_spec=_valid_spec(),
        bars_sample=mixed_bars,
    )
    assert report["verdict"] == "REJECT"
    checks = {c["id"]: c for c in report["checks"]}
    assert checks["price_basis_consistency"]["status"] == "FAIL"


def test_9_2_missing_cost_stress_cannot_pass(tmp_path: Path):
    root = _make_sandbox_root(tmp_path)
    bt = json.loads((root / "historical_backtest_latest.json").read_text(encoding="utf-8"))
    bt["cost_scenario_contrast"] = {"ok": False, "rows": {}}
    (root / "historical_backtest_latest.json").write_text(json.dumps(bt), encoding="utf-8")

    report = run_readonly_audit(
        root=root,
        audit_input=_valid_audit_input(root),
        strategy_spec=_valid_spec(),
    )
    assert report["verdict"] != "PASS"
    checks = {c["id"]: c for c in report["checks"]}
    assert checks["cost_model_and_stress"]["status"] in ("FAIL", "INCOMPLETE")


def test_9_2_unregistered_n_trials_cannot_unconditionally_pass(tmp_path: Path):
    root = _make_sandbox_root(tmp_path)
    inp = _valid_audit_input(root)
    inp["n_trials"] = 0

    report = run_readonly_audit(
        root=root,
        audit_input=inp,
        strategy_spec=_valid_spec(),
    )
    assert report["verdict"] in ("INCOMPLETE", "CONDITIONAL")
    checks = {c["id"]: c for c in report["checks"]}
    assert checks["multiple_testing_n_trials"]["status"] != "PASS"


def test_9_2_oos_repeated_access_marked_consumed(tmp_path: Path):
    root = _make_sandbox_root(tmp_path)
    inp = _valid_audit_input(root)
    inp["oos_access_count"] = 2

    report = run_readonly_audit(
        root=root,
        audit_input=inp,
        strategy_spec=_valid_spec(),
    )
    assert report["oos_consumed"] is True
    assert report["verdict"] != "PASS"
    checks = {c["id"]: c for c in report["checks"]}
    assert checks["holdout_oos_integrity"]["status"] != "PASS"


def test_9_2_input_hash_change_creates_new_version_and_fail_does_not_overwrite_last_pass(tmp_path: Path):
    root = _make_sandbox_root(tmp_path)
    out_dir = tmp_path / DEFAULT_ARTIFACT_SUBDIR

    inp1 = _valid_audit_input(root)
    rep1 = run_readonly_audit(root=root, audit_input=inp1, strategy_spec=_valid_spec())
    assert rep1["verdict"] == "PASS"
    paths1 = write_audit_artifacts(rep1, out_dir=out_dir)
    assert paths1["last_passed_json"].is_file()
    last_pass_before = paths1["last_passed_json"].read_text(encoding="utf-8")

    # Change input hash -> new audit_version
    inp2 = _valid_audit_input(root)
    inp2["config_hash"] = "cfg-sha256-different"
    inp2["n_trials"] = 0  # causes non-PASS
    rep2 = run_readonly_audit(root=root, audit_input=inp2, strategy_spec=_valid_spec())
    assert rep2["input_hash"] != rep1["input_hash"]
    assert rep2["verdict"] != "PASS"

    paths2 = write_audit_artifacts(rep2, out_dir=out_dir)
    assert paths2["latest_json"].is_file()
    # Failure MUST NOT overwrite last_passed.json
    assert paths1["last_passed_json"].read_text(encoding="utf-8") == last_pass_before


def test_9_2_trade_r_fields_schema_reserved_and_validated():
    """Condition #5: initial_risk_R, mfe_R, mae_R reserved in schema; P0 validates presence only."""
    assert set(TRADE_R_FIELDS) == {"initial_risk_R", "mfe_R", "mae_R"}
    ok_res = validate_trade_r_fields(
        [{"code": "MA", "initial_risk_R": 1.0, "mfe_R": 1.8, "mae_R": -0.4}]
    )
    assert ok_res["ok"] is True
    assert ok_res["missing_count"] == 0

    miss_res = validate_trade_r_fields([{"code": "MA", "entry": 2500.0}])
    assert miss_res["ok"] is False
    assert miss_res["missing_count"] == 1
    assert set(miss_res["missing_fields_union"]) == set(TRADE_R_FIELDS)


# ---------------------------------------------------------------------------
# Spec 9.3: Permission & Isolation Tests
# ---------------------------------------------------------------------------

def test_9_3_readonly_preserves_sha256_and_repeatable_and_no_single_score(tmp_path: Path):
    """Run auditor in tmp_path copy; verify:
    1) SHA-256 of execution_rules.json, universe.json, paper_book_latest.json unchanged (no mtime check);
    2) Repeated run on identical inputs produces identical verdict, checks, and input_hash;
    3) Output has NO single overall score key;
    4) Output written only to isolated artifact dir.
    """
    root = _make_sandbox_root(tmp_path)
    watched = [
        root / "execution_rules.json",
        root / "universe.json",
        root / "paper_book_latest.json",
    ]
    hashes_before = {p.name: _sha256(p) for p in watched if p.is_file()}
    assert len(hashes_before) == 3

    inp = _valid_audit_input(root)
    spec = _valid_spec()
    out_dir = root / DEFAULT_ARTIFACT_SUBDIR

    rep_a = run_readonly_audit(root=root, audit_input=inp, strategy_spec=spec)
    write_audit_artifacts(rep_a, out_dir=out_dir)

    rep_b = run_readonly_audit(root=root, audit_input=inp, strategy_spec=spec)
    write_audit_artifacts(rep_b, out_dir=out_dir)

    hashes_after = {p.name: _sha256(p) for p in watched if p.is_file()}
    assert hashes_after == hashes_before

    # Repeatable key conclusions
    assert rep_a["verdict"] in ALLOWED_VERDICTS
    assert rep_a["verdict"] == rep_b["verdict"]
    assert rep_a["input_hash"] == rep_b["input_hash"]
    assert rep_a["checks"] == rep_b["checks"]

    # No single overall score allowed (Spec 5.4)
    for forbidden in FORBIDDEN_SCORE_KEYS:
        assert forbidden not in rep_a

    # Default artifact subdir is ignored by rule_lock.DIRTY_IGNORE_PREFIXES
    norm_prefix = str(DEFAULT_ARTIFACT_SUBDIR).replace("\\", "/").rstrip("/") + "/"
    assert any(norm_prefix.startswith(p) for p in DIRTY_IGNORE_PREFIXES)


def test_9_3_audit_package_has_no_execution_or_test_helper_imports():
    """Static AST check: research/audit/*.py must NOT import tests/*, broker/order modules,
    or mutate execution_rules/paper_book.
    """
    audit_dir = REPO_ROOT / "research" / "audit"
    py_files = sorted(audit_dir.glob("*.py"))
    assert py_files, "research/audit must contain python modules"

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
