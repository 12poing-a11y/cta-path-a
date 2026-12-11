# Needs user decision（跟踪池合并）

## 已决议（2026-12-11 磊）

1. **C**：影子跟踪 only；排除当前核心观察名单；无正式回测。依据：流动性（近3年日均约 108.6 亿）与 ATR 差过硬门槛。仓库**无** C 单合约/连续日线 → `data_status=pending_per_contract`。试验已写入 `data/experiments/ledger.jsonl`（main 上已有 ledger）。
2. **Y**：显示名统一 **豆油**，code=`Y`，交易所 DCE。code 唯一键；Wind 别名「大豆原油」、同花顺「豆油」。
3. **4000**：标注 **参考手数口径**（20 万×2%、止损 2×ATR20 的手数约定）。**不**映射 `risk_pct`；不改仓库 `risk_pct` / R7a。
4. **ATR**：仓库单合约日线 ATR 权威（换月日不做跨合约 TR；T2 开盘修复后才完整）。Wind/同花顺仅交叉核对；差>2× → `待重算` 并排除核心观察名单；单合约未齐前临时用 max(两家)。

## 仍开放

1. **`horizon_tag_hypothesis_only`**  
   `horizon_tag` 仍为工作簿假设；N1-a 自选长期池前不固化。

2. **`l1_vs_tech_momentum_divergence` · MA**  
   L1 与 tech_score 动量文案可能不一致；核心名单仅为观察标签，非结论。

3. **`out_of_universe_codes` · CJ, PB, HC**  
   仍不在正式宇宙且缺本地日线（Y 已统一显示名但仍为对照）。
