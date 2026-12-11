# Needs user decision（跟踪池合并）

合并时**不猜测**；下列歧义/冲突留给磊。

1. **`out_of_universe_a_tier` · C**  
   工作簿 A 层含黄玉米 C，但 `universe.json` 正式 27 池无 C。是否扩宇宙，或 C 仅影子对照？

2. **`out_of_universe_codes` · CJ, PB, Y, HC**  
   均不在正式宇宙，本地亦无 `.cache/history/{CODE}0.json`。已写入研究池作对照，**不**自动拉数。

3. **`name_ambiguity` · Y**  
   工作簿品种名「大豆原油」——惯例上 Y=豆油；是否笔误需确认。

4. **`risk_budget_vs_path_a`**  
   工作簿：单品种风险预算 4000 元（账户 20 万）。Path-A：`risk_pct=2%` 随权益浮动。跟踪池手数测算是否改用正式口径？

5. **`atr_source_conflict` · TA, FU, HC**  
   工作簿两家 ATR 差 >2 已降 B；仓库 L1 ATR 基于连续价。是否以仓库 ATR 重算分层——本刀不猜。

6. **`horizon_tag_hypothesis_only`**  
   `horizon_tag` 仅为工作簿假设（「趋势版」→ `long_trend_candidate`）。N1-a prereg 将按冻结规则自选 10–15 池；**本合并不选定长期核心池/入场规则**。

7. **`l1_vs_tech_momentum_divergence` · MA**  
   同日 L1 `r20/r60` 与 `tech_score` 动量文案可能不一致（口径/复权/时点）。若启用短趋势入场结论，需先统一。
