# -*- coding: utf-8 -*-
"""Structured read-only audit findings & suspected defects (Step 3a).

Records verified engine behavior and suspected defects with file/line evidence
and impact assessment ONLY. Does NOT modify or patch formal engine code.
"""
from __future__ import annotations

from typing import Any

BASELINE_COMMIT = "7e50b77432278d70af5004cbad1bd22bd1503519"

T3_GAP_THROUGH_STOP_FINDING: dict[str, Any] = {
    "id": "FINDING-T3-GAP-STOP-FILL",
    "baseline_commit": BASELINE_COMMIT,
    "question": "主引擎在跳空穿越止损时（隔夜/开盘价已越过止损价），平仓按开盘价还是止损价成交？",
    "fills_at_open_price": True,
    "underestimates_gap_tail_loss_via_stop_price": False,
    "paths": {
        "minute_15m_path": {
            "fill_rule": "按该根 15m K 线开盘价 o 成交（若该 bar 缺 open 字段则回退 close）",
            "evidence": [
                "book_core.py:348-387",
                "wyckoff_pullback.py:524-555 (apply_stop_target_intraday)",
                "wyckoff_pullback.py:442-468 (apply_stop_target: 多单 o<=stop 返回 ('stop', o); 空单 o>=stop 返回 ('stop', o))",
            ],
        },
        "daily_ohlc_fallback_path": {
            "fill_rule": (
                "无分钟线/分钟校验被拒/fill_basis=='contract'(book_core.py:349 跳过分钟)/"
                "换月期间持旧合约(held_mbar is not None, book_core.py:270-287,350 跳过新主力分钟) "
                "全部回退调用 apply_stop_target(..., mbar)，开盘穿越止损均按日线开盘价 mbar['open'] 成交。"
                "唯一非止损特例：fill_basis=='contract' 且缺当日合约日线且主连已换月时，"
                "manage_bar_fixed (historical_backtest.py:271-281) 返回 force_reason='roll_unpriced'，"
                "按旧合约 last_close 强平 (book_core.py:342-344)。"
            ),
            "evidence": [
                "book_core.py:270-287, 348-385",
                "historical_backtest.py:219-290 (manage_bar_fixed)",
                "wyckoff_pullback.py:442-468 (apply_stop_target)",
            ],
        },
        "roll_day_open_path": {
            "fill_rule": (
                "计划换月日先取旧合约当日真实开盘价 o_open，经 roll_open_gaps_through_stop(p, o_open) "
                "判定穿越止损后放弃换月，直接以旧合约开盘价 o_open 止损平仓 (pre_exit=('stop', o_open))。"
                "若旧/新合约缺真实日线，走 unpriced_cont 回退连续主连，由 apply_stop_target 按连续主连开盘价判定。"
            ),
            "evidence": [
                "book_core.py:224-250, 339-341",
                "historical_backtest.py:293-298 (roll_open_gaps_through_stop)",
            ],
        },
    },
    "remaining_gap": (
        "成交价口径正确（按开盘价成交，不构成按止损价成交的尾部亏损低估）；"
        "但 book_core.py:486-509 平仓明细未单独输出 excess_stop_loss（超出计划止损点数/金额）字段，"
        "需在研究统计层单独核算。"
    ),
}

SUSPECTED_DEFECTS: tuple[dict[str, Any], ...] = (
    {
        "id": "DEFECT-01-ENTRY-LIMIT-MISSING-CONTEXT",
        "severity": "MEDIUM",
        "title": "entry_fill_allowed 调用 classify_bar 时未传 prev_close 与 limit_pct",
        "baseline_commit": BASELINE_COMMIT,
        "evidence_locations": [
            "historical_backtest.py:401-430 (entry_fill_allowed 未向 classify_bar 传 prev_close/limit_pct)",
            "research/data_quality/masks.py:93-121 (_limit_locked 启发式一字板判定依赖 prev_close 与 limit_pct)",
        ],
        "impact": (
            "对新浪/腾讯/iFinD 等未显式携带 limit_locked/limit_status 字段的历史日线，"
            "一字涨跌停封板启发式判定永远返回 (False, None)，导致开仓侧无法拦截一字板不可成交日，"
            "可能引入乐观入场偏差。"
        ),
        "fixed_in_p1": False,
        "handling": "仅记录于审计发现与报告，不在 P1 修改正式引擎代码。",
    },
    {
        "id": "DEFECT-02-EXIT-NO-LIMIT-LOCK",
        "severity": "HIGH",
        "title": "平仓/止损侧无涨跌停封板不可成交及顺延约束",
        "baseline_commit": BASELINE_COMMIT,
        "evidence_locations": [
            "book_core.py:374-386 (持仓止损/止盈触发直接成交，未调用 tradability_mask/_limit_locked)",
            "wyckoff_pullback.py:442-468, 524-555 (apply_stop_target / apply_stop_target_intraday 无封板检查)",
            "tests/test_timing_fill_minimal.py::test_t4_limit_down_locked_stop_deferral_gap (strict xfail 证据)",
        ],
        "impact": (
            "极端行情下连续一字跌停/涨停封板时，回测假设可在封板当日顺利止损平仓，"
            "会低估连续封板造成的尾部亏损、最大回撤并遗漏受阻延迟时长统计。"
        ),
        "fixed_in_p1": False,
        "handling": "仅记录于审计发现与报告，不在 P1 修改正式引擎代码。",
    },
)


KNOWN_LIMITATIONS: tuple[dict[str, Any], ...] = (
    {
        "id": "LIMIT-01-EXPERIMENT-LEDGER-LOG-DIR-MUTATION",
        "module": "research/audit/experiment_ledger.py",
        "description": (
            "由于不修改 research_experiment.py，register_structured_experiment 在指定非默认 root 时"
            "通过临时改写模块全局变量 research_experiment.LOG_DIR 实现重定向。"
            "该模式不具备无锁并发安全性；现已加进程内 threading.RLock 串行化并校验重定向目标，"
            "仍要求同一进程内不可绕过包装器并发读写 research_experiment.LOG_DIR。"
        ),
        "mitigation": "进程内 _LOG_DIR_LOCK (threading.RLock) + 重定向路径断言；跨进程各自独立地址空间不受影响。",
    },
)


def get_audit_findings() -> dict[str, Any]:
    return {
        "schema": "cta-audit-findings-v1",
        "baseline_commit": BASELINE_COMMIT,
        "t3_gap_through_stop": dict(T3_GAP_THROUGH_STOP_FINDING),
        "suspected_defects": [dict(d) for d in SUSPECTED_DEFECTS],
        "known_limitations": [dict(x) for x in KNOWN_LIMITATIONS],
    }
