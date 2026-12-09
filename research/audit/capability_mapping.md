# CTA Path-A 现有能力 — 新增需求 — 重复建设风险 — 风险边界矩阵

> 对应规格 4.1、4.3 及 P0 第 6 项交付（复用映射表）。
> 核对基线：`origin/main` `7e50b77432278d70af5004cbad1bd22bd1503519`（2026-12-09）。

| 维度 | CTA 现有能力（已核对代码位置） | 新增需求（P0 / P1） | 重复建设风险 | 风险边界 |
|---|---|---|---|---|
| **数据与信号质量门禁** | `research_quality.py`（`validate_signals`, `validate_backtest_meta`）；`research/data_quality/`（`masks.py` 区分 `data_valid_mask` vs `tradability_mask`、`calendar.py`、`dual_source_diff.py`、`validate.py`） | P0：本地化 Checklist 映射到既有门禁；缺失字段/证据时返回 `INCOMPLETE` | 高：若另写校验框架会与 `research.data_quality` 分叉 | 仅组合调用既有模块，不另建平行门禁；质量门禁失败必须 fail-closed |
| **实验台账与治理** | `research_experiment.py`（append-only `data/experiments/ledger.jsonl`）；`research/governance/`（`experiment_registry.py`, `strategy_gate.py`, `scorecard_gate.py`）；`historical_backtest.py:523` `n_trials_census()` | P0：Strategy Spec 模板、5.3 输入契约与 5.4 分项输出契约、只读 Research Auditor 原型；P1：强结构化登记 `n_trials`/样本区间/数据快照 hash | 高：已有实验台账与晋级门禁，不可另建第二套台账或晋级开关 | Auditor 只读消费产物并写入隔离目录 `data/research_audit/`；`auto_promote=false` 保持不变，禁止输出单一总分 |
| **回测引擎与成交时点** | `historical_backtest.py` + `book_core.py`（日频外循环 + `next_open` 成交 + 15m 静态止损/止盈首次触及 + 合约换月）；`weekly_backtest.py` 复用同引擎 | P0：9.1 日线时点单测 + 9.4 日内 T1–T6 合成单测（主引擎已知缺口以 `xfail(strict=True)` 显式标注）；P1：评估日内止损试点所需逐 bar 路径、品种时段表与平仓涨跌停缺口 | 高：禁止移植外部 `qtlib.py`，禁止另建第二套正式回测引擎或独立日内风险引擎 | 不修改正式 Path-A 回测引擎与 `configs/formal_rule_lock.json` 锁定口径 |
| **成本模型** | `research_cost.json` + `research/execution/cost_model.py`（Base/Stress/Extreme）；`path_a_filters.py:39` `fill_cost()`；`universe.json` 品种费率；`virtual_portfolio/instruments.py` 预留 `commission_close_today`（当前全 `null`） | P0：审计器强制核验 Stress 成本对照；P1：日内试点需补齐平今费率与开/收盘时段滑点加倍口径 | 中：不得另建成本配置覆盖 `research_cost.json` | 正式 KPI 维持 Base；`execution_rules.json` / `universe.json` 只读 |
| **统计检验与 OOS** | `lab/validation/`（`walk_forward.py`, `dsr.py`, `pbo.py`, `psr.py`, `effective_trials.py`, `purge.py`, `report.py`, `trial_matrix.py`） | P0：核验样本区间预注册与 OOS 消耗状态；P1：补齐期货滚动切分/参数冻结、参数稳定性与多重检验审计对接 | 高：`lab/validation/` 已含 PSR/DSR/PBO 核心实现，应直接复用 | 统计检验 PASS 仅表示研究质量达标，不代表盈利或可实盘 |
| **仓位、结构与组合风险（4.3 日内止损）** | `signal_core.py:55` `sizing()`（按止损距反推手数）；`position_rules.py`（组合上限与风险预算）；`portfolio/`（MRC/VaR/CVaR/压力表）；`lab/lsp/levels.py`（因果确认滞后 `confirmed_index` 分形高低点） | P0：schema 预留交易级 `initial_risk_R` / `mfe_R` / `mae_R`；P1：复用 `sizing()`（研究层扩展计入滑点+单手费与过远止损规则）、复用 `lab/lsp/levels.py`，Auditor 输出 Stop Quality 分项指标 | 高：不得另建仓位账本或独立运行的日内风险引擎 | 止损/熔断仅作研究规则，禁止写入 `execution_rules.json`、`paper_book` 或直接改实盘止损 |
| **复盘与展示** | `research/shadow_perf/attribution.py`（只读归因）；`desk/validation_panel.py`（只读展示验证与成绩卡） | P1：Post-trade Review 复用/扩展归因；P2：Desk 轻量只读审计摘要 + CI 只读审计任务 | 中：P2 应集成入既有 Desk 面板，不重写展示层 | Desk 与 CI 审计只读；研究失败不得覆盖上次通过正式产物 |
| **执行规则与安全开关** | `execution_rules.json`（SSOT）+ `research/execution/rule_lock.py`；`virtual_portfolio/permissions.py`（`AUTO_OPEN=false`, `AUTO_CLOSE=false`, `SIGNAL_INGEST_ALLOWED=false`） | P0：只读引用 `execution_rules_hash` + 9.3 隔离与权限单测（SHA-256 守门） | 无（100% 复用） | 严禁任何研究/审计模块修改正式规则、参数、模拟账本或接入下单接口 |
