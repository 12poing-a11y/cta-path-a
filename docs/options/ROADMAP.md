# 期权研究台 · 路线图

**日期**：2026-11-30（已完成 **F1c** `ea3b9c6` + **O-P1** `66376b3` + **F1d** 盘中采集任务与三类独立定价校验；**O-P2** 已完成；锁定下一刀为 **F2a**）  
**已完成**：阶段 A–E + F1 + F1b + **F1c** + **O-P1** + **F1d**；旁轨 **Vol-V1.4**（已轻量入库 · Shadow only · **结果弱 · 不晋级**）  
**原则**：全程不改 Path-A 正式层（`paper_book` / 正式 BT / seats）；不另建平行 `options_risk/` 目录，统一在 `research/options/` 演进。  
**逐步开放 / 迭代反馈 / 合并总表**：见 `docs/UPGRADE_ITERATIONS.md`（五轨 O/T/A/V/VP）。  
**当前姿态**：**F1d 已落地并注册本机 `14:30 / 14:50 CST` 双次盘中采集 + `15:10` 只读体检任务**；已按日期制定执行时间表（见下「执行时间表」）：**O-P2 已于 11-30 夜提前完成 → 12-07 起按门槛开 F2a 初版 → 12-14 终版**；若某时点体检不达标则顺延，不硬开。  
**R 审计升级旁注（2026-11-25）**：R8 本金 + 极端风险过滤研究已跑完（分支 `r8-equity-filter`，未合入；无组通过预注册标准；正式层未动；后续已冻结候选并提交样本外预注册，长样本数据可行性检查已完成（`archive/R8/LONG_FEASIBILITY_REPORT.md`，只读，27 个品种不能算全部齐全，待磊决定；磊决定后做了主力字面重判与本地数据核对 `archive/R8/MAIN_RECOMPUTE_REPORT.md`，因换月对等比较不为 0 停在等磊；磊选成交量守卫（5%，仅官方路径）后，做了阈值敏感性与 216 天窗口缺口检查（`GUARD_SENSITIVITY_REPORT.md` / `WINDOW_GAP_REPORT.md`，A/B 交易均不受影响），并已提交附录 1 `archive/R8/APPENDIX_1.md`（早于任何长样本运行）；之后实现长样本入口与 C，9 个正式组已跑完：A/B/C 均未通过预注册标准，B、C 均不优于 A，见 `archive/R8/OOS_VERDICT.md`；之后 30 万诊断档已跑（均不适用）、分支已合入 main、收尾前三项只读归因已做（R8_CLOSEOUT.md 附录 A.5：信号层判定无优势，问题在信号层）；管道未实现、shadow 未开，停在等磊看诊断结果），详见 `docs/UPGRADE_ITERATIONS.md` §7；与本期权研究台路线无依赖。  
**官方数据管道（2026-11-26）**：已实现并注册本地计划任务（official_pipeline/，docs/OFFICIAL_DATA_PIPELINE_DESIGN.md 实现记录；价格匹配器已合并最新 `.cache/sina` 快照，2026-11-26 判定 normal，streak 1/5）；**shadow 未开**：需满连续 5 个正常交易日。  
**信号质量评价体系 SQF（2026-11-26）**：设计文档 `docs/SIGNAL_QUALITY_FRAMEWORK.md` 已出（仅设计，未写代码），停在等磊确认门槛、市场状态定义与报警阈值；管道与 shadow 优先级不变。  
**旁轨**：可信度旁轨已完成；**Vol-V1.4 已归档但不晋级**；**VP-1A** 已合 main；**VP-1B-0 只读收件箱已落地（停）**；锁定 **F2**（积样）。后续刀序见总表 §4。

---

## 总览

| 阶段 | 内容 | 状态 | 依赖 |
|------|------|------|------|
| **A** | 审计、设计、OH-01、本路线图 | **完成** | — |
| **B** | Black-76 定价核 + CF/SR/MA 合约规格 | **完成** | A |
| **C** | 日链落盘 + 质量闸；option_compare 缓存过期 | **完成** | B |
| **D** | 卖方信用价差研究回测 + Desk 只读面板 | **完成** | C |
| **E** | 研究纸面台账 + 风险报告 + soft 日报钩子 | **完成** | D |
| **F1** | 活链 Bid/Ask 写入快照（Tq） | **完成** | E |
| **F1b** | 日积活链盘口（快路径+截止时间） | **完成** | F1 |
| **F1c** | 盘口自抹止血 + CF tick=1.0 + 双月(2701/2705)换月防串价 + 14:45 盘中入库 | **完成** | F1b |
| **O-P1** | 美式二叉树 CRR 定价核 + 纯净 OTM 波动率曲面（ATM/25D RR/BF/Rank&Pct/双月期限） | **完成** | F1c |
| **F1d** | 盘中采集落地（本机 14:30/14:50）+ 快照交易日/盘中标签 + 门槛只数盘中 + MA tick=0.5 + Rank/Pct 同口径 + 同刻期货价 + O-P1 独立校验 | **完成** | O-P1 |
| **F2a** | （原 F2 改造）执行成本标定：按虚实度×剩余天数统计实际半价差 vs `settle_discount`；信用价差回测仅描述（n_closed<30 不下结论，封顶 WARN） | **锁定·等样本** | F1d + CF2705 盘中盘口 ≥10 日 |
| **O-P2** | （收窄）CF/SR/MA 单手期货多/空套保成本卡 × 价格/IV 冲击矩阵；可选只读 VP 手工账本；RBU 待定义风险预算 | **完成**（2026-11-30 夜，含动态对冲复制研究） | O-P1 + F1d |
| **O-P3** | 远期事件窗口买方价差/跨式研究 + OTM 拼接 RND 实验 | **延后** | F2a + ≥60 个盘中盘口日 + SQF `trial_ledger` 已实现 |
| **F+** | 全宇宙 / 历史盘口晋升 / 写入正式层 | **延后** | O-P2 + 人工评审 |

```mermaid
flowchart LR
  A[A 审计设计] --> B[B 定价+规格]
  B --> C[C 链存储+质量]
  C --> D[D 信用价差BT]
  D --> E[E 纸面+风险]
  E --> F[F+ 买方/全宇宙]
```

---

## 阶段 B — 基础定价与合约规格（**完成**）

见 `research/options/pricing/black76.py`、`specs.py`、`docs/options/SPECS_CF_SR_MA.md`。

---

## 阶段 C — 链数据与质量闸（**完成** 2026-11-15）

1. [x] `research/options/chain_store.py` + `parse.py` + `quality.py` → `data/options/snapshots/`  
2. [x] 质量闸 OK/WARN/REJECT；无 Bid/Ask → WARN  
3. [x] `scripts/run_options_chain_collect.py`；日报 soft 钩子  
4. [ ] Tq 活链 Bid/Ask 字段扩展 → **挪到 F+**（报价未稳）  
5. [x] `option_compare` hist/months 缓存带 `fetched_at`，24h 过期  

**实测**：CF 6 日 / SR 1 / MA 1 快照已落盘（gamma raw 缓存）。

---

## 阶段 D — 卖方信用价差研究回测（**完成** 2026-11-15）

1. [x] `strategies/credit_vertical.py`：选腿、settle_discount / bid_ask  
2. [x] `backtest/engine.py` + `metrics.py`；产物 `data/options/backtests/credit_vertical_latest.json`  
3. [x] `desk/options_research_panel.py` 挂在「期权机会」页  
4. [x] 无未来函数：出场日必须严格晚于入场日（单测）  

**实测（settle_discount）**：n_closed=5，win=0.4，state=**WARN**。

---

## 阶段 E — 研究纸面与风险（**完成** 2026-11-15）

1. [x] `data/options/paper_trades/ledger.jsonl` 幂等指纹  
2. [x] `risk_report.py` → `data/options/risk_reports/latest.json`  
3. [x] 状态：`RESEARCH` / `WARN` / `PAPER_CANDIDATE`（人工）  
4. [x] `daily_update` soft：链采集 + BT + 风险报告，失败不挡 Path-A  

---

## 阶段 F1 — 活链 Bid/Ask（**完成** 2026-11-15）

1. [x] `tqsdk_client.quote_bid_ask` + 链行写入 `买价`/`卖价`/`bid`/`ask`  
2. [x] `parse.normalize_leg` 识别盘口；Tq 无 CZCE 码时用 期权类型+行权价  
3. [x] `chain_store.build_from_tq_live`；`run_options_chain_collect.py --tq-live`  
4. [x] 有盘口的快照质量可为 OK；**历史 settle BT 仍 WARN**（无历史盘口不晋升）  

## 阶段 F1b — 日积活链盘口（**完成** 2026-11-15）

1. [x] 快路径：`compute_iv=False` + `overall_deadline_s`（避免挂死）  
2. [x] `accumulate_live_bidask`；`--tq-live-only` / `--deadline`  
3. [x] `daily_update` soft 挂载（45s/品种）  

```bash
python scripts/run_options_chain_collect.py --codes CF --tq-live-only --deadline 45
```

## 阶段 F1c — 盘口自抹止血 + 双月换月防串价 + CF tick 修正（**完成** 2026-11-30）

**背景（GPT 双引擎 V1.0 审计发现）**：① `daily_update.py` 先跑 `collect_code_from_cache(limit=5)` 会用无盘口缓存覆写并抹掉前 5 日已采集的 Tq 活链 Bid/Ask；② `specs.py` 将 `CF.option_tick` 误写为 `5.0`（郑商所真实规则为 `1.0` 元/吨）；③ `CF2701` 期权 `2026-12-11` 到期（郑商所现行规则：前月 15 日含前倒数第 3 个交易日，非 GPT 引用的旧规第 3 个交易日），单月存储与回测存在跨合约串价风险；④ `daily.yml` 未将 `data/options/` 入库且 `15:30` 已闭市。

1. [x] `chain_store.merge_preserve_bid_ask` + `write_snapshot`：已有盘口快照绝不被日终无盘口重建抹除，仅合并补齐 `settle/oi/volume/exchange_iv`  
2. [x] `specs.py` 修正 `CF.option_tick = 1.0`  
3. [x] 按合约分目录存储 `data/options/snapshots/<CODE>/contracts/<CONTRACT>/<YYYY-MM-DD>.json`（兼容顶层读取），动态调度主力+次主力双月（`2701`+`2705`，到期前 7 日主路径自动切 `2705`）  
4. [x] `credit_vertical` + `backtest/engine.py` + `upgrade_gate.py` 强制同合约边界（禁止 `2701` 开仓 `2705` 平仓，禁止跨合约拼凑 F2 天数门槛）  
5. [x] `daily.yml` 补 `data/options/` 入库 + 新增 `.github/workflows/options_bidask_intraday.yml`（工作日 `14:45 CST` 盘中采集双月活链盘口）  

## 阶段 O-P1 — 美式二叉树定价核与去美式化 OTM 风险曲面（**完成** 2026-11-30）

1. [x] `research/options/pricing/american_tree.py`：128 步 CRR 美式期货期权树 + Black-76 欧式控制变量（Hull-White CV），提供 `american_price` / `early_exercise_premium` / 无折点树内节点 `american_greeks` / `american_implied_vol` / `deamericanize_quote`  
2. [x] `research/options/volatility/iv_surface.py`：活链快照强制隔离盘中 `mid(live_underlying_last)` 与盘后无盘口 `settle`（消除 `2026-11-23` 实值腿时间戳错配引发的 `14/60 FAIL`）  
3. [x] `research/options/volatility/otm_surface.py`：虚值拼接（`K<F` Put + `K>F` Call + ATM 均值）+ 去美式化欧式等价单调性/蝶式凸性无套利硬门禁（违例拒绝平滑拟合并降级 `RAW_POINTS_ARB_VIOLATION`）+ PCHIP 总方差插值（严禁翼部外推）  
4. [x] 偏度/尾部与期限指标接入 `daily_vol_report.py`：`atm_iv`、`put_25d_iv`、`call_25d_iv`、`put_10d_iv`、`call_10d_iv`、`rr_25d`、`bf_25d`、`downside/upside_risk_premium`、严格无前视分离的 `iv_rank` vs `iv_percentile`、同日双月 `term_structure`  

**实盘快照核验（2026-11-30，`write=False`）**：CF（`atm=10.92%`, `rr_25d=-0.51%`, `bf_25d=+1.02%`, `PASS`）、SR（`atm=11.61%`, `rr_25d=+0.15%`, `bf_25d=+1.04%`, `PASS`）、MA（`atm=48.48%`, `rr_25d=-1.21%`, `iv_rank=29.6%` vs `iv_percentile=64.0%`, `PASS`）。

## 计划复评（2026-11-30 晚）· 新增 F1d、改造 F2/O-P2

复评用落盘采集时间、GitHub 定时实际触发时间、报价小数位与 IV 缓存字段检验原计划前提，发现：

1. **P0 盘中采集不可达**：`daily.yml` 定时 15:30 CST，近 8 次 schedule 实际触发于次日 00:18–03:25 CST；`options_bidask_intraday.yml` 同样依赖 GitHub cron，采到的会是收盘后盘口。  
2. **P0 门槛计数虚高**：CF 的 2 个盘口日分别为 11-15（周日 18:38）与 11-30（17:43），均为收盘后；`asof` 取本机日期而非交易日。严格按“交易日盘中”口径，CF/SR/MA 有效盘口日均为 0。  
3. **P0 MA tick 错配**：`specs.py` 写 `MA.option_tick=1.0`，11-30 MA 买价 69 个中 33 个为 x.5 → 应为 0.5（F1c 承诺核对 SR/MA 时漏核）。  
4. **P1 Rank/Pct 口径混用**：当前值为本仓去美式化 ATM IV，历史为交易所成交量加权全链 IV（`czce_vw`）；CF 的 Rank=0/Pct=0 是假信号。  
5. **P1 时间戳隔离空转**：落盘快照无同刻期货价，合并逻辑以结算价回填，期权 mid 实际配结算价 F。  
6. **P1 O-P1 单测自洽循环**：缺收敛、BAW、交易所逐腿隐波三类独立校验。  
7. **P2 产出定义**：10 日盘口的信用价差回测无统计意义；Path-A SUSPENDED 下 O-P2 无真实持仓可压测 → F2 改 F2a 成本标定，O-P2 改单手套保成本卡。

**时间线**：F1d 已于 11-30 晚落地并注册本机 `CTA_Options_Intraday_1430` / `1450` 计划任务 → 12-01 起采集 `2701+2705` 双月盘中盘口 → 12-04 主路径自动切 2705（2701 采至 12-11，标 `near_expiry=true` 不进门槛）→ 每日盘中采集零失败时 CF2705 于 12-14 满 10 日，现实估计 12-15～12-17 可开 F2a。

## 阶段 F1d — 本机盘中采集 + 会话/临近到期硬闸 + MA tick=0.5 + O-P1 三类独立校验（**完成** 2026-11-30）

1. [x] `research/options/install_tasks.py`：注册本机计划任务 `CTA_Options_Intraday_1430` 与 `CTA_Options_Intraday_1450`（工作日 `14:30/14:50 CST`，`StartWhenAvailable=false` + `--min-session intraday`）；`.github/workflows/options_bidask_intraday.yml` 降为云端兜底（`--min-session night_session`，跳过盘后 cron 延迟）  
2. [x] `research/options/session.py` + `chain_store.py` + `upgrade_gate.py`：快照打 `session_state` / `trading_day` / `quote_lag_s` / `near_expiry`（`DTE <= 7`）；合并逻辑按 `session_rank` 禁止盘后覆盖盘中；`F2a` 门槛严格只计同合约 `intraday` 且 `not near_expiry`  
3. [x] `specs.py` 修 `MA.option_tick = 0.5`，并在 `tests/test_options_f1d.py` 用全库实盘快照校验 `CF/SR/MA` 全部报价均为 `option_tick` 整数倍  
4. [x] `tqsdk_client.py` + `otm_surface.py`：同步记录同刻期货 `bid/ask/last/quote_time`；缺同刻期货价时仍取期权 `mid(bid,ask)` 但强制降级 `DEGRADED`（`mid_vs_settle_F`）；`czce_vw` 与本仓盘中 `ATM IV`（满 60 日启用）严格同口径自比  
5. [x] `tests/test_options_f1d.py` 三类独立基准校验通过：① `N=128 vs N=2048` 树收敛误差 `≤ 0.1 tick`；② 独立 Barone-Adesi & Whaley (1987) 二次解析近似核对一致；③ 对照郑商所 `2026-11-27` 官方结算 `exchange_iv` 与 `delta`，三品种近月平值带隐波中位绝对误差仅 `0.04–0.08` 个波动率百分点（`4–8 bps`）、Delta 中位误差 `0.0003–0.0006`  

## 执行时间表（2026-11-30 制定 · 按日期执行）

**总则**：一次只开一刀；每个时点先跑只读体检，不达标就顺延不硬开；硬围栏不变（不写 `paper_book` / 正式 BT / `seats`）；推送 `main` 仍逐次授权。F2a 门槛按 `upgrade_gate` 现定义：**同合约、非临期、`intraday`** 且（`CF≥10` **或** `CF/SR/MA` 各 `≥5`）。

| 日期（CST） | 时点 | 动作 | 通过条件 / 产物 | 不通过则 |
|---|---|---|---|---|
| 12-01 周二 | 14:30 / 14:50 | 本机计划任务首次盘中采集 `2701+2705` | 6 个合约（3 品种×2 月）快照 `session_state=intraday`、有盘口 | 当晚排查 Tq 凭证 / 机器是否在线 / 休眠；不补采盘后簿冒充 |
| 12-01 | 15:10 | 计划任务 `CTA_Options_Health_1510` 只读体检 → `data/options/intraday_health_latest.json` | `ok=true`；`2705` 盘中日计数 1 | 退出码非 0 则顺延计数，次日同法复检 |
| ~~12-02～12-03~~ | — | **O-P2 已于 11-30 夜提前完成（用户明示）**；原计划：开 O-P2（收窄版）：CF/SR/MA 单手套保成本卡 × 价格/IV 冲击矩阵，只读；定价用 O-P1；`RBU` 不做（待你定义风险预算） | `tests/test_options_op2.py` 绿；`data/options/op2/` 只读产物；不碰 VP/`paper_book` | 体检连续失败则暂缓 O-P2，先修采集 |
| 12-04 周五 | 15:10 | 换月核对：`2701` `DTE≤7` → `near_expiry=true`；主路径切 `2705`；`2701` 停止计入门槛 | 体检显示 `2701 near_expiry=true`、`2705 is_primary=true` | 修 `primary_option_month` 后补测 |
| 12-07 周一 | 15:10 | **门槛检查 ①**（`2705` 满第 5 个盘中日；`CF/SR/MA` 各 ≥5 分支） | `gate.ready=true` → 开 **F2a 初版**（半价差标定，描述性，不下结论） | 不够则顺延至下一交易日再查 |
| 12-08～12-10 | — | F2a 初版收口 + 文档同步；之后停 | `tests/test_options_f2a.py` 绿 | — |
| 12-11 周五 | 15:30 | `CF2701` 等摘牌核对：停采 2701、确认 2705 仍连续 | 体检 `2701` 不再要求；`2705` OK | 补采日志审计 |
| 12-14 周一 | 15:10 | **门槛检查 ②**（`CF2705` 满第 10 个盘中日） | `CF≥10` → F2a 终版重跑（样本翻倍，仍封顶 WARN；`n_closed<30` 不下结论） | 顺延 |
| 12-15 之后 | — | 停步评审：是否开 O-P3 前置（需 `≥60` 盘中日 + SQF 台账已实现，约 2027-02 底）；`F+` 仍封闭 | — | — |

**日常（每交易日自动）**：14:30 / 14:50 采集 → 15:10 体检；你不需要手动操作。机器须保持开机、已登录、`.env.tqsdk` 有效。
**不会自动发生**：推送 `main`、写 Path-A 正式层、开 O-P3 / F+、定义 `RBU` 风险预算。



- **吸收**：A/B 双引擎隔离；**O-P1** 美式 CRR 树 + 去美式化 OTM 曲面（`ATM/25D RR/BF/Tail Premium/IV Rank vs Pct/双月期限`）；**O-P2** 期货+期权全重定价压力测试 + `RBU` 风险预算 + 三对冲结构成本效率对比（只读）。  
- **拒绝**：新建平行顶层 `options_risk/` 目录；围绕单一 `CF2701` 写死配置；无结构化数据源的 B4 基本面概率代码化；郑商所旧到期日公式。  
- **延后（O-P3）**：事件窗口有限风险买方结构（须预登记 SQF `trial_ledger.jsonl`）与 `[10Δ, 90Δ]` OTM 拼接 RND。

## 阶段 F+ — 仍延后

| 项 | 为何延后 |
|----|----------|
| 历史 Bid/Ask 回测与状态晋升到 PAPER | 日积刚起步，无长史；策略上限仍 WARN |
| 买方引擎 / 跨式 / 日历 | 阶段一先卖方 |
| 全品种扫描 | CF/SR/MA 样本仍薄 |
| 写入 Path-A `paper_book` / 替换 seats | 审计禁止，需人工决议 |
| Gamma Flip / VRP 当交易信号 | 语义不足 |

---

## 常用命令

```bash
python scripts/run_options_chain_collect.py --codes CF,SR,MA
python scripts/run_options_credit_bt.py --codes CF,SR,MA --ingest-paper
python -m pytest tests/test_options_pipeline.py tests/test_options_black76.py -q
```

---

## 与观察模块

| 模块 | 状态 |
|------|------|
| `option_hedge` Synthetic | 保留；OH-01 已修 |
| `gamma_wall` | 保留；共享 black76 |
| `desk/options_panel` | 保留 Synthetic；研究面板另建 |

## 相关研究轨（非本 ROADMAP 主刀，见总计划）

| 轨 | 状态 | 说明 |
|----|------|------|
| 套利影子 V1.1–V1.3 | **观察** | 不晋级；细则 `docs/ARBITRAGE_VOLATILITY_UPGRADE.md` |
| Gemini TVS / 波动率协同模拟 | **观察** | 不写 `position_rules`；审计见 `gemini_scheme_sim_audit_latest.json` |
| Vol-V1.4（定价/Greeks/Shadow） | **已归档 · 不晋级** | 结果弱；规格头注禁止作交易/F2 依据；V1.5+ 仍封闭 |

