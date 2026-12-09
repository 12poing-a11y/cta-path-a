# -*- coding: utf-8 -*-
"""T9-G5: 组合与绩效审计 workspace (display-only).

概览对比, 虚拟组合 (isolated, RESEARCH_ONLY), 影子归因·品类胜率, and the two E1
shadow pages share one top-level entry as sub-views. Each keeps its render branch.
"""
from __future__ import annotations

from pathlib import Path

from desk.nav import DESK_NAV, DESK_TOP, LEAF_BADGES, WORKSPACE_NOTES, resolve_page

ROOT = Path(__file__).resolve().parents[1]
G5_LEAVES = (
    "概览对比",
    "虚拟组合",
    "影子归因·品类胜率",
    "E1·情绪影子·不计分",
    "E1·NPD影子·不计分",
)


def test_audit_workspace_holds_g5_leaves():
    assert dict(DESK_NAV)["组合与绩效审计"] == G5_LEAVES


def test_g5_leaves_not_top_level():
    for leaf in G5_LEAVES:
        assert leaf not in DESK_TOP


def test_legacy_names_resolve_into_audit_workspace():
    assert resolve_page("概览对比") == ("组合与绩效审计", "概览对比")
    assert resolve_page("虚拟组合") == ("组合与绩效审计", "虚拟组合")
    assert resolve_page("E1·NPD影子·不计分") == ("组合与绩效审计", "E1·NPD影子·不计分")


def test_virtual_portfolio_marked_isolated_research_only():
    assert "RESEARCH_ONLY" in LEAF_BADGES["虚拟组合"]
    assert "隔离" in LEAF_BADGES["虚拟组合"]


def test_shadow_pages_marked_not_scored():
    assert "不计分" in LEAF_BADGES["E1·情绪影子·不计分"]
    assert "不计分" in LEAF_BADGES["E1·NPD影子·不计分"]


def test_audit_workspace_note_present():
    assert "RESEARCH_ONLY" in WORKSPACE_NOTES["组合与绩效审计"]


def test_g5_pages_keep_render_branches():
    app = (ROOT / "desk" / "app.py").read_text(encoding="utf-8")
    for leaf in G5_LEAVES:
        assert f'page == "{leaf}"' in app, f"orphan: {leaf}"
