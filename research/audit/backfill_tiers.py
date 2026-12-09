# -*- coding: utf-8 -*-
"""Read-only backfill grading of 4 existing candidates under Four-Tier Gate (v1.2 §5.5).

Candidates:
1. daily_stop_pilot       (data/research_audit/pilots/daily_stop_comparison/pilot_train_val_report.json)
2. formal_path_a          (historical_backtest_latest.json + pbo_path_a_latest.json + formal_scorecard_latest.json)
3. xs_reversal_original   (lab/research/oos/oos_vs_path_a_latest.json)
4. arb_v13                (lab/research/arb_v13_shadow_latest.json + arb_v12_bt_agri_black_latest.json)

Read-only: never modifies formal code, configs, or paper_book.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from research.audit.gate_tiers import (
    DEFAULT_GATE_THRESHOLDS,
    GateThresholds,
    evaluate_gate_tiers,
)

BACKFILL_SCHEMA = "cta-gate-tiers-backfill-v1"


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _grade_daily_stop_pilot(root: Path, th: GateThresholds) -> dict[str, Any]:
    rep = _load_json(
        root / "data" / "research_audit" / "pilots" / "daily_stop_comparison" / "pilot_train_val_report.json"
    )
    sel = rep.get("selected_c2_from_train_only") or "C2_k20"
    val_stress = (
        ((((rep.get("signal_layer_main") or {}).get("common_subset") or {}).get("validation") or {}).get("stress") or {}).get(sel)
        or {}
    )
    train_stress = (
        ((((rep.get("signal_layer_main") or {}).get("common_subset") or {}).get("train") or {}).get("stress") or {}).get(sel)
        or {}
    )
    mt_val = ((rep.get("multiple_testing_audit") or {}).get("validation_common_stress") or {})
    psr_val = ((mt_val.get("psr") or {}).get("psr"))
    dsr_val = ((mt_val.get("dsr") or {}).get("dsr"))
    pbo_val = ((mt_val.get("pbo") or {}).get("pbo"))
    ledger = rep.get("ledger_registration") or {}
    n_trials = ledger.get("n_trials") or 0

    stress_exp = val_stress.get("expectancy_yuan")
    ev = {
        "candidate_id": "daily_stop_pilot",
        "account_yuan": 200_000.0,
        "no_lookahead": bool(rep) and bool((rep.get("entry_consistency_gate") or {}).get("ok")),
        "fill_timing_consistent": bool(rep),  # historical_simulate next_open verified in pilot
        "base_real_cost_all_legs": bool(rep) and bool((rep.get("cost_stress_audit") or {}).get("train_common")),
        "n_trials_registered": bool(ledger.get("ok")) and int(n_trials) > 0,
        "n_trials": n_trials,
        "stress_cost_evaluated": bool(val_stress),
        "tradable_for_account": bool(rep.get("portfolio_layer_reference")),
        "stress_expectancy": stress_exp,
        "psr_stress": psr_val,
        "shadow_fill_matches_backtest": False,
        "shadow_trading_days": 0,
        "shadow_expectancy_direction_matches_backtest": False,
        "shadow_deviation_within_tolerance": False,
        "human_approval": False,
        "dsr": dsr_val,
        "pbo": pbo_val,
        "multi_window_stable": False,
        "notes": [
            f"selected_variant={sel}, train_stress_exp={train_stress.get('expectancy_yuan')} RMB, "
            f"val_stress_exp={stress_exp} RMB ({val_stress.get('expectancy_R')} R), val_psr={psr_val}",
            "15 个变体在 Base/Stress 下期望全部为负；最终 OOS (2025-08-21..2026-12-09) 未触碰并保持锁定。",
        ],
    }
    return evaluate_gate_tiers(ev, thresholds=th)


def _grade_formal_path_a(root: Path, th: GateThresholds) -> dict[str, Any]:
    hb = _load_json(root / "historical_backtest_latest.json")
    pbo_rep = _load_json(root / "lab" / "research" / "validation" / "pbo_path_a_latest.json")

    contrast_rows = ((hb.get("cost_scenario_contrast") or {}).get("rows") or {})
    base_row = contrast_rows.get("base") or {}
    stress_row = contrast_rows.get("stress") or {}
    val = hb.get("validation") or {}
    psr_base = (val.get("psr") or {}).get("psr")
    dsr_base = (val.get("dsr") or {}).get("dsr")
    pbo_val = (pbo_rep.get("pbo") or {}).get("pbo")
    n_trials = hb.get("n_trials_assumed") or 0

    stress_ret = stress_row.get("ret_pct")
    ev = {
        "candidate_id": "formal_path_a",
        "account_yuan": 200_000.0,
        "no_lookahead": bool(hb.get("ok")),
        "fill_timing_consistent": hb.get("fill_price") == "next_open",
        "base_real_cost_all_legs": bool(base_row.get("ok")),
        "n_trials_registered": int(n_trials) > 0,
        "n_trials": n_trials,
        "stress_cost_evaluated": bool(stress_row.get("ok")),
        "tradable_for_account": bool(hb.get("enforce_tradability")),
        "stress_expectancy": stress_ret,
        "psr_stress": psr_base,  # Base PSR already 0.4273 (< 0.8); Stress is lower
        "shadow_fill_matches_backtest": False,
        "shadow_trading_days": 0,
        "shadow_expectancy_direction_matches_backtest": False,
        "shadow_deviation_within_tolerance": False,
        "human_approval": False,
        "dsr": dsr_base,
        "pbo": pbo_val,
        "multi_window_stable": False,
        "notes": [
            f"窗口 {hb.get('start')}..{hb.get('end')} (57 笔): Base ret={base_row.get('ret_pct')}%, "
            f"Stress ret={stress_ret}%, PSR(Base)={psr_base}, DSR={dsr_base}, PBO={pbo_val}, n_trials={n_trials}",
            f"proxy_entry_share={base_row.get('proxy_entry_share')} (fill_series={hb.get('fill_series')})；"
            "此处为只读回填分级，不改动正式 Path-A 运行规则或 execution_rules.json。",
        ],
    }
    return evaluate_gate_tiers(ev, thresholds=th)


def _grade_xs_reversal_original(root: Path, th: GateThresholds) -> dict[str, Any]:
    oos = _load_json(root / "lab" / "research" / "oos" / "oos_vs_path_a_latest.json")
    comp = oos.get("lab_composite_is_sign") or {}
    ev = {
        "candidate_id": "xs_reversal_original",
        "account_yuan": 200_000.0,
        # Known L0 correctness defects from factor audit
        "no_lookahead": False,  # close[t] signal traded at close[t] + carry_gap_pct uses alive[0] near-delivery
        "fill_timing_consistent": False,  # fwd_ret = close[t+1]/close[t]-1 (T close fill, open dropped by desk/local_bars.py)
        "base_real_cost_all_legs": False,  # hardcoded turn*2*3bp, not per-symbol universe.json + research_cost.json all legs
        "n_trials_registered": False,  # >=16 unregistered historical iterations
        "n_trials": 0,
        "stress_cost_evaluated": False,
        "tradable_for_account": False,  # 4 long + 4 short futures legs exceed 200k account integer-lot/margin cap
        "stress_expectancy": None,
        "psr_stress": None,
        "shadow_fill_matches_backtest": False,
        "shadow_trading_days": 0,
        "shadow_expectancy_direction_matches_backtest": False,
        "shadow_deviation_within_tolerance": False,
        "human_approval": False,
        "dsr": None,
        "pbo": None,
        "multi_window_stable": False,
        "notes": [
            f"原报告口径 (T 收盘建仓, 3bp): ret={comp.get('ret_pct')}%, ann={comp.get('ann_pct')}%, "
            f"sharpe={comp.get('sharpe')}, max_dd={comp.get('max_dd_pct')}%。",
            "存在多项 L0 正确性缺陷（同 bar 收盘成交、3bp 粗糙成本、未登记迭代 >=16 次），且无 Stress 成本与 20 万可交易性检验；统计结果不得弥补正确性缺陷。",
        ],
    }
    return evaluate_gate_tiers(ev, thresholds=th)


def _grade_arb_v13(root: Path, th: GateThresholds) -> dict[str, Any]:
    v13 = _load_json(root / "lab" / "research" / "arb_v13_shadow_latest.json")
    v12 = _load_json(root / "lab" / "research" / "arb_v12_bt_agri_black_latest.json")
    totals = v13.get("dual_path_totals") or {}
    v12_port = (((v12.get("controls") or {}).get("fixed_lots") or {}).get("portfolio") or {})
    ev = {
        "candidate_id": "arb_v13",
        "account_yuan": 200_000.0,
        "no_lookahead": True,
        # desk/local_bars.py drops open -> research/arbitrage_backtest.py silently falls back from next_open_else_close to T+1 close!
        "fill_timing_consistent": False,
        # V1.3 shadow counterfactual is 0-cost; V1.2 bt lacks research_cost.json Base/Stress/Extreme multi-tier
        "base_real_cost_all_legs": False,
        "n_trials_registered": False,
        "n_trials": 0,
        "stress_cost_evaluated": False,
        # V1.2 bt ran with capital_yuan=1,000,000, not verified at 200,000 RMB
        "tradable_for_account": False,
        "stress_expectancy": v12_port.get("net_pnl_yuan"),
        "psr_stress": None,
        "shadow_fill_matches_backtest": False,
        "shadow_trading_days": 0,
        "shadow_expectancy_direction_matches_backtest": False,
        "shadow_deviation_within_tolerance": False,
        "human_approval": False,
        "dsr": None,
        "pbo": None,
        "multi_window_stable": False,
        "notes": [
            f"V1.3 门控监控: n_signal={totals.get('n_signal')}, n_pass={totals.get('n_pass')}, "
            f"gated_pnl={totals.get('gated_signal_pnl_sum')} RMB, blocked_counterfactual={totals.get('blocked_only_counterfactual_pnl_sum')} RMB (0成本)；"
            f"V1.2 回测 (100万资金): net_pnl={v12_port.get('net_pnl_yuan')} RMB ({v12_port.get('ret_pct')}%)。",
            "desk/local_bars.py 丢弃 open 导致 arbitrage_backtest.py 的 next_open_else_close 静默退化为收盘成交；且含 30 条 suspected_roll_or_gap 未剔除、未登记 n_trials。",
        ],
    }
    return evaluate_gate_tiers(ev, thresholds=th)


def backfill_four_candidates(
    root: Path,
    *,
    thresholds: GateThresholds | None = None,
) -> dict[str, Any]:
    """Read-only backfill tier evaluation for the 4 existing candidates."""
    root = Path(root)
    th = thresholds or DEFAULT_GATE_THRESHOLDS
    candidates = {
        "daily_stop_pilot": _grade_daily_stop_pilot(root, th),
        "formal_path_a": _grade_formal_path_a(root, th),
        "xs_reversal_original": _grade_xs_reversal_original(root, th),
        "arb_v13": _grade_arb_v13(root, th),
    }
    return {
        "schema": BACKFILL_SCHEMA,
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "thresholds_used": th.to_dict(),
        "candidates": candidates,
        "live_trading": False,
        "auto_promote": False,
    }


def render_backfill_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# 四级门禁（L0～L3）已有候选只读回填报告",
        "",
        f"- **生成时间**：`{report.get('generated_at')}`",
        f"- **使用阈值**：`{json.dumps(report.get('thresholds_used'), ensure_ascii=False)}`",
        "",
        "| 候选 | 已达到最高级别 | L0 正确性 | 正确性缺陷 | L1 未通过项 | L2 未通过项 | L3 未通过项 |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, ev in (report.get("candidates") or {}).items():
        defects = ", ".join(d["id"] for d in ev.get("correctness_defects") or []) or "无"
        l1u = ", ".join(x["id"] for x in (ev["tiers"]["L1"]["unmet_items"] or [])) or "无"
        l2u = ", ".join(x["id"] for x in (ev["tiers"]["L2"]["unmet_items"] or [])) or "无"
        l3u = ", ".join(x["id"] for x in (ev["tiers"]["L3"]["unmet_items"] or [])) or "无"
        lines.append(
            f"| `{name}` | **{ev['highest_tier']}** ({ev['highest_tier_label']}) | "
            f"{'PASS' if ev['l0_correctness_met'] else 'FAIL'} | {defects} | {l1u} | {l2u} | {l3u} |"
        )
    lines.append("")
    return "\n".join(lines)
