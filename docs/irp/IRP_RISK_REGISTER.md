# IRP Phase 0 风险登记册（`IRP_RISK_REGISTER.md`）

- **审计基线**：`origin/main` = `7e50b77`；工作分支 `feat/irp-phase0`（基于 `2adc84f`）
- **审计日期**：2026-12-09
- **覆盖范围**：全面核实 V1.1 §2.5 预置的 **10 项风险**，并新增本轮只读审计实测发现的 **5 项风险**（共 15 项），按**综合影响程度从高到低排序**。

---

## 1. 风险总表（按影响排序，含 V1.1 预置 10 项 + 新发现 5 项）

| 排名 | 编号 | 来源 | 严重度 | 风险标题 | 核实代码/数据证据 | 影响面 | 修复成本 | 建议处置 |
|---:|---|---|---|---|---|---|---|---|
| 1 | **RISK-OPEN** | V1.1 预置 | **P0 严重** | `desk/local_bars.py` 丢弃 `open` 字段导致下游静默退化 | `desk/local_bars.py:52-59` `_read_bars()` 只输出 `date/close/high/low/volume/open_interest`；而 `.cache/history/{CODE}0.json` 20 品种工作日 `open` 100% 完整（0 缺失） | 直接扭曲 4 条关键链路：① `research/arbitrage_backtest.py` (`next_open_else_close` 100% 退化为 T+1 收盘)；② `lab/scripts/ingest_bars_from_path_a.py` → 整条 Lab 因子链无 `open`；③ `desk/tech_score.py:26`（`open==close` 实体恒为 0）；④ `desk/chart_board.py:83-86`（`open=prev_close` 抹平跳空）。共扇出 17 直接/26 传递调用方 | **低**（1–2 小时，改 `_read_bars` 保留 `open` + 给 `arbitrage_backtest` 加缺失报错 + 回归测试） | **第一优先修复项**（Phase 0 批准后单开修复分支，改正式代码需批准） |
| 2 | **RISK-CI-WRITE** | V1.1 预置 | **P0 严重** | 5 个 GitHub workflow 具 `contents: write` 且直接 `git push main` | `.github/workflows/{daily,gamma_wall_daily,options_bidask_intraday,weekly,historical_backtest}.yml` 均配置 `permissions: contents: write` 并直接 push `main`；`daily.yml` 单次 `git add` 覆盖 15+ 目录与 `-f .cache/` | 易与本地未提交工作区冲突、放大仓库体积（`.cache/` 已 764 MB）、存在误提交未审计产物风险 | **中**（拆数据分支或收敛写入白名单 + 保护分支规则） | Phase 0 后评审收敛策略（改 workflow 需批准） |
| 3 | **RISK-HIST-WF-UNIVERSE** | **本轮新发现** | **P0 严重** | `historical_backtest.yml` 仍含定时调度且 `git add` 包含 `universe.json` | `.github/workflows/historical_backtest.yml:5-10, git add ... universe.json`；而 `docs/OFFICIAL_DATA_PIPELINE_DESIGN.md` 声称其“继续暂停”（GitHub UI 是否手动禁用**未确认**） | 周日定时任务若运行，不仅自动覆盖正式回测产物，还将配置 SSOT `universe.json` 直接提交并推送 `main` | **低**（将 `universe.json` 移出 `git add` 并确认禁用/改为 PR） | 立即核实 GitHub UI 状态并经批准后移除 `universe.json` 写入 |
| 4 | **RISK-EXEC-BYPASS-STALE** | **本轮新发现** | **P1 高** | `execution_rules.json` 仍启用已否定/已关闭研究线的软旁路 | `execution_rules.json:30-46` 中 `vol_bypass.enabled=true`（已验证使收益 `+5.23% → -2.69%`）与 `lab_edge_bypass.enabled=true`（指向已关闭的 L0 Lab 截面反转）；`desk/app.py:137-151` 与 `final_signal`/`decision` 持续展示其观望提示 | 虽然 `action="observe"` 不直接硬拦回测，但会在日常决策界面持续向人工输出基于失效/错误口径研究的观望干扰信号 | **低**（经签字修改 `execution_rules.json` + 同步更新 `configs/formal_rule_lock.json` SHA） | 需用户明确批准后关闭并重签正式锁 |
| 5 | **RISK-ROLL** | V1.1 预置 | **P1 高** | 2024-09-18 前连续合约为未复权主连（`continuous_proxy`） | `historical_backtest_latest.json`：`fill_series="mixed"`、`proxy_entry_share=45.61%`；`shadow_attribution_latest.json`：`proxy_entry_share=60.61%`；2015–2024 主连无复权因子 | 换月日价格跳空污染 ATR、趋势动量、止损触发统计与长样本回测真实性 | **高**（需补齐官方逐合约历史或搭建 `OFFICIAL_DATA_PIPELINE_DESIGN.md`） | 评估数据补齐可行性；新研究必须显式分层报告 `contract` vs `proxy` |
| 6 | **RISK-CARRY** | V1.1 预置 | **P1 高** | 2025 年前本地无单月交割合约缓存，期限结构因子无法复现 | 实测 `.cache/sina/` 中 `pre_2025_contract_files=0`，最早 carry 日期仅至 `2023-12-22`；直接导致 `exp_xs_reversal_life_death_v1` 无法复现原 `+106.98%`（仅得 `+62.23%`）并判 `REJECT` | 阻断所有涉及 2015–2024 期限结构的研究（含 R14 `CARRY_SLEEVE_R14.md`） | **高**（需离线归档历史单月合约或引入付费/官方数据源） | 评估外部/官方数据成本后再决定是否重启 carry 研究 |
| 7 | **RISK-WORKTREE** | V1.1 预置 | **P1 高** | 多 worktree、主工作区脏、历史备份与 21 个未清理分支并存 | 实测 5 个 worktree（`cta-path-a` 51 行脏、`cta-path-a-arb-v11` 2 行脏、`cta-path-a-p0` 2 行脏）、3 个备份目录（共 112.63 MB）、4 个未合并审计分支 | 极易跨目录误操作、代码状态漂移、难以确认唯一权威副本 | **低–中**（人工逐一核对脏文件后清理/归档 + 合并审计分支） | 严格遵循“一 worktree 一执行方”；由用户逐项审批清理与合并 |
| 8 | **RISK-DESK-MUTATION** | **本轮新发现** | **P1 高** | Streamlit Desk 宣称只读，实则内置多处直接写文件/跑回测按钮 | `desk/app.py:224` 标“只读引擎产物”，但 `L177-210` 侧栏可直接执行 `git pull`、`daily_update.py`、`refresh_paper_book(ROOT)`（写 `paper_book_latest.json`）；`L760-804` 期权页可直接触发 `paper_book` 刷新与 `historical_backtest.py --observe` | 违背 IRP V1.1 §4.1“Desk 仅只读展示”边界；人工误点可在无审计日志下改写 `paper_book_latest.json` 或拉脏本地树 | **低**（Phase 1 移除或加显式运维锁开关，将写操作收归 CLI/CI） | 纳入 Phase 1 收敛改造清单（需批准） |
| 9 | **RISK-COST** | V1.1 预置 | **P2 中高** | 回测不区分平今/平昨手续费，且 `sizing()` 未计滑点与手续费 | `universe.json:30-120` 仅存单一 `fee_yuan`/`fee_rate`；`path_a_filters.py:39-63` 未区分平今；`signal_core.py` `sizing()` 按 `risk_budget_yuan()` 反推手数时未扣除滑点与手续费 | 低频 Path-A 影响中等，但对高频/高换手或日内策略会系统性低估成本并略微放大单笔真实风险 | **中**（补齐交易所平今费率表并在 `sizing()` 增加成本缓冲项） | 在开发日内或高换手策略前必须修复；当前日频研究线已在报告中显式披露 |
| 10 | **RISK-EMBARGO** | V1.1 预置 | **P2 中** | Lab 配置 `embargo_days=5` 但未在脚本中执行 | `lab/config/oos_split.json` 声明 `embargo_days=5`，但 `lab/scripts/run_oos_vs_path_a.py` 与 `run_ic_groups.py` 均未扣减隔离期，样本外隔离为 0 天（新模块 `research/audit/factor/xs_reversal_life_death.py` 已实现该检查） | 相邻 20d/60d 动量与滚动波动特征在 IS/OOS 切点存在序列相关泄漏 | **低**（已有 `research/audit/walk_forward_audit.py` 强制校验） | 随着截面反转线关闭，Lab 链路已冻结；新研究强制走 `research/audit/` |
| 11 | **RISK-LIMIT-PCT** | V1.1 预置 | **P2 中** | 涨跌停幅度全局固定 7%，缺乏按品种按日历史数据 | `configs/calendar/delivery_rules.json:8` 仅配置全局 `limit_pct=0.07`；仓库无分品种分日交易所涨跌停与节前扩板序列（标 **未确认**） | 极端行情下封板检测存在误判/漏判，无法精确复现历史上扩板/跌停连板流动性枯竭 | **中–高**（需对接交易所历史风控参数表） | 标为“未确认”，在回测报告中作敏感性披露 |
| 12 | **DEFECT-02** | V1.1 预置 | **P2 中** | 平仓 / 止损侧无涨跌停封板不可成交与顺延逻辑 | `book_core.py:374-386`、`wyckoff_pullback.py:442-468`；已在 `tests/test_timing_fill_minimal.py::test_t4_limit_down_locked_stop_deferral_gap` 登记为 `XFAIL`；P1 试点实测影响幅度约 `0.02%～0.17%` | 正常行情影响小，但在极端封板行情下会低估尾部止损滑点与隔日跳空穿仓风险 | **中**（修改 `book_core.py` 正式撮合逻辑，须回归全套门禁与重新签字） | 排在 `RISK-OPEN` 与数据可行性评估之后，经批准后立项修复 |
| 13 | **DEFECT-01** | V1.1 预置 | **P3 中低** | 开仓侧 `entry_fill_allowed` 未传 `prev_close` / `limit_pct` | `historical_backtest.py:423-429` 调用 `entry_fill_allowed` 时未传入昨收与涨跌停比例 | P1 试点实测影响极小（约 `0.02%～0.17%`），但导致开仓涨跌停保护形同虚设 | **低**（与 `DEFECT-02` 同批修复） | 合并至 `DEFECT-01/02` 独立修复分支（改正式代码需批准） |
| 14 | **RISK-OPT-BIDASK-0DAYS** | **本轮新发现** | **P2 中** | 上市期权实时 Bid/Ask 采集尚未累积有效交易日，信用价差无法标定 | `data/options/upgrade_gate_latest.json`（2026-12-09）：CF 22 快照 / SR 14 / MA 14，但三品种合格 `n_bidask_days` 全部为 **`0`**（`ready=false`）；`credit_vertical_latest.json` 退化为 `settle_discount` 且均笔 `-11.62` 元 | F2a 升级门控长期锁死；当前期权卖方回测不可信 | **中**（排查 `options_bidask_intraday.yml` 盘中采集时点与合约过滤条件） | 保持信用价差 FREEZE；排查采集脚本前不开放期权策略扩展 |
| 15 | **RISK-DOC-DRIFT** | **本轮新发现** | **P3 低中** | 45 份历史文档与最新代码/决策存在多处口径漂移 | ① `UPGRADE_ITERATIONS.md` / `UPGRADE_R_TRACK.md` 未反映 R9 改期、截面反转关闭与四级门禁；② `SIGNAL_QUALITY_FRAMEWORK.md` 存在与 `research/audit/` 重复建设倾向；③ *(2026-12-09 更正)* `desk/prediction_panel.py` 仅处于休眠状态，`daily_update.py` 并无写入 `lab/research/predictions/`（原误判已纠正） | 导致跨平台（Quick / Cursor / 人工）协作误读基线或重复造轮子 | **低**（以 `docs/irp/` 作为 Phase 0 新基准，后续逐步标注旧文档归档头） | Phase 0 后统一以 `docs/irp/` 与 `research/audit/` 为准 |

---

## 2. 风险与四级门禁（L0～L3）联动说明

- 上述 `RISK-OPEN`、`RISK-ROLL`、`RISK-CARRY`、`RISK-COST`、`DEFECT-01/02` 均属于《审计规格 v1.2》第 5.5 节中的**正确性维度**；在未修复前，受影响研究线不得靠任何历史收益或 Sharpe 突破 `L0`。
- 当前 4 个既有候选全部处于 `L0`，满足 IRP V1.1 第 8 节“**Phase 3 与 Phase 4 必须等待至少一个候选达到 L1**”的硬前置保护，防止在底座缺陷未清零前盲目扩张平台功能。
