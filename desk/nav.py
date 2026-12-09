# -*- coding: utf-8 -*-
"""Desk top-level navigation (T9-G1: decision-centre convergence).

Display-only. Pure helpers so routing can be unit-tested without Streamlit.
"""
from __future__ import annotations

# Top-level radio pages. 日信号 is folded into 最终信号 as a sub-view.
DESK_PAGES: tuple[str, ...] = (
    "最终信号",
    "决策",
    "席位板块",
    "技术分析",
    "图表",
    "概览对比",
    "状态评分",
    "情绪",
    "期权机会",
    "虚拟组合",
    "Gamma 结构",
    "套利观察",
    "LSP 扫荡研究",
    "P4 轻量ML",
    "影子归因·品类胜率",
    "E1·情绪影子·不计分",
    "E1·NPD影子·不计分",
)

# Sub-views inside the 最终信号 page (order = radio order).
FINAL_SIGNAL_VIEWS: tuple[str, ...] = ("最终信号", "日信号")

# Legacy top-level route -> (top-level page, sub-view).
_LEGACY_ALIASES: dict[str, tuple[str, str]] = {
    "日信号": ("最终信号", "日信号"),
}


def resolve_page(name: str) -> tuple[str, str | None]:
    """Map a page name (possibly legacy) to (top-level page, sub-view or None)."""
    if name in _LEGACY_ALIASES:
        return _LEGACY_ALIASES[name]
    if name == "最终信号":
        return ("最终信号", "最终信号")
    return (name, None)
