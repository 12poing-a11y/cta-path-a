# -*- coding: utf-8 -*-
"""Read-only spec validator and artifact readers for XS Reversal & Arb V1.3 audits.

Strictly read-only:
- Validates draft pre-registration specs against required schema & safety guardrails.
- Reads existing JSON artifacts on disk (oos_vs_path_a_latest.json, arb_v13_shadow_latest.json,
  arb_v12_bt_agri_black_latest.json) without executing any backtest or factor recomputation.
- Never writes to paper_book, approved/, or any formal configuration.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any


REQUIRED_COMMON_FIELDS = (
    "schema",
    "status",
    "live_trading",
    "auto_promote",
    "experiment_id",
    "strategy_id",
    "research_question",
    "hypothesis",
    "falsification_criteria",
    "cost_model_version",
    "cost_scenarios",
    "n_trials_plan",
    "stratified_reporting",
    "metrics_policy",
    "admission_thresholds",
    "known_engine_and_data_gaps",
)


def validate_draft_spec(spec: dict[str, Any], *, line: str) -> dict[str, Any]:
    """Validate a draft pre-registration spec without modifying files."""
    errors: list[str] = []
    if not isinstance(spec, dict):
        return {"ok": False, "errors": ["spec must be a dict"]}

    for field in REQUIRED_COMMON_FIELDS:
        if field not in spec or spec[field] in (None, "", []):
            errors.append(f"missing_required_field:{field}")

    if spec.get("status") != "draft":
        errors.append("status_must_be_draft")
    if spec.get("live_trading") is not False:
        errors.append("live_trading_must_be_false")
    if spec.get("auto_promote") is not False:
        errors.append("auto_promote_must_be_false")
    if spec.get("cost_scenarios") != ["base", "stress", "extreme"]:
        errors.append("cost_scenarios_must_be_base_stress_extreme")

    mp = spec.get("metrics_policy") or {}
    if mp.get("single_composite_score_forbidden") is not True:
        errors.append("single_composite_score_must_be_forbidden")

    nt = spec.get("n_trials_plan") or {}
    if not isinstance(nt.get("planned_n_trials"), int) or nt["planned_n_trials"] < 1:
        errors.append("planned_n_trials_must_be_positive_int")

    if line == "xs_reversal":
        frozen = spec.get("frozen_is_model") or {}
        if frozen.get("retune_allowed") is not False:
            errors.append("xs_reversal_retune_must_be_false")
        if len(frozen.get("members") or []) != 6:
            errors.append("xs_reversal_must_freeze_6_is_members")
        disc = spec.get("post_2022_contamination_disclosure") or {}
        if disc.get("post_2022_is_clean_oos") is not False:
            errors.append("xs_reversal_post_2022_cannot_be_clean_oos")
        if "描述性重估" not in str(disc.get("recompute_label") or ""):
            errors.append("xs_reversal_must_label_post2022_descriptive_reeval")
        shadow = spec.get("forward_shadow_protocol") or {}
        if shadow.get("writes_paper_book") is not False:
            errors.append("xs_reversal_shadow_cannot_write_paper_book")
        if int(shadow.get("min_decision_trading_days") or 0) < 252:
            errors.append("xs_reversal_shadow_min_decision_days_lt_252")
    elif line == "arb_v13_gate":
        lim = spec.get("short_window_limitation") or {}
        if lim.get("can_relax_gate_from_1y_window") is not False:
            errors.append("arb_cannot_relax_gate_from_1y_window")
        if "线索" not in str(lim.get("short_window_conclusion_ceiling") or ""):
            errors.append("arb_must_limit_short_window_to_leads_only")
        grid = spec.get("threshold_scan_grid") or {}
        if int(grid.get("total_grid_variants") or 0) != int(nt.get("planned_n_trials") or -1):
            errors.append("arb_planned_n_trials_must_match_grid_total")
        if not (spec.get("controls") and isinstance(spec["controls"], list)):
            errors.append("arb_missing_controls")
    else:
        errors.append(f"unknown_line:{line}")

    return {"ok": not errors, "errors": errors}


def summarize_xs_oos_artifacts_readonly(root: Path) -> dict[str, Any]:
    """Read existing lab XS reversal artifacts (no recomputation, no backtests)."""
    oos_path = root / "lab" / "research" / "oos" / "oos_vs_path_a_latest.json"
    split_path = root / "lab" / "config" / "oos_split.json"
    script_path = root / "lab" / "scripts" / "run_oos_vs_path_a.py"
    ic_script_path = root / "lab" / "scripts" / "run_ic_groups.py"
    runs_dir = root / "lab" / "research" / "runs"

    if not oos_path.is_file():
        return {"ok": False, "error": "missing_oos_vs_path_a_latest"}

    rep = json.loads(oos_path.read_text(encoding="utf-8"))
    split = json.loads(split_path.read_text(encoding="utf-8")) if split_path.is_file() else {}
    is_sign = rep.get("lab_composite_is_sign") or {}
    curve = (rep.get("equity_curves") or {}).get("lab_is_sign") or []

    peak = curve[0]["equity"] if curve else 1.0
    peak_d = curve[0]["date"] if curve else None
    max_dd = 0.0
    dd_peak_d = peak_d
    dd_trough_d = peak_d
    dd_peak_e = peak
    for pt in curve:
        e = float(pt["equity"])
        if e > peak:
            peak = e
            peak_d = pt["date"]
        dd = (peak - e) / peak if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd
            dd_peak_d = peak_d
            dd_trough_d = pt["date"]
            dd_peak_e = peak

    rec_d = None
    for pt in curve:
        if dd_trough_d and pt["date"] > dd_trough_d and float(pt["equity"]) >= dd_peak_e:
            rec_d = pt["date"]
            break

    by_yr: dict[str, list[float]] = defaultdict(list)
    for i, pt in enumerate(curve):
        prev_e = 1.0 if i == 0 else float(curve[i - 1]["equity"])
        r = float(pt["equity"]) / prev_e - 1.0
        by_yr[str(pt["date"])[:4]].append(r)

    yearly: dict[str, dict[str, float]] = {}
    for yr, rs in sorted(by_yr.items()):
        eq = [1.0]
        for r in rs:
            eq.append(eq[-1] * (1.0 + r))
        mu = sum(rs) / len(rs)
        sd = math.sqrt(sum((x - mu) ** 2 for x in rs) / max(1, len(rs) - 1)) if len(rs) > 1 else 0.0
        sh = (mu * 252.0) / (sd * math.sqrt(252.0)) if sd > 0 else 0.0
        yearly[yr] = {"n_days": len(rs), "ret_pct": round((eq[-1] - 1.0) * 100.0, 2), "sharpe": round(sh, 3)}

    script_txt = script_path.read_text(encoding="utf-8") if script_path.is_file() else ""
    ic_txt = ic_script_path.read_text(encoding="utf-8") if ic_script_path.is_file() else ""
    embargo_enforced = ("embargo_days" in script_txt) or ("embargo_days" in ic_txt)

    hist_runs = sorted(runs_dir.glob("oos_*")) if runs_dir.is_dir() else []
    overlap = ((rep.get("overlap_vs_official_path_a") or {}).get("lab_is_sign") or {})

    return {
        "ok": True,
        "oos_ret_pct": float(is_sign.get("ret_pct") or 0.0),
        "oos_sharpe": float(is_sign.get("sharpe") or 0.0),
        "max_dd_pct": round(max_dd * 100.0, 3),
        "max_dd_peak_date": dd_peak_d,
        "max_dd_trough_date": dd_trough_d,
        "max_dd_recovered_date": rec_d,
        "recent_193d_ret_pct": float(overlap.get("lab_ret_pct") or 0.0),
        "recent_193d_start": overlap.get("start"),
        "recent_193d_end": overlap.get("end"),
        "yearly": yearly,
        "historical_oos_runs_count": len(hist_runs),
        "embargo_days_configured": int(split.get("embargo_days") or 0),
        "embargo_days_enforced_in_code": embargo_enforced,
    }


def summarize_arb_v13_artifacts_readonly(root: Path) -> dict[str, Any]:
    """Read existing V1.3 shadow & V1.2 backtest JSONs (no recomputation)."""
    v13_path = root / "lab" / "research" / "arb_v13_shadow_latest.json"
    v12_path = root / "lab" / "research" / "arb_v12_bt_agri_black_latest.json"
    if not v13_path.is_file():
        return {"ok": False, "error": "missing_arb_v13_shadow_latest"}

    v13 = json.loads(v13_path.read_text(encoding="utf-8"))
    dual = v13.get("dual_path_totals") or {}
    brc = v13.get("block_reason_counts") or {}
    dq = v13.get("data_quality_counts") or {}

    v12_ungated_trades = 0
    v12_ungated_net = 0.0
    v12_gated_trades = 0
    v12_gated_net = 0.0
    if v12_path.is_file():
        v12 = json.loads(v12_path.read_text(encoding="utf-8"))
        sv = ((v12.get("controls") or {}).get("spread_vol") or {})
        v12_ungated_trades = sum(int((p or {}).get("trades") or 0) for p in (sv.get("pairs") or {}).values())
        v12_ungated_net = float(((sv.get("portfolio") or {}).get("net_pnl_yuan")) or 0.0)
        svg = ((v12.get("controls") or {}).get("spread_vol_gate") or {})
        v12_gated_trades = sum(int((p or {}).get("trades") or 0) for p in (svg.get("pairs") or {}).values())
        v12_gated_net = float(((svg.get("portfolio") or {}).get("net_pnl_yuan")) or 0.0)

    return {
        "ok": True,
        "window": v13.get("window"),
        "n_signal": int(dual.get("n_signal") or 0),
        "n_pass": int(dual.get("n_pass") or 0),
        "n_block": int(dual.get("n_block") or 0),
        "gated_pnl_sum": float(dual.get("gated_signal_pnl_sum") or 0.0),
        "blocked_cf_pnl_sum": float(dual.get("blocked_only_counterfactual_pnl_sum") or 0.0),
        "cointegration_failed_pair_days": int(brc.get("cointegration_failed") or 0),
        "suspected_roll_or_gap_rows": int(dq.get("suspected_roll_or_gap") or 0),
        "v12_ungated_independent_trades": v12_ungated_trades,
        "v12_ungated_net_pnl_yuan": v12_ungated_net,
        "v12_gated_independent_trades": v12_gated_trades,
        "v12_gated_net_pnl_yuan": v12_gated_net,
    }
