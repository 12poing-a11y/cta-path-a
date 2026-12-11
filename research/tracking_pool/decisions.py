# -*- coding: utf-8 -*-
"""Apply explicit user decisions onto the research tracking pool.

Hard fence: never writes paper_book / seats / formal BT / universe risk_pct.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from research.tracking_pool.schema import shanghai_now_iso

ROOT = Path(__file__).resolve().parents[2]

ATR_RECALC = "待重算"
ATR_VENDOR_TEMP = "vendor_max_temporary"
ATR_REPO_SINGLE = "repo_single_contract"


def _f(v: Any) -> float | None:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def has_per_contract_bars(root: Path, code: str) -> bool:
    """True if continuous or any single-contract daily bars exist for code."""
    code = str(code).upper()
    hist = root / ".cache" / "history" / f"{code}0.json"
    if hist.is_file():
        return True
    contracts = root / ".cache" / "contracts"
    if contracts.is_dir():
        for p in contracts.iterdir():
            name = p.name.upper()
            if name.startswith(code) and name[len(code) : len(code) + 1].isdigit():
                return True
    # sina overlays
    sina = root / ".cache" / "sina"
    if sina.is_dir():
        for day in sina.iterdir():
            if not day.is_dir():
                continue
            if (day / f"{code}0.json").is_file():
                return True
    return False


def apply_atr_policy(entry: dict[str, Any], *, has_repo_atr: bool) -> None:
    """Annotate ATR authority / 待重算; temp value = max(Wind, 同花顺) until repo ATR."""
    metrics = dict(entry.get("metrics") or {})
    wind = _f(metrics.get("wind_2x_atr20_yuan"))
    ths = _f(metrics.get("ths_2x_atr20_yuan"))
    ratio = _f(metrics.get("atr_diff_ratio"))
    if ratio is None and wind and ths and min(wind, ths) > 0:
        ratio = max(wind, ths) / min(wind, ths)
        metrics["atr_diff_ratio"] = ratio

    vendor_max = None
    if wind is not None and ths is not None:
        vendor_max = max(wind, ths)
    elif wind is not None:
        vendor_max = wind
    elif ths is not None:
        vendor_max = ths

    atr_status = "ok"
    if ratio is not None and ratio > 2.0:
        atr_status = ATR_RECALC

    if has_repo_atr:
        authority = ATR_REPO_SINGLE
        note = "仓库单合约日线 ATR 权威（换月日不做跨合约 TR；T2 开盘修复后才算完整）"
    else:
        authority = ATR_VENDOR_TEMP
        note = (
            "单合约数据尚未齐全：临时用 max(Wind,同花顺) 作参考；"
            "两家仅交叉核对。权威口径=仓库单合约 ATR。"
        )

    metrics["atr_status"] = atr_status
    metrics["atr_authority"] = authority
    metrics["atr_policy_note"] = note
    if vendor_max is not None:
        metrics["temporary_2x_atr20_yuan"] = vendor_max
        # keep conservative field as vendor max when no repo ATR (sheet already used max)
        if not has_repo_atr:
            metrics["conservative_2x_atr20_yuan"] = vendor_max
    entry["metrics"] = metrics


def apply_user_decisions(pool: dict[str, Any], *, root: Path | None = None) -> dict[str, Any]:
    """Mutate/return pool with 磊 decisions (2026-12-11)."""
    root = root or ROOT
    pool = dict(pool)
    entries = dict(pool.get("entries") or {})
    decided_at = shanghai_now_iso()

    # --- account: 4k = 参考手数口径 only ---
    account = dict(pool.get("account") or {})
    ref = account.pop("per_symbol_risk_budget_yuan", None)
    if ref is None:
        ref = account.get("reference_lot_budget_yuan")
    account["reference_lot_budget_yuan"] = ref
    account["reference_lot_budget_label"] = "参考手数口径"
    account["reference_lot_budget_note"] = (
        "工作簿 4000=账户20万×2%、止损按2×ATR20 的参考手数约定；"
        "不是 Path-A risk_pct，不映射、不改仓库 risk_pct / R7a。"
    )
    account.pop("maps_to_risk_pct", None)
    pool["account"] = account

    # --- per-code ---
    for code, entry in list(entries.items()):
        e = dict(entry)
        has_bars = has_per_contract_bars(root, code)
        # L1 atr present is continuous proxy — user said single-contract is authoritative;
        # treat history continuous as NOT yet the final single-contract authority.
        apply_atr_policy(e, has_repo_atr=False)  # until T2 single-contract path is ready
        # still record whether any bars exist at all
        e["data_availability"] = {
            "per_contract_or_continuous_bars": has_bars,
            "history_continuous": (root / ".cache" / "history" / f"{code}0.json").is_file(),
            "note": (
                "权威 ATR 需单合约日线（换月日无跨合约 TR）；"
                "当前仅标记本地是否已有连续/合约缓存。"
            ),
        }

        if code == "Y":
            e["name"] = "豆油"
            e["exchange"] = "DCE"
            e["name_aliases"] = {"wind": "大豆原油", "ths": "豆油", "display": "豆油"}
            e["name_policy"] = "code_is_key_names_display_only"
            notes = list(e.get("notes") or [])
            if "display_name_unified_douyou" not in notes:
                notes.append("display_name_unified_douyou")
            e["notes"] = notes

        if code == "C":
            e["tracking_role"] = "shadow_only"
            e["exclude_from_core_ranking"] = True
            e["formal_backtest"] = False
            e["layer"] = "B 仅影子跟踪"
            e["tier"] = "B"
            # keep sheet A evidence as rationale, but operational role is shadow
            e["shadow_rule_basis"] = {
                "liquidity_adv_3y_yi": (e.get("metrics") or {}).get("adv_3y_yi_wind"),
                "liquidity_threshold_yi": 50,
                "atr_diff_ratio": (e.get("metrics") or {}).get("atr_diff_ratio"),
                "atr_diff_threshold": 2.0,
                "note": "流动性与 ATR 差过硬门槛 → 影子跟踪；不进当前核心名单、不做正式回测",
            }
            if has_bars:
                e["data_status"] = "ready"
            else:
                e["data_status"] = "pending_per_contract"
                e["data_pending_note"] = (
                    "仓库无 C 连续/单合约日线缓存（无 .cache/history/C0.json、无 contracts）；"
                    "影子跟踪登记，数据待补。"
                )
            notes = list(e.get("notes") or [])
            if "shadow_tracking_user_decision" not in notes:
                notes.append("shadow_tracking_user_decision")
            e["notes"] = notes

        # atr 待重算 → exclude from core
        if (e.get("metrics") or {}).get("atr_status") == ATR_RECALC:
            e["exclude_from_core_ranking"] = True
            e["atr_core_exclusion"] = "待重算_vendor_atr_diff_gt_2"

        e["decisions_applied_at"] = decided_at
        entries[code] = e

    pool["entries"] = entries
    pool["policy"] = {
        "atr": {
            "authority": "repo_single_contract_daily",
            "cross_check_only": ["Wind", "同花顺"],
            "diff_gt_2": "待重算 + exclude_from_core_ranking",
            "until_single_contract": "use max(Wind,同花顺) temporary",
            "no_cross_contract_tr_on_roll": True,
            "complete_after": "T2 open fix",
        },
        "reference_lot_budget": {
            "label": "参考手数口径",
            "maps_to_risk_pct": False,
        },
        "core_list": {
            "meaning": "observation_label_only_not_conclusion",
            "ranking_system": "current_short_trend_r20_r60",
        },
        "decided_at": decided_at,
    }

    # resolve decided needs_user_decision topics; keep open ones
    open_topics = {"horizon_tag_hypothesis_only", "l1_vs_tech_momentum_divergence"}
    resolved = {
        "out_of_universe_a_tier",
        "name_ambiguity",
        "risk_budget_vs_path_a",
        "atr_source_conflict",
    }
    kept = []
    for item in pool.get("needs_user_decision") or []:
        topic = item.get("topic")
        if topic in resolved:
            continue
        kept.append(item)
    # add resolution log (not "needs")
    pool["decisions_resolved"] = [
        {
            "topic": "C_shadow_tracking",
            "detail": (
                "C=影子跟踪 only；排除核心排名；无正式 BT。"
                f" data_status={(entries.get('C') or {}).get('data_status')}"
            ),
        },
        {
            "topic": "Y_display_name",
            "detail": "Y 显示名=豆油（DCE）；code 唯一键；Wind 别名大豆原油 / 同花顺豆油",
        },
        {
            "topic": "reference_lot_budget_4k",
            "detail": "4000=参考手数口径；不映射 risk_pct；不改仓库 risk_pct/R7a",
        },
        {
            "topic": "atr_authority",
            "detail": "仓库单合约 ATR 权威；两家>2x→待重算并排除核心；暂无单合约时用 max(两家)",
        },
    ]
    # keep remaining open decisions
    if "out_of_universe_codes" not in {i.get("topic") for i in kept}:
        # CJ/PB/HC still out of universe without a decision — leave a reminder if was present
        pass
    # filter: also drop out_of_universe_codes partial for Y only? Keep CJ,PB,HC note
    refreshed = []
    for item in kept:
        if item.get("topic") == "out_of_universe_codes":
            refreshed.append(
                {
                    "topic": "out_of_universe_codes",
                    "code": "CJ,PB,HC",
                    "detail": "CJ/PB/HC 仍不在正式宇宙且缺本地日线；Y 已统一显示名但仍不在宇宙（对照）。",
                }
            )
        elif item.get("topic") in open_topics:
            refreshed.append(item)
        else:
            refreshed.append(item)
    # ensure open topics remain
    have = {i.get("topic") for i in refreshed}
    if "horizon_tag_hypothesis_only" not in have:
        refreshed.append(
            {
                "topic": "horizon_tag_hypothesis_only",
                "code": None,
                "detail": "horizon_tag 仍为工作簿假设；N1-a 自选长期池前不固化。",
            }
        )
    if "l1_vs_tech_momentum_divergence" not in have:
        refreshed.append(
            {
                "topic": "l1_vs_tech_momentum_divergence",
                "code": "MA",
                "detail": "L1 与 tech_score 动量文案可能不一致；核心名单仅为观察标签，非结论。",
            }
        )
    pool["needs_user_decision"] = refreshed
    pool["updated_at"] = decided_at
    return pool


def record_c_shadow_trial(*, root: Path | None = None) -> dict[str, Any]:
    """Append C shadow-tracking trial to experiment ledger (exists on origin/main)."""
    root = root or ROOT
    from research.governance.experiment_registry import register_experiment

    c = ( __import__("json").loads((root / "data/tracking_pool/pool.json").read_text(encoding="utf-8"))
          .get("entries", {}).get("C", {}) )
    return register_experiment(
        name="tracking_pool_C_shadow",
        kind="tracking_pool_shadow",
        params={
            "code": "C",
            "tracking_role": "shadow_only",
            "exclude_from_core_ranking": True,
            "formal_backtest": False,
            "data_status": c.get("data_status"),
            "status": "Research",
        },
        metrics={
            "adv_3y_yi_wind": (c.get("metrics") or {}).get("adv_3y_yi_wind"),
            "adv_12m_yi_wind": (c.get("metrics") or {}).get("adv_12m_yi_wind"),
            "atr_diff_ratio": (c.get("metrics") or {}).get("atr_diff_ratio"),
            "temporary_2x_atr20_yuan": (c.get("metrics") or {}).get("temporary_2x_atr20_yuan"),
        },
        artifact="data/tracking_pool/pool.json",
        status="Research",
        notes=(
            "User decision: C shadow tracking only (liquidity+ATR pass sheet hard thresholds); "
            "no formal BT; per-contract data pending if missing. Research ledger only."
        ),
        root=root,
    )
