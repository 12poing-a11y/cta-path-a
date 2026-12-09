# IRP Phase 0 只读瘦身审计报告（`IRP_PHASE0_AUDIT.md`）

- **文档版本**：Phase 0 v1.0（依据《IRP 规格 V1.1》第 2、8、10 节 &《审计规格 v1.2》第 5.5 节）
- **审计日期**：2026-12-09
- **正式审计基线**：`origin/main` = `7e50b77432278d70af5004cbad1bd22bd1503519`（`chore(cta): daily 20261209 seats+minute+IV+CODE0+sentiment+lsp`）
- **工作分支**：`feat/irp-phase0`（自 `feat/research-gate-tiers` `2adc84f` 新建，领先 `origin/main` 6 个研究审计提交，落后 `origin/main` 0 个提交）
- **执行性质**：**纯只读审计 + 新增 `docs/irp/` 五份文档**；未修改任何既有代码、配置、数据、文档、workflow、账本或安全开关。

---

## 1. 前置检查（规格 2.2 第 1–12 项实测记录）

| # | 检查项 | 实测结果（2026-12-09） | 备注 / 核验状态 |
|---|---|---|---|
| 1 | 仓库地址与本地路径 | 远程 `https://github.com/12poing-a11y/cta-path-a.git`；当前审计 worktree `D:\AI\cta-path-a-audit` | 已确认 |
| 2 | 分支与 HEAD | `origin/main` = `7e50b77`；`feat/irp-phase0` 起自 `2adc84f`（merge-base = `7e50b77`，ahead 6 / behind 0） | 已确认 |
| 3 | 工作区状态 | `D:\AI\cta-path-a-audit` 审计前 clean（0 dirty）；主目录 `D:\AI\cta-path-a` 存在 **51 条未提交改动**（见下表） | 未 stash / 未覆盖 |
| 4 | Python 与关键依赖 | Python `3.13.2`；`streamlit 1.66.0`、`pandas 2.2.3`、`numpy 2.2.3`、`scipy 1.16.2`、`plotly 7.1.0`、`requests 2.32.3`、`pytest 9.2.0` | 运行入口：`streamlit run desk/app.py` |
| 5 | 账户模式与安全开关 | `execution_rules.json`：`paper_only=true`、`equity=200000`、`fill_price="next_open"`；`research_cost.json`：`live_trading=false`；`data/virtual_portfolio/A01/account.json` & `virtual_portfolio/permissions.py`：`ACCOUNT_MODE="RESEARCH_ONLY"`、`MARGIN_STATUS="UNVERIFIED"`、`AUTO_OPEN_ALLOWED=false`、`AUTO_CLOSE_ALLOWED=false`、`SIGNAL_INGEST_ALLOWED=false` | **全部实测确认有效**；未做任何修改 |
| 6 | GitHub Actions 状态 | 6 个 workflow 文件（5 个定时写回 `main` + 1 个只读 CI）；`gh run list --limit 10` 显示 `daily.yml`、`gamma_wall_daily.yml`、`options_bidask_intraday.yml`、`ci.yml` 最近均 `completed/success`（2026-12-08～09）；`historical_backtest.yml` 与 `weekly.yml` 是否在 GitHub UI 被手动禁用**未确认**（YAML 中 schedule 仍启用） | 详见 §2.5 |
| 7 | 数据/缓存/账本目录 | `data/`（403 文件，~21.8 MB）、`.cache/`（3,643 文件，~764.4 MB，其中 `.cache/sina/` 457.7 MB、`.cache/member/` 272.7 MB）、`lab/research/`（124 文件）、`archive/`（含 R0–R8 快照与日报归档）；账本见 §2.7 | 无 SQLite/DuckDB 主库，以 JSON/JSONL 为主 |
| 8 | 安全只读测试基线 | 本轮实测只读门禁与 `research/audit` 套件：**`78 passed, 4 xfailed`**（0 failed）；其余 103 个测试文件含潜在网络/缓存写入风险，按 Phase 0 禁令未盲跑，标为**未验证** | 见 §6 |
| 9 | 全部 worktree 状态（V1.1） | 共 5 个 worktree，仅只读登记，不切换/不合并/不删除（详见 §1.1） | 已确认 |
| 10 | 本地 `main` vs `origin/main`（V1.1） | `git rev-list --left-right --count main...origin/main` = **`0 / 0`**（均在 `7e50b77`）。与 V1.1 历史记载“落后 45 提交”相比，当前已同步，但 `D:\AI\cta-path-a` 工作区仍有 51 条未提交改动 | 已更新为最新实态 |
| 11 | `D:\AI` 备份目录（V1.1） | 共 3 个 `cta-path-a_untracked_backup_*`（合计 42 文件，112.63 MB），仅只读登记（详见 §1.2） | 仓库代码零引用 |
| 12 | 未合并审计分支（V1.1） | `feat/research-auditor-p0` (`11846f7`) → `feat/research-auditor-p1` (`78894e3`) → `feat/research-factor-audit` (`dcdec0e`) → `feat/research-gate-tiers` (`2adc84f`) → `feat/irp-phase0`（当前）；测试基线 `78 passed, 4 xfailed` | 尚未合并入 `main` |

### 1.1 五个 Worktree 只读登记

| 路径 | 分支 | HEAD | 工作区脏行数 | 典型脏文件样本 / 状态 |
|---|---|---|---|---|
| `D:\AI\cta-path-a` | `main` | `7e50b77` | **51** | `M data/desk_composite_latest.json`、`?? archive/_lost_stash_candidates.md`、`?? archive/_staged_inventory.md`、`?? data/options/intraday_health_latest.json`、`?? data/options/snapshots/CF/2026-11-30.json` 等 |
| `D:\AI\cta-path-a-arb-v11` | `(detached)` | `70767e0` | **2** | `A lab/research/arb_v13_shadow_decisions_20251120_20261120.json`、`A lab/research/arb_v13_shadow_ledger.jsonl` |
| `D:\AI\cta-path-a-audit` | `feat/irp-phase0` | `2adc84f` | **0** | 干净（本审计工作区） |
| `D:\AI\cta-path-a-p0` | `cursor/p0-desk-hardening` | `318e78d` | **2** | `M lab/research/predictions/latest.json`、`M lab/research/predictions/pred_20261029.json` |
| `D:\AI\cta-path-a-proxy-pos` | `cursor/proxy-paper-positions` | `82f8cdc` | **0** | 干净 |

另存在 16 个其他本地分支（含 `backup/pre-rebase-R7a`、`backup/pre-rebase-R7b-artifacts`、`feature/vp-phase1a-fix`、`feature/vp-phase1b0-signal-inbox`、`r8-equity-filter`、`r8-gross-equity` 等），均保持只读登记，不操作。

### 1.2 `D:\AI` 未跟踪备份目录只读登记

| 目录 | 最后修改时间 | 文件数 | 总大小 | 顶层内容概要 | 是否被仓库引用 |
|---|---|---|---|---|---|
| `cta-path-a_untracked_backup_20261124` | 2026-11-25 19:49 | 26 | 1.19 MB | `R_TRACK_HANDOFF.md`、`archive/`、`hash_map.txt`、`merge_collisions_4e4969b/`、`pytest_post_rebase.log` | 否（历史 rebase 备份） |
| `cta-path-a_untracked_backup_20261125` | 2026-11-25 19:49 | 10 | 0.38 MB | `gamma_wall_local_20261125/`、`oos_runs/` | 否 |
| `cta-path-a_untracked_backup_20261201` | 2026-12-01 18:19 | 6 | 111.06 MB | `_dangling_scan.json`、`options_pre_trigger_20261201.csv`、`staged_20261201.patch`、`unstaged_20261201.patch`、`status_20261201.txt`、`untracked_20261201.txt` | 否（历史清理补丁与大体积期权快照） |

---

## 2. 全仓库完整盘点

### 2.1 Streamlit 页面与隐藏入口（`desk/app.py`）

- **主导航**：`desk/app.py:76-95` 定义 `DESK_PAGES` 共 **18 个页面**（单选 `st.radio`，每次仅渲染当前页）。*(2026-12-09 更正：Phase 1 G1–G6 已将顶层导航重构为 `desk/nav.py` 的 **7 项顶层工作区/入口 + 19 个叶子子视图**〔含 G6 新增“数据资产”〕，分别为：① 最终信号〔最终信号、日信号〕、② 决策、③ 市场研究〔技术分析、图表、席位板块、状态评分、情绪〕、④ 期权与风险定价〔期权机会、Gamma 结构〕、⑤ 策略实验室〔套利观察、LSP 扫荡研究、P4 轻量ML〕、⑥ 组合与绩效审计〔概览对比、虚拟组合、影子归因·品类胜率、E1·情绪影子·不计分、E1·NPD影子·不计分〕、⑦ 数据与研究资产〔数据资产〕；原 HIDE 项中“情绪”与“LSP 扫荡研究”已降级/收入对应工作区子视图，未挂载孤立模块仍为 2 个〔`equity_timing_panel`、`prediction_panel`〕，且当前导航中未找到路线图提及的 `vnpy` 探测页〔待确认〕；依据 `feat/irp-phase1-g1..g6` `e4e09c4..1807a34`。)*
- **隐蔽 / 非导航入口（盘点发现）**：
  1. **侧栏写操作面板**（`desk/app.py:118-211` `_render_sync_panel`）：含 **“同步日报”**（执行 `git pull` + 可选 `daily_update.py`）与 **“仅刷新模拟仓”**（执行 `paper_book.refresh_paper_book(ROOT)` 写 `paper_book_latest.json`）——与页面抬头“只读引擎产物”自相矛盾。*(2026-12-09 更正：已在 T4 `fix/t4-desk-readonly` `f036e10` 全部由 `write_button` / `DESK_ALLOW_WRITE=1` + 逐动作二次确认门控，`sync_desk` 只读模式下拒绝执行。)*
  2. **期权页隐藏回测触发器**（`desk/app.py:758-811`）：折叠区含 **“刷新模拟仓 paper_book”** 与 **“重跑保护期权回测”**（`subprocess.run(["historical_backtest.py", "--observe", "--fill", "next_open"])` 写 `_art_opt/`）。*(2026-12-09 更正：同上，已在 T4 `f036e10` 门控。)*
  3. **侧栏已下架策略对照复选框**（`desk/app.py:64-73, 235-239`）：`PARKED_COMPARE_IDS` 隐藏了 6 条对照（`sleeve_mr`、`sleeve_donchian`、`sleeve_xs_mom`、`path_a_opt_hedge`、`param_sweep`、`benchmark`），勾选可重现。
  4. **嵌入式隐藏子面板**：`desk/lab_panel.py` 嵌在 `decision.py` / `composite_eval.py` *(2026-12-09 更正：`decision.py` 已于 G1 `e4e09c4` 移除内嵌，`composite_eval.py` 已于 `73003e1` / `fix/t3-signed` `e66aa17` 移除内嵌)*；`proxy_positions`、`ablation_panel`、`validation_panel`、`portfolio_panel` 嵌在 `概览对比`；`hv_panel` 与 `options_research_panel` 嵌在 `期权机会`；`behav_finance_panel` 嵌在 `情绪`；`npd_panel.render_npd_event_day_banner` 嵌在 `最终信号` 与 `日信号` 顶部。
  5. **完全未挂载的孤立模块（2 个）**：`desk/equity_timing_panel.py`、`desk/prediction_panel.py`（`desk/app.py:673` 注明预测归因 UI 已搁置；~~原记 `daily_update.py` 每天写 `lab/research/predictions/`~~ **2026-12-09 更正**：经核查 `daily_update.py` 并不写入 `lab/research/predictions/`，实际仅 `desk/prediction_panel.py` 按钮触发写入，`latest.json` 最后一次提交为 `2026-11-25`，且按钮已被 T4 `f036e10` 门控；T5 记为 **SKIPPED**）。

### 2.2 Desk 18 页面 `desk/local_bars.py` 暴露与缺陷矩阵

| # | 页面名（`DESK_PAGES`） | 主模块 | 直接/传递依赖 `local_bars.py` | 是否受 `RISK-OPEN` 或其他已知缺陷影响 |
|---|---|---|---|---|
| 1 | 最终信号 | `desk/final_signal.py` | 传递（经 `regime_board`/`decision`/`composite_eval`） | **间接高影响**：读取 `tech_score_latest.json`（`RISK-OPEN` 实体恒为 0）与 `execution_rules.json` 中已过时的 `vol_bypass` / `lab_edge_bypass`（`RISK-EXEC-BYPASS-STALE`）；`regime_board` 本身仅用 `close/high/low` *(2026-12-09 更正：`RISK-OPEN` 已在 T2 `fix/t2-local-bars-open` `02a061a` 修复；`lab_edge_bypass` 已在 T3 `fix/t3-signed` `e66aa17` 经磊签字关闭，`vol_bypass` 保留不变)* |
| 2 | 日信号 | `desk/app.py:497-623` + `premarket_compare.py` | 否（读 `l1_report.json`、`vol_engine_latest.json`） | `vol_engine_latest.json` 上游用 `load_local_bars`（仅用 close/high/low，无 `open` 失真）；但 L1 Path-A 本身停在 L0 |
| 3 | 决策 | `desk/decision.py` + `lab_panel.py` | 传递（经 `regime_board`/`composite_eval`） | 展示 `lab_panel`（L0 已关闭的截面反转结果）与 `execution_rules.json` 中过时旁路提示；`regime_board` 仅用 `close/high/low` *(2026-12-09 更正：`decision.py` 已于 G1 `e4e09c4`、`composite_eval.py` 已于 `73003e1` / `fix/t3-signed` `e66aa17` 移除 `lab_panel` 内嵌)* |
| 4 | 席位板块 | `desk/seat_board.py` | 否 | 依赖 `.cache/member/` 席位数据与 `l1_report.json`，无 `RISK-OPEN` 直接影响 |
| 5 | 技术分析 | `desk/tech_score_panel.py` → `desk/tech_score.py` | **直接**（`tech_score.py:13,296`） | **直接严重失真（RISK-OPEN）**：`tech_score.py:26` 回退 `open = close`，所有日 K 线实体长度恒为 0 *(2026-12-09 更正：已在 T2 `fix/t2-local-bars-open` `02a061a` 修复；G2 `c71126d` 复核后保留在“市场研究”)* |
| 6 | 图表 | `desk/chart_board.py` + `chart_flow.py` | **直接**（`chart_board.py:20,580`、`chart_flow.py:11`） | **直接中度失真（RISK-OPEN）**：`chart_board.py:83-86` 100% 用 `prev_close` 代替 `open`，隔夜跳空缺口被抹平，红绿柱与周/月线首日开盘失真 *(2026-12-09 更正：已在 T2 `fix/t2-local-bars-open` `02a061a` 修复；G2 `c71126d` 复核后保留在“市场研究”)* |
| 7 | 概览对比 | `desk/app.py:336-495` + 4 子面板 | 传递（经 `ablation_panel`/`blend_positions`） | 曲线对照本身读 `historical_backtest_latest.json` / proxy JSON（无 `RISK-OPEN`）；但展示的正式 Path-A 停在 L0（Stress `-2.34%`, PBO `0.73`） |
| 8 | 状态评分 | `desk/regime_board.py` + `regime_factor_eval.py` | **直接**（`regime_board.py:26,576,1002`） | 仅用 `close/high/low` 计算趋势/波动，不受 `open` 缺失直接失真；但上游 `.cache/history/` 含未复权换月跳空（`RISK-ROLL`） |
| 9 | 情绪 | `desk/sentiment_panel.py` + `behav_finance_panel.py` | **直接**（`behav_finance_panel.py:12,128`） | `behav_finance_panel` 仅用 `close/high/low`；无四级门禁正期望实证 |
| 10 | 期权机会 | `desk/options_panel.py` + `hv_panel.py` + `options_research_panel.py` | 否 | 内嵌 `credit_vertical_latest.json`（均笔 `-11.62` 元、无 Bid/Ask、仅 `settle_discount` 定价）与已下架 `path_a_opt_hedge`；含隐藏回测写按钮（`RISK-DESK-MUTATION`） |
| 11 | 虚拟组合 | `desk/virtual_portfolio_panel.py` | 否 | 账本完全隔离在 `data/virtual_portfolio/`；所有安全开关已核实为关闭/只读（`RESEARCH_ONLY`） |
| 12 | Gamma 结构 | `desk/gamma_panel.py` | 否 | 依赖 `data/gamma_wall/` 与 `cf_option_pressure.py`（自带保留 `open` 的 `_read_bars`）；仅研究观察，无策略验证 |
| 13 | 套利观察 | `desk/arb_panel.py` | **直接**（`arb_panel.py:12,211`） | **直接严重失真（RISK-OPEN）**：展示的 `arb_v12_bt_agri_black_latest.json` 经 `research/arbitrage_backtest.py` 100% 静默退化为 T+1 收盘成交；V1.3 反事实 0 成本且含 30 条疑似换月/跳空 |
| 14 | LSP 扫荡研究 | `desk/lsp_panel.py` | 否 | 读 `.cache/akshare/minute/` 15m/60m 与 `lab/research/lsp/`，不受日线 `RISK-OPEN` 影响；未过四级门禁 |
| 15 | P4 轻量ML | `desk/ml_panel.py` | 否 | 读 `lab/research/ml/p4_light_latest.json`：仅 CF 单品种 `n=208`（IS AUC `1.0` vs OOS AUC `0.678`），严重过拟合风险 |
| 16 | 影子归因·品类胜率 | `desk/shadow_perf_panel.py` | 否 | 读 `lab/research/validation/shadow_attribution_latest.json` 与 `data/shadow_perf/ledger.jsonl`（其中 `proxy_entry_share=60.61%`） |
| 17 | E1·情绪影子·不计分 | `desk/sentiment_history.py` | 否 | 仅读 `data/sentiment_mds/`，显式不计分 |
| 18 | E1·NPD影子·不计分 | `desk/npd_panel.py` | 否 | 仅读 `data/cotton/`，显式不计分 |

### 2.3 核心模块、脚本与 CLI 盘点

- **根目录核心引擎（41 个 `.py`）**：
  - 正式日更与回测链：`daily_update.py`、`historical_backtest.py`、`weekly_backtest.py`、`paper_book.py`、`book_core.py`、`signal_core.py`、`path_a_filters.py`、`position_rules.py`、`research_quality.py`、`research_experiment.py`、`notion_sync.py`。
  - 数据源客户端：`market_data.py`、`member_rank.py`、`public_curve.py`、`minute_data.py`、`warehouse_receipt.py`、`basis_data.py`、`tqsdk_client.py`、`ifind_call.py`、`fuyao_client.py`。
  - 研究/代理/期权脚本：`proxy_cta.py`、`paper_sleeves.py`、`benchmark_stack.py`、`param_sweep.py`、`vol_engine.py`、`vol_factor_combo.py`、`iv_breakout.py`、`gamma_wall.py`、`option_hedge.py`、`option_compare.py`、`sentiment_mds.py`、`cotton_npd.py`、`equity_timing.py`、`regime_enable.py`、`supertrend.py`、`ema_cross.py`、`wyckoff_pullback.py`、`volume_price.py`、`prediction_log.py`、`prediction_score.py`、`lab_signal.py`。
- **`scripts/`（23 文件）**：含 2 个定时采集器（`gamma_wall_daily_collect.py`、`run_options_chain_collect.py`）、期权回测与健康检查（`run_options_credit_bt.py`、`options_intraday_health.py`、`fetch_czce_official_expiry.py`）、审计与对照脚本（`audit_exit_vs_daily.py`、`run_dual_source_diff.py`、`run_shadow_perf.py`、`render_readme_kpi.py`）、影子策略与消融（`shadow_supertrend.py`、`shadow_ema_cross.py`、`shadow_pullback_abc.py`、`lsp_shadow.py`、`lsp_mtf_compare.py`、`order_block_shadow.py`、`sentiment_shadow.py`、`run_sentiment_shadow_range.py`、`strategy_blend_grid.py`、`strategy_indicator_ablation.py`）、探活与缓存刷新（`probe_tqsdk.py`、`probe_fuyao.py`、`refresh_chart_history.py`）。
- **`lab/scripts/`（19 文件）**：因子面板与 IC/OOS 链（`ingest_bars_from_path_a.py`、`build_factor_panel.py`、`run_ic_groups.py`、`run_oos_vs_path_a.py`、`run_oos_smoke.py`）、验证与计分卡（`run_formal_scorecard.py`、`run_pbo_path_a.py`、`run_portfolio_risk.py`、`run_r2_align_paper.py`、`run_vol_bypass_validate.py`、`run_vnpy_cta_applicability.py`）、LSP/ML/Gamma（`run_lsp_cf.py`、`run_p4_light.py`、`run_gamma_research.py`）、数据回填（`backfill_front_month_daily.py`、`backfill_member_cache.py`）。
- **`research/`（93 文件）**：包含 `research/audit/`（已建成的 P0/P1/四级门禁/影子账本规格/因子审计算法，**待合并审批**）、`research/options/`（Black-76、美式二叉树、Greeks、IV 曲面、信用价差回测、upgrade_gate）、`research/data_quality/`、`research/governance/`、`research/execution/`、`research/shadow_perf/`、`research/arbitrage_backtest.py`、`research/desk_daily_refresh.py` 等。
- **`virtual_portfolio/`（10 文件）**：独立虚拟组合引擎与权限/污染护栏（`engine.py`、`ledger.py`、`permissions.py`、`guard.py`、`signal_inbox.py`、`adapters/l1.py`）。

### 2.4 数据源与缓存目录盘点

详见 `docs/irp/IRP_DATA_DICTIONARY.md`。核心缓存规模：`.cache/sina/`（457.7 MB，1,794 文件，**缺少 2025 年前单月交割合约**）、`.cache/member/`（272.7 MB，848 文件）、`.cache/akshare/`（18.7 MB，925 文件，含分钟线与期权 IV）、`.cache/history/`（15.0 MB，27 个 `{CODE}0.json` 主连日线，含完整工作日 `open`）、`.cache/warehouse/`（0.25 MB，49 文件）。

- **2026-12-09 更正（T2.5b / T2.5c 实测补充）**：
  - T2.5b 对 `.cache/history/` 近 60 天 git 历史抽样 5 品种（`RB0/CF0/MA0/AU0/I0`）检出 **16 次同日 OHLCV 事后改写**（含 `RB0` 2026-12-01 收盘差 26 点、`AU0` 2026-11-25 收盘差 2 点）。
  - **T2.5c**（`fix/t25c-history-same-day-refresh` `38442fc`）已实现纯免费源在“当日（`date == expected_iso`）”覆盖同日终盘行；但**次日修订场景仍依赖 TqSdk 全量合并**（`chart_dirty=True`）。
  - 对 `data_snapshot_id` 含义明确要求：**必须记录文件 `sha256`，不能只记路径**（否则无法识别同路径文件的事后改写）。

### 2.5 六个 GitHub Workflows 盘点（`.github/workflows/*.yml`）

| Workflow | 触发时间（UTC / 北京时间） | 权限 | 主要执行脚本 | 写入路径（`git add`） | 是否 `git push` 到 `main` | 最近运行状态 |
|---|---|---|---|---|---|---|
| `ci.yml` | `push` / `pull_request` | `contents: read` | `pytest`（3 个正式门禁 + 全量 `tests/`） | 无 | **否** | `success`（2026-12-08 PR #36） |
| `daily.yml` | `30 7 * * 1-5`（工作日 15:30 CST） | **`contents: write`** | `pytest` → `daily_update.py` → `notion_sync.py signals/trades/verify` | `archive/*.json`、`l1_report*.json`、`paper_book_latest.json`、`data/`（多子目录）、`lab/research/`（多子目录）、`-f .cache/{member,akshare,warehouse}/` | **是** | `success`（2026-12-09） |
| `gamma_wall_daily.yml` | `35 8 * * 1-5`（工作日 16:35 CST） | **`contents: write`** | `scripts/gamma_wall_daily_collect.py` | `data/gamma_wall/` | **是** | `success`（2026-12-09） |
| `options_bidask_intraday.yml` | `45 6 * * 1-5`（工作日 14:45 CST） | **`contents: write`** | `scripts/run_options_chain_collect.py --codes CF,SR,MA --tq-live-only --dual-month` | `data/options/snapshots/`、`data/options/upgrade_gate_latest.json` | **是** | `success`（2026-12-09） |
| `weekly.yml` | `0 1 * * 6`（周六 09:00 CST） | **`contents: write`** | `pytest` → `weekly_backtest.py` → `notion_sync.py backtest` | `weekly_backtest_latest.json`、`equity_state.json`、`archive/*.json`、`-f .cache/member/` | **是** | 未在近 10 次列表（**未确认**是否在 UI 禁用） |
| `historical_backtest.yml` | `0 13 * * 0`（周日 21:00 CST） | **`contents: write`** | `historical_backtest.py --fill next_open` → `notion_sync.py backtest/annual` | `historical_backtest_latest.json`、`historical_equity_curve.svg`、`archive/*.json`、**`universe.json`** | **是** | 未在近 10 次列表（YAML 未暂停，UI 状态**未确认**） |

### 2.6 Notion 同步盘点（`notion_sync.py` + `notion_ids.json`）

- 支持子命令：`signals`（默认）、`backtest`、`annual`（`annual_backtest`/`1y`）、`trades`（`trade`/`ledger`）、`dedupe`、`verify`、`brief`（`trade_brief`/`actionable`）。
- 仅在 `NOTION_TOKEN` 非空时运行，单向推送（GitHub Actions → Notion DB），无 Notion → GitHub 反向覆盖写入。由 `daily.yml`、`weekly.yml`、`historical_backtest.yml` 触发。

### 2.7 账本隔离边界盘点

| 账本域 | 路径 | 写入源 | 隔离状态 |
|---|---|---|---|
| **正式模拟仓 (`paper_book`)** | `paper_book_latest.json` | `daily_update.py` / `paper_book.py` / `desk/app.py` 侧栏按钮 | 与 `virtual_portfolio`、`research/audit` 隔离；但 `desk/app.py` 暴露手动刷新按钮（`RISK-DESK-MUTATION`） |
| **既有影子归因 (`shadow_perf`)** | `data/shadow_perf/ledger.jsonl` | `scripts/run_shadow_perf.py`（`daily.yml`） | 不写 `paper_book`；当前记录 `proxy_entry_share=60.61%` |
| **四级门禁隔离影子账本** | `data/research_audit/shadow/`（规格已定，尚未启动） | `research/audit/shadow_ledger.py` | 强路径护栏禁止写 `paper_book`/`execution_rules`、`live_trading=False`、`emits_signals=False` |
| **虚拟组合 (`virtual_portfolio`)** | `data/virtual_portfolio/A01/{account,equity,positions}.json` + `ledger.jsonl` | `virtual_portfolio/engine.py` / `desk/virtual_portfolio_panel.py` | **隔离完整**：`ACCOUNT_MODE=RESEARCH_ONLY`、`MARGIN_STATUS=UNVERIFIED`、三大自动开关全 `false`，且有 `test_vp_phase1a.py` / `test_vp_phase1b0.py` 防污染护栏 |
| **期权研究纸面账本** | `data/options/paper/`（可选） | `research/options/paper/ledger.py` | 不写 `paper_book` 与正式 Path-A |

---

## 3. 完整裁决表（含四级门禁引用及与 V1.1 预填裁决差异）

### 3.1 展示层页面与模块裁决（18 主页 + 2 孤立模块）

| # | 页面 / 模块 | 裁决 | 目标工作区 | 代码位置 | 四级门禁 / 质量依据 | 理由与与 V1.1 预填差异 |
|---|---|---|---|---|---|---|
| 1 | 最终信号 | **KEEP** | A. 决策中心 | `desk/final_signal.py` | 展示正式 Path-A（**L0**） | 核心决策入口；须标注 `vol_bypass`/`lab_edge_bypass` 已过时提示并移除对失真 `tech_score` 的隐式依赖 |
| 2 | 日信号 | **MERGE** | A. 决策中心（并入最终信号） | `desk/app.py:497-623`、`desk/premarket_compare.py` | 正式 Path-A（**L0**） | 与最终信号数据高度重叠（均读 `l1_report.json` + `paper_book`），合并后保留历史追踪与组合帽明细 |
| 3 | 决策 | **KEEP** | A. 决策中心 | `desk/decision.py` | 正式 Path-A（**L0**） | 呈现入场条件、风险预算与反证；须剔除/折叠已关闭 L0 截面因子的 `lab_panel` 嵌入 |
| 4 | 席位板块 | **KEEP** | B. 市场研究 | `desk/seat_board.py` | 数据组件（无 `RISK-OPEN`） | 席位集中度与多空结构具有独立市场研究价值，保留为市场研究工作区核心 |
| 5 | 技术分析 | **FREEZE**（待修 `RISK-OPEN` 后再 MERGE）*(2026-12-09 更正：T2 `02a061a` 已修 `RISK-OPEN`，G2 `c71126d` 复核后保留于市场研究子视图)* | B. 市场研究（修复后并入图表） | `desk/tech_score.py`、`desk/tech_score_panel.py` | **正确性缺陷（RISK-OPEN）**：`open == close` 实体恒为 0 *(2026-12-09 更正：T2 `02a061a` 已修复)* | **修正 V1.1**：V1.1 上表写 `MERGE`、下表写“待修复后再裁决”；按 2.3 规则正确性未修前不得 KEEP/MERGE，先判 **FREEZE**，待 RISK-OPEN 修复并复核后再并入图表 |
| 6 | 图表 | **FREEZE**（待修 `RISK-OPEN` 后再 KEEP/MERGE）*(2026-12-09 更正：T2 `02a061a` 已修 `RISK-OPEN`，G2 `c71126d` 复核后保留于市场研究子视图)* | B. 市场研究 | `desk/chart_board.py`、`desk/chart_flow.py` | **正确性缺陷（RISK-OPEN）**：用 `prev_close` 替代 `open` 抹平跳空 *(2026-12-09 更正：T2 `02a061a` 已修复)* | **修正 V1.1**：同上，未修复 `RISK-OPEN` 前先判 **FREEZE**（展示层加失真警示），修复后再作为市场结构主图吸收技术分析 |
| 7 | 概览对比 | **MERGE** | E. 组合与绩效审计 | `desk/app.py:336-495` + 4 子面板 | Path-A（**L0**，Stress `-2.34%`，PBO `0.73`） | **修正 V1.1**：V1.1 建议“与状态评分整合”，但实查其内嵌 `proxy_positions`、`ablation_panel`、`validation_panel`、`portfolio_panel`，职责实为组合/策略绩效对比，应并入 **E. 组合与绩效审计**，而非与市场状态评分合并 |
| 8 | 状态评分 | **MERGE** | A. 决策中心 / B. 市场研究 | `desk/regime_board.py`、`desk/regime_factor_eval.py` | 仅用 `close/high/low`；受 `RISK-ROLL` 影响 | 与市场结构/波动率环境指标整合（保留底层模块） |
| 9 | 情绪 | **HIDE** | B. 市场研究（辅助折叠） | `desk/sentiment_panel.py`、`desk/behav_finance_panel.py` | 未过四级门禁 | 从主导航隐藏，降为辅助参考，不作为核心决策打分项 |
| 10 | 期权机会 | **MERGE** | C. 期权与风险定价 | `desk/options_panel.py`、`hv_panel.py`、`options_research_panel.py` | 内嵌 `credit_vertical`（**FREEZE**）与已下架 `path_a_opt_hedge` | 与 Gamma 合并为 C 工作区；显式区分合成保护 vs 上市期权，剥离或锁定写按钮（`RISK-DESK-MUTATION`） |
| 11 | Gamma 结构 | **MERGE** | C. 期权与风险定价 | `desk/gamma_panel.py`、`desk/cf_option_pressure.py` | 数据组件（自带保留 `open` 读取器） | 与期权机会、IV/HV、Greeks 整合入 C 工作区 |
| 12 | 虚拟组合 | **KEEP** | E. 组合与绩效审计（独立隔离页） | `desk/virtual_portfolio_panel.py`、`virtual_portfolio/` | 账本隔离通过 `test_vp_phase1a/1b0` | 保持强隔离与只读/RESEARCH_ONLY 边界，绝不混入正式绩效 |
| 13 | 套利观察 | **FREEZE** | D. 策略实验室（冻结归档） | `desk/arb_panel.py`、`research/arbitrage_backtest.py` | **L0**（3 项正确性缺陷 + 门控后收益为负） | 与 V1.1 一致：冻结扩展，直至 `RISK-OPEN` 与零成本/换月问题修复 *(2026-12-09 更正：`RISK-OPEN` 已在 T2 `fix/t2-local-bars-open` `02a061a` 修复，但零成本与换月问题未解，维持 FREEZE)* |
| 14 | LSP 扫荡研究 | **HIDE** | D. 策略实验室 | `desk/lsp_panel.py`、`lab/lsp/` | 未过 L1 | 低频实验，移出日常主导航，保留代码与 15m/60m 事件数据 |
| 15 | P4 轻量ML | **FREEZE** | D. 策略实验室 | `desk/ml_panel.py`、`lab/scripts/run_p4_light.py` | 未过 L1（CF 单品种 `n=208`，IS AUC `1.0` vs OOS `0.678`） | **明确 V1.1**：V1.1 写 `HIDE / FREEZE`，依据实测过拟合证据直接判 **FREEZE**（并从主导航隐藏） |
| 16 | 影子归因·品类胜率 | **KEEP** | E. 组合与绩效审计 | `desk/shadow_perf_panel.py`、`research/shadow_perf/` | 诊断组件（标注 `proxy_entry_share=60.61%`） | 保留归因基础设施；后续与 `research/audit/shadow_ledger.py` 区分账本标识 |
| 17 | E1·情绪影子·不计分 | **MERGE** | E. 组合与绩效审计（并入影子归因） | `desk/sentiment_history.py` | 仅观察不计分 | 合并至影子验证工作区，减少顶层导航噪音 |
| 18 | E1·NPD影子·不计分 | **MERGE** | E. 组合与绩效审计（并入影子归因） | `desk/npd_panel.py`、`cotton_npd.py` | 仅观察不计分 | 同上，保留 `final_signal` 顶部事件提醒横幅（可折叠） |
| 19 | *(孤立)* 权益择时面板 | **HIDE** | D. 策略实验室 | `desk/equity_timing_panel.py`、`equity_timing.py` | 未接入主导航、未过 L1 | 登记为隐藏/孤立资产，保留代码不删除 |
| 20 | *(孤立)* 预测归因面板 | **DEPRECATE**（T5 记为 **SKIPPED**） | 处于休眠状态（无后台自动写入） | `desk/prediction_panel.py`、`prediction_log.py`、`prediction_score.py` | UI 已搁置（`app.py:673`）；~~原记 `daily_update.py` 每天写 `lab/research/predictions/`~~ **2026-12-09 更正**：`daily_update.py` 无 `prediction` 写入，实际仅由面板按钮手工触发，`latest.json` 最后提交为 `2026-11-25`，且按钮已被 T4 `f036e10` 门控 | 原误判“后台日更持续写入”已更正，无空转写入风险；T5 记为 **SKIPPED**，保留休眠代码不改动 |

### 3.2 研究线、核心引擎与基础设施裁决

| # | 研究线 / 能力 | 裁决 | 生命周期 / 四级门禁 | 代码位置 | 核实依据与与 V1.1 差异 |
|---|---|---|---|---|---|
| 21 | 正式 Path-A 引擎（日更+回测+纸面仓） | **KEEP**（暂停策略扩展） | 既有正式基线 / 回填 **L0**（Stress `-2.34%`, PSR `0.427`, PBO `0.73`） | `historical_backtest.py`、`daily_update.py`、`paper_book.py`、`book_core.py` | 作为核心基础设施保留；但按 L0 现状不基于该入场开展 R9 扩展（已改期） |
| 22 | 研究审计框架（`research/audit/`） | **KEEP**（待合并审批） | 验证层唯一实现（78 passed, 4 xfailed） | `research/audit/{auditor,gate_tiers,shadow_ledger,experiment_ledger,oos_tracker,walk_forward_audit,multiple_testing_audit,cost_stress_audit,post_trade_review,raw_bars}.py` | 与 V1.1 一致：已在独立分支建成并测试，作为 IRP 验证层底座，须先走审批合并 |
| 23 | 截面反转多因子链（Lab 因子面板 + IC/OOS） | **FREEZE**（研究线关闭） | **RETIRED / L0**（4 项正确性缺陷 + 20 万账户 8 腿最低敞口 22 万不可交易） | `lab/scripts/{ingest_bars_from_path_a,build_factor_panel,run_ic_groups,run_oos_vs_path_a}.py` | 与 V1.1 + 12-09 裁决一致：关闭该研究线，保留脚本与 `exp_xs_reversal_life_death_v1` 失败证据；须同步停用 `execution_rules.json` 中指向它的 `lab_edge_bypass` |
| 24 | 日频止损对照试点（C1/C2/C3） | **FREEZE**（归档） | **RETIRED / L0**（15 变体全负期望，OOS 保持锁定） | `research/audit/pilots/run_daily_stop_pilot.py`、`data/research_audit/pilots/` | 与 V1.1 一致：在五类功能裁决中归入 **FREEZE**（生命周期 `RETIRED`），永久保留记录 |
| 25 | `vol_bypass` 多维波动旁路 | **DEPRECATE**（配置停用待批） | **RETIRED**（`vol_bypass_validate_latest.json`：收益 `+5.23% → -2.69%`，MaxDD `6.11% → 11.33%`） | `vol_factor_combo.py`、`execution_rules.json:30-39` | **修正/细化 V1.1**：不仅标注 RETIRED，且实查发现 `execution_rules.json` 仍将其设为 `enabled: true (action: observe)`，建议经人工审批后改为 `DEPRECATE` 并关闭配置开关 |
| 26 | `vnpy` CTA 适用性探测 | **FREEZE** | **L0**（`adopt_list=[]`，4/5 品种中位负收益） | `lab/scripts/run_vnpy_cta_applicability.py` | 明确 V1.1 `HIDE / FREEZE` 为 **FREEZE**，仅归档不扩展 *(2026-12-09 更正：路线图提及的 `vnpy` 探测页在当前 `desk/nav.py` 导航中未找到，仅存脚本与历史产物，状态待确认)* |
| 27 | 期权信用价差研究回测 | **FREEZE** | **L0**（`n_closed=65`，均笔 `-11.62` 元，总盈亏 `-755` 元；CF/SR/MA 有效 Bid/Ask 日数 = `0`） | `research/options/strategies/credit_vertical.py`、`scripts/run_options_credit_bt.py` | 与 V1.1 一致：冻结至 `upgrade_gate_latest.json` 达到 F2a 门槛并完成真实 Bid/Ask 标定 |
| 28 | 数据质量门禁与治理底座 | **KEEP** | 正式门禁（`test_rule_lock` / `test_freeze_fix_gates` 全过） | `research_quality.py`、`research/data_quality/`、`research/governance/` | 核心安全护栏，继续复用不另建 |
| 29 | Notion 单向同步（`notion_sync.py`） | **KEEP** | 知识层协作通道 | `notion_sync.py`、`notion_ids.json` | 保持单向推送，Phase 2 补齐 `research_id` 与 commit 双向引用 |
| 30 | 6 个 GitHub Actions Workflows | **KEEP**（需收紧写权限） | `ci.yml` 只读；其余 5 个含 `contents: write` | `.github/workflows/*.yml` | 保留自动化能力，但将 5 个直接 push `main` 的写权限与 `historical_backtest.yml` 写 `universe.json` 登记为高风险（`RISK-CI-WRITE`、`RISK-HIST-WF-UNIVERSE`） |

### 3.3 裁决计数汇总（共 30 项）

| 裁决分类 | 数量 | 明细 |
|---|---:|---|
| **KEEP** | 10 | 最终信号、决策、席位板块、虚拟组合、影子归因·品类胜率、正式 Path-A 引擎、研究审计框架(`research/audit/`)、数据质量与治理底座、Notion 同步、6 个 GitHub Actions Workflows（含收紧写权限条件） |
| **MERGE** | 7 | 日信号、概览对比、状态评分、期权机会、Gamma 结构、E1·情绪影子、E1·NPD影子 |
| **HIDE** | 3 | 情绪、LSP 扫荡研究、权益择时面板（孤立） |
| **FREEZE** | 8 | 技术分析、图表、套利观察、P4 轻量ML、截面反转多因子链（RETIRED）、日频止损试点（RETIRED）、vnpy CTA 探测、期权信用价差回测 |
| **DEPRECATE** | 2 | 预测归因面板/后台写入、`vol_bypass` 配置启用项（待人工批准） |

*(注：上表 30 项逐项核对：KEEP = 10 [#1,3,4,12,16,21,22,28,29,30]、MERGE = 7 [#2,7,8,10,11,17,18]、HIDE = 3 [#9,14,19]、FREEZE = 8 [#5,6,13,15,23,24,26,27]、DEPRECATE = 2 [#20,25]，合计 = 30。)*
*(2026-12-09 更正：G1–G6 落地后，原 HIDE 3 项中 `情绪` 与 `LSP 扫荡研究` 已分别收入“市场研究”与“策略实验室”子视图，孤立未挂载模块仍为 2 个〔`equity_timing_panel`、`prediction_panel`〕；原 FREEZE 项中 `技术分析` 与 `图表` 因 T2 `02a061a` 修复 `RISK-OPEN` 经 G2 复核保留于“市场研究”；G6 新增只读叶视图“数据资产”；总顶层导航为 7 项入口 + 19 个叶子子视图，见 `desk/nav.py`。)*

---

## 4. 已有文档索引（沿用 / 已过时 / 与本次结论冲突）

仓库根目录（2 份）+ `docs/`（43 份）共 **45 份既有 Markdown 文档**，关键文档索引与状态核定如下：

| 文档路径 | 原定位 / 日期 | 状态分类 | 沿用 / 过时 / 冲突说明 |
|---|---|---|---|
| `docs/UPGRADE_ITERATIONS.md` (694L) | 合并刀序权威（2026-11-23） | **部分冲突 / 需同步** | 原定 12-10 的 R9 五组出场对照已改期；四级门禁与截面反转关闭未反映在其中 |
| `docs/UPGRADE_R_TRACK.md` (591L) | 轨 R 升级清单（2026-11-23） | **部分过时 / 冲突** | 基于旧 `v13-tradability` 基线；R9 已改期、R14 另见 `CARRY_SLEEVE_R14.md`；R0–R7b 已落地 |
| `docs/R_TRACK_HANDOFF.md` (136L) | R7a/R7b 交接文档（2026-11-24） | **已过时（历史归档）** | R7b 签字与 11-25 正式窗已完结并固化在 `configs/formal_rule_lock.json` |
| `docs/STRATEGY_EVIDENCE_REVIEW.md` (167L) | 20 万个人账户策略证据综述 | **沿用** | 与 12-09 审计结论高度一致（强调 20 万可交易性约束与真实经济逻辑） |
| `docs/audit/VP_PHASE1_GO_NO_GO.md` (190L) 及同目录 14 份 VP 文档 | Virtual Portfolio Phase 0/1A/1B-0 审计与规格 | **沿用** | `virtual_portfolio/` 独立边界、权限开关与防污染护栏依然完全有效，作为 IRP 账本隔离范本 |
| `docs/options/AUDIT_PHASE1.md` / `DESIGN_PHASE1.md` / `ROADMAP.md` / `SPECS_CF_SR_MA.md` | 期权研究台阶段 A 审计与设计（2026-11-15） | **沿用（受 F2a 门控约束）** | 隔离原则与 CF/SR/MA 规格沿用；但实测当前有效 Bid/Ask 天数仍为 0，信用价差回测为负，维持 FREEZE |
| `docs/CARRY_SLEEVE_R14.md` (240L) | R14 期限结构独立袖套细化方案 | **受阻 / 待数据前提** | 依赖历史单月交割合约与复权主连（当前 `RISK-CARRY` / `RISK-ROLL` 未解决，暂不可直接实施） |
| `docs/DESK_EVAL_BRIEF.md` (244L) | 研究台完整功能说明（2026-11-15） | **已过时（部分失真）** | 未反映新增页面、未披露 `RISK-OPEN` 对技术评分/图表/套利的影响、未反映四级门禁现状 |
| `docs/P0_CODE_AUDIT.md` (121L) | 代码级研究可信度清单（2026-11-15） | **沿用（增量被 `research/audit/` 承接）** | 早期审计基线，相关缺陷与门禁现已纳入 `IRP_RISK_REGISTER.md` 与 `research/audit/` |
| `docs/PHASE2_AUDIT_DECISIONS.md` (114L) | 第二阶段审计取舍（2026-11-15） | **历史归档** | T-DU/T-GV/T-P1 已完成，余项已被 `UPGRADE_ITERATIONS.md` 及 IRP V1.1 接管 |
| `docs/OFFICIAL_DATA_PIPELINE_DESIGN.md` (163L) | 官方逐合约日行情设计（仅设计） | **沿用（但一处状态冲突）** | 设计方案仍是解决 `RISK-ROLL`/`RISK-CARRY` 的备选路径；但文中称“`historical_backtest.yml` 继续暂停”，而当前 YAML 中 schedule 仍启用（需人工核实 UI） |
| `docs/SIGNAL_QUALITY_FRAMEWORK.md` (428L) | SQF 信号质量评价设计（仅设计） | **部分冲突（防重复建设）** | 尚未实现代码；V1.1 明确验证层统一复用 `research/audit/` 四级门禁，不得另建第二套 SQF 体系 |
| `docs/ARBITRAGE_VOLATILITY_UPGRADE.md`、`docs/VOLATILITY_ENGINE_SPEC.md`、`docs/gamma_wall_*.md`、`docs/cotton_npd.md` | 子研究线设计文档 | **沿用为参考** | 其中套利 V1.1–V1.3 已降级 FREEZE；其余仅作隔离研究文档 |
| `docs/UPGRADE_PLAN.md`、`docs/research_roadmap_12_weeks.md`、`docs/CURSOR_PROMPTS_R0_R1.md` | 早期路线图与执行提示 | **已过时（历史归档）** | 已被 IRP V1.1 与 `docs/irp/IRP_ROADMAP.md` 取代 |
| `README.md`、`MOBILE.md` | 仓库入口与移动端操作说明 | **部分需同步** | `README.md` 为公共主页，KPI 块受 `render_readme_kpi.py` 管理；未体现 IRP 分层与 `research/audit/` |

---

## 5. 测试基线与未验证范围

- **本次实际执行的安全只读测试**（9 个文件，0 外部写入、0 网络请求、0 账本变更）：
  - `tests/test_research_gate_tiers.py`（14 passed）
  - `tests/test_xs_reversal_life_death.py`（6 passed）
  - `tests/test_research_factor_arb_audit.py`（5 passed）
  - `tests/test_research_auditor_p0.py`（11 passed）
  - `tests/test_research_auditor_p1.py`（15 passed）
  - `tests/test_timing_fill_minimal.py`（7 passed, 4 xfailed）
  - `tests/test_freeze_fix_gates.py`（8 passed）
  - `tests/test_rule_lock.py`（11 passed）
  - `tests/test_formal_write_dirty_exit2.py`（1 passed）
  - **合计：`78 passed, 4 xfailed`（0 failed）**。
- **未运行测试（103 个 `tests/test_*.py`）**：因 Phase 0 严禁触发任何数据写入、缓存变更或外部副作用，未逐一确认隔离性前不运行，统一标为 **“未验证”**（注：GitHub Actions `ci.yml` 于 2026-12-08 PR #36 全量跑通 `pytest tests/ -q`）。
- **2026-12-09 更正（T11 测试隔离与全新 CI Checkout 验证）**：已完成全量测试文件写入审计与隔离改造——`fix/test-isolation`（`4b74114`）隔离了 `tests/test_lsp_shadow.py` 覆写 `data/lsp/shadow/lsp_shadow_DEMO_*.json`；`fix/t11-test-isolation`（`93c4326`）新增 `tests/conftest.py` 会话级仓库写入守卫；`fix/t11-ci-fresh-checkout`（`52124b4`）解耦 `tests/test_research_gate_tiers.py` 对 git-ignored `pilot_train_val_report.json` 的硬依赖；9 个基线只读测试保持 **`78 passed, 4 xfailed`**，全量测试运行后仓库脏文件数 = `0`。
