# P1 试点预注册草案：日频 Path-A 持仓止损方式对照（DRAFT — 尚未批准，禁止运行）

> **状态**：预注册草案（Step 3c），等待人工审阅并敲定待决选项后才允许登记并运行。
> **范围调整**：日内逐 bar 止损研究推迟至主引擎补齐逐 bar 能力之后；本试点聚焦**日频 Path-A 持仓**的止损方式单变量对照。
> **边界约束**：不修改 `historical_backtest.py`、`book_core.py`、`execution_rules.json`、`universe.json`、`paper_book_latest.json`；产物仅写入 `data/research_audit/` 或临时目录。

---

## 1. 现有 Path-A `target` 定义核查与解耦方案

### 1.1 现状证据（耦合问题）
- `execution_rules.json:6-9`：`stop_atr_mult = 0.8`、`reward_rr = 2.0`、`stop_distance_atr = 0.8`、`target_distance_atr = 1.6`。
- `signal_core.py:69-76`：
  ```python
  stop_dist = stop_atr_mult * atr
  target_dist = reward_rr * stop_dist
  ```
- **结论**：现行 Path-A 的止盈目标距 `target_dist` **直接耦合于 `stop_dist`**。若直接改变止损距离（C1 固定距离、C2 不同 `k×ATR`、C3 结构止损），`target` 会同步按 `reward_rr` 成比例缩放，导致“止损方式”与“止盈距离”混淆，**破坏单变量对照**。

### 1.2 保持 `target` 不变的可选方案（请三选一）

| 方案 | 做法 | 优点 | 缺点 / 注意事项 |
|---|---|---|---|
| **方案 A（推荐）** | **关闭固定止盈目标位**（仅止损 + 现行 Path-A 趋势失效收盘平仓） | 严格对齐规格附录 A.5（不设目标位，盈亏比留待 R9）；最纯粹地隔离止损效果 | 与现行正式 Path-A（有 2R 止盈）出场结构不同；需注意 `historical_backtest.py:142,326` 与 `book_core.py:635` 对 `target=None` 会抛 `TypeError`，不改引擎时须用极大不可达目标距（如 `1e6 × ATR` 且 `option_hedge=False`）实现 |
| **方案 B** | **锁定固定 ATR 目标距**（全组统一 `target_dist = 1.6 × ATR14`，与当前基线 `0.8 × 2.0` 一致） | 贴近现行 Path-A 实盘观察结构；`C2` 可直接传 `stop_atr_mult=k, reward_rr=1.6/k` 零改代码运行 | 止盈仍依赖 `ATR14`；当 `k` 较大（如 `k=2.0`）时名义盈亏比小于 1:1，结果会受 1.6×ATR 封顶影响 |
| **方案 C** | **双轨对照（主跑 A + 附加 B 敏感性）** | 同时回答“纯趋势出场下止损优劣”与“现行 1.6×ATR 止盈下止损优劣” | `n_trials` 翻倍（15 → 30），DSR 惩罚略重 |

---

## 2. 预注册实验设计要点（完整 JSON 见同目录 `daily_stop_comparison_spec_draft.json`）

- **对照组与参数网格**：
  - **C1（固定距离，4 变体）**：按品种独立标定（仅用训练集统计中位 `ATR14` 换算为固定点数并取整到 `tick`，不跨品种用统一点数）：`C1_tight`（0.6×）、`C1_mid`（1.0×）、`C1_wide`（1.5×）及固定 `2.0%` 价格距 `C1_pct2`。
  - **C2（ATR 动态，7 变体）**：`k × ATR14`，`k ∈ {0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0}`（使用 roll-free adjusted `ATR14`，仅含 T 日及以前已完成日线）。
  - **C3（结构止损，4 变体）**：复用 `lab/lsp/levels.py::detect_swing_levels` 在日线上提取仅满足 `confirmed_index <= i` 的因果分形前低/前高，网格 `swing_right_confirm_k ∈ {2, 3}` × `buffer ∈ {0.0, 0.25} × ATR14`；无已确认结构位或止损距超 `max_stop_atr`（如 `3.0×ATR`）时的处理规则（跳过 vs 截断）须开跑前定死。
- **预计 `n_trials`**：单 target 方案（A 或 B）共 **15** 个变体；双轨方案（C）共 **30** 个变体。全部一次性登记入结构化实验台账，并与 `historical_backtest.n_trials_census()` 取较大值用于 DSR。
- **样本区间与 Walk-Forward**：开跑前锁定本地历史数据快照（`data_snapshot_id`），登记 `train / validation / oos` 区间；Walk-forward 施加 `purge_bars=5`、`embargo_bars=5` 与窗口内参数冻结校验，OOS 访问经 `oos_tracker.py` 记录。
- **成本三档**：直接读取 `research_cost.json`（Base 1 跳 / Stress 2 跳+1.25×费率 / Extreme 4 跳+1.5×费率）；若优势仅在 Base 成立而 Stress 失效，按 `cost_stress_audit.py` 判 `CONDITIONAL`。
- **分层报告**：按品种、按板块、按入场前波动状态（ATR14/Close 四分位：低/中/高/极端）。
- **评价指标（分项报告，禁止单一总分）**：
  - 收益与风险：期望值（R / 金额）、胜率、平均盈亏（R）、总收益、最大回撤、回撤恢复天数、最大连亏、止损触发率；
  - 交易级 R 归一化字段：`initial_risk_R`（=1.0）、`mfe_R`、`mae_R`；
  - 尾部超损：`excess_stop_loss`（跳空开盘价越过计划止损的超出点数/R 占比）；
  - Stop Quality 分项：止损后继续不利运行比例、止损后 N（3/5）日内反向比例、正常波动扫出比例；
  - 多重检验：PSR、DSR（含 `N_eff`）、PBO（15×T 或 30×T 矩阵）。

---

## 3. 不修改 `historical_backtest.py` / `book_core.py` 的运行可行性分析

| 维度 | 能否不改引擎实现 | 具体方式与限制说明 |
|---|---|---|
| **C2 (`k×ATR`) 变体** | **可以（直接参数）** | 调用 `historical_backtest.simulate(..., stop_atr_mult=k, reward_rr=...)`。方案 B 传 `reward_rr=1.6/k`；方案 A 传不可达哨兵 `reward_rr=1e6`（`option_hedge=False`），绕过 `float(c["target"])` 对 `None` 的 `TypeError`（`historical_backtest.py:142,326`、`book_core.py:635`）。 |
| **C1 (固定距离) 与 C3 (结构止损)** | **可以（研究封装层作用域包装）** | `simulate()` 内部调用模块级符号 `historical_backtest.path_a_candidate`（L1661）。研究脚本可在上下文管理器中临时包装 `hb.path_a_candidate`：先调用真实 `signal_core.path_a_candidate` 保证入场信号 100% 相同，再仅替换 `stop`、`target`（按选定解耦方案）与按新 `stop_dist` 重算的 `lots`，结束立即还原。全程不改主仓文件。 |
| **组合帽口径差异（重要限制）** | **须双层报告** | `position_rules.py:163-167` 的 8% 组合风险帽按 `Σ(lots × ATR × mult)` 计算而非自定义 `stop_dist`。因此研究脚本须同时跑：① 现行组合层；② `long_sample={"signal_layer": True}`（`historical_backtest.py:1539,1763` 已内置的 1-lot 独立信号层），隔离组合风险帽对 C1/C3 的非对称缩放。 |
| **`initial_risk_R` / `mfe_R` / `mae_R` / `excess_stop_loss`** | **可后处理近似计算（有明确边界）** | `book_core.py:486-509` 原生不输出这些字段。研究后处理脚本可只读遍历 `closed_pnls` 与同份 `series[code]["hist"]`：1) `excess_stop_loss` 可由 `reason=="stop"` 时 `exit` 与 `stop` 差值精确算出；2) `mfe_R` / `mae_R` 按持仓区间日线 OHLC 计算（须明确标注为日线近似，忽略入场/出场当日盘内先后顺序，并考虑 `roll_events` 价差平移）。 |
| **涨跌停平仓顺延（DEFECT-02）与开仓一字板（DEFECT-01）** | **不改引擎无法消除** | 本试点沿用主引擎现状并在审计报告中以 `known_engine_gaps` 显式披露两项疑似缺陷的影响，不强行在封装层另建第二套回测引擎。 |
| **产物隔离** | **完全可行** | 所有实验结果、trial matrix、审计报告写入 `data/research_audit/pilots/daily_stop_comparison/` 或 `tmp`，不触碰 `execution_rules.json`、`paper_book_latest.json`、`historical_backtest_latest.json`。 |
