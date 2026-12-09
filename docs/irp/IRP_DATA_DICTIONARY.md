# IRP Phase 0 数据字典（`IRP_DATA_DICTIONARY.md`）

- **审计基线**：`origin/main` = `7e50b77`；工作分支 `feat/irp-phase0`（基于 `2adc84f`）
- **审计日期**：2026-12-09
- **说明**：严格依据现有仓库源码、配置与实存文件编写；无法从代码或数据确认的口径显式标注 **“未确认”**。

---

## 1. 市场行情与合约数据层

| 数据集 / 路径 | 关键字段 | 单位 | 频率 | 来源与优先级 | 时区与交易日归属 | 更新时间 | 缺失处理 | 复权 / 换月口径 |
|---|---|---|---|---|---|---|---|---|
| **主连日线缓存**<br>`.cache/history/{CODE}0.json`（27 品种，15.0 MB） | `date`, `open`, `high`, `low`, `close`, `volume`, `open_interest` | 价格：交易所报价元/吨（AG 元/kg 等）；量/持仓：手 | 日频 | Sina `InnerFuturesNewService`（经 `market_data.py` / `refresh_chart_history.py`） | 交易日日期 `YYYY-MM-DD`（`Asia/Shanghai` 习惯，无显式时区字段）；**夜盘归属下一交易日**（由交易所/Sina 日线聚合决定） | `daily.yml` 工作日 15:30 CST | 20 核心品种工作日 `open` 100% 完整；少量周末占位行 `open<=0` 须过滤。**注意：`desk/local_bars.py:52-59` 读取时丢弃 `open`！** | **未复权主力连续名义价（`continuous_proxy`）**；换月日存在价格跳空（`RISK-ROLL`） |
| **具体交割合约日线**<br>`.cache/sina/{YYYY-MM-DD}/{SYM}.json`（457.7 MB）<br>`.cache/contracts/`（CI cache） | `date`, `open`, `high`, `low`, `close`, `volume`, `open_interest` | 同上 | 日频 | Sina 单月合约（`public_curve.py` / `market_data.py`），失败回退 iFinD / TqSdk | `YYYY-MM-DD`（中国期货交易日） | `daily.yml` 每日按日期分目录缓存 | **本地 `.cache/sina/` 仅含 `2508/2509..2801` 合约（最早至 2023-12-22），无 2025 年前单月合约（`RISK-CARRY`）** | **真实交割合约价（`contract`）**；`historical_backtest.py` 在可用窗口（约 2024-09-18 后）优先用具体合约，缺合约时回退 `continuous_proxy`（当前 `fill_series="mixed"`，54.4% contract / 45.6% proxy） |
| **分钟线缓存**<br>`.cache/akshare/minute/{SYM}_{15,60}_sina.json`（18.7 MB 含 IV） | `datetime`/`date`, `open`, `high`, `low`, `close`, `volume`, `hold` | 价格/手 | 15m / 60m | AkShare / Sina 分钟接口（`minute_data.py`） | `Asia/Shanghai`（字符串无 tz 偏移）；夜盘跨零点时**缺乏全品种统一交易时段表**（`minute_data.py:256-269`） | `daily.yml` 工作日 15:30 CST | 缺分钟缓存时 `historical_backtest.py` 回退日线 OHLC 判止盈止损 | 具体主力合约为主；跨合约拼接时存在换月跳空 |
| **会员席位排名**<br>`.cache/member/{shfe,czce,dce,em}-YYYYMMDD.*`（272.7 MB，848 文件） | 品种/合约、前 20 会员多单/空单/成交及增减 | 手 | 日频 | 上期所/郑商所/大商所公开文件 + 东财回退（`member_rank.py`） | 交易日 `YYYY-MM-DD`；**可用性滞后 1 个交易日**（`availability_lag_days=1`，盘后公布） | `daily.yml` 工作日 15:30 CST、`weekly.yml` | 大商所无会员排名时按 `universe.json` 注释放行；缺失则 `seat=neutral` | 按交易所口径（中信建投并入中建投、东证并入东证融汇） |
| **仓单与库存**<br>`.cache/warehouse/*.json`（0.25 MB） | 注册仓单量、日增减、库存 | 吨/张（按品种） | 日频/周频 | 交易所/东财（`warehouse_receipt.py`） | `YYYY-MM-DD` | `daily.yml` | 缺失字段留 `null`（如 `panel_daily` 中 `warrant_w` 长期全空） | 现货/仓单口径，无复权 |

---

## 2. 期权与波动率数据层

| 数据集 / 路径 | 关键字段 | 单位 | 频率 | 来源 | 时区与会话 | 更新时间 | 缺失处理 | 质量与限制 |
|---|---|---|---|---|---|---|---|---|
| **上市期权链快照**<br>`data/options/snapshots/{CF,SR,MA}/*.json`（102 文件，1.73 MB） | `symbol`, `side` (`C`/`P`), `strike`, `expiry`, `bid`, `ask`, `last`, `settle`, `volume`, `oi`, `iv`, `session` | 权利金：元/吨；IV：小数年化 | 日内/日频 | TqSdk 盘中实时采集（`run_options_chain_collect.py`）+ AkShare/CZCE 官方到期日 | `UTC` 写入 `built_at`，会话标记 `night_session`/`day_session`（CST） | `options_bidask_intraday.yml` 工作日 14:45 CST | 缺 Bid/Ask 时回退 `settle_discount`（信用价差回测封顶 `WARN`） | **实测截至 2026-12-09：CF/SR/MA 合格 Bid/Ask 天数均为 `0`（`upgrade_gate_latest.json` `ready=false`）** |
| **Gamma Wall 快照**<br>`data/gamma_wall/*.json`（173 文件，2.44 MB） | `call_wall`, `put_wall`, `gamma_flip`, `net_gex`, `iv_atm`, `quality` | 价格：元/吨；GEX：研究归一化单位 | 日频 | AkShare / CZCE 期权链（`gamma_wall.py`） | `YYYY-MM-DD`（CST） | `gamma_wall_daily.yml` 工作日 16:35 CST | 失败记 `quality=FAIL` 不覆盖历史 | 仅研究观察，不直接驱动交易 |
| **期权 IV 缓存**<br>`.cache/akshare/option_iv/` | `date`, `code`, `iv`, `product`, `venue` | 小数年化波动率 | 日频 | AkShare（`daily_update.py`） | `YYYY-MM-DD` | `daily.yml` | 缺天数时跳过对应日期 | 部分品种样本短（如 `iv_breakout_validate` 仅 28 天） |

---

## 3. 配置 SSOT 与质量/成本契约

| 文件 | 关键字段 | 单位 / 口径 | 权威性 | 变更约束 |
|---|---|---|---|---|
| `execution_rules.json` | `stop_atr_mult=0.8`, `reward_rr=2.0`, `min_r20_pct=4.0`, `min_r60_pct=6.0`, `max_positions=3`, `max_per_bucket=1`, `max_gross_exposure_pct=50`, `max_portfolio_risk_pct=8`, `risk_pct=2.0`, `equity=200000`, `entry_filter="seats"`, `fill_price="next_open"`, `availability_lag_days=1`, `paper_only=true`, `carry_bypass`, `vol_bypass`, `lab_edge_bypass` | 权益：人民币元；比例：% | **执行规则 SSOT** | 被 `configs/formal_rule_lock.json` 的 LF-SHA256 锁定；`tests/test_rule_lock.py` 强制校验；研究工具只读 |
| `universe.json` | 27 品种的 `code`, `name`, `ticker`, `bucket`, `mult`（乘数）, `tick`（最小变动价位）, `fee_yuan`（按手固定费）, `fee_rate`（按成交额比例费）, `max_gross_exposure_pct=50`, `backtest.fill_price="next_open"` | 乘数：吨/手（或 kg/手）；费用：元或小数比例 | **品种合约规格 SSOT** | **缺失项**：无按品种平今/平昨费率区分、无按品种交易所保证金率表（按默认估计）、无逐日涨跌停幅度表 |
| `research_cost.json` | `schema="cta-research-cost-v2"`, `live_trading=false`, `scenarios.base`（`1.0 tick / 1.0x fee`）, `stress`（`2.0 tick / 1.25x fee`）, `extreme`（`4.0 tick / 1.5x fee`）, `sleeve_proxy.cost_bps_one_way=3.0` | 跳数倍数 / 费率倍数 / bps | **研究成本三档契约** | 所有研究线成本压力测试必须统一引用 |
| `configs/calendar/delivery_rules.json` | `default.limit_pct=0.07`, `no_new_position_sessions=5`, `roll_warn_sessions=10`, 各交易所 `last_trade_rule` | 比例小数 / 交易日数 | **交割限仓与涨跌停近似规则** | 仅全局 `limit_pct=0.07` 研究近似；无分品种分日交易所涨跌停与临停扩板数据（标 **未确认**） |

---

## 4. 账本与研究产物数据契约（严格隔离域）

| 域 / 文件 | Schema / 关键字段 | 时间口径 | 写入权限 | 隔离规则 |
|---|---|---|---|---|
| **正式日信号**<br>`l1_report.json` | `asof`, `equity`, `entry_filter`, `quality_ok`, `quality`, `portfolio`, `signals[]`, `live_trading=false` | `asof` = 最新交易日 `YYYY-MM-DD` | `daily_update.py` | 质量门禁失败时 fail-closed 扣留 |
| **正式模拟仓 (`paper_book`)**<br>`paper_book_latest.json` | `asof`, `equity`, `equity_realized`, `equity_floating`, `equity_mark`, `positions[]`, `pending[]`, `trade_ledger[]` | `asof` = 交易日（当前 `2026-12-09`） | `paper_book.py` / `daily.yml` / Desk 侧栏按钮 | 仅承载正式 Path-A 纸面记账；禁止研究/Shadow/VP 写入 |
| **正式历史回测**<br>`historical_backtest_latest.json` | `schema_version="cta-backtest-v14-execfix"`, `fill_price="next_open"`, `fill_series="mixed"`, `start`, `end`, `cost_scenario_contrast.{base,stress}`, `validation.{psr,dsr,moments}`, `n_trials_assumed=11`, `closed_pnls[]`, `equity_curve[]` | 交易日；正式锁定窗 `2026-01-05..2026-11-25` | `historical_backtest.py`（受脏树 exit 2 护栏保护） | 正式 KPI 与 `formal_rule_lock.json` 绑定 |
| **虚拟组合 (`virtual_portfolio`)**<br>`data/virtual_portfolio/A01/*` | `cta-vp-account-v1` / `cta-vp-ledger-v1` / `cta-vp-positions-v1` / `cta-vp-equity-v1`；显式含 `ACCOUNT_MODE="RESEARCH_ONLY"`, `MARGIN_STATUS="UNVERIFIED"`, `AUTO_OPEN_ALLOWED=false`, `AUTO_CLOSE_ALLOWED=false`, `SIGNAL_INGEST_ALLOWED=false` | `recorded_at` 带 `+08:00` 时区偏移 | `virtual_portfolio/engine.py` | 严禁读写污染 `paper_book`、CTA 信号或正式回测 |
| **四级门禁隔离影子账本**<br>`data/research_audit/shadow/*` | `cta-shadow-ledger-entry-v1`：`strategy_id`, `version_id`, `params_hash`, `rules_hash`, `trading_date`, `shadow_day_index`, `fill_convention`, `backtest_ref_expectancy`, `realized_pnl_yuan`, `realized_ret_pct`, `cost_yuan`, `account_yuan`, `live_trading=false`, `emits_signals=false` | `trading_date` `YYYY-MM-DD`，`recorded_at` ISO-8601 | `research/audit/shadow_ledger.py`（当前尚未启动任何影子盘） | 禁止写入 `paper_book`；参数/规则变化必须新建 `version_id` 且 `shadow_day_index` 归零重建 |
| **审计与实验台账**<br>`data/research_audit/*`、`data/experiments/ledger.jsonl` | `cta-research-audit-report-v1`、`cta-gate-tiers-v1`、`cta-xs-reversal-life-death-v1`、`n_trials`、`data_snapshot_id`、`config_hash`、`oos_consumed` | ISO-8601 | `research/audit/*`、`research_experiment.py` | append-only；`data/research_audit/` 默认 git-ignored，仅 `approved/` 受版本追踪 |

---

## 5. 口径未确认与待补齐清单

1. **交易所逐日涨跌停与临停扩板历史**：仓库无按品种按日涨跌停幅度表，当前统一用 `0.07` 近似（**未确认**）。
2. **各品种历史与当前真实交易所/期货公司保证金率**：`universe.json` 未存按品种保证金率字段（部分核算以 `12%` 估算，**未确认**）。
3. **平今 / 平昨分品种手续费表**：`universe.json` 仅存单一 `fee_yuan` / `fee_rate`，未区分开仓、平昨与平今（**未确认**真实平今倍数）。
4. **全品种精细交易时段表**：`minute_data.py` 与 `research/options/session.py` 尚缺覆盖 27 品种小节休、午休与不同夜盘收盘时点的统一时段表（**未确认**统一标准）。
5. **`historical_backtest.yml` 与 `weekly.yml` 在 GitHub 远端 UI 的启停状态**：YAML 中 cron 仍启用，但近 10 次 `gh run list` 未覆盖周末时段（**未确认**）。
