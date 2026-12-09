# Wind 全样本 CTA 报告 × 研究台对账与本地核验清单

**日期**：2026-12-09（Asia/Shanghai）  
**性质**：只读审计 + 本地核验清单。**不**重跑 Wind 数据；**不**开新升级刀；**不**写 Path-A 正式 `paper_book` / 正式 BT 晋级 / seats。  
**外部报告摘要**（磊 余 收到的 Wind 全样本 CTA）：32 主力连续、2014–2026、收盘信号次日开盘成交、单边 3bp、12 指标（9 趋势 + RSI/布林反转 + 量仓/价仓）、单品种+组合、t 检验约 13/384 显著、任意 5 年持有期金/铁矿/锌/豆粕为正、MA20/60+MACD 等权组合 Sharpe≈0.65 / MDD≈−11.9% / 12 年中 11 年正、30 参数稳健性扫描。

---

## 1. 结论先行

| 维度 | 研究台现状 | 与 Wind 报告对齐度 |
|------|------------|-------------------|
| 成交时点 | 正式层 **T 收盘算信号 → T+1 开盘成交**（`fill_price=next_open`） | **一致** |
| 成本 | Path-A：**1 跳滑点 + 品种手续费**（base/stress/extreme）；袖套代理：**单边 3bp** | **部分一致**：3bp 仅在 lab/代理袖套；正式层不是固定 3bp |
| 主信号 | Path-A **r20/r60 同向动量**（门槛 4%/6%）+ ATR 止损/止盈 | **不一致**：不是 Wind 的 12 指标库 |
| 指标库 | 观察层有 MA20/60、SuperTrend、EMA 交叉、OI 过滤、vnpy 日线降采样 RSI/布林等 | **碎片化**：无统一 12 指标 × 品种全网格 |
| 显著性 | PSR / DSR / PBO / walk-forward 折（`lab/validation/`） | **替代框架**：无经典 t 检验 384 组合流水线 |
| 持仓期 / 买入持有 | **无**任意 N 年 buy-and-hold 面板脚本 | **缺口** |
| 等权组合 MA+MACD | **无**该策略回测 | **缺口**（最近似：tech_score 展示 MA；lab OOS 等权 mom20/60 烟雾） |
| 样本窗 | 正式 KPI ≈ **2026 一年窗**；长样本设计 **2016–2025**（R8）；lab OOS 切 **IS≤2021 / OOS≥2022** | **不一致**：Wind 2014–2026；云端无 Wind |
| 品种池 | `universe.json` **27** 个（含 observe 袖套） | **不一致**：Wind 32；缺 ZN/HC/AP 等 |

**总判读**：成交时点可直接对照；成本与显著性要用「映射」而不是「复读」；Wind 的指标网格、5 年持有期、MA+MACD 组合 **不能**用现成一键脚本复现——本地核验应以 Path-A 正式口径 + lab 3bp/5bp 代理 + OOS/WF 为主，Wind 数字仅作观察假说。

---

## 2. 能力对账矩阵

### 2.1 指标 / 信号

| Wind 声称 | 仓库实现 | 路径 | 备注 |
|-----------|----------|------|------|
| 9 类趋势指标全网格 | **未实现**为统一库 | — | Path-A 正式只有 r20/r60 |
| RSI / 布林反转 | **部分**（研究/适用性） | `lab/scripts/run_vnpy_cta_applicability.py`（`AtrRsiStrategy` / `BollChannelStrategy`，日线降采样） | 非 Wind 参数；非正式层 |
| OI + 价格 | **部分** | `path_a_filters.oi_reason`；`entry_filter=oi`（研究模式） | 正式默认 `seats`，base 模式不读 OI |
| MA20 / MA60 | **观察展示** | `desk/tech_score.py`（价相对 MA20/60、重叠） | 不计分晋级 |
| MACD | **未找到**可交易实现 | — | 无 MACD 信号/回测模块 |
| EMA 交叉 | Shadow | `ema_cross.py` + `scripts/shadow_ema_cross.py` | 研究模拟 |
| SuperTrend | 观察 + Shadow | `supertrend.py`；`desk/tech_score.py`；`scripts/shadow_supertrend.py` | 非正式 |
| 消融 / 组合扫描 | 代理因子消融 | `scripts/strategy_indicator_ablation.py` | CWFT/短趋势等，**不是** Wind 12×32 网格 |
| Path-A 参数扫 | 止损×RR×门槛 | `param_sweep.py`；`--rr-grid` | 远小于 384 / 30-param Wind 扫描 |

### 2.2 成本 / 成交 / 复权

| 项 | 研究台 SSOT | Wind | 差异 |
|----|-------------|------|------|
| 成交 | `universe.json` → `backtest.fill_price=next_open`；`execution_rules.json`；`research_cost.json` → `path_a_fill` | 收盘信号、次日开盘 | 对齐 |
| 可用性滞后 | `availability_lag_days=1`（席位/升贴水） | 报告未强调席位 | Path-A seats 路径多一截滞后 |
| Path-A 成本 | 滑点 `slippage_ticks`（base=1）+ `fee_yuan`/`fee_rate`；情景 base / stress(×2 tick, fee×1.25) / extreme | 单边 **3bp** | 单位不同；不能把 3bp 当成正式 KPI |
| 代理袖套成本 | `research_cost.json` → `sleeve_proxy.cost_bps_one_way=3.0`；`lab/scripts/run_oos_vs_path_a.py` 同口径 | 3bp | **对齐 lab 代理** |
| 5bp 敏感性 | **无一等公民情景** | （建议核验） | 见清单 §4.3：临时改 `cost_bps_one_way` 或手工对照 |
| 价格序列 | 主力连续为主；长窗缺合约级换月复权（见 `archive/R8/LONG_COVERAGE_REPORT.md`） | Wind 主力连续 | 长窗假跳空风险双方都有；实现细节不同 |
| 评估起点 | 正式 `historical_backtest_latest.json` 约 **2026-01 → 2026-11**；R8 长样本设计 **2016**；lab IS 自 **2015** | **2014** | 起点不同；2014 年部分品种缓存更晚 |

### 2.3 统计 / 组合 / 持仓期

| Wind 声称 | 研究台 | 路径 |
|-----------|--------|------|
| t 检验 ~13/384 | **无**等价 t 检验网格 | 用 `lab/validation/` PSR/DSR/PBO 替代；`lab/scripts/run_pbo_path_a.py` |
| Walk-forward OOS | **有**（折 Sharpe + 冻结 OOS 窗） | BT 结果 `validation.walk_forward`；`lab/validation/walk_forward.py`；`lab/config/oos_split.json`；`lab/scripts/run_oos_vs_path_a.py` / `run_oos_smoke.py` |
| 任意 5 年 buy-and-hold | **缺口** | 无脚本；勿用 Path-A 短持仓 `avg_held` 冒充 |
| MA20/60+MACD 等权组合 | **缺口** | — |
| 稳健性 30 参数 | Path-A 有限扫参 | `param_sweep.py`、archive `rr_grid`；**不是** Wind 30-param |

### 2.4 数据与品种

| 项 | 现状 |
|----|------|
| 云端 | **无 Wind**；本清单要求本机明日有行情源后再跑 |
| 正式池 | 27：`MA V EG M FG EB TA SA PP L JD P RB FU CF BU RU AG SP SR` + observe `AU CU AL NI I JM SS` |
| Wind 报告提名但池外 | **ZN（锌）、HC（热卷）、AP（苹果）** 等不在 `universe.json` |
| 池内可对照提名 | **AU、I、M、CU、P、RB**（金/铁矿/豆粕/铜/棕榈/螺纹） |

---

## 3. 长期观察品种短名单（观察-only）

**纪律**：下列品种仅作 **观察名单**（desk / shadow / 手记），**不得**据此改 `universe.json` 正式门槛、不得写 `paper_book`、不得当晋级证据。Wind 全样本多重试错（384 组合）后挑出的「显著」名次有过拟合风险；持仓期分析是 **β/漂移**，不是 Path-A 短持仓 CTA alpha。

### 3.1 持仓期候选（报告：任意 5 年持有为正）

| 优先级 | 代码 | 名称 | 池内？ | 理由 | 观察caveat |
|--------|------|------|--------|------|------------|
| A | AU | 沪金 | 是（observe） | 5y 持有期为正；与风险偏好/美元宏观相关 | 合约乘数大；observe 袖套，非 20 万执行主仓 |
| A | I | 铁矿石 | 是（observe） | 同上 | 黑色景气周期；换月与贴水结构敏感 |
| A | M | 豆粕 | 是（正式池） | 同上 | 农产品季节性；持仓期 ≠ 趋势短打 |
| B | ZN | 沪锌 | **否** | 报告持仓期候选 | **未入池**：只能 Wind/外源旁路观察，勿假装 Path-A 可交易 |
| B | CU | 沪铜 | 是（observe） | 报告列为持仓期候选族 | 与 AU 同属有色；板块去重下难同时进正式 TopN |

### 3.2 指标/交易性候选（报告点名）

| 代码 | 名称 | 池内？ | 用途 | caveat |
|------|------|--------|------|--------|
| HC | 热卷 | **否** | 指标表现候选 | 池外；与 RB 高度相关，勿双计 |
| P | 棕榈油 | 是 | 指标候选 | 正式池农产品；流动性与夜盘跳空 |
| AP | 苹果 | **否** | 指标候选 | 池外；郑商所品种，季节与政策噪声大 |
| AU | 沪金 | 是（observe） | 指标+持仓期重叠 | 观察层可跟 tech_score / Path-A 方向对照 |
| RB | 螺纹钢 | 是 | 指标候选 | 正式池黑色代表；与 HC 勿重复叙事 |

### 3.3 建议观察动作（仍不晋级）

1. 每日 desk：`tech_score` 看 AU/I/M/CU/P/RB 的 MA20/60 与 Path-A 同向/冲突。  
2. 本机有长历史后：对 **池内** 六只做 5y 滚动持有收益表（需新建一次性 notebook/脚本；**本 PR 不实现**）。  
3. ZN/HC/AP：**仅**在 Wind 侧续跑对照，入库前先走品种准入讨论。

---

## 4. 本机核验清单（明日开机 · 有行情源后）

> 目标：用**仓库已有命令**核对「成交口径 / 3bp·5bp 代理 / OOS·WF」，**不对齐 Wind 点数也要记差异原因**。  
> 硬围栏：需要写根目录 `historical_backtest_latest.json` 时必须带 rule lock；研究跑法一律 `--out` 到 `lab/research/` 或 `/tmp`，**不要**碰正式产物。

### 4.0 开机前置

```bash
cd /path/to/cta-path-a
git status -sb   # 确认工作区干净或已知改动
python -c "import json; print(json.load(open('research_cost.json'))['sleeve_proxy']); print(json.load(open('universe.json'))['backtest'])"
# 确认本地 .cache/history 覆盖到你要对的窗口；Wind 文件另存，勿混进正式 cache
```

### 4.1 成交时点与 Path-A 正式口径（对照「收盘信号 → 次日开盘」）

```bash
# 研究写出（不覆盖正式 latest）——窗口取决于本地 cache，不是 Wind 2014
python historical_backtest.py --fill next_open --out lab/research/runs/wind_check_patha_base.json

# 可选：显式 close 对照（仅诊断；非正式 KPI）
python historical_backtest.py --fill close --out lab/research/runs/wind_check_patha_close.json
```

核对输出 JSON：`fill_price`、`cost_scenario`、`validation.walk_forward`、`ret_pct` / `max_dd_pct` / `avg_held`。  
正式 seats 模式依赖会员缓存；长窗若席位不足会退化——见 R8 覆盖报告，长窗更应用 `base` 理解核心动量。

比较模式（多 filter）：

```bash
python historical_backtest.py --compare --out lab/research/runs/wind_check_compare.json
```

### 4.2 成本情景（tick/fee · 非 3bp）

正式 BT 默认会附带 **base vs stress** 对照（`attach_cost_scenario_contrast`）。读产物：

```bash
python -c "import json; d=json.load(open('lab/research/runs/wind_check_patha_base.json')); print(d.get('cost_scenario')); print(d.get('cost_scenario_contrast'))"
```

情景定义：`research/execution/cost_model.py` + `research_cost.json`（stress = 滑点×2、手续费×1.25）。  
**这不等于 5bp**，但是 Path-A 存活压力的标准读数。

### 4.3 单边 3bp → 5bp 敏感性（lab 代理层 · 有脚本）

Lab 截面/TSMOM 代理使用 `COST_BPS_ONE_WAY = 3.0`（与 `sleeve_proxy` 对齐）：

```bash
# 基线 3bp（脚本内常量）
python lab/scripts/run_oos_vs_path_a.py
# 产物：lab/research/oos/oos_vs_path_a_latest.json 及 lab/research/runs/oos_* 

# 5bp：临时改两处后重跑，跑完还原（不要提交）
# 1) research_cost.json → sleeve_proxy.cost_bps_one_way: 5.0
# 2) lab/scripts/run_oos_vs_path_a.py → COST_BPS_ONE_WAY = 5.0
python lab/scripts/run_oos_vs_path_a.py
# 另存：cp lab/research/oos/oos_vs_path_a_latest.json lab/research/oos/oos_vs_path_a_5bp.json
# git checkout -- research_cost.json lab/scripts/run_oos_vs_path_a.py
```

**缺口**：Path-A 手数引擎没有「`--cost-bps 5`」开关；不要把 5bp lab 结果写进正式 scorecard。

轻量 OOS 烟雾（等权 mom20/60 方向，非完整 KPI）：

```bash
python lab/scripts/run_oos_smoke.py
# 依赖 lab/data/factors/panel_daily.jsonl ；缺失则先：
python lab/scripts/build_factor_panel.py
```

OOS 切分 SSOT：`lab/config/oos_split.json`（IS 2015-01-01→2021-12-31；OOS 2022-01-01→最新；embargo 5 日）。

### 4.4 Walk-forward / 多重试错折扣

```bash
# 附着在 BT validation 块（折 Sharpe）
python -c "import json; v=json.load(open('lab/research/runs/wind_check_patha_base.json')).get('validation') or {}; print(v.get('walk_forward')); print('psr', (v.get('psr') or {}).get('psr')); print('dsr', (v.get('dsr') or {}).get('dsr'))"

# Path-A 参数试验矩阵 + PBO（研究；可加 --max-trials 做冒烟）
python lab/scripts/run_pbo_path_a.py --mode base --max-trials 4
# 全量去掉 --max-trials；耗时取决于拉数
```

对照 Wind「13/384 t 显著」时：报告 **PSR/DSR/PBO + 试验次数**，不要声称已复现 t 检验计数。

### 4.5 指标碎片（可选 · 不指望对齐 Sharpe 0.65）

```bash
# vnpy 示例策略日线降采样适用性（含 RSI/布林等；窗口脚本内偏短）
python lab/scripts/run_vnpy_cta_applicability.py
# → lab/research/oos/vnpy_cta_applicability_latest.json

# EMA / SuperTrend shadow（研究）
python scripts/shadow_ema_cross.py
python scripts/shadow_supertrend.py

# 代理因子消融（非 Wind 12 指标）
python scripts/strategy_indicator_ablation.py --mode ablation
```

### 4.6 Wind 侧（仓库外）建议核对项

在 Wind 终端 / 原笔记本上（**本仓库无入口**）：

1. 固定：主力连续定义、复权、2014 上市不足品种的处理。  
2. 重跑：**单边 5bp** 下 MA20/60+MACD 等权组合是否仍 Sharpe≳0.5、MDD 是否显著恶化。  
3. 样本切开：训练≤2021、测试≥2022（与 `oos_split.json` 对齐），看组合是否仍 11/12 年为正。  
4. 多重试错：384 组合的 t 显著个数在 OOS 是否仍 ≫ 偶然水平（约 5%×384）。  
5. 池外 ZN/HC/AP：只记观察，不并入 Path-A 正式池。

### 4.7 明确缺口（明日也不要假装有命令）

| 缺口 | 说明 |
|------|------|
| Wind 数据适配器 | 无 |
| 12×32×参数 t 检验网格 | 无 |
| 任意 5y buy-and-hold 面板 | 无 |
| MA20/60+MACD 等权组合 BT | 无 |
| `--start/--end` 长样本正式入口 | R8 文档记载仍受限；长跑前先读 `archive/R8/LONG_COVERAGE_REPORT.md` 并经明示 |
| 一等公民 5bp Path-A 成本情景 | 无（仅 lab bps 代理可临时改） |

---

## 5. 相关 SSOT 索引

| 主题 | 文件 |
|------|------|
| 正式规则 | `universe.json`、`execution_rules.json` |
| 成本 | `research_cost.json`、`research/execution/cost_model.py`、`path_a_filters.fill_cost` |
| 信号 | `signal_core.py`、`path_a_filters.py` |
| 回测 | `historical_backtest.py` |
| 统计 | `lab/validation/{psr,dsr,pbo,walk_forward,report}.py` |
| OOS | `lab/config/oos_split.json`、`lab/scripts/run_oos_vs_path_a.py` |
| 长窗覆盖 | `archive/R8/LONG_COVERAGE_REPORT.md`、`docs/COVERAGE_2010_2015_PROBE.md` |
| 台评估说明 | `docs/DESK_EVAL_BRIEF.md` |
| 证据综述（动量持有期） | `docs/STRATEGY_EVIDENCE_REVIEW.md` |

---

## 6. 本迭代反馈（3–6 行）

1. **Ship**：只读对账 + 本机核验清单 + 观察品种短名单 → `docs/audit/WIND_CTA_FULL_SAMPLE_VERIFICATION.md`。  
2. **产物**：仅上述文档；未改 `docs/UPGRADE_ITERATIONS.md` / `docs/options/ROADMAP.md`（状态未变）。  
3. **验证**：静态检索 `research/`、`docs/`、`data/`、lab 脚本与成本 SSOT；**未**跑 Wind、未写正式 BT。  
4. **风险**：把 Wind Sharpe 0.65 或 5y 持有期当成 Path-A 可交易证据会误导；池外 ZN/HC/AP 无执行路径。  
5. **下一刀**：**停在观察**——明日本机按 §4 跑 3bp/5bp + OOS；**不要**开 F2 / 新指标网格 / 正式晋级，除非磊明示。锁定期权下一刀仍为 gate 中的 **F2a**（样本 `ready=false`），与本审计无关。
