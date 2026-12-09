# -*- coding: utf-8 -*-
"""Desk top-level navigation (T9 Phase 1 display convergence, IRP ROADMAP G1–G6).

Display-only. Pure data + helpers so routing can be unit-tested without Streamlit.

Each top-level entry is either a single page or a workspace with sub-views.
The app renders the top-level radio first; a workspace shows a second radio
whose value becomes ``page`` for the existing ``if page == ...`` blocks.
"""
from __future__ import annotations

# (top-level label, sub-views in radio order). Single page = one sub-view.
DESK_NAV: tuple[tuple[str, tuple[str, ...]], ...] = (
    # G1 决策中心：日信号并入最终信号（子视图）；决策保持独立。
    ("最终信号", ("最终信号", "日信号")),
    ("决策", ("决策",)),
    # G2 市场研究：技术分析、图表、席位板块、状态评分；情绪降级为辅助子视图。
    ("市场研究", ("技术分析", "图表", "席位板块", "状态评分", "情绪")),
    # G3 期权与风险定价：期权机会 + Gamma 结构合并为一个工作区。
    ("期权与风险定价", ("期权机会", "Gamma 结构")),
    # G4 策略实验室：研究线收入一处，不占日常主导航。
    ("策略实验室", ("套利观察", "LSP 扫荡研究", "P4 轻量ML")),
    # G5 组合与绩效审计：概览对比 / 虚拟组合（隔离）/ 影子归因 / E1 影子，同一工作区内分视图。
    ("组合与绩效审计", ("概览对比", "虚拟组合", "影子归因·品类胜率", "E1·情绪影子·不计分", "E1·NPD影子·不计分")),
    # G6 数据与研究资产：只读新鲜度 / 资产 / 规则锁摘要。
    ("数据与研究资产", ("数据资产",)),
)

# Top-level radio options (what the user clicks first).
DESK_TOP: tuple[str, ...] = tuple(label for label, _ in DESK_NAV)

# Every leaf page, flattened in display order (literal: static checks parse it via ast).
DESK_PAGES = (
    "最终信号",
    "日信号",
    "决策",
    "技术分析",
    "图表",
    "席位板块",
    "状态评分",
    "情绪",
    "期权机会",
    "Gamma 结构",
    "套利观察",
    "LSP 扫荡研究",
    "P4 轻量ML",
    "概览对比",
    "虚拟组合",
    "影子归因·品类胜率",
    "E1·情绪影子·不计分",
    "E1·NPD影子·不计分",
    "数据资产",
)

_TOP_TO_LEAVES: dict[str, tuple[str, ...]] = dict(DESK_NAV)
_LEAF_TO_TOP: dict[str, str] = {
    leaf: top for top, leaves in DESK_NAV for leaf in leaves
}

# Workspace-level notes shown under the workspace radio (display only).
WORKSPACE_NOTES: dict[str, str] = {
    "策略实验室": (
        "研究线统一收在此处，均不作为日常决策依据。"
        "截面反转与止损试点：RETIRED（IRP 审计结论）。"
        "LSP 扫荡研究为原隐藏入口，保留访问路径。"
    ),
    "市场研究": "情绪为辅助视图；技术分析与图表已于 T2 修复 open 字段。",
    "组合与绩效审计": "概览对比与虚拟组合分视图展示；虚拟组合为隔离账本（RESEARCH_ONLY），不计入正式结果。",
}

# Status / freshness badges shown under the active page (display only).
LEAF_BADGES: dict[str, str] = {
    "技术分析": "T2 已修复 local_bars 的 open 字段（02a061a）；G2 复核：保留在市场研究，数据口径以本地 bars 为准。",
    "图表": "T2 已修复 local_bars 的 open 字段（02a061a）；G2 复核：保留在市场研究。",
    "情绪": "辅助视图（原主导航隐藏项，G2 降级为市场研究的辅助子视图）。",
    "期权机会": "credit_vertical 处于 FREEZE（Bid/Ask 天数为 0），仅供参考。",
    "套利观察": "已冻结·仅供参考。",
    "P4 轻量ML": "已冻结·仅供参考。",
    "LSP 扫荡研究": "研究入口（原隐藏项）；不作为日常决策依据。",
    "虚拟组合": "隔离展示·RESEARCH_ONLY（不计入正式结果）。",
    "E1·情绪影子·不计分": "影子·不计分。",
    "E1·NPD影子·不计分": "影子·不计分。",
    "数据资产": "只读页面：仅展示文件元信息与规则锁摘要，不写入、不刷新。",
}


def resolve_page(name: str) -> tuple[str, str | None]:
    """Map a page name (top-level, leaf, or legacy) to (top-level, sub-view).

    Legacy route names keep working, e.g. ``日信号`` -> ``("最终信号", "日信号")``.
    Unknown names pass through as ``(name, None)``.
    """
    if name in _TOP_TO_LEAVES:
        return (name, _TOP_TO_LEAVES[name][0])
    if name in _LEAF_TO_TOP:
        return (_LEAF_TO_TOP[name], name)
    return (name, None)


def leaves_for(top: str) -> tuple[str, ...]:
    """Sub-views for a top-level entry (single-page entries return one item)."""
    return _TOP_TO_LEAVES.get(top, (top,))
