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

---

## 11. 用户裁决与 LC-4 验收门槛（2026-12-10，本节优先于第 10.2 节）

用户裁决：第 1–3 项按本节确认；第 4 项（三套账与引擎权益对账）为 **LC-4 强制验收门槛**，不得降级为报告备注。未经本节门槛通过，不得发布任何生命周期盈亏结论。

### 11.1 P 版本断言（替代第 10.2-1 项，已接受）
- P 版本：`main_map = MainMap()`（空）、`adjusted_signals=False`、`skip_contract_overlay=True`。
- **有效信号日** 定义：第 j 日满足 (a) 该日 `close/high/low` 为有限数值，且前一交易日同样有效；(b) `volume > 0`（排除停牌或无成交日）；(c) `ret[j]` 可计算（参与 r20/r60 信号计算）。日历日数量不作为判据。
- 缺失行情日与停牌日分别计数，**不计为有效回退日**。
- 断言：对每个品种，全部有效信号日 `roll[j] == False` 且 `fallback[j] == True`；引擎 P 版本真实换月事件 `roll_events` 总数 `== 0`；`roll_shifted_n == 0`。
- 正对照：C 版本（正常 `MainMap` + 合约缓存）必须识别出真实 `shifted` 换月事件（长历史组数量 `> 0`），并有单测用合成合约存储验证 `shifted` 事件可被产生。
- 第 10.2-1 项中“adj_fallback_days == 全部交易日数”字面断言不适用（`adj={}` 时为 `None`），以上述有效信号日断言替代。

### 11.2 P/C 入场重合度（已接受保守口径）
- 公式：`Overlap = min(N_common / N_P, N_common / N_C)`；阈值 90%（可用）/ 80%（不可用）。
- 必须同时报告：`N_P`（P 入场笔数）、`N_C`（C 入场笔数）、`N_common`（共同入场笔数）。
- **配对键（预先固定，跨成本情景不变，不得按结果调整）**：`(code, direction, signal_date, strategy_tag)`。
  - `signal_date`：入场日（T+1 成交日）在该品种 `hist` 中的前一交易日（信号日 T）。
  - `strategy_tag = "path_a_base"`。
- 另报告仅在 P、仅在 C 的笔数（集合差异）。

### 11.3 Bias 统计（已接受均值定义，附加约束）
- 主统计量：`Bias = mean(R_P − R_C)`，仅在**共同交易样本**内计算；`R` 为价格口径毛 R（`(exit − entry)·sign / |entry − stop|`，入场与止损均取换月平移后的值）。
- 同步报告：均值、中位数、25% / 75% 分位数、95% 置信区间（以配对笔为单位，固定种子 `20261210` 的 2000 次有放回重抽样百分位法）、配对样本数 `n`，以及入场价差 `entry_P − entry_C` 的同样统计量。
- **报告分两层，不得混用结论**：
  1. 共同交易样本：相同交易的成交价、盈亏、R 差异；
  2. 全样本：入场数量、交易频率、总体期望、最大回撤、交易集合差异。
- 均值 Bias 只描述共同样本的平均差异，**不解释全部 P/C 总体绩效差异**。
- 第 4 节判读阈值（`0.02R`、`0.05R`、重合 90% / 80%）为本研究的**预注册判读标准**，不作为通用统计规律引用。

### 11.4 三套账与引擎权益对账（强制验收门槛）
引擎账本取数方式：对 `PositionEngine.manage` 与 `PositionEngine.fill_selected` 做只读包装（不修改引擎源码），记录每次调用前后 `acc["price_pnl"]` 与 `acc["day_cost"]` 的增量，并按仓位对象身份归属。每笔交易的“引擎已实现盈亏”= 其所有开仓成交与管理调用增量之和。

**第一层：逐笔对账（每笔真实定价换月交易）**
- 三套账：旧合约段（含入场单边成本）+ 新合约段（含平仓单边成本）+ 换月账（移仓双边成本）；合计与“引擎已实现盈亏”对比。
- 容差：绝对值 `≤ 1e-6` 元（不使用相对容差）。
- `unpriced_cont` 交易：不拆分、不估算缺失换月价格。仅核验闭式恒等式：引擎已实现盈亏 == `(exit − entry)·sign·mult·lots − 入场成本 − 平仓成本`（无移仓成交、无 shift 入账），容差同上。此类交易单列计数与占比。

**第二层：按交易日汇总对账**
- 每日 `Σ(price 增量 − cost 增量)`（包装记录）对比引擎 `day_pnls` 的当日盈亏。
- 容差：`0.005` 元（引擎输出为 2 位小数，浮点误差远小于此）。
- 同时断言：当日无未归属的成本或价格增量（`unhooked_delta == 0`，即包装外的任何记账均视为失败）。

**第三层：全样本累计对账**
- `Σ 已平仓已实现盈亏 + Σ 未平仓浮动盈亏（期末 MTM）` == `equity_end − equity0`；容差 `0.005` 元（`equity_end` 为 2 位小数）。
- 浮动盈亏：期末未平仓仓位的 MTM 单独列示，不计入已实现盈亏。
- 资金变动：本回测无外部入出金（`equity0` 为常数），断言为 0 并记录。
- 期权保护、滚动 carry 等其他记账路径：运行配置中关闭（`option_hedge=False`、`carry_bypass={"enabled": False}`），断言对应计数为 0。

**门槛裁决**
- 任一层出现超出容差的差额、任一未归属增量、任一未解释的成本或价格记账 → 该次运行对账状态为 `FAIL`。
- `FAIL` 时：允许完成诊断与数据缺陷报告，但该运行的结论标记为 **`invalid_for_performance_conclusion`**，不得产出任何策略有效性或生命周期盈亏结论。
- 只有三层全部 `PASS` 时，才可对外发布生命周期盈亏结论。

### 11.5 执行顺序（用户裁决，强制）
1. 生成数据快照与 SHA256 清单（仅复制引擎实际读取的文件，见 11.6）；
2. 检查快照文件数量、路径、覆盖范围、哈希（重算源文件与快照哈希比对）；
3. 确认 LC-4 输入全部来自快照：`contract_root` 与序列数据目录仅指向快照，读取追踪显示无快照外的数据读取；
4. 快照校验通过后，由 `oos_tracker` 登记本次实验与 OOS 消耗范围（`strategy_id = path_a_base`，`oos_start = 2025-08-21`，`oos_end = 2026-12-09`）；
5. 执行预注册的 P/C 回测（P、C 两版；成本情景 Stress 为主，Base 为敏感性；Extreme 视计算时间另行批准）；
6. 运行结束后重新计算快照哈希并与清单比对，不一致则本次结果作废；
7. 三层对账与门槛裁决。

**禁止**：在第 2 步之前登记 OOS；在第 4 步之前运行回测。

### 11.6 快照范围（引擎实际读取的文件集合）
- `.cache/history/*0.json`：27 个品种（全部）；
- `.cache/contracts/*.json`：全部单月合约（`contract_store` 首选来源）；
- `.cache/gamma_wall/raw/*_daily.json`：引擎 `load_exact_contract_daily` 的第二来源；
- `.cache/sina/<日期目录>/<CONTRACT>.json`：仅单月合约文件（`*/{contract}.json` 命中项），日期目录仅保留 `<= 2026-12-09`；
- `universe.json`：配置副本，哈希须与仓库版本一致；
- 排除：`sina/2026-12-10/` 及其后的目录（截止日之后）；sina 连续合约文件；`gamma_wall/raw` 中非 `*_daily.json` 文件。
- 截止日：`2026-12-09`，序列通过 `load_offline_daily_series(end_date=...)` 截断，并断言序列内不存在晚于截止日的 K 线。

### 11.7 范围限定
- 本次授权仅限：生成并校验快照、登记 OOS、执行预注册 P/C 回测、输出运行日志、数据完整性与对账结果。
- **不包括** LC-5、LC-6；不修改正式引擎（`historical_backtest.py`、`book_core.py`）、正式配置（`configs/`、`universe.json`、`execution_rules.json`）或交易规则；不根据回测结果调整参数。
- 未提交文件 `data/desk_composite_latest.json` 保持原样，不纳入提交，不作为本研究输入。

## 12. LC-4 执行记录（2026-12-10，运行后状态）

12.1 快照与 OOS（已按 11.5 顺序执行）
- 快照目录：`D:/AI/cta-path-a-snapshots/lc4-cutoff-2026-12-09`。**偏离 JSON `data_snapshot_protocol.snapshot_dir`（仓库内路径）**：约 1.2 GB 的 sina 数据不宜入 git，快照置于仓库外；清单与哈希照常生成。
- 21,597 个文件（history 27、contracts 615、gamma_raw_daily 11、sina_monthly 20,943、universe 副本 1）；聚合哈希 `6c39f8c4…`。
- 校验（`verification.json`）：重算哈希 0 处不一致、源文件 0 处变化、路径集合与重新规划一致、无截止日后的 sina 目录、`universe.json` 与仓库版本一致。
- 输入确认（`inputs_confirmation.json`）：读取追踪 1,764 次快照内读取，0 次快照外数据读取，0 根晚于截止日的 K 线。
- `universe.json` 来源修正：主目录检出（`09a9b35d`）落后于审计分支（含 `69bd8f3b` 规则同步）。快照中的 universe 副本取自仓库版本（§11.6 要求），主目录与仓库的配置差异仅作来源说明记录。
- OOS：`path_a_base::2025-08-21::2026-12-09` 登记 1 次访问；实验 `exp_path_a_lifecycle_split_v1` 登记通过。

12.2 运行与对账（`runs/`，报告 `REPORT.md`）
- P/stress PASS、P/base PASS：23,724 笔；三层对账残差均在 1e-9 量级以内（容差 1e-6 / 0.005 / 0.005）；运行前后快照哈希一致；零未归属增量。
- 对账仪器修正记录（均在运行前后按序复跑，引擎交易不变）：
  (a) 行输出对 entry/exit/stop/entry_orig 做了 `round(x, 4)`，首次对账的残差源于此；改为从引擎内部取全精度价格（出场价取自引擎 `fill_cost` 的价格参数，入场与止损取自仓位字典），并对"全精度值舍入后必须等于行上写入值"做健全性检查。
  (b) 报告字段误读已修正（原误读导致 max 残差显示为 0）。
- 试跑归档（不提交）：`attempt1_instrument_bug`、`attempt2_pre_report_fix`、`attempt3_pre_overlay_selfcheck`。

12.3 C 版缺陷（**关键，结论不可用**）
- C 版运行时，合约覆盖层 `prepare_pack_for_execution` 读取 `<快照>/configs/calendar/delivery_rules.json`，快照中不存在该文件，抛出异常后被 `except` 吞掉，返回 `ok: False`；引擎静默继续，**全部 14,723 笔交易的入场成交都是 `continuous_proxy`，合约成交数为 0**。
- 换月重定价（191 次 `shifted`）因直接读取合约文件而仍然生效，因此对账门槛全部通过，门槛无法发现此问题。运行器已补充自检：C 版覆盖层必须无错误、合约成交数必须 > 0；P 版合约成交数必须为 0。修正后 C 版两个情景均判为 `FAIL`（`C_contract_overlay_error`、`C_no_contract_fills`）。
- 诊断（只读，未回测）：把 `delivery_rules.json` 补入后覆盖层正常，OOS 窗口 8,659 根 K 线中 6,185 根有 `contract_open`；各品种合约覆盖率差异很大（CU 6.7%、JM 9.3%、FU 9.1%、MA 14.4%、AG 51.7%、L 12.0%），基差拒绝数也较高（FU 667、MA 275）。
- 结论：当前 C 版校准数字（共同样本 Bias、重合度、全样本对比）**仅为诊断输出，不作为任何结论依据**；Gate 2 对 1,113 笔 OOS 交易全部不合格（`not_contract_fill`）。
- 根因属于快照范围遗漏（§11.6 未列入 `configs/calendar/delivery_rules.json`）。修正需在快照中补充该配置副本，并将结果与 OOS 登记的 `data_snapshot_id` 对应；这会改变快照哈希，涉及是否再次消耗 OOS，**待用户裁决**。

12.4 未纳入本次范围（仍为开放项）
- SHFE 六品种（FU、BU、SP、AL、NI、SS）交割规则仍未确认，本次运行未应用诊断补丁（RISK-DELIVERY-SHFE 保留）。
- 15 分钟线敏感性取消（`no_minute=True`）；引擎 `daily_exit_fallback_n` 计数 84,625（P）为日线止损路径的正常计数，不是错误。

13. S2 快照修正与第二次 OOS 登记（用户裁决：修正快照并重跑 P 和 C）
13.1 修正内容：新快照 S2 `D:/AI/cta-path-a-snapshots/lc4-cutoff-2026-12-09-s2`，21,598 个文件，聚合哈希 `9287bf78…`。新增 `configs/calendar/delivery_rules.json`（来自仓库版本，SHA256 `6A989EB7…`，与主检出一致）。`verify` 新增门禁 `delivery_rules_in_snapshot_matches_repo`。参数、交易规则、正式引擎与正式配置均未改动。
13.2 S1 处理：S1 快照（聚合 `6c39f8c4…`）保持原样；S1 输出已改名为 `data/research_audit/lifecycle/lc4_s1_archive/`（本地、未提交）。S1 的 OOS 访问记录保留，不删除。
13.3 OOS：S2 追加第二次登记（2026-12-10T21:30:49+08:00），绑定 S2 快照。追踪器累计 `access_count = 2`（S1 一次 + S2 一次）。运行器守卫改为：仅允许在 S1 的那一次访问之上追加恰好一次，且运行前必须存在且仅存在一次 S2 访问。
13.4 运行结果（S2，四次运行，每次运行前后快照哈希一致，门禁均为 PASS）：
- 对账残差：一级最大 7.3e-12，二级最大 1.2e-10，三级 9.3e-10，均远小于容差。
- P 版（连续代理，不使用覆盖层）：stress 与 S1 完全一致（OOS 已实现 -389,204.60 元，回撤 -487,843.94 元）；base 一致（-319,815.82 元）。P 结果与 S1 相同是预期的完整性检查，说明快照修正只影响 C 版。
- C 版（合约覆盖层已生效）：全样本 14,723 笔，合约成交 2,175 笔，覆盖层无错误。OOS 1,113 笔：stress 已实现 -85,992.62 元、回撤 -227,085.45 元；base 已实现 -43,964.78 元、回撤 -209,516.31 元。S1（无效）的 C stress 为 -105,825.41 元，仅作对照，不再使用。
13.5 预注册校准（共同样本，配对键 code/direction/signal_date/path_a_base）：全部组别判读为 `unusable`。全体（all）N_P=1,944，N_C=1,113，N_common=952，Overlap(min)=0.49（阈值 0.80），Bias 均值 -0.097R，95%CI [-0.150, -0.047]，median 0.000。long 与 short 同样判读为 `unusable`。结论：P 与 C 不能互相替代，P 不能作为合约口径的近似。
13.6 **Gate 2 发现（关键，需用户复核）**：OOS 的 1,113 笔 C 交易**全部不合格**：588 笔 `not_contract_fill`（入场不是合约成交），525 笔 `attribution_unknown`（入场为合约成交，但持仓合约归属缺失）。全样本同样为 0 笔合格。引擎统计 `held_missing_n = 8,657`：持仓合约的 K 线缺失时，引擎不写入 `held_contract`，且不补值（这是正确行为）。因此，当前没有任何 Gate 2 合格的合约口径交易样本可支撑绩效结论。运行器标签 `reconciled_eligible_for_conclusion` 只表示**对账通过**，不等于 Gate 2 合格，后续需要在报告中拆分这两个概念。
13.7 IO 说明：引擎的日历辅助逻辑会读取审计仓库 `configs/` 与根目录配置（`delivery_rules.json`、`universe.json`、`research_cost.json`、`execution_rules.json`），IO 追踪将其记为 `audit_repo`（非违规，违规数为 0）。S2 副本与仓库版本哈希一致，因此内容无差异；但这不完全等同于"只读快照"，需如实说明。
13.8 本轮未做：未调整任何参数；未启动 LC-5、LC-6；未修改正式引擎、正式配置或交易规则；未纳入 `data/desk_composite_latest.json`。
13.9 **LC-4 关闭（用户裁决：仅作诊断）**：本轮结果不发布任何合约口径的策略绩效或有效性结论。不再消耗 OOS（`path_a_base` 窗口累计 2 次访问，之后不得再次登记）。对 held_contract 缺失原因的诊断、引擎归属修复、以及任何新的 OOS 使用，均需另行预注册并获得用户授权。
