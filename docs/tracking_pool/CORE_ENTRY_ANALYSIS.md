# 跟踪池 · 核心可开仓短名单与入场条件（研究层）

**性质**：Research only · 不下单 · 不写 `paper_book` / seats / 正式 BT。
「入场条件」= 信号 / 时机 / 风险 / 就绪度诊断，**不是**实盘或纸面开仓。
范围：**只深挖当前短趋势系统下的核心短名单**；其余跟踪池品种仅作低成本对照。
Horizon：`horizon_tag` 仅来自工作簿假设（`short_trend` / `long_trend_candidate` / `unclassified`）。**不**在此选定长期趋势核心池或入场规则；长期轨延后到 N1。

- 池 `updated_at`：`2026-12-11T21:52:00+08:00`
- 排名系统：`current_short_trend_r20_r60`
- 动量门槛：`|r20|≥4.0%` 且 `|r60|≥6.0%`（`universe.json`）
- 池内 17 个 · A 层 7 · 核心短名单：MA, RB, SR, SS, M
- horizon 假设 · short_trend：C, JD, RB, SR, SS · long_trend_candidate：CF, HC, M, MA, Y

## 核心短名单（当前短趋势系统 · 按适宜度排序）

硬门槛：工作簿 A 层 ∩ 正式宇宙 ∩ 本地日线缓存 ∩ L1/技术分行 ∩ 两家 ATR 差≤2 ∩ 4k 预算测算≥2 手 ∩ min(ADV3y,ADV12m)≥50 亿 ∩ L1 非 blocked。
`long_trend_candidate` 若仍出现在本名单：只保留成本/流动性/就绪事实，**不下入场条件结论**（等 N1）。

### #1 MA 甲醇 · score=96.0 · horizon=`long_trend_candidate`

- 板块：化工 · A 交易候选
- 理由：高流动性(min ADV≈205亿); 两家ATR可接受(1.96x); 取整损失可接受(16.2%); 4k预算可≥2手(测算2手); 单手保证金可控(2519); Path-A动量同向过门槛; L1 core=ok; 技术分与L1同向(看涨); 有可算止损风险/手; horizon=long_trend_candidate→入场结论延后N1
- 成本/仓位：2×ATR20=1676.402617119988 · 保证金/手=2519.2 · 测算手数=2 · 取整损失=0.161798691440006
- 流动性：ADV3y=223.9 · ADV12m=204.97
- 入场条件：**延后到 N1**（long_trend_candidate；此处无结论）
- 仅观察事实：L1=多/ok · 技术=看涨 · r20=10.13 r60=18.201
- L1 快照：asof=20261211 close=3328.0 ATR=114.36 r20=10.13 r60=18.201 risk/手=914.9
- Vol：state=low pricing=fair tag=no_trade

### #2 RB 螺纹钢 · score=70.0 · horizon=`short_trend`

- 板块：黑色 · A 交易候选
- 理由：高流动性(min ADV≈233亿); 两家ATR可接受(1.79x); 取整损失可接受(13.4%); 4k预算可≥2手(测算4手); 单手保证金可控(2375); 动量同向但未过门槛; 技术分与L1同向(看跌); 有可算止损风险/手
- 成本/仓位：2×ATR20=866.0 · 保证金/手=2375.2 · 测算手数=4 · 取整损失=0.134
- 流动性：ADV3y=552.3 · ADV12m=232.72
- 入场条件：动量=`below_threshold` · L1=空/no_signal · 技术=看跌
- L1 action：有信号但未入选（限3品种/名义≤50.0%/风险≤8.0%）
- 仍存 blockers（研究提醒，非硬淘汰）：momentum:below_threshold
- L1 快照：asof=20261211 close=2969.0 ATR=28.21 r20=-0.821 r60=-4.32 risk/手=225.7
- Vol：state=high pricing=rich tag=no_trade

### #3 SR 白砂糖 · score=61.0 · horizon=`short_trend`

- 板块：软商品 · A 交易候选
- 理由：流动性过门槛(min ADV≈98亿); 两家ATR接近(1.02x); 取整损失低(1.5%); 4k预算可≥2手(测算4手); 单手保证金可控(4122); 动量同向但未过门槛; 有可算止损风险/手
- 成本/仓位：2×ATR20=985.3962155426116 · 保证金/手=4121.6 · 测算手数=4 · 取整损失=0.0146037844573884
- 流动性：ADV3y=218.3 · ADV12m=98.19
- 入场条件：动量=`below_threshold` · L1=空/no_signal · 技术=震荡
- L1 action：有信号但未入选（限3品种/名义≤50.0%/风险≤8.0%）
- 仍存 blockers（研究提醒，非硬淘汰）：momentum:below_threshold
- L1 快照：asof=20261211 close=5152.0 ATR=59.14 r20=-0.716 r60=-6.237 risk/手=473.1
- Vol：state=high pricing=rich tag=sell_vol_credit_spread

### #4 SS 不锈钢 · score=57.0 · horizon=`short_trend`

- 板块：黑色 · A 交易候选
- 理由：流动性过门槛(min ADV≈97亿); 两家ATR可接受(1.36x); 取整损失低(9.0%); 4k预算可≥2手(测算2手); 动量同向但未过门槛; 技术分与L1同向(看跌); 有可算止损风险/手
- 成本/仓位：2×ATR20=1820.484503181818 · 保证金/手=5436.0 · 测算手数=2 · 取整损失=0.089757748409091
- 流动性：ADV3y=97.4 · ADV12m=128.49
- 入场条件：动量=`below_threshold` · L1=空/no_signal · 技术=看跌
- L1 action：有信号但未入选（限3品种/名义≤50.0%/风险≤8.0%）
- 仍存 blockers（研究提醒，非硬淘汰）：momentum:below_threshold
- L1 快照：asof=20261211 close=13545.0 ATR=160.36 r20=-2.657 r60=-1.836 risk/手=641.4

### #5 M 豆粕 · score=50.0 · horizon=`long_trend_candidate`

- 板块：农产品 · A 交易候选
- 理由：高流动性(min ADV≈322亿); 两家ATR接近(1.24x); 取整损失可接受(12.5%); 4k预算可≥2手(测算4手); 单手保证金可控(2317); 动量20/60冲突或走平; 历史证据偏负(旁证); horizon=long_trend_candidate→入场结论延后N1
- 成本/仓位：2×ATR20=875.0 · 保证金/手=2316.8 · 测算手数=4 · 取整损失=0.125
- 流动性：ADV3y=379.5 · ADV12m=322.4
- 入场条件：**延后到 N1**（long_trend_candidate；此处无结论）
- 仅观察事实：L1=空仓/no_signal · 技术=看跌 · r20=0.246 r60=-7.268
- L1 快照：asof=20261211 close=3150.0 ATR=38.86 r20=0.246 r60=-7.268 risk/手=None

## 其余跟踪池（低成本对照）

- `C` 黄玉米 · tier=A · horizon=`short_trend` · 不在正式宇宙; horizon=short_trend
- `CF` 一号棉花 · tier=B · horizon=`long_trend_candidate` · B影子层; 4000预算不足2手; horizon=long_trend_candidate
- `CJ` 干制红枣 · tier=B · horizon=`unclassified` · B影子层; 不在正式宇宙; 流动性<50亿; horizon=unclassified
- `FU` 燃料油 · tier=B · horizon=`unclassified` · B影子层; 4000预算不足2手；两家ATR差>2倍，需先重算; horizon=unclassified
- `HC` 热轧卷板 · tier=B · horizon=`long_trend_candidate` · B影子层; 不在正式宇宙; 两家ATR差>2倍，需先重算; horizon=long_trend_candidate
- `JD` 鲜鸡蛋 · tier=A · horizon=`short_trend` · blockers:l1_blocked:机构席位反向; horizon=short_trend
- `P` 棕榈油 · tier=B · horizon=`unclassified` · B影子层; 4000预算不足2手; horizon=unclassified
- `PB` 铅 · tier=B · horizon=`unclassified` · B影子层; 不在正式宇宙; 流动性<50亿; horizon=unclassified
- `RU` 天然橡胶 · tier=B · horizon=`unclassified` · B影子层; 4000预算不足2手; horizon=unclassified
- `SA` 纯碱 · tier=B · horizon=`unclassified` · B影子层; 取整损失>20%; horizon=unclassified
- `TA` 精对苯二甲酸(PTA) · tier=B · horizon=`unclassified` · B影子层; 两家ATR差>2倍，需先重算; horizon=unclassified
- `Y` 大豆原油 · tier=B · horizon=`long_trend_candidate` · B影子层; 不在正式宇宙; 4000预算不足2手; horizon=long_trend_candidate

## Needs user decision

1. `out_of_universe_a_tier` · C · 工作簿 A 层含黄玉米 C，但 universe.json 正式 27 池无 C；是否扩宇宙或仅影子跟踪需磊决定。
2. `out_of_universe_codes` · CJ,PB,Y,HC · CJ/PB/Y/HC 不在正式宇宙且本地无 .cache/history/*0.json；合并已入库为研究对照，不自动拉数。
3. `name_ambiguity` · Y · 工作簿写「大豆原油」——按期货惯例更像豆油 Y，还是笔误？需确认后再当数据键用。
4. `risk_budget_vs_path_a` ·  · 工作簿单品种风险预算 4000 元（账户 20 万） vs Path-A universe 默认 risk_pct=2%（随权益浮动）；跟踪池 sizing 是否改用正式口径待定。
5. `atr_source_conflict` · TA,FU,HC · 工作簿两家 ATR 差>2 已降 B；与仓库 L1 ATR（连续价）未对齐。是否以仓库 ATR 重算分层不在本刀猜测。
6. `horizon_tag_hypothesis_only` ·  · horizon_tag 仅工作簿假设（趋势版→long_trend_candidate）。N1-a 将按冻结规则自选 10–15 池；本合并不选定长期核心池/入场规则。
7. `l1_vs_tech_momentum_divergence` · MA · 同日 L1 r20/r60 与 tech_score 动量文案可能不一致（口径/复权/时点）；短趋势入场若启用需先统一。

## N1 之后需返工的字段（预告）

- `horizon_tag` / `horizon_tag_note`（假设 → N1 冻结口径）
- `core_ranked` 排名系统与硬门槛（可能切到慢速趋势规则）
- `entry_condition`（长趋势候选现为 deferred）
- 分析侧对 `r20`/`r60`/`min_r20_pct`/`min_r60_pct` 的依赖
- 工作簿 `validation_plan` 中 20/60/120/250 等权信号与 Path-A 短趋势对齐方式
- `baskets` 中「趋势版」与 N1-a 自选 10–15 池的关系
