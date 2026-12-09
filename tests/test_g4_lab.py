# -*- coding: utf-8 -*-
"""T9-G4: 策略实验室 workspace (display-only).

套利观察 (FREEZE), LSP 扫荡研究 (HIDE -> reachable inside lab), P4 轻量ML (FREEZE)
live under one top-level entry. Research lines are not daily top-level pages.
"""
from __future__ import annotations

from pathlib import Path

from desk.nav import DESK_NAV, DESK_PAGES, DESK_TOP, LEAF_BADGES, WORKSPACE_NOTES, resolve_page

ROOT = Path(__file__).resolve().parents[1]
G4_LEAVES = ("套利观察", "LSP 扫荡研究", "P4 轻量ML")


def test_lab_workspace_holds_research_lines():
    assert dict(DESK_NAV)["策略实验室"] == G4_LEAVES


def test_research_lines_not_top_level():
    for leaf in G4_LEAVES:
        assert leaf not in DESK_TOP


def test_lsp_remains_reachable_via_legacy_and_lab():
    assert resolve_page("LSP 扫荡研究") == ("策略实验室", "LSP 扫荡研究")
    assert resolve_page("策略实验室") == ("策略实验室", "套利观察")


def test_lab_note_marks_retired_and_hidden_entry():
    note = WORKSPACE_NOTES["策略实验室"]
    assert "RETIRED" in note
    assert "截面反转" in note
    assert "LSP" in note


def test_freeze_badges_on_frozen_lines():
    assert "已冻结" in LEAF_BADGES["套利观察"]
    assert "已冻结" in LEAF_BADGES["P4 轻量ML"]


def test_lab_pages_keep_render_branches():
    app = (ROOT / "desk" / "app.py").read_text(encoding="utf-8")
    for leaf in G4_LEAVES:
        assert f'page == "{leaf}"' in app
    assert all(leaf in DESK_PAGES for leaf in G4_LEAVES)
