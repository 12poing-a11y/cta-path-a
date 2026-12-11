# 跟踪池（研究层）

Research-only store for the CTA 合并核验与跟踪池 workbook.  
**Hard fence**：不写 `paper_book`、不晋级正式 BT、不改 seats / `universe.json` / `execution_rules.json`。  
不产出正式 `*_latest.json` 闸口产物；本目录用 `pool.json` / `history.jsonl` / `analysis.json`。

## 工作簿结构（输入）

| Sheet | 内容 |
|-------|------|
| `01_合并核验` | 17 品种分层（A 交易候选 / B 影子）、保守 ATR/保证金、流动性、夏普旁证 |
| `02_跟踪组合` | 账户假设（20 万 / **参考手数口径** 4k / 保证金帽 3 万）与 A 层手数测算 |
| `03_篮子复核` | 6 个历史候选篮子的保守口径风险/保证金 |
| `04_相关矩阵` | Wind 2016–2025 日收益相关 |
| `05_跟踪验证方案` | 前向影子验证阶段与所需年数表（事先登记） |
| `06_数据问题` | Wind / 同花顺 / 棉花·效率版口径问题 |

取数日见标题「取数日 YYYY-MM-DD」；本刀合并用该日作为条目 `updated_at`（可 CLI 覆盖）。

## 仓库落点

| 路径 | 角色 |
|------|------|
| `data/tracking_pool/pool.json` | 当前研究池（含 `horizon_tag`） |
| `data/tracking_pool/history.jsonl` | 被更新条目的 superseded 历史 |
| `data/tracking_pool/imports/` | 工作簿解析快照（可重放） |
| `data/tracking_pool/analysis.json` | 核心短名单 + 对照（研究） |
| `research/tracking_pool/` | 解析 / 时间戳合并 / 分析纯函数 |
| `scripts/merge_tracking_pool.py` | 合并 CLI |
| `scripts/analyze_tracking_pool.py` | 核心分析 CLI |
| `docs/tracking_pool/CORE_ENTRY_ANALYSIS.md` | 短趋势**观察**短名单（非结论）与入场条件诊断 |

正式 Path-A 宇宙仍在根目录 `universe.json`（27 品种）；研究台面板读 L1 / tech_score / vol_engine 等既有产物，本池不改正式层。  
**核心短名单 = observation label only，不是结论。**

## 合并规则

- Key = 品种 `code`
- **较新的 `updated_at` 获胜**；旧值写入 `history.jsonl`（`event=superseded`）
- 同时戳 + 内容指纹相同 → 幂等 no-op
- 同时戳 + 内容不同 → **冲突**：保留当前，记入 `needs_user_decision`（不猜）

```bash
python scripts/merge_tracking_pool.py --xlsx PATH [--updated-at ISO]
python scripts/analyze_tracking_pool.py
```

## Horizon 标签（仅假设）

| 值 | 含义 |
|----|------|
| `short_trend` | 工作簿 A 层且不在「趋势版」→ 今日观察名单用 **当前 r20/r60 短趋势系统** |
| `long_trend_candidate` | 出现在「趋势版」→ **假设**为长期趋势候选；**不下入场条件结论** |
| `unclassified` | 其余（多为 B 影子） |

**不**在此选定长期趋势核心池或入场规则；那是 N1 慢速趋势研究（N1-a prereg 按冻结规则自选 10–15）的事。

## 已落地政策（磊 2026-12-11）

- **C**：影子跟踪；排除观察短名单；无正式 BT；缺单合约数据 → pending；ledger 已记一笔试验
- **Y**：显示名豆油（DCE）；code 唯一键
- **4k**：`参考手数口径`，不映射 `risk_pct`
- **ATR**：单合约权威；两家>2× → `待重算` 排除观察名单；否则临时 max(两家)

```bash
python scripts/apply_tracking_pool_decisions.py
```

## 相关文档

- `CORE_ENTRY_ANALYSIS.md` — 当前系统下的观察短名单（非结论）
- `NEEDS_USER_DECISION.md` — 已决议 + 仍开放项
