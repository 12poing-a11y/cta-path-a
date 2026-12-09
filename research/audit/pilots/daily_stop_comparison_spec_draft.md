# P1 试点预注册规格：日频 Path-A 持仓止损方式对照（已锁定 `train + validation` 预注册）

> **状态**：`preregistered_train_val_only`（样本切分与 3 项开跑前补充已获批准并冻结，**仅允许运行 `train + validation`，最终 OOS `2025-08-21 .. 2026-12-09` 锁定严禁访问**）。
> **适用范围声明**：本试点明确采用 `mode="base"`、关闭 `carry_bypass`、`no_minute=True`、完全离线运行。**结论仅适用于 20/60 趋势入场，不代表带席位过滤的正式 Path-A；将来运行 OOS 时必须沿用同一口径。**
> **边界约束**：不修改任何现有正式代码/配置/workflow；产物只写 `data/research_audit/pilots/daily_stop_comparison/`；不提交结果到 `approved/`；结果出来后不调参重跑、不改 Spec 重跑。

---

## 1. 样本区间与 OOS 硬守卫（已确认）

- **Warmup（60 交易日）**：`2019-12-06 .. 2020-03-09`
- **Train（60%，993 交易日）**：`2020-03-10 .. 2024-04-11`
- **Validation（20%，331 交易日）**：`2024-04-12 .. 2025-08-20`
- **最终 OOS（20%，331 交易日，锁定禁止访问）**：`2025-08-21 .. 2026-12-09`
- **硬守卫**：运行时强制校验任何进入计算的 bar 日期不得 `> 2025-08-20`，一旦违规立即抛错中止。Train 与 Validation 严格分开报告，不合并。

---

## 2. 实验设计、对照组与开跑前 3 项补充

1. **`target` 解耦（方案 A，已锁定）**：关闭固定止盈（哨兵 `target_dist = 1e6 × ATR14`，`option_hedge = False`），仅保留止损与趋势失效收盘平仓；`n_trials = 15`；方案 B 留待 R9。
2. **15 个预注册变体**：
   - **C1 固定距离（4 变体）**：按品种仅用训练集 `2020-03-10 .. 2024-04-11` 中位 `ATR14` 换算并取整至 `tick`：`C1_tight`（0.6×）、`C1_mid`（1.0×）、`C1_wide`（1.5×），以及 `C1_pct2`（入场价 2.0%）。
   - **C2 ATR 动态（7 变体）**：`k × ATR14`，`k ∈ {0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0}`；必须汇报**相邻 `k` 值稳定区间**，不可只报最优点。
   - **C3 因果结构止损（4 变体）**：复用 `lab/lsp/levels.py::detect_swing_levels`（仅 `confirmed_index <= i`），`swing_k ∈ {2, 3}` × `buffer ∈ {0.0, 0.25} × ATR14`；无已确认结构位或 `< 0.4×ATR14` 或 `> 3.0×ATR14` 一律**跳过不截断**，上下限 `0.4 / 3.0` 锁定不调。
3. **补充 A（C3 主结论口径）**：C3 与 C1/C2 的对比以 **15 变体共同交易子集（intersection）** 为主结论；全样本结果仅作参考；报告每组 C3 的跳过笔数、占比与原因分类。
4. **补充 B（主结论层）**：**信号层（1-lot、`signal_layer=True`、`compound=False`、`no_minute=True`）为主结论**；组合层（现行 Path-A 组合帽 + `compound=True`）仅作“放进真实组合后的效果”参考，且明示组合层入场集合非单变量对照（受 `ENG-02/03/04` 影响）。
5. **补充 C（换月止损单独统计与连续价复权证据）**：
   - **证据**：`.cache/history/{CODE}0.json` 为新浪**未复权**原始连续合约名义价；`research/data_quality/adjusted.py:1-22` 仅在 `main_map` 可用时剔除信号层换月跳空，而 `2024-09-04` 之前无本地单月交割合约缓存，因此整个 `train` 与 `validation` 前段均运行在未复权连续代理价上。
   - **统计与敏感性**：单独统计每变体在换月日（`2024-09-04` 起为精确 `main_map` 切换日含 `roll_open_gaps_through_stop`；此前为连续代理疑似换月跳空日：`|open_d - prev_close| >= 1.0×ATR14` 且 `|ΔOI|/OI >= 10%`）触发的止损笔数、占比、盈亏与 `excess_stop_loss`，并在主结论中另给**剔除换月日止损**后的敏感性结果。

---

## 3. 登记门禁、入场一致性门禁与评价指标

- **先登记、后验门禁、再运行**：先通过 `experiment_ledger.register_structured_experiment` 登记 `experiment_id`、`n_trials=15`、`sample`、`data_snapshot_id`、`config_hash`、`cost_model_version`（返回 `INCOMPLETE` 则中止）；再在全 27 品种 `train+validation` 上运行入场一致性校验（不通过立即中止不出结果）。
- **成本三档**：Base / Stress / Extreme（读 `research_cost.json`）；仅 Base 成立判 `CONDITIONAL`。
- **分项指标（禁止单一总分）**：期望值（元/笔与 R）、胜率、平均盈亏、最大回撤与恢复天数、最大连亏、止损触发率、`initial_risk_R` / `mfe_R`（日线近似）/ `mae_R`（日线近似）、`excess_stop_loss`、Stop Quality 分项、DEFECT-02 顺延敏感性扣减（严格一字板 7%/5% 与收盘封板上界，全局 7% 标为“未确认”）、分层（品种/板块/入场前 ATR 波动四分位）、Walk-forward 窗口胜率与 H1 检验、PSR / DSR（取 `max(15, n_trials_census)` 与 `N_eff`）/ PBO、以及 Auditor 分项状态。
