# -*- coding: utf-8 -*-
"""T9-G1: decision-centre navigation convergence (display-only).

- 日信号 is no longer a top-level page; it is a sub-view of 最终信号.
- Legacy route name 日信号 still resolves (compatibility alias).
- 决策 no longer embeds lab_panel (L0 截面反转 result shown as a hard-coded gate).
"""
from __future__ import annotations

from pathlib import Path

from desk.nav import DESK_PAGES, FINAL_SIGNAL_VIEWS, resolve_page

ROOT = Path(__file__).resolve().parents[1]


def test_top_level_pages_do_not_list_daily_signal_separately():
    assert "日信号" not in DESK_PAGES
    assert "最终信号" in DESK_PAGES
    assert "决策" in DESK_PAGES


def test_final_signal_views_contain_both_subviews():
    assert FINAL_SIGNAL_VIEWS == ("最终信号", "日信号")


def test_legacy_daily_signal_route_resolves_to_final_signal_subview():
    assert resolve_page("日信号") == ("最终信号", "日信号")


def test_final_signal_resolves_to_default_subview():
    assert resolve_page("最终信号") == ("最终信号", "最终信号")


def test_other_pages_pass_through_unchanged():
    assert resolve_page("决策") == ("决策", None)
    assert resolve_page("技术分析") == ("技术分析", None)


def test_decision_tab_no_longer_embeds_lab_gate_panel():
    text = (ROOT / "desk" / "decision.py").read_text(encoding="utf-8")
    assert "render_lab_gate_panel(" not in text
