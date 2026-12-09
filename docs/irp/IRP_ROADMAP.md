# IRP Phase 0 实施路线图与修复方案（`IRP_ROADMAP.md`）

- **审计基线**：`origin/main` = `7e50b77`；工作分支 `feat/irp-phase0`（基于 `2adc84f`）
- **审计日期**：2026-12-09
- **约束声明**：本文件为 Phase 0 规划草案，**不构成对任何后续阶段的自动授权**；每一项变更均须经用户明确批准后在独立分支执行。

---

## 1. 总体阶段与前置门控（对齐 IRP V1.1 第 8 节）

| 阶段 | 核心目标 | 硬前置条件 | 当前状态 |
|---|---|---|---|
| **Phase 0（当前）** | 只读审计、风险登记、基线冻结、五份文档交付 | 无 | **已完成，停下待审阅批准** |
| **前置修复窗口（Phase 0.5）** | 消除 P0/P1 底座缺陷（`RISK-OPEN` 优先）、收紧 CI 写权限、合并 `research/audit/` | Phase 0 审阅通过 + 逐项批准 | ~~未开始~~ **2026-12-09 更正**：T1-b(`3ad087a`+`88c17d5`)、T2(`02a061a`)、T2.5a(`737db4e`)、T2.5c(`38442fc`)、T3(`e03a47c`+`e66aa17`)、T4(`f036e10`)、T6(`9a0efdd`)、T11(`93c4326`+`52124b4`) 已在本地分支完成并合入 `integration/irp-run`；T5 **SKIPPED**；T7（DEFECT-01/02）保持待定；T8-b 推送/PR 未授权 |
| **Phase 1：界面瘦身与导航重组** | 18 页收敛至 6 工作区、剥离 Desk 写按钮、展示新鲜度与门禁状态 | `RISK-OPEN` 修复 + Phase 1 分组获批 | ~~未开始~~ **2026-12-09 更正**：G1–G6（`e4e09c4..1807a34`）已在本地分支完成并合入 `integration/irp-run`（实际为 7 顶层入口 + 19 叶子子视图，写按钮改为 T4 门控） |
| **Phase 2：多平台协作基础设施** | `research_id` 统一编号、GitHub–Notion 双向引用、交接单标准化 | Phase 1 稳定 + 数据契约获批 | 未开始 |
| **Phase 3：期权与期货双引擎整合** | 期货–期权联合风险、Greeks 与压力测试 | Phase 2 稳定 + **至少一个期货/期权候选达到 L1** | 锁定 |
| **Phase 4：AI 研究协作增强** | 事件自动整理、反证清单与复核辅助 | Phase 3 稳定 + **至少一个候选达到 L1** | 锁定 |

---

## 2. 推荐修复顺序（Phase 0.5：先修底座，再合分支，后做瘦身）

每项均标明是否涉及**正式代码/配置/workflow 修改**及**是否需要用户批准**：

| 顺序 | 事项编号 | 任务内容 | 涉及文件范围 | 修改正式代码/配置？ | 需用户批准？ | 验收标准 & 回滚方案 |
|---:|---|---|---|---|---|---|
| **1** | **FIX-01 (`RISK-OPEN`)** | 修复 `desk/local_bars.py:_read_bars` 保留原始 `open` 字段（过滤 `open<=0` 异常行），并为 `research/arbitrage_backtest.py`、`desk/tech_score.py`、`desk/chart_board.py` 增加 `open` 缺失显式告警/测试（不自动重跑正式回测） | `desk/local_bars.py`、`research/arbitrage_backtest.py`、`desk/tech_score.py`、`desk/chart_board.py`、新增单测 | **是**（修改 `desk/` 与 `research/`） | **是** | 20 品种 `load_local_bars` 返回有效 `open`；`tech_score` 实体不再恒为 0；全量只读测试通过。回滚：单 commit `git revert` *(2026-12-09 更正：**已完成**于 T2 `fix/t2-local-bars-open` `02a061a`；同期追加完成 T2.5a `fix/t25a-hv-panel-fallback` `737db4e` 与 T2.5c `fix/t25c-history-same-day-refresh` `38442fc`；T2.5b 发现 `.cache/history/` 近 60 天抽样 5 品种存在 16 次同日 OHLCV 事后改写〔含 `RB0` 2026-12-01 收盘差 26 点〕，T2.5c 仅覆盖“当日”场景，次日修订场景仍依赖 TqSdk 全量合并，明确 `data_snapshot_id` 必须记录文件 sha256)* |
| **2** | **FIX-02 (`RISK-HIST-WF-UNIVERSE` + `RISK-CI-WRITE`)** | 核实 GitHub UI 中 `historical_backtest.yml` / `weekly.yml` 启停状态；从 `historical_backtest.yml` 的 `git add` 移除 `universe.json`；评估将 5 个 `contents: write` workflow 的数据快照提交收紧为白名单或独立数据分支 | `.github/workflows/*.yml` | **是**（修改 workflow） | **是** | `universe.json` 与 `execution_rules.json` 永不被 CI 自动提交；CI 仍正常产出日报。回滚：`git revert` 对应 workflow 提交 *(2026-12-09 更正：W1/W2/W3 已完成于 T1-b `fix/t1-workflow-write-scope` `3ad087a` + `88c17d5`，W4 暂缓)* |
| **3** | **FIX-03 (`RISK-EXEC-BYPASS-STALE`)** | 决定是否关闭 `execution_rules.json` 中已否定/已关闭的 `vol_bypass` 与 `lab_edge_bypass`（`enabled: false`），并按正式流程更新 `configs/formal_rule_lock.json` SHA256 | `execution_rules.json`、`configs/formal_rule_lock.json` | **是**（触及正式执行 SSOT 与锁文件） | **是（必须人工签字）** | `test_rule_lock.py` 通过；Desk 不再展示已关闭研究线的观望干扰提示。回滚：恢复两文件并重跑 `test_rule_lock.py` *(2026-12-09 更正：**已完成**于 T3 `fix/t3-disable-lab-edge-bypass` `e03a47c` + `fix/t3-signed` `e66aa17`：磊明确批准关闭 `lab_edge_bypass` 并重签 `formal_rule_lock.json`，保留 `vol_bypass` 与 `carry_bypass` 不变，同分支清理 `composite_eval.py` lab 门控面板)* |
| **4** | **AUDIT-04 (`RISK-ROLL` / `RISK-CARRY` 可行性评估)** | 只读评估是否落地 `docs/OFFICIAL_DATA_PIPELINE_DESIGN.md`（交易所逐合约日线自动归档）以及历史单月合约补齐成本，产出“成本-收益决策单”（不直接开跑全量爬取） | 仅文档/探活评估 | **否** | **是**（立项确认） | 明确 20 万个人账户下是否值得投入精力补齐 2015–2024 单月合约。回滚：无代码改动 *(2026-12-09 更正：**已完成**于 T6 `docs/t6-data-backfill` `9a0efdd` → `docs/irp/IRP_DATA_BACKFILL_ASSESSMENT.md`)* |
| **5** | **FIX-05 (`DEFECT-01` + `DEFECT-02`)** | 在 `historical_backtest.py:423-429` 传入 `prev_close`/`limit_pct`；在 `book_core.py` 补齐止损/平仓侧涨跌停封板不可成交与顺延逻辑（消除 `test_t4` xfail） | `historical_backtest.py`、`book_core.py`、`tests/test_timing_fill_minimal.py` | **是**（修改正式撮合核心） | **是** | `test_t4` 转 PASS；对比修复前后 Path-A 净值差异并归档。回滚：独立分支 `git revert` *(2026-12-09 更正：T7 保持待定/STOPPED，尚未实施)* |
| **6** | **MERGE-06（研究审计分支合并）** | 将 `feat/research-auditor-p0` → `p1` → `factor-audit` → `gate-tiers` → `irp-phase0`（共 7 个纯隔离提交，零正式代码改动）合并入 `main`，并整理 5 个 worktree 与 3 个历史备份目录 | `research/audit/*`、`tests/test_research_*`、`docs/irp/*` | **否**（均为隔离审计代码、测试与文档） | **是**（合并/push 需明确授权） | 详见 §3 合并方案 *(2026-12-09 更正：T8-a 拆 PR 方案已批准，T8-b 推送/开 PR/删分支仍未授权；另在 T11 补齐测试隔离守卫 `fix/t11-test-isolation` `93c4326` 与全新 CI checkout 解耦修复 `fix/t11-ci-fresh-checkout` `52124b4`)* |

---

## 3. 研究审计分支合并与 Worktree 收敛方案

### 3.1 审计分支链现状
当前 5 个审计分支构成严格线性链，且基于最新 `origin/main`（`7e50b77`，0 commits behind）：
1. `11846f7` (`feat/research-auditor-p0`)：P0 只读 Auditor 原型与 9.1–9.4 测试
2. `4ae9ac5` → `c4d0c80` → `78894e3` (`feat/research-auditor-p1`)：P1 质量模块与日频止损试点
3. `dcdec0e` (`feat/research-factor-audit`)：截面反转与套利 V1.3 只读审计与预注册草案
4. `2adc84f` (`feat/research-gate-tiers`)：四级门禁 L0–L3、影子账本规格、4 候选回填、生死检验预检
5. `HEAD` (`feat/irp-phase0`)：`docs/irp/` 五份 Phase 0 审计文档

### 3.2 推荐合并方式（待用户批准）
- **前置检查**：先处理主目录 `D:\AI\cta-path-a`（`main`）中的 **51 行未提交改动**（逐项确认保留/归档/丢弃，避免与合并冲突）。
- **合并策略**：在确认 `origin/main` 无冲突后，通过 PR（优先 squash 或保留阶段 commit，经 `ci.yml` 全量 pytest 验证）将 `feat/irp-phase0` 一次性合并进 `main`；合并后删除已合本地分支与过期 worktree（`cta-path-a-arb-v11`、`cta-path-a-p0`、`cta-path-a-proxy-pos` 在人工确认 2+2 行脏文件无需保留后移除）；3 个 `D:\AI\cta-path-a_untracked_backup_*` 压缩冷归档或人工确认删除。
- **回滚方案**：若合入后发现任何测试异常，单条 `git revert -m 1 <merge_sha>` 即可无损撤回（因零正式业务文件受影响）。

---

## 4. Phase 1 页面收敛分组与回滚方案（待 Phase 0 + `RISK-OPEN` 批准后实施）

原则：**仅调整展示层导航与布局，不删除底层计算模块与历史数据**；每次仅实施一个分组并单独提交 PR/commit；所有页面顶部统一显示数据截止时间、质量门控状态、来源与（如受已知缺陷影响）警示横幅。

| 分组 | 目标工作区 | 涉及现有页面/模块 | 具体动作 | 修改正式代码？ | 需批准？ | 独立回滚方案 |
|---|---|---|---|---|---|---|
| **G1：决策中心收敛** | **A. 决策中心** | `最终信号` + `日信号` + `决策`（移除 `lab_panel` 内嵌与 `app.py` 侧栏写按钮） | 将 `日信号` 合并为 `最终信号` 的可切换子视图；剥离侧栏 `git pull`/`paper_book` 写按钮（移入独立 CLI 文档提示或运维锁）*(2026-12-09 更正：已完成 `feat/irp-phase1-g1` `e4e09c4..d51def6` + T4 `f036e10`；实际顶层为“最终信号〔含最终信号/日信号子视图〕”与“决策”两项，侧栏写按钮由 T4 运维锁门控；`decision.py` 于 G1、`composite_eval.py` 于 `73003e1` / `fix/t3-signed` `e66aa17` 移除 `lab_panel` 内嵌)* | **是**（仅 `desk/` 展示层） | **是** | 还原 `desk/app.py` 与 `desk/final_signal.py` 该组 commit |
| **G2：市场研究收敛** | **B. 市场研究** | `席位板块` + `图表` + `技术分析` + `状态评分` + 隐藏 `情绪` | **前提：`FIX-01 (RISK-OPEN)` 已合入**；将 `技术分析` 与 `图表` 合并为市场结构视图，整合 `状态评分`，将 `情绪` 降级为辅助折叠面板 *(2026-12-09 更正：已完成 `feat/irp-phase1-g2` `c71126d`；前提 T2 `02a061a` 已修复 `RISK-OPEN`；顶层“市场研究”含 5 子视图：技术分析、图表、席位板块、状态评分、情绪〔原 HIDE 项降级为辅助子视图〕)* | **是**（仅 `desk/` 展示层） | **是** | 还原该组 `desk/` commit，旧页面路由保留兼容别名 |
| **G3：期权与风险定价收敛** | **C. 期权与风险定价** | `期权机会` + `Gamma 结构` | 合并为一个工作区（分“上市期权/Gamma/IV”与“合成保护参考”两栏）；显式标出 `credit_vertical` 处于 FREEZE 且 Bid/Ask 天数为 0；移除页内直接跑回测按钮 *(2026-12-09 更正：已完成 `feat/irp-phase1-g3` `08e6dc0`；顶层“期权与风险定价”含 2 子视图：期权机会、Gamma 结构；页内回测按钮由 T4 `f036e10` 门控)* | **是**（仅 `desk/` 展示层） | **是** | 还原该组 `desk/` commit |
| **G4：策略实验室收敛** | **D. 策略实验室** | `套利观察`（FREEZE）+ `LSP 扫荡研究`（HIDE）+ `P4 轻量ML`（FREEZE）+ 孤立 `equity_timing_panel` + 新增只读 `research/audit/` 门禁视图 | 移出日常顶层导航，归入“策略实验室”分组；为每条线展示四级门禁（L0–L3）与未通过项；标明截面反转与止损试点为 RETIRED *(2026-12-09 更正：已完成 `feat/irp-phase1-g4` `a065e66`；顶层“策略实验室”含 3 子视图：套利观察、LSP 扫荡研究〔原 HIDE 项保留路径〕、P4 轻量ML；截面反转与止损试点标 RETIRED；孤立 `equity_timing_panel` 维持未挂载；另核查路线图提及的 `vnpy` 探测页在当前导航中找不到〔待确认〕)* | **是**（仅 `desk/` 展示层） | **是** | 还原该组 `desk/` commit，底层 `lab/` 与 `research/` 零改动 |
| **G5：组合与绩效审计收敛** | **E. 组合与绩效审计** | `概览对比` + `虚拟组合`（隔离）+ `影子归因·品类胜率` + `E1·情绪影子` + `E1·NPD影子` | 合并 E1 两页进入影子归因；`概览对比` 与 `虚拟组合` 分 Tab 强隔离展示（显式标出账本来源与 `RESEARCH_ONLY` 状态）*(2026-12-09 更正：已完成 `feat/irp-phase1-g5` `10b3840`；因两层导航无法再嵌套第三层，实际在“组合与绩效审计”下保留 5 个并列子视图：概览对比、虚拟组合〔隔离 `RESEARCH_ONLY`〕、影子归因·品类胜率、E1·情绪影子·不计分、E1·NPD影子·不计分)* | **是**（仅 `desk/` 展示层） | **是** | 还原该组 `desk/` commit，账本文件零改动 |
| **G6：数据与研究资产视图** | **F. 数据与研究资产** | 新建只读数据新鲜度/契约/质量状态页（~~原列“停用 `prediction_panel` 后台写入”~~ **2026-12-09 更正**：`daily_update.py` 并不写 `lab/research/predictions/`，仅 Desk 按钮写入且最后提交 `2026-11-25`，已被 T4 `f036e10` 门控；**T5 记为 SKIPPED**） | 集中展示资产目录条目数、最近修改时间与正式规则锁摘要 *(2026-12-09 更正：已完成 `feat/irp-phase1-g6` `1807a34`，顶层“数据与研究资产”含只读子视图“数据资产”)* | **是**（仅 `desk/` 展示层） | **是** | 还原该组 commit |

---

## 5. 验收门槛与停止条件

- **本 Phase 0 停止**：交付 `docs/irp/` 全部五份文档、本地提交于 `feat/irp-phase0` 后立即停下，不进入 FIX-01 或 Phase 1。
- **后续任一阶段停止条件**：若发现未解释的工作区脏改动、未经批准的正式配置/账本写入、或新暴露的前视/成交时点缺陷，立即中止并汇报。
