# CTA 合约生命周期拆分回测预注册 Spec 草稿（`lifecycle_spec_draft.md`）

- **实验编号**：`exp_path_a_lifecycle_split_v1`
- **版本 / 状态**：`prereg-v1.1` / `approved_pre_run`（用户 2026-12-10 批准 LC-2 / LC-3；已实现并通过单测；LC-4 运行前停，见第 10 节）
- **日期**：2026-12-10
- **分支**：`research/lifecycle-split`（基于 `integration/irp-run`）
- **定位**：**L0 诊断性研究**。仅做逐笔交易归属、口径校准与统计拆分；**不修改回测引擎、不修改正式规则、不新增策略变体、不覆盖正式产物**。
- **核心研究问题**：当前 Path-A（`mode="base"`）回测的亏损究竟来自策略本身、换月处理、成交价格口径，还是连续合约数据失真？切换日之前的连续合约代理口径还能信几分？
- **`n_trials`**：`2`（仅 P、C 两个口径版本；所有分组维度、切换日规则与阈值均在本 Spec 开跑前锁定，开跑后不得新增分组或修改阈值）。

---

## 1. 数据快照与只读隔离协议

- **源目录**：主目录 `D:\AI\cta-path-a`（只读，**全程禁止向主目录写入任何文件**）。
  - LC-0 基线实测：`.cache/history` 27 文件（聚合 sha256 前缀 `c0fa0a01def95de8`）、`.cache/contracts` 615 文件（`2023-12-22..2026-12-09`，聚合 sha256 前缀 `a11d9b56f75fddbb`）、`.cache/sina` 46 目录 / 22,037 文件。
- **数据截止日**：`2026-12-09`（以实际冻结快照为准）。
- **冻结与复核流程（LC-4 强制）**：
  1. LC-4 运行前，对本次实际使用的 `.cache/history/*0.json`、`.cache/sina` 单月合约文件、`.cache/contracts/*.json` 生成逐文件 `sha256` 清单，写入 `data/research_audit/lifecycle/snapshot/sha256_manifest.json`。
  2. 将上述文件只读复制到 `data/research_audit/lifecycle/snapshot/`；回测与后处理严格只从该快照目录读取（`contract_root` 指向快照）。
  3. 运行结束后重新计算快照目录逐文件 `sha256` 并与清单逐项比对；**任何不一致即判定当次运行作废**。

---

## 2. 品种分组与分段规则

### 2.1 长历史组与短历史组严格分开报告（不合并结论）

| 组别 | 品种 | LC-0 切换日区间 | 切换后覆盖率 | 纳入第 7 节主口径校准？ |
|---|---|---|---:|---|
| **长历史组（20 品种）** | `MA, V, EG, M, FG, EB, TA, SA, PP, L, JD, P, RB, FU, CF, BU, RU, AG, SP, SR` | `2018-06-06 .. 2020-01-03` | `94.7% .. 100.0%` | **是** |
| **短历史组（7 品种）** | `I, JM, AU, SS, AL, NI, CU` | `2025-04-29 .. 2025-06-23` | `98.1% .. 100.0%` | **否**（约 1.5 年短样本，单独汇报） |

### 2.2 按品种切换日与双门槛（吸收 `REV-2`）

1. **初筛门槛（Gate 1）**：每个品种单独取首个满足“过去 20 个交易日 `main_map` 覆盖率 ≥ 95%（≥ 19/20）”的交易日作为候选切换日。
2. **正式纳入门槛（Gate 2）**：进入 `regime = contract` 主统计的交易，必须同时满足真实合约价格可验证、交易合约归属明确、持仓期间换月事件均为 `shifted`（存在 `unpriced_cont` 换月的交易单独归入异常桶，不混入三套账主统计）。
3. **缓冲与跨界**：切换日前后各 20 个交易日作缓冲，不进入 `proxy` 或 `contract` 主结论；跨切换日持仓按入场日归属 `regime`。两段结论分别报告，禁止合并。

---

## 3. 合约生命周期与交易归属（含三套账勾稽，吸收 `REV-1`）

### 3.1 生命周期阶段（预注册锁定）
- `MAIN_EARLY`：成为主力后第 `0..19` 个交易日；
- `MAIN_MID`：第 `20` 个交易日起至距 `roll_out_date` ≥ 10 个交易日；
- `MAIN_LATE`：距 `roll_out_date` 不足 10 个交易日；
- `PRE_MAIN` / `POST_MAIN`：不在主力期内，记录为异常；
- 连续特征：`days_since_main_start` 与 `main_position = (入场日 - main_start) / main_days`。

### 3.2 换月窗口分类（`[r-5, r+5]`）与信号污染（`[r-3, r+3]`）
- **A**：入场在 `[r-5, r-1]` 且未跨换月；**B**：持仓跨换月（`rolled_n >= 1`）；**C**：入场在 `[r, r+5]`；**D**：其余交易（对照）。
- 对换月日前后 3 日内入场，分别用去跳空序列与原始连续价格重算 `r20/r60`；仅原始价格触发者记 `signal_roll_contaminated = True`。

### 3.3 跨换月三套账强制勾稽
对每笔 `status == "shifted"` 的跨换月交易，拆分三套账并要求单测恒等校验（误差 `<= 1e-6` 元）：
1. **旧合约段**：`(old_open - entry_orig) × mult × lots × sign`（扣入场单边成本）；
2. **新合约段**：`(exit - new_open) × mult × lots × sign`（扣平仓单边成本）；
3. **换月账**：移仓双边成本（`fill_cost(old_open) + fill_cost(new_open)`）与移仓执行损益。换月价差 `shift = new_open - old_open` 仅记录为价格平移量，**严禁计入交易盈亏**。
4. 三者之和严格等于整笔交易净盈亏；`status == "unpriced_cont"` 交易单列异常桶，不强行拆分。

---

## 4. 口径校准（第 7 节，吸收 `REV-3`）

- **范围**：仅在 **20 个长历史品种** 的 `regime = contract` 期间执行。
- **P 版本（纯连续合约模拟）**：`mode="base"`、`compound=False`、`adjusted_signals=False`、`long_sample={"skip_contract_overlay": True, "no_minute": True, "main_map": MainMap(), "signal_layer": True}`。
  - **强制单测断言（LC-2/LC-3 必写）**：在空 `MainMap()` 下，全部交易的 `roll_events` 数量严格等于 `0`，且 `adj_fallback_days` 等于全部交易日数（零去跳空调整）。
- **C 版本（真实合约口径）**：`mode="base"`、`compound=False`、`adjusted_signals=True`、`contract_root=<snapshot>`、`long_sample={"no_minute": True, "signal_layer": True}`。
- **两层对比（不混为一谈）**：
  1. **共同交易样本**：匹配 P、C 同品种同入场日同方向交易，报告入场价差与 `R_P - R_C` 的均值、中位数、5%/95% 分位，隔离纯成交价/换月/止损路径偏差 `bias_common`。
  2. **全部交易样本**：报告入场集合重合度、交易频率与整体期望差异，以及仅在 P 出现交易中 `signal_roll_contaminated` 的比例。
- **预注册判读阈值**：
  - `|bias_common| < 0.02R` 且入场重合 ≥ 90%：切换日前结论可用（标注代理口径）；
  - `0.02R ～ 0.05R`：结论降级，必附偏差修正敏感性；
  - `> 0.05R` 或入场重合 < 80%：切换日前结论不可用于判断期望，仅作背景。

---

## 5. 统计口径、相关性处理与裁剪（吸收 `REV-4`）

- **回测口径**：`mode="base"`（`seats` 仅在 `2025-09-22` 后作参考）；主结论为信号层（1 手不复利），组合层仅作参考；三档成本（Base / Stress / Extreme，**Stress 为主**）；**取消 15 分钟线敏感性**（`no_minute=True`）。
- **相关性处理**：除周块 bootstrap 95% CI 与 `N_eff` 外，新增：① 按交易日聚类有效样本数 `N_eff`；② 按品种聚类稳健性检验；③ 按年度与行情阶段拆分。
- **最小样本**：`N_eff < 20` 只列数字不比较不下结论；`20..50` 描述性必附 CI；`> 50` 允许组间比较。
- **交割月份统计**：降级为**纯描述性附录**；即使计算置换检验（1,000 次）与 BH-FDR，也**不得单独用于形成策略筛选结论或规则线索**。

---

## 6. 交割日历诊断层补全与新风险项（`RISK-DELIVERY-SHFE`）

- 正式配置 `configs/calendar/delivery_rules.json` **不修改**。
- 在 `research/audit/lifecycle/` 诊断层为缺失的 6 个 SHFE 品种（`FU, BU, SP, AL, NI, SS`）补充 `mid_month_15` 映射，并显式标注 **“未确认”**。
- LC-4/LC-5 中增加一项只读统计：**这 6 个品种在最后交易日前 10 个交易日内的正式回测入场笔数**。
- 在最终报告中登记新风险项 **`RISK-DELIVERY-SHFE`**（6 个 SHFE 品种在正式配置中回退至 `month_day_10`，存在约 5 天交割日历偏差）。

---

## 7. 《评估有效性》四项修正对照表

| 编号 | 原文摘录 | 出处 | 本 Spec 处理方式 |
|---|---|---|---|
| **REV-1** | “旧合约平仓和新合约开仓之间的价差，究竟如何计入权益？……建议明确三套账：旧合约段 / 新合约段 / 换月账。三者必须能够勾稽到整笔交易最终盈亏。” | `评估有效性.md` 二.1（L38–66） | §3.3 强制三套账拆分与 `<= 1e-6` 勾稽单测；`shift` 仅作平移记录不计盈亏；`unpriced_cont` 单列异常桶。 |
| **REV-2** | “覆盖率达到95%不代表价格数据、合约映射和成交记录全部可靠。……建议将切换日规则拆成两个条件：映射覆盖率达到95%作为初筛条件；真实合约价格、交易归属、换月事件均可验证作为正式纳入条件。” | `评估有效性.md` 二.2（L68–87） | §2.2 改为双门槛（Gate 1 覆蓋率初筛 + Gate 2 价格/归属/换月可验证）。 |
| **REV-3** | “如果P和C的入场集合不同，直接比较平均收益 E(R_P)-E(R_C) 就不能完全解释为连续合约价格造成的偏差。……建议拆成两个比较：共同交易样本 / 全部交易样本。” | `评估有效性.md` 二.3（L89–123） | §4 将第 7 节校准拆为“共同交易样本”与“全部交易样本”两层分别报告。 |
| **REV-4** | “建议增加：按品种聚类的稳健性检验、按交易日聚类的有效样本数、按年度或行情阶段的稳定性分析。……交割月份统计只作为描述性分析，不得单独用于形成策略筛选结论。” | `评估有效性.md` 二.4–5（L125–159） | §5 增加日/品种聚类与年度阶段拆分；交割月降级为纯描述性附录，禁止作筛选依据。 |

*(另：采纳 `评估有效性.md` 三 L162–177，取消 15 分钟线敏感性。)*

---

## 8. 软提示（仅登记，不回溯修改旧结论）

1. **`NOTE-WORKTREE-DATA-GAP`**：审计 worktree（`D:\AI\cta-path-a-audit`）缺少 `.cache/contracts` 且 `.cache/sina` 仅 30 日目录，而主目录（`D:\AI\cta-path-a`）具备 615 个合约文件与 46 日 22,037 个 sina 文件（20 品种回溯至 2018 年底）。此前基于审计 worktree 产出的旧结论——**日频止损试点、截面反转 carry 重建、T6 / `RISK-CARRY` / `RISK-ROLL` 数据评估**——均可能受单月合约缺失影响。本实验仅登记此软提示，不修改历史报告。
2. **`NOTE-CI-LOCAL-DATA-DRIFT`**：GitHub Actions CI 与本地主目录的单月合约缓存覆盖不一致，可能导致 CI 正式回测与本地正式回测结果存在差异。本实验仅登记此风险，不改动 CI 或正式回测。

---

## 9. OOS 消耗与硬停点

- 用户已于 `2026-12-10` 明确同意消耗 `2025-08-21` 之后的锁定 OOS；LC-4 运行前将通过 `research/audit/oos_tracker.py` 正式登记消耗，此后该时段不再称 untouched holdout。
- **当前停点（LC-4 运行前）**：LC-2 / LC-3 已完成（见第 10 节）。未生成快照、未登记 OOS、未运行任何回测；`data/research_audit/lifecycle/` 未创建。LC-4 需用户明确批准后再执行快照冻结、OOS 登记与回测。

---

## 10. LC-2 / LC-3 实现记录与 LC-4 前待确认项

### 10.1 已实现（分支 `research/lifecycle-split`）
- `research/audit/lifecycle/contract_lifecycle.py`（LC-2）：主力周期切分（`main_runs` / `build_periods`，首尾未观测为 censored）、生命周期阶段（`lifecycle_stage`，EARLY 0..19、MID 距 r ≥ 10、LATE 距 r < 10）、`main_position`、Gate 1（`gate1_switch_index`）、Gate 2（`gate2_reason`）、三段 regime（`regime_of`）、SHFE 六品种诊断规则（`diagnostic_rule`，仅在副本中补 `exchange=SHFE`，正式 `delivery_rules.json` 不改）、20/7 分组常量。
- `research/audit/lifecycle/trade_attribution.py`（LC-3）：逐笔三套账（`decompose_trade`）、A/B/C/D 窗口（`window_class`）、换月前后 ±3 日判定（`near_roll`）、信号污染（`signal_contaminated`）、P/C 共同样本配对（`pair_common`）、统计（`calibration_stats`）、重合度（`overlap_ratio`）、判读（`verdict`）。
- 单测：`tests/test_lifecycle_split_lc2.py`（12）、`tests/test_lifecycle_split_lc3.py`（22，含引擎级 P 版本零换月断言及正对照）。与 `test_roll_handling.py`、`test_audit_exit_vs_daily.py`、`test_research_auditor_p0.py` 合跑 79 通过。全程只使用合成数据，未读取真实缓存，未写入仓库。

### 10.2 需要你确认的偏差或未定义项（LC-4 前必须定稿）
1. **P 版本 `adj_fallback_days` 字面断言不成立**：`adjusted_signals=False` 时引擎 `adj={}`，`adj_fallback_days` 为 `None`，无法等于交易日数。实现的替代断言：空 `MainMap()` 下 `build_adjusted_pack` 的每个有前一日的交易日均为 fallback（`fallback_days() == n-1`，`roll` 全 False），同时引擎零换月事件。请确认是否接受此替代写法。
2. **三套账推广到多次换月**：单次换月时与 §3.3 公式完全一致。多次换月时按段累加：`old_leg = Σ_k (old_open_k - start_{k-1})`，`start_0 = entry_orig`，`start_k = new_open_k`；`new_leg = exit - start_K`。`shift_k` 仅记为 memo。勾稽对象是行内 `entry`/`exit` 独立重算的净盈亏，残差 ≤ 1e-6。
3. **P/C 入场重合度分母未定义**：采用保守口径 `min(common/|P|, common/|C|)`，阈值 90% / 80%。
4. **bias_common 统计量未定义**：阈值作用于 `mean(R_P - R_C)`；`median / p5 / p95` 同步报告。
5. **缓冲边界**：`[s-20, s+20]` 为 buffer（含端点），proxy 为 `< s-20`，contract 为 `> s+20`。
6. **Gate 1** 按正文字面取“首个满足”，无持续性要求。
7. **阶段优先级**：入场前 20 个交易日优先判为 EARLY（即使主力期很短）。
8. **引擎对账缺口**：LC-3 的三套账勾稽是对行级字段的代数恒等校验，尚未与引擎自身的逐笔盈亏（权益曲线）做交叉核对。LC-4 必须补一项“三套账净额合计 vs 引擎权益变动”的对账，否则不得出结论。
9. **短历史组**：仅在 Gate 1/Gate 2 与三套账层面单独报告，不进入第 7 节 P/C 校准。

### 10.3 未执行（需 LC-4 批准后）
- 快照冻结与 `sha256_manifest.json`、`data/research_audit/lifecycle/` 目录创建、OOS 消耗登记（`oos_tracker.py`）、P/C 回测运行、真实交易的三套账与校准结果、LC-5 / LC-6 报告。
