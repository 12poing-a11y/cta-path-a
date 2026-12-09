# IRP Phase 0 系统依赖图与单点故障分析（`IRP_DEPENDENCY_MAP.md`）

- **审计基线**：`origin/main` = `7e50b77`；工作分支 `feat/irp-phase0`（基于 `2adc84f`）
- **审计日期**：2026-12-09

---

## 1. 端到端数据流与依赖全景图

```mermaid
flowchart LR
    subgraph Sources["外部数据源 & 本地缓存 (.cache/)"]
        SINA["Sina 免费行情\n.cache/history/{CODE}0.json (含open)\n.cache/sina/ (缺2025前单月)"]
        EXCH["交易所席位/仓单\n.cache/member/ (273MB)\n.cache/warehouse/"]
        AK["AkShare 分钟/期权IV\n.cache/akshare/minute/\n.cache/akshare/option_iv/"]
        TQ["TqSdk / iFinD / Fuyao\n(期权实时Bid-Ask / 回退)"]
    end

    subgraph Workflows["GitHub Actions (6个)"]
        WF_D["daily.yml\n工作日15:30 CST [write+push]"]
        WF_H["historical_backtest.yml\n周日21:00 CST [write+push]"]
        WF_W["weekly.yml\n周六09:00 CST [write+push]"]
        WF_G["gamma_wall_daily.yml\n工作日16:35 CST [write+push]"]
        WF_O["options_bidask_intraday.yml\n工作日14:45 CST [write+push]"]
        WF_CI["ci.yml\npush/PR [read-only]"]
    end

    subgraph Core["核心计算与加载层"]
        MD["market_data.py\n(保留open)"]
        LB["⚠️ desk/local_bars.py\n(_read_bars 丢弃 open!)"]
        DU["daily_update.py"]
        HB["historical_backtest.py\n+ book_core.py + signal_core.py"]
        PB["paper_book.py"]
        NS["notion_sync.py"]
        RA["research/audit/*\n(只读审计 + L0-L3门禁)"]
        VP["virtual_portfolio/*\n(RESEARCH_ONLY 隔离)"]
    end

    subgraph Artifacts["产物与账本"]
        SSOT["execution_rules.json\nuniverse.json\nconfigs/formal_rule_lock.json"]
        L1["l1_report.json\npaper_book_latest.json"]
        BT["historical_backtest_latest.json\nweekly_backtest_latest.json"]
        LAB_OUT["lab/data/bars/continuous/ (无open)\nlab/research/oos/ & arb_*"]
        OPT_OUT["data/options/*\ndata/gamma_wall/*"]
        VP_OUT["data/virtual_portfolio/A01/*"]
        AUD_OUT["data/research_audit/*"]
    end

    subgraph Desk["Streamlit 研究台 (desk/app.py · 18页)"]
        D_DEC["A. 最终信号 / 日信号 / 决策"]
        D_MKT["B. 席位 / 技术分析⚠️ / 图表⚠️ / 状态评分"]
        D_OPT["C. 期权机会 / Gamma结构"]
        D_LAB["D. 套利观察⚠️ / LSP / P4 ML"]
        D_PF["E. 概览对比 / 虚拟组合 / 影子归因 / E1×2"]
    end

    SINA --> MD & LB
    EXCH --> DU & HB
    AK --> DU & HB & OPT_OUT
    TQ --> WF_O & HB

    WF_D --> DU --> L1
    WF_D --> PB --> L1
    WF_D --> NS
    WF_H --> HB --> BT
    WF_H --> NS
    WF_W --> BT & NS
    WF_G --> OPT_OUT
    WF_O --> OPT_OUT

    SSOT --> DU & HB & PB & RA
    MD --> DU & HB
    LB --> LAB_OUT & D_MKT & D_LAB & D_DEC

    L1 --> D_DEC & D_OPT
    BT --> D_PF & D_DEC
    LAB_OUT --> D_LAB & D_DEC
    OPT_OUT --> D_OPT
    VP --> VP_OUT --> D_PF
    RA --> AUD_OUT
```

---

## 2. 关键单点故障（SPOF）与扇出分析

### 2.1 SPOF #1（最高风险）：`desk/local_bars.py`（`_read_bars` L52–59 丢弃 `open`）

**直接调用方共 17 个生产/研究模块（含传递依赖共 26 个脚本/面板）**：

| 扇出类别 | 直接调用模块 | 下游产物 / 页面 | `open` 丢失实际后果 |
|---|---|---|---|
| **直接失真（声称 `next_open` 或强依赖 `open`）** | `research/arbitrage_backtest.py` (`L449,467-468`) | `lab/research/arb_v12_bt_agri_black_latest.json`、`desk/arb_panel.py` | `next_open_else_close` **100% 静默退化为 T+1 收盘成交** |
| **直接失真（上游毒化整条 Lab 链）** | `lab/scripts/ingest_bars_from_path_a.py` (`L13,26`) | `lab/data/bars/continuous/*.json` → `lab_common.py` → `run_ic_groups.py` / `run_oos_vs_path_a.py` | 整条因子链缺失 `open`，只能计算 `close[t+1]/close[t]-1`（T 收盘建仓） |
| **直接失真（技术形态退化）** | `desk/tech_score.py` (`L13,26,296`) | `data/tech_score_latest.json` → `desk/tech_score_panel.py` → `desk/final_signal.py` | `open` 回退为 `close`，所有日 K 线实体恒为 0 |
| **直接失真（视觉与周期聚合）** | `desk/chart_board.py` (`L20,83-86,580`) | Desk 图表页 | `open` 100% 替换为 `prev_close`，抹平隔夜跳空缺口 |
| **仅用 `close/high/low`（暂无 `open` 失真但被锁死扩展能力）** | `desk/regime_board.py`、`desk/regime_factor_eval.py`、`desk/arb_panel.py`、`desk/behav_finance_panel.py`、`desk/chart_flow.py`、`vol_engine.py`、`vol_factor_combo.py`、`iv_breakout.py`、`lab/research/_arb_shadow_bt_1y.py`、`research/gemini_scheme_sim.py`、`research/gemini_tvs_per_symbol.py` | Desk 状态评分/情绪/决策/最终信号、`vol_engine_latest.json`、`iv_breakout_validate_latest.json` | 当前未读 `open`，但任何未来在其上加 `next_open` 回测都会静默踩坑 |

*(对照：`desk/cf_option_pressure.py:70` 自行实现 `_read_bars` 保留了 `open`；`historical_backtest.py` / `daily_update.py` 经 `market_data.py` 读取，保留了 `open`。)*

### 2.2 SPOF #2：配置 SSOT（`execution_rules.json` + `universe.json` + `configs/formal_rule_lock.json`）

- `execution_rules.json` 被 `historical_backtest.py`、`daily_update.py`、`paper_book.py`、`desk/app.py`、`desk/final_signal.py`、`research/audit/auditor.py`、`tests/test_rule_lock.py` 共同读取。
- `configs/formal_rule_lock.json` 通过 LF-normalized SHA256 锁死 `execution_rules.json`，防止未经签字修改；但当前 `execution_rules.json` 内仍残留 `vol_bypass.enabled=true` 与 `lab_edge_bypass.enabled=true`（均为已否定/关闭研究线的遗留软旁路）。
- `universe.json` 在 `historical_backtest.yml` 中被纳入 `git add` 列表，存在 CI 自动回写配置面的风险（`RISK-HIST-WF-UNIVERSE`）。

### 2.3 SPOF #3：`daily.yml` + `daily_update.py`（单一大一统日更管道）

- 工作日 15:30 CST 单次运行 11–20 分钟，串联 pytest、行情/席位/仓单/分钟/期权 IV 抓取、Path-A 信号、`paper_book`、情绪/技术分/波动引擎/LSP/ML/Shadow 归因、Notion 同步以及 **对 15+ 路径的 `git add` + 直接 `git push origin main`**。
- 任一上游免费数据源超时或格式变动，可能导致部分快照滞后或整次提交失败；且直接 push `main` 容易与本地脏工作区（当前 `D:\AI\cta-path-a` 有 51 行未提交改动）冲突。

### 2.4 SPOF #4：离线曲线与合约历史缺口（`public_curve.py` & `.cache/sina/`）

- `public_curve.py` 依赖 Sina 单月合约接口构建主力换月与 `carry_gap_pct`；本地 `.cache/sina/` 无 2025 年前单月合约，导致任何涉及 2015–2024 期限结构的研究（包括截面反转与 R14 carry 袖套）均无法离线复现。

---

## 3. 页面 → 模块 → 数据输入 → 输出/副作用 完整映射表

| 页面（`DESK_PAGES`） | 调用模块链 | 读取数据/产物 | 潜在写副作用 |
|---|---|---|---|
| 最终信号 | `final_signal.py` → `decision.py` / `composite_eval.py` / `regime_board.py` / `sentiment_panel.py` / `npd_panel.py` | `l1_report.json`、`paper_book_latest.json`、`execution_rules.json`、`desk_composite_latest.json`、`tech_score_latest.json`、`data/cotton/` | 无（侧栏同步按钮除外） |
| 日信号 | `app.py` → `premarket_compare.py` / `equity_book.py` / `vol_engine_panel.py` | `l1_report.json`、`paper_book_latest.json`、`data/vol_engine_latest.json` | 无 |
| 决策 | `decision.py` → `regime_board.py` / `seat_board.py` / `composite_eval.py` / `lab_panel.py` | `historical_backtest_latest.json`、`universe.json`、`l1_report.json`、`lab/research/oos/oos_vs_path_a_latest.json` | 无 |
| 席位板块 | `seat_board.py` | `l1_report.json`、`.cache/member/` | 无 |
| 技术分析 | `tech_score_panel.py` → `tech_score.py` → `local_bars.py` | `data/tech_score_latest.json`、`.cache/history/` | 无 |
| 图表 | `chart_board.py` + `chart_flow.py` → `local_bars.py` | `.cache/history/`、`.cache/akshare/minute/`、`paper_book_latest.json` | 无 |
| 概览对比 | `app.py` → `loaders.py` + `proxy_positions` / `ablation_panel` / `validation_panel` / `portfolio_panel` | `historical_backtest_latest.json`、`weekly_backtest_latest.json`、`data/ablation/*`、`lab/research/validation/*`、`lab/research/portfolio/*` | 无 |
| 状态评分 | `regime_board.py` + `regime_factor_eval.py` → `local_bars.py` | `.cache/history/`、`external/event_factors_latest.json`（可选） | 无 |
| 情绪 | `sentiment_panel.py` + `behav_finance_panel.py` → `local_bars.py` | `data/sentiment_mds/`、`paper_book_latest.json`、`.cache/history/` | 含刷新波动引擎按钮（可写 `data/vol_engine_latest.json`） |
| 期权机会 | `options_panel.py` + `hv_panel.py` + `options_research_panel.py` | `paper_book_latest.json`、`l1_report.json`、`data/options/*`、`lab/research/vol_observe_latest.json` | **有**：折叠区按钮可写 `paper_book_latest.json` 或跑 `historical_backtest.py --observe` 写 `_art_opt/` |
| 虚拟组合 | `virtual_portfolio_panel.py` → `virtual_portfolio/*` | `data/virtual_portfolio/A01/*`、`universe.json` | 仅写 `data/virtual_portfolio/` 隔离域（人工点击重建/录入时） |
| Gamma 结构 | `gamma_panel.py` + `cf_option_pressure.py` | `data/gamma_wall/*`、`historical_backtest_latest.json`、`.cache/history/CF0.json` | 无 |
| 套利观察 | `arb_panel.py` → `local_bars.py` | `lab/research/arb_v12_bt_agri_black_latest.json`、`lab/research/arb_v13_shadow_latest.json`、`.cache/history/` | 无 |
| LSP 扫荡研究 | `lsp_panel.py` | `lab/research/lsp/*`、`data/lsp/*` | 无 |
| P4 轻量ML | `ml_panel.py` | `lab/research/ml/p4_light_latest.json` | 无 |
| 影子归因·品类胜率 | `shadow_perf_panel.py` | `lab/research/validation/shadow_attribution_latest.json`、`data/shadow_perf/ledger.jsonl` | 无 |
| E1·情绪影子 | `sentiment_history.py` | `data/sentiment_mds/*` | 无 |
| E1·NPD影子 | `npd_panel.py` | `data/cotton/*` | 无 |
| *(侧栏全局)* 同步日报 | `app.py:_render_sync_panel` → `sync_desk.py` / `paper_book.py` | Git remote、本地缓存 | **有**：`git pull`、`daily_update.py`、`paper_book_latest.json` |
