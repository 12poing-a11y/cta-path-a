# -*- coding: utf-8 -*-
"""Localized CN Commodity Futures Backtest Audit Checklist (Spec 6.1 - 6.6).

Maps each checklist item to existing CTA Path-A gates/modules without forking
a second quality framework.
"""
from __future__ import annotations

from typing import Any

LOCALIZED_CHECKLIST: tuple[dict[str, Any], ...] = (
    # 6.1 Strategy Spec
    {
        "id": "spec_6_1_completeness",
        "section": "6.1",
        "title": "策略规格完整性与可证伪假设",
        "cta_module": "research.audit.schemas.validate_strategy_spec",
        "severity": "INCOMPLETE",
        "intraday_only": False,
    },
    # 6.2 Data Quality
    {
        "id": "data_6_2_signal_and_calendar",
        "section": "6.2",
        "title": "行情日期、ATR、合约乘数、tick 与字段完整性",
        "cta_module": "research_quality.validate_signals / validate_backtest_meta",
        "severity": "REJECT",
        "intraday_only": False,
    },
    {
        "id": "data_6_2_price_basis",
        "section": "6.2",
        "title": "连续合约与具体合约价格基准不混用",
        "cta_module": "research.data_quality.masks.classify_bar",
        "severity": "REJECT",
        "intraday_only": False,
    },
    {
        "id": "data_6_2_snapshot_hash",
        "section": "6.2",
        "title": "数据快照不可变 hash / 版本引用",
        "cta_module": "historical_backtest.write_input_snapshot / pack_sha256",
        "severity": "INCOMPLETE",
        "intraday_only": False,
    },
    # 6.3 Execution & Costs
    {
        "id": "exec_6_3_fill_timing",
        "section": "6.3",
        "title": "成交时点一致性（T收盘信号 -> T+1开盘成交，不赚隔夜未成交收益）",
        "cta_module": "book_core.PositionEngine + tests/test_timing_fill_minimal.py",
        "severity": "REJECT",
        "intraday_only": False,
    },
    {
        "id": "exec_6_3_cost_scenarios",
        "section": "6.3",
        "title": "手续费与滑点情景（至少含 Base + Stress）",
        "cta_module": "research.execution.cost_model + research.governance.scorecard_gate.has_stress_contrast",
        "severity": "CONDITIONAL",
        "intraday_only": False,
    },
    {
        "id": "exec_6_3_rule_ssot",
        "section": "6.3",
        "title": "execution_rules.json 只读引用与规则锁对齐",
        "cta_module": "research.execution.rule_lock.normalized_sha256",
        "severity": "REJECT",
        "intraday_only": False,
    },
    # 6.4 Statistics & Overfitting
    {
        "id": "stat_6_4_n_trials",
        "section": "6.4",
        "title": "参数试验次数 n_trials 登记与多重检验披露",
        "cta_module": "research_experiment + historical_backtest.n_trials_census + lab.validation.dsr",
        "severity": "CONDITIONAL",
        "intraday_only": False,
    },
    {
        "id": "stat_6_4_holdout_oos",
        "section": "6.4",
        "title": "训练/验证/OOS 样本区间预注册与 OOS 消耗追踪",
        "cta_module": "research.audit.schemas.validate_audit_input",
        "severity": "CONDITIONAL",
        "intraday_only": False,
    },
    # 6.5 Risk & Trade-level R
    {
        "id": "risk_6_5_trade_r_schema",
        "section": "6.5",
        "title": "交易级风险归一化字段（initial_risk_R, mfe_R, mae_R）预留校验",
        "cta_module": "research.audit.schemas.validate_trade_r_fields",
        "severity": "CONDITIONAL",
        "intraday_only": False,
    },
    # 6.6 Intraday Specifics
    {
        "id": "intraday_6_6_engine_and_rules",
        "section": "6.6",
        "title": "日内专项：结构确认滞后、K线内路径、跳空止损、涨跌停封板、ATR口径、品种时段表、平今费率、逐bar熔断",
        "cta_module": "lab.lsp.levels + tests/test_timing_fill_minimal.py (T1-T6)",
        "severity": "INCOMPLETE",
        "intraday_only": True,
    },
)


def get_checklist_items(*, include_intraday: bool = True) -> list[dict[str, Any]]:
    return [
        dict(item)
        for item in LOCALIZED_CHECKLIST
        if include_intraday or not item.get("intraday_only")
    ]
