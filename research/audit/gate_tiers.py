# -*- coding: utf-8 -*-
"""Four-Tier Research Gate (L0-L3) per Audit Spec v1.2 §5.5.

Core principles:
- Correctness requirements are NEVER relaxed at any tier. Any unmet
  correctness requirement caps the candidate at L0 and lists every defect.
  Statistical results can NEVER compensate for correctness defects.
- Statistical requirements tighten monotonically from L0 (none) -> L1
  (Stress expectancy > 0 and PSR > 0.8; no historical OOS or DSR required) ->
  L2 (forward shadow >= 60 trading days, direction & tolerance match, human
  approval) -> L3 (DSR, PBO, multi-window stability).
- Outputs highest achieved tier and itemized unmet items for every tier.
  NEVER outputs a single composite score.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from research.audit.schemas import FORBIDDEN_SCORE_KEYS

GATE_TIERS_SCHEMA = "cta-gate-tiers-v1"

TIER_ORDER = ("L0", "L1", "L2", "L3")

TIER_META: dict[str, dict[str, str]] = {
    "L0": {
        "label": "L0 探索",
        "allowed_action": "自由迭代；结论只称“线索”，禁止进入影子盘或交易路径",
    },
    "L1": {
        "label": "L1 影子候选",
        "allowed_action": "允许进入 data/research_audit/shadow/ 隔离前向影子盘（只读、不写 paper_book、不产生交易信号）；允许多候选并行",
    },
    "L2": {
        "label": "L2 小资金",
        "allowed_action": "人工审批后允许 paper_book 或极小仓位试跑",
    },
    "L3": {
        "label": "L3 正式",
        "allowed_action": "允许走独立人工变更流程评审修改 execution_rules.json",
    },
}


@dataclass(frozen=True)
class GateThresholds:
    """Configurable threshold constants for L0-L3 (v1.2 §5.5).

    All active values are emitted in every evaluation report under
    ``thresholds_used``.
    """

    l1_min_stress_expectancy: float = 0.0
    l1_min_psr: float = 0.8
    l1_default_account_yuan: float = 200_000.0
    l2_min_shadow_trading_days: int = 60
    l2_recommended_shadow_max_days: int = 120
    l2_default_deviation_tolerance_pct: float = 30.0
    l3_min_dsr: float = 0.95
    l3_max_pbo: float = 0.50
    l3_min_wf_win_share: float = 0.60

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_GATE_THRESHOLDS = GateThresholds()


def _unmet(
    item_id: str,
    category: str,
    tier: str,
    summary: str,
    actual: Any = None,
    required: Any = None,
) -> dict[str, Any]:
    return {
        "id": item_id,
        "category": category,
        "tier": tier,
        "summary": summary,
        "actual": actual,
        "required": required,
    }


def _to_float_or_none(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def evaluate_gate_tiers(
    evidence: dict[str, Any],
    *,
    thresholds: GateThresholds | None = None,
) -> dict[str, Any]:
    """Evaluate a research candidate against L0-L3 gates (fail-closed, no single score).

    Parameters
    ----------
    evidence:
        Structured dictionary describing correctness booleans, account size,
        Stress expectancy & PSR, shadow ledger summary, human approval, and
        DSR/PBO/multi-window stability metrics. Missing fields fail closed.
    thresholds:
        Optional ``GateThresholds`` override; defaults to ``DEFAULT_GATE_THRESHOLDS``.
    """
    th = thresholds or DEFAULT_GATE_THRESHOLDS
    ev = dict(evidence) if isinstance(evidence, dict) else {}

    candidate_id = str(ev.get("candidate_id") or "unknown_candidate")
    account_yuan = _to_float_or_none(ev.get("account_yuan"))
    if account_yuan is None or account_yuan <= 0:
        account_yuan = float(th.l1_default_account_yuan)

    # ------------------------------------------------------------------
    # L0: Correctness requirements (never relaxed at any tier)
    # ------------------------------------------------------------------
    l0_unmet_corr: list[dict[str, Any]] = []
    if not bool(ev.get("no_lookahead")):
        l0_unmet_corr.append(
            _unmet(
                "no_lookahead",
                "correctness",
                "L0",
                "未证明无前视偏差（信号/特征使用了未来信息或未核实可用时点）",
                actual=ev.get("no_lookahead"),
                required=True,
            )
        )
    if not bool(ev.get("fill_timing_consistent")):
        l0_unmet_corr.append(
            _unmet(
                "fill_timing_consistent",
                "correctness",
                "L0",
                "成交时点与收益归属不一致（须为 next_open 或 Spec 声明的可执行时点，不得 close-to-close 偷换）",
                actual=ev.get("fill_timing_consistent"),
                required=True,
            )
        )
    if not bool(ev.get("base_real_cost_all_legs")):
        l0_unmet_corr.append(
            _unmet(
                "base_real_cost_all_legs",
                "correctness",
                "L0",
                "Base 真实成本未按品种费率与跳数核算，或未计入多空开平各腿",
                actual=ev.get("base_real_cost_all_legs"),
                required=True,
            )
        )
    n_trials_val = ev.get("n_trials")
    n_trials_ok = bool(ev.get("n_trials_registered")) and (
        n_trials_val is None or (isinstance(n_trials_val, (int, float)) and n_trials_val > 0)
    )
    if not n_trials_ok:
        l0_unmet_corr.append(
            _unmet(
                "n_trials_registered",
                "correctness",
                "L0",
                "试验次数 n_trials 未完整登记（含历史迭代）",
                actual={"n_trials_registered": ev.get("n_trials_registered"), "n_trials": n_trials_val},
                required="registered & n_trials > 0",
            )
        )

    l0_correctness_met = len(l0_unmet_corr) == 0
    l0_passed = l0_correctness_met

    # ------------------------------------------------------------------
    # L1: Correctness (+Stress cost, +Tradability) & Stats (Stress E>0, PSR>0.8)
    # Historical OOS and DSR are explicitly NOT required for L1.
    # ------------------------------------------------------------------
    l1_unmet_corr: list[dict[str, Any]] = list(l0_unmet_corr)
    if not bool(ev.get("stress_cost_evaluated")):
        l1_unmet_corr.append(
            _unmet(
                "stress_cost_evaluated",
                "correctness",
                "L1",
                "未按 research_cost.json 核算 Stress 成本情景",
                actual=ev.get("stress_cost_evaluated"),
                required=True,
            )
        )
    if not bool(ev.get("tradable_for_account")):
        l1_unmet_corr.append(
            _unmet(
                "tradable_for_account",
                "correctness",
                "L1",
                f"目标账户（{account_yuan:,.0f} 元）下不满足整数手、保证金或名义暴露帽可交易性约束",
                actual={"tradable_for_account": ev.get("tradable_for_account"), "account_yuan": account_yuan},
                required=f"integer lots >= 1 & margin/exposure feasible at {account_yuan:,.0f} RMB",
            )
        )

    l1_unmet_stat: list[dict[str, Any]] = []
    stress_exp = _to_float_or_none(ev.get("stress_expectancy"))
    if stress_exp is None or not (stress_exp > th.l1_min_stress_expectancy):
        l1_unmet_stat.append(
            _unmet(
                "stress_expectancy",
                "statistical",
                "L1",
                f"Stress 成本下期望值/年化未大于 {th.l1_min_stress_expectancy}",
                actual=stress_exp,
                required=f"> {th.l1_min_stress_expectancy}",
            )
        )
    psr_stress = _to_float_or_none(ev.get("psr_stress"))
    if psr_stress is None or not (psr_stress > th.l1_min_psr):
        l1_unmet_stat.append(
            _unmet(
                "psr_stress",
                "statistical",
                "L1",
                f"Stress 下 PSR 未大于 {th.l1_min_psr}",
                actual=psr_stress,
                required=f"> {th.l1_min_psr}",
            )
        )

    l1_passed = l0_passed and len(l1_unmet_corr) == 0 and len(l1_unmet_stat) == 0

    # ------------------------------------------------------------------
    # L2: Correctness (+shadow fill match) & Stats (shadow >= 60d, dir, tol, human)
    # ------------------------------------------------------------------
    l2_unmet_corr: list[dict[str, Any]] = list(l1_unmet_corr)
    if not bool(ev.get("shadow_fill_matches_backtest")):
        l2_unmet_corr.append(
            _unmet(
                "shadow_fill_matches_backtest",
                "correctness",
                "L2",
                "前向影子盘成交口径未证实与回测口径一致（或期间存在参数/规则漂移）",
                actual=ev.get("shadow_fill_matches_backtest"),
                required=True,
            )
        )

    l2_unmet_stat: list[dict[str, Any]] = []
    shadow_days = ev.get("shadow_trading_days")
    try:
        shadow_days_int = int(shadow_days) if shadow_days is not None else 0
    except (TypeError, ValueError):
        shadow_days_int = 0
    if shadow_days_int < th.l2_min_shadow_trading_days:
        l2_unmet_stat.append(
            _unmet(
                "shadow_trading_days",
                "statistical",
                "L2",
                f"前向影子盘交易日不足 {th.l2_min_shadow_trading_days} 个交易日（建议 {th.l2_min_shadow_trading_days}–{th.l2_recommended_shadow_max_days} 日）",
                actual=shadow_days_int,
                required=f">= {th.l2_min_shadow_trading_days}",
            )
        )
    if not bool(ev.get("shadow_expectancy_direction_matches_backtest")):
        l2_unmet_stat.append(
            _unmet(
                "shadow_expectancy_direction_matches_backtest",
                "statistical",
                "L2",
                "前向影子盘期望方向与回测不一致（或尚无影子盘样本）",
                actual=ev.get("shadow_expectancy_direction_matches_backtest"),
                required=True,
            )
        )

    tol_pct = _to_float_or_none(ev.get("shadow_deviation_tolerance_pct"))
    if tol_pct is None or tol_pct <= 0:
        tol_pct = float(th.l2_default_deviation_tolerance_pct)
    dev_pct = _to_float_or_none(ev.get("shadow_deviation_pct"))
    explicit_within = ev.get("shadow_deviation_within_tolerance")
    if dev_pct is not None:
        within_tol = abs(dev_pct) <= tol_pct
    elif explicit_within is not None:
        within_tol = bool(explicit_within)
    else:
        within_tol = False
    if not within_tol:
        l2_unmet_stat.append(
            _unmet(
                "shadow_deviation_within_tolerance",
                "statistical",
                "L2",
                f"影子盘与回测偏差超出 Spec 预设容忍范围（<= {tol_pct:.1f}%）或缺失",
                actual=dev_pct if dev_pct is not None else explicit_within,
                required=f"<= {tol_pct:.1f}%",
            )
        )
    if not bool(ev.get("human_approval")):
        l2_unmet_stat.append(
            _unmet(
                "human_approval",
                "governance",
                "L2",
                "缺少人工审批（human_approval=True）",
                actual=bool(ev.get("human_approval")),
                required=True,
            )
        )

    l2_passed = l1_passed and len(l2_unmet_corr) == 0 and len(l2_unmet_stat) == 0

    # ------------------------------------------------------------------
    # L3: Correctness (L2 all) & Stats (DSR, PBO, multi-window stability)
    # ------------------------------------------------------------------
    l3_unmet_corr: list[dict[str, Any]] = list(l2_unmet_corr)
    l3_unmet_stat: list[dict[str, Any]] = []

    dsr_val = _to_float_or_none(ev.get("dsr"))
    if dsr_val is None or dsr_val < th.l3_min_dsr:
        l3_unmet_stat.append(
            _unmet(
                "dsr",
                "statistical",
                "L3",
                f"DSR 未达到现行正式门槛（>= {th.l3_min_dsr}）",
                actual=dsr_val,
                required=f">= {th.l3_min_dsr}",
            )
        )
    pbo_val = _to_float_or_none(ev.get("pbo"))
    if pbo_val is None or pbo_val > th.l3_max_pbo:
        l3_unmet_stat.append(
            _unmet(
                "pbo",
                "statistical",
                "L3",
                f"PBO 超过现行正式上限（<= {th.l3_max_pbo}）或缺失",
                actual=pbo_val,
                required=f"<= {th.l3_max_pbo}",
            )
        )
    wf_share = _to_float_or_none(ev.get("wf_win_share"))
    multi_stable_flag = ev.get("multi_window_stable")
    if multi_stable_flag is not None:
        multi_ok = bool(multi_stable_flag)
    elif wf_share is not None:
        multi_ok = wf_share >= th.l3_min_wf_win_share
    else:
        multi_ok = False
    if not multi_ok:
        l3_unmet_stat.append(
            _unmet(
                "multi_window_stable",
                "statistical",
                "L3",
                f"多窗口稳定性未达标（要求 multi_window_stable=True 或 wf_win_share >= {th.l3_min_wf_win_share}）",
                actual={"multi_window_stable": multi_stable_flag, "wf_win_share": wf_share},
                required=f"True / >= {th.l3_min_wf_win_share}",
            )
        )

    l3_passed = l2_passed and len(l3_unmet_corr) == 0 and len(l3_unmet_stat) == 0

    # ------------------------------------------------------------------
    # Highest achieved tier (hard cap at L0 on any correctness defect)
    # ------------------------------------------------------------------
    if l3_passed:
        highest = "L3"
    elif l2_passed:
        highest = "L2"
    elif l1_passed:
        highest = "L1"
    else:
        highest = "L0"

    # Collect unique correctness defects across L0 + L1 (+ L2 if attempting L2)
    seen_corr: set[str] = set()
    correctness_defects: list[dict[str, Any]] = []
    for item in l0_unmet_corr + l1_unmet_corr:
        if item["id"] not in seen_corr:
            seen_corr.add(item["id"])
            correctness_defects.append(item)

    tiers_report = {
        "L0": {
            "label": TIER_META["L0"]["label"],
            "passed": l0_passed,
            "unmet_correctness": l0_unmet_corr,
            "unmet_statistical": [],
            "unmet_items": list(l0_unmet_corr),
            "allowed_action": TIER_META["L0"]["allowed_action"],
        },
        "L1": {
            "label": TIER_META["L1"]["label"],
            "passed": l1_passed,
            "unmet_correctness": l1_unmet_corr,
            "unmet_statistical": l1_unmet_stat,
            "unmet_items": l1_unmet_corr + l1_unmet_stat,
            "allowed_action": TIER_META["L1"]["allowed_action"],
        },
        "L2": {
            "label": TIER_META["L2"]["label"],
            "passed": l2_passed,
            "unmet_correctness": l2_unmet_corr,
            "unmet_statistical": l2_unmet_stat,
            "unmet_items": l2_unmet_corr + l2_unmet_stat,
            "allowed_action": TIER_META["L2"]["allowed_action"],
        },
        "L3": {
            "label": TIER_META["L3"]["label"],
            "passed": l3_passed,
            "unmet_correctness": l3_unmet_corr,
            "unmet_statistical": l3_unmet_stat,
            "unmet_items": l3_unmet_corr + l3_unmet_stat,
            "allowed_action": TIER_META["L3"]["allowed_action"],
        },
    }

    if not l0_correctness_met:
        summary = (
            f"存在 {len(l0_unmet_corr)} 项正确性缺陷（{[x['id'] for x in l0_unmet_corr]}），"
            "最高级别硬封顶为 L0；统计结果不得弥补正确性缺陷。"
        )
    elif highest == "L0":
        summary = (
            f"已满足 L0 基础正确性，但未通过 L1（未通过项：{[x['id'] for x in tiers_report['L1']['unmet_items']]}），"
            "最高级别为 L0。"
        )
    elif highest == "L1":
        summary = (
            f"已达到 L1 影子候选（Stress 期望与 PSR 及可交易性达标，不要求历史 OOS/DSR）；"
            f"距离 L2 未通过项：{[x['id'] for x in tiers_report['L2']['unmet_items']]}。"
        )
    elif highest == "L2":
        summary = (
            f"已达到 L2 小资金试跑资格；距离 L3 未通过项：{[x['id'] for x in tiers_report['L3']['unmet_items']]}。"
        )
    else:
        summary = "已通过 L0–L3 全部研究门禁，可提交独立人工变更流程评审（不自动修改 execution_rules.json）。"

    out: dict[str, Any] = {
        "schema": GATE_TIERS_SCHEMA,
        "candidate_id": candidate_id,
        "highest_tier": highest,
        "highest_tier_label": TIER_META[highest]["label"],
        "l0_correctness_met": l0_correctness_met,
        "correctness_defects": correctness_defects,
        "account_yuan": account_yuan,
        "thresholds_used": {
            **th.to_dict(),
            "l2_effective_deviation_tolerance_pct": tol_pct,
        },
        "tiers": tiers_report,
        "summary": summary,
        "notes": ev.get("notes") or [],
        "live_trading": False,
        "auto_promote": False,
    }

    for k in FORBIDDEN_SCORE_KEYS:
        assert k not in out
    return out
