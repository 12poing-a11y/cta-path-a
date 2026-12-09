# -*- coding: utf-8 -*-
"""Offline tests for CI staged-path whitelist & workflow governance (T1-b)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ci_check_staged_paths as wl  # noqa: E402

CONFIG_PATH = ROOT / "configs" / "ci_write_whitelist.json"
WORKFLOWS_DIR = ROOT / ".github" / "workflows"


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )


def _init_tmp_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "test-bot")
    _git(repo, "config", "user.email", "test-bot@example.local")
    (repo / "README.md").write_text("init\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    return repo


class TestGlobAndWhitelistPure:
    def test_glob_segment_vs_double_star(self):
        assert wl.glob_match("archive/l1_20261209.json", "archive/*.json")
        assert not wl.glob_match("archive/R4/foo.json", "archive/*.json")
        assert wl.glob_match("data/gamma_wall/CF2701/2026-12-09.json", "data/gamma_wall/**")
        assert wl.glob_match("lab/research/foo.py", "**/*.py")
        assert wl.glob_match("daily_update.py", "**/*.py")
        assert wl.glob_match(".cache/history/CF0.json", ".cache/history/*0.json")
        assert not wl.glob_match(".cache/history/CF2701.json", ".cache/history/*0.json")
        assert wl.glob_match(".cache/sina/2026-12-09/CF0.json", ".cache/sina/*/*0.json")
        assert not wl.glob_match(".cache/sina/2026-12-09/CF2701.json", ".cache/sina/*/*0.json")

    def test_global_denylist_blocks_protected_files_across_all_workflows(self):
        cfg = wl.load_whitelist(CONFIG_PATH)
        forbidden = [
            "execution_rules.json",
            "universe.json",
            "configs/formal_rule_lock.json",
            "configs/ci_write_whitelist.json",
            ".github/workflows/daily.yml",
            "data/virtual_portfolio/A01/ledger.jsonl",
            "data/virtual_portfolio/runtime.json",
            "data/virtual_portfolio/signal_inbox/latest.json",
            "data/research_audit/shadow/exp1.jsonl",
            "data/options/paper_trades/ledger.jsonl",
            "data/options/op2/op2_latest.json",
            "data/options/README.md",
            "daily_update.py",
            "scripts/ci_check_staged_paths.py",
            "scripts/ci_safe_push.sh",
            "tests/test_rule_lock.py",
            "docs/irp/IRP_PHASE0_AUDIT.md",
        ]
        for wf in cfg["workflows"]:
            res = wl.validate_paths(forbidden, workflow=wf, config=cfg)
            assert not res["ok"], f"{wf} should reject forbidden files"
            assert res["violation_count"] == len(forbidden)
            assert all(v["kind"] == "DENYLIST_HIT" for v in res["violations"])

    def test_cross_workflow_ownership_isolation(self):
        cfg = wl.load_whitelist(CONFIG_PATH)

        # daily must NOT stage gamma_wall or options/snapshots or upgrade_gate
        res_daily = wl.validate_paths(
            [
                "data/gamma_wall/CF2701/2026-12-09.json",
                "data/options/snapshots/CF/2026-12-09.json",
                "data/options/upgrade_gate_latest.json",
            ],
            workflow="daily",
            config=cfg,
        )
        assert not res_daily["ok"]
        assert res_daily["violation_count"] == 3
        assert all(v["kind"] == "OUT_OF_WHITELIST" for v in res_daily["violations"])

        # historical_backtest must NOT stage universe.json or weekly_backtest_latest.json
        res_hist = wl.validate_paths(
            ["universe.json", "weekly_backtest_latest.json"],
            workflow="historical_backtest",
            config=cfg,
        )
        assert not res_hist["ok"]
        kinds = {v["path"]: v["kind"] for v in res_hist["violations"]}
        assert kinds["universe.json"] == "DENYLIST_HIT"
        assert kinds["weekly_backtest_latest.json"] == "OUT_OF_WHITELIST"

    def test_legitimate_paths_allowed_for_each_workflow(self):
        cfg = wl.load_whitelist(CONFIG_PATH)
        samples = {
            "daily": [
                "archive/l1_20261209.json",
                "l1_report.json",
                "l1_report_risk15.json",
                "paper_book_latest.json",
                "data/sentiment_mds/shadow/sentiment_20261209.json",
                "data/tech_score_latest.json",
                "data/desk_composite_latest.json",
                "data/vol_engine_latest.json",
                "data/shadow_perf/ledger.jsonl",
                "data/ablation/latest.json",
                "data/cotton/npd_reminders_latest.json",
                "data/options/expiry/CF.json",
                "data/options/backtests/credit_vertical_latest.json",
                "data/options/risk_reports/latest.json",
                "lab/research/lsp/cf_latest.json",
                "lab/research/ml/p4_light_latest.json",
                "lab/research/gamma/latest.json",
                "lab/research/ic/latest.json",
                "lab/research/oos/oos_vs_path_a_latest.json",
                "lab/research/portfolio/risk_latest.json",
                "lab/research/desk_daily_refresh_latest.json",
                ".cache/member/dce-20261209.json",
                ".cache/member/em-20261209.json",
                ".cache/member/shfe-20261209.txt",
                ".cache/member/czce-20261209.txt",
                ".cache/akshare/minute/CF2701_15_sina.json",
                ".cache/akshare/option_iv/2026-12-09.json",
                ".cache/warehouse/em-inventory-20261209.json",
                ".cache/warehouse/ex-day-20261209.json",
                ".cache/warehouse/latest.json",
                ".cache/history/CF0.json",
                ".cache/sina/2026-12-09/CF0.json",
            ],
            "gamma_wall_daily": [
                "data/gamma_wall/CF2701/2026-12-09.json",
                "data/gamma_wall/latest.json",
            ],
            "options_bidask_intraday": [
                "data/options/snapshots/CF/2026-12-09.json",
                "data/options/snapshots/CF/contracts/CF2701/2026-12-09.json",
                "data/options/upgrade_gate_latest.json",
            ],
            "weekly": [
                "weekly_backtest_latest.json",
                "equity_state.json",
                "archive/weekly_20261206.json",
                ".cache/member/dce-20261206.json",
                ".cache/member/shfe-20261206.txt",
            ],
            "historical_backtest": [
                "historical_backtest_latest.json",
                "historical_equity_curve.svg",
                "archive/backtest_20261209.json",
            ],
        }
        for wf, paths in samples.items():
            res = wl.validate_paths(paths, workflow=wf, config=cfg)
            assert res["ok"], f"{wf} rejected valid paths: {res['violations']}"
            assert res["allowed_count"] == len(paths)


class TestWhitelistCliWithTmpGitRepo:
    def test_cli_allows_valid_staged_files_exit_0(self, tmp_path: Path):
        repo = _init_tmp_repo(tmp_path)
        p = repo / "data" / "gamma_wall" / "CF2701" / "2026-12-09.json"
        p.parent.mkdir(parents=True)
        p.write_text('{"ok": true}\n', encoding="utf-8")
        _git(repo, "add", str(p.relative_to(repo)))

        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "ci_check_staged_paths.py"),
                "--workflow",
                "gamma_wall_daily",
                "--config",
                str(CONFIG_PATH),
                "--repo",
                str(repo),
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "PASS" in proc.stdout
        assert "staged=1 allowed=1 violations=0" in proc.stdout

    def test_cli_blocks_out_of_scope_and_denylist_exit_2(self, tmp_path: Path):
        repo = _init_tmp_repo(tmp_path)
        bad1 = repo / "universe.json"
        bad2 = repo / "data" / "virtual_portfolio" / "A01" / "account.json"
        bad3 = repo / "data" / "gamma_wall" / "CF2701" / "2026-12-09.json"
        bad2.parent.mkdir(parents=True)
        bad3.parent.mkdir(parents=True)
        bad1.write_text("{}\n", encoding="utf-8")
        bad2.write_text("{}\n", encoding="utf-8")
        bad3.write_text("{}\n", encoding="utf-8")
        _git(repo, "add", "universe.json", "data/virtual_portfolio/A01/account.json", "data/gamma_wall/CF2701/2026-12-09.json")

        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "ci_check_staged_paths.py"),
                "--workflow",
                "daily",
                "--config",
                str(CONFIG_PATH),
                "--repo",
                str(repo),
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 2
        assert "FAIL (exit 2)" in proc.stdout
        assert "[DENYLIST_HIT] universe.json" in proc.stdout
        assert "[DENYLIST_HIT] data/virtual_portfolio/A01/account.json" in proc.stdout
        assert "[OUT_OF_WHITELIST] data/gamma_wall/CF2701/2026-12-09.json" in proc.stdout

    def test_cli_unknown_workflow_fails_closed_exit_2(self, tmp_path: Path):
        repo = _init_tmp_repo(tmp_path)
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "ci_check_staged_paths.py"),
                "--workflow",
                "nonexistent_wf",
                "--config",
                str(CONFIG_PATH),
                "--repo",
                str(repo),
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 2
        assert "Unknown workflow" in proc.stderr


class TestWorkflowYamlStaticGovernance:
    def test_all_six_workflows_parse_valid_yaml(self):
        ymls = sorted(WORKFLOWS_DIR.glob("*.yml"))
        assert len(ymls) == 6
        for path in ymls:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
            assert isinstance(doc, dict), f"{path.name} did not parse to mapping"
            assert "jobs" in doc, f"{path.name} missing jobs"

    def test_historical_backtest_hardening_w1(self):
        raw = (WORKFLOWS_DIR / "historical_backtest.yml").read_text(encoding="utf-8")
        doc = yaml.safe_load(raw)
        on_block = doc.get("on") or doc.get(True)  # PyYAML 1.1 parses bare 'on' as True
        assert "schedule" not in on_block
        assert "workflow_dispatch" in on_block
        inputs = on_block["workflow_dispatch"]["inputs"]
        assert inputs["commit_results"]["type"] == "boolean"
        assert inputs["commit_results"]["default"] is False
        assert "universe.json" not in raw
        assert 'Path("weekly_backtest_latest.json").write_text' not in raw
        assert "continue-on-error" not in raw
        assert "ci_check_staged_paths.py --workflow historical_backtest" in raw

    def test_all_five_write_workflows_enforce_whitelist_and_never_touch_vp(self):
        write_wfs = {
            "daily.yml": "daily",
            "gamma_wall_daily.yml": "gamma_wall_daily",
            "options_bidask_intraday.yml": "options_bidask_intraday",
            "weekly.yml": "weekly",
            "historical_backtest.yml": "historical_backtest",
        }
        for fname, wf_key in write_wfs.items():
            raw = (WORKFLOWS_DIR / fname).read_text(encoding="utf-8")
            assert f"ci_check_staged_paths.py --workflow {wf_key}" in raw
            assert "virtual_portfolio" not in raw
        daily_raw = (WORKFLOWS_DIR / "daily.yml").read_text(encoding="utf-8")
        assert "git add data/gamma_wall/" not in daily_raw
        assert "git add data/options/ " not in daily_raw
        assert "git add data/options/expiry/" in daily_raw
