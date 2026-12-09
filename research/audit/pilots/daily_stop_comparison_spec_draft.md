# P1 试点预注册草案：日频 Path-A 持仓止损方式对照（DRAFT — 日期待用户确认，尚未运行）

> **状态**：`draft`（已按 5 项决策与 2 项开跑前补充更新，**样本起止日期待用户确认后才允许登记并运行 `train + validation`**）。
> **范围**：聚焦**日频 Path-A 持仓**的止损方式单变量对照（日内逐 bar 止损推迟至引擎具备逐 bar 能力之后）；本轮**只跑 `train + validation`，不触碰最终 OOS**。
> **边界约束**：不修改 `historical_backtest.py`、`book_core.py`、`signal_core.py`、`execution_rules.json`、`universe.json`、`paper_book_latest.json`；运行产物仅写 `data/research_audit/pilots/daily_stop_comparison/` 或临时目录；`data/research_audit/approved/oos_access_log.jsonl` 受 git 追踪。

---

## 1. 已定案的实验设计（基于 5 项决策）

1. **`target` 解耦 — 锁定方案 A**：
   - 关闭固定止盈目标位，出场仅保留**止损**与 **Path-A 现有趋势失效收盘平仓**（`r20/r60` 不再同向）。
   - 不改引擎，通过包装器将 `target` 设为不可达哨兵（`target_dist = 1e6 × ATR14`），并固定 `option_hedge = False`。
   - 方案 B（锁定 `1.6×ATR14` 止盈）留待 R9；本试点预注册 **`n_trials = 15`**。
2. **对照组与参数网格（共 15 变体）**：
   - **C1（固定距离，4 变体）**：按品种仅使用**训练集**中位 `ATR14` 换算并取整至 `tick`（至少 1 tick）：`C1_tight`（0.6×）、`C1_mid`（1.0×）、`C1_wide`（1.5×）及固定 `2.0%` 入场参考价距 `C1_pct2`。
   - **C2（ATR 动态，7 变体）**：`k × ATR14`，`k ∈ {0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0}`（roll-free adjusted `ATR14`，仅含 T 日及以前已完成日线）。
   - **C3（因果结构止损，4 变体）**：复用 `lab/lsp/levels.py::detect_swing_levels` 提取仅满足 `confirmed_index <= i` 的日线分形前低/前高，网格 `swing_k ∈ {2, 3}` × `buffer ∈ {0.0, 0.25} × ATR14`。
3. **C3 跳过规则与共同交易子集**：
   - 入场日无已确认有效结构位、或 `stop_dist < 0.4 × ATR14`、或 `stop_dist > 3.0 × ATR14` 时，**一律跳过该笔信号，不截断**。
   - 强制报告每组 C3 变体的**跳过笔数、跳过占比**及原因分类（`no_confirmed_level` / `below_min_stop_atr` / `above_max_stop_atr`）。
   - 除全样本外，必须在 **C1 / C2 / C3 全部 15 变体的共同交易子集（intersection）** 上额外输出一套公平对照结果。
4. **样本区间（`待用户确认`，仅跑 `train + validation`）**：
   - 基于本地 27 品种完整共同覆盖区间（`2019-12-06 .. 2026-12-09`，扣除 60 日 warmup 后 1,655 有效交易日），建议按约 60/20/20 切分：
     - Warmup（60d）：`2019-12-06 .. 2020-03-09`
     - Train（60%，993d）：`2020-03-10 .. 2024-04-11`（**待用户确认**）
     - Validation（20%，331d）：`2024-04-12 .. 2025-08-20`（**待用户确认**）
     - 最终 OOS（20%，331d）：`2025-08-21 .. 2026-12-09`（**本轮严禁访问**，后续访问须登记至 `data/research_audit/approved/oos_access_log.jsonl`）
   - Walk-forward 施加 `purge_bars = 5`、`embargo_bars = 5` 与窗口内参数冻结校验。
5. **成本三档、分层与分项评价指标（禁止单一总分）**：
   - 直接读取 `research_cost.json`（Base / Stress / Extreme）；仅 Base 成立而 Stress 失效判 `CONDITIONAL`。
   - 按品种、板块、入场前波动状态四分位、以及 C1/C2/C3 共同交易子集分层报告。
   - 指标涵盖：净/毛期望值（R）、胜率、均盈亏（R）、总收益、最大回撤与恢复天数、最大连亏、止损触发率、C3 跳过统计、`initial_risk_R` / `mfe_R` / `mae_R`、`excess_stop_loss`（跳空超损）、Stop Quality 分项、DEFECT-02 封板顺延敏感性扣减，以及 PSR / DSR（`n_trials >= 15` 与 `N_eff`）/ PBO。

---

## 2. 入场一致性断言与双层并跑机制

- **引擎交互核查结论（详见 `research/audit/pilots/entry_consistency.py::ENGINE_STOP_TARGET_ENTRY_INTERACTIONS`）**：
  - `target` / `reward_rr` 不参与任何入场过滤、排序或选股；设哨兵值仅改变持仓时长。
  - `stop_dist` 会通过 4 个环节影响入场集合：① `signal_core.py:77-88, 285-287` 的 `lots == 0`（`lots0`）丢弃；② `position_rules.py:159-275` 的名义暴露/ATR 风险帽缩放与 refill/topup；③ `historical_backtest.py:1635-1643, 1782-1804` 的持仓槽位占用与复利权益路径依赖；④ 实测发现即使在 `signal_layer=True` 下，若保留 `compound=True`，`historical_backtest.py:1635-1636` 仍会使 `day_risk` 随各变体盈亏漂移并触发 `lots0` 差异。
- **双层并跑口径**：
  1. **信号层（`long_sample={"signal_layer": True, "no_minute": True, "skip_contract_overlay": True}` + `compound=False`）**：包装器先调用真实 `signal_core.path_a_candidate(stop_atr_mult=0.8)` 锁定基线入场资格，再替换止损与哨兵 `target`。**开跑前门禁断言**：11 个 C1/C2 变体与 baseline 100% 逐笔一致（`extra=0, missing=0`）；4 个 C3 变体为严格子集（`extra=0`）。已在 5 品种早期训练小样本（`2019-12-06..2021-06-30`，不计入 `n_trials`）实测通过（481/481 严格一致，`target_exits=0`）。
  2. **组合层（现行 Path-A 组合帽 + `compound=True`）**：完整保留按变体 `stop_dist` 重算 `lots` 与组合帽交互，单列 `lots0` 丢弃笔数与路径依赖差异。

---

## 3. 已知引擎缺口与限制（`known_engine_gaps`）

1. **`DEFECT-01`（开仓侧未传 `prev_close/limit_pct`）**：`historical_backtest.py:401-430`；`train+validation`（27 品种、35,745 品种-日）统计显示严格一字板开仓仅占基线组合层 `0.166%`（1/604）、信号层 `0.022%`（2/9,163）。历史逐日/品种/交易所临时扩板 `limit_pct` 数据源为**未确认**（仅仓库默认 `delivery_rules.json:8 = 0.07`）。
2. **`DEFECT-02`（平仓/止损侧无涨跌停顺延）**：`book_core.py:374-386`、`wyckoff_pullback.py:442-468`；`train+validation` 严格一字板下基线组合层仅 1/604（`0.166%`，顺延估算 `-1,900` 元），信号层跨 C1/C2/C3 为 `0.12%–0.26%`（均摊 `-1.1 ~ -2.5` 元/笔），方向均为负向（主引擎略乐观）。试点报告须附顺延敏感性扣减。
3. **`mfe_R` / `mae_R` 日线近似**：`book_core.py:486-509` 原生不输出 R 过程字段；后处理脚本可精确计算 `excess_stop_loss`，但 `mfe_R` / `mae_R` 仅能基于持仓期日线 OHLC 近似（忽略入场/出场当日盘内先后顺序）。
4. **组合风险帽按 ATR 计算**：`position_rules.py:163-167` 的 8% 组合风险帽按 `Σ(lots×ATR×mult)` 计算而非自定义 `stop_dist`，由双层并跑隔离。
5. **`experiment_ledger.py` 重定向限制（`LIMIT-01`）**：不改 `research_experiment.py` 前提下对 `LOG_DIR` 的重定向已加进程内 `threading.RLock` 与目标路径断言，但同一进程内不得绕过包装器并发读写 `research_experiment.LOG_DIR`。
