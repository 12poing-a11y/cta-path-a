# -*- coding: utf-8 -*-
"""T9-G2: 市场研究 workspace (display-only).

技术分析、图表、席位板块、状态评分、情绪 move under one top-level entry
(sub-views). Legacy page names keep resolving; every leaf page keeps its
render branch in desk/app.py (no orphaned pages).
"""
from __future__ import annotations

import re
from pathlib import Path

from desk.nav import DESK_NAV, DESK_PAGES, DESK_TOP, LEAF_BADGES, leaves_for, resolve_page

ROOT = Path(__file__).resolve().parents[1]
G2_LEAVES = ("技术分析", "图表", "席位板块", "状态评分", "情绪")


def test_market_research_workspace_holds_g2_leaves():
    assert dict(DESK_NAV)["市场研究"] == G2_LEAVES


def test_g2_leaves_are_not_top_level_entries():
    for leaf in G2_LEAVES:
        assert leaf not in DESK_TOP


def test_legacy_names_resolve_into_market_research():
    assert resolve_page("技术分析") == ("市场研究", "技术分析")
    assert resolve_page("席位板块") == ("市场研究", "席位板块")
    assert resolve_page("情绪") == ("市场研究", "情绪")


def test_workspace_name_resolves_to_first_subview():
    assert resolve_page("市场研究") == ("市场研究", "技术分析")


def test_flat_leaf_list_matches_nav_structure():
    flat = tuple(leaf for _, leaves in DESK_NAV for leaf in leaves)
    assert DESK_PAGES == flat


def test_single_page_entries_have_no_subviews_to_render():
    assert leaves_for("决策") == ("决策",)


def test_tech_and_chart_badges_record_t2_readjudication():
    assert "02a061a" in LEAF_BADGES["技术分析"]
    assert "02a061a" in LEAF_BADGES["图表"]


def test_every_leaf_page_has_a_render_branch_in_app():
    app = (ROOT / "desk" / "app.py").read_text(encoding="utf-8")
    for leaf in DESK_PAGES:
        assert f'page == "{leaf}"' in app, f"orphan leaf page: {leaf}"


def test_top_radio_uses_workspace_list_and_sub_radio_drives_page():
    app = (ROOT / "desk" / "app.py").read_text(encoding="utf-8")
    assert re.search(r'top_page = st\.radio\(\s*"页面",\s*list\(DESK_TOP\)', app)
    assert re.search(r'page = st\.radio\(\s*f"\{top_page\}视图"', app)
