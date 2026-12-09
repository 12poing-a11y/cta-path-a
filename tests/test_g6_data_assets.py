# -*- coding: utf-8 -*-
"""T9-G6: 数据与研究资产 (read-only). Nav leaf + read-only summary helpers."""
from __future__ import annotations

import json
import re
from pathlib import Path

from desk.data_assets_panel import collect_asset_rows, read_rule_lock_status
from desk.nav import DESK_NAV, DESK_TOP, LEAF_BADGES, resolve_page

ROOT = Path(__file__).resolve().parents[1]


def test_data_workspace_is_top_level_with_asset_leaf():
    assert "数据与研究资产" in DESK_TOP
    assert dict(DESK_NAV)["数据与研究资产"] == ("数据资产",)


def test_legacy_leaf_name_resolves():
    assert resolve_page("数据资产") == ("数据与研究资产", "数据资产")


def test_asset_rows_report_missing_and_present(tmp_path: Path):
    (tmp_path / ".cache" / "history").mkdir(parents=True)
    (tmp_path / ".cache" / "history" / "RB0.json").write_text("[]", encoding="utf-8")
    rows = {r["资产"]: r for r in collect_asset_rows(tmp_path)}
    assert rows["历史 K 线缓存"]["状态"] == "存在"
    assert rows["历史 K 线缓存"]["条目数"] == 1
    assert rows["期权快照"]["状态"] == "缺失"


def test_rule_lock_pending_flag_read(tmp_path: Path):
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "formal_rule_lock.json").write_text(
        json.dumps(
            {
                "note": "change only with 磊 sign-off; re-signature PENDING 磊 approval",
                "execution_rules_sha256_lf": "0ff80d5f6cd673a2d84b76e5e7bd78d978df7992",
                "signed_off": "R7b 2026-11-25 磊",
            }
        ),
        encoding="utf-8",
    )
    status = read_rule_lock_status(tmp_path)
    assert status["可读"] is True
    assert status["重签状态"].startswith("待签署")
    assert status["签署"].startswith("R7b")


def test_rule_lock_missing_is_flagged(tmp_path: Path):
    status = read_rule_lock_status(tmp_path)
    assert status["可读"] is False


def test_asset_panel_is_read_only():
    text = (ROOT / "desk" / "data_assets_panel.py").read_text(encoding="utf-8")
    for token in (".write_text(", ".write_bytes(", "unlink(", "mkdir(", "to_csv(", "st.button("):
        assert token not in text, token


def test_app_routes_data_assets_page():
    app = (ROOT / "desk" / "app.py").read_text(encoding="utf-8")
    assert 'page == "数据资产"' in app
    assert re.search(r"render_data_assets\(ROOT\)", app)


def test_data_assets_badge_states_read_only():
    assert "只读" in LEAF_BADGES["数据资产"]
