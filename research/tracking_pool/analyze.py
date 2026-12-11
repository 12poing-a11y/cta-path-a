# -*- coding: utf-8 -*-
"""Research-level core + entry-condition analysis for tracking-pool codes.

Read-only over existing repo artifacts. Does not pull bulk market data.
Does not write paper_book / seats / formal BT / *_latest formal artifacts.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from research.tracking_pool.schema import HORIZON_LONG_CAND, HORIZON_SHORT

ROOT = Path(__file__).resolve().parents[2]

UNIVERSE_CODES_NOTE = "Path-A formal universe is universe.json (27 symbols)."
HORIZON_NOTE = (
    "horizon_tag is a sheet hypothesis only; N1 slow-trend research owns the "
    "future long-trend core pool and entry rules (deferred)."
)


def _load_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None


def _universe_map(root: Path) -> dict[str, dict]:
    uni = _load_json(root / "universe.json") or {}
    return {s["code"]: s for s in uni.get("symbols") or [] if isinstance(s, dict) and s.get("code")}


def _tech_map(root: Path) -> dict[str, dict]:
    raw = _load_json(root / "data" / "tech_score_latest.json") or {}
    out: dict[str, dict] = {}
    for row in raw.get("rows") or []:
        label = str(row.get("品种") or "")
        code = label.split()[0] if label else ""
        if code:
            out[code] = row
    return out


def _l1_map(root: Path) -> dict[str, dict]:
    raw = _load_json(root / "l1_report.json") or {}
    return {s["code"]: s for s in raw.get("signals") or [] if isinstance(s, dict) and s.get("code")}


def _vol_map(root: Path) -> dict[str, dict]:
    raw = _load_json(root / "data" / "vol_engine_latest.json") or {}
    out: dict[str, dict] = {}
    for rep in raw.get("reports") or []:
        if isinstance(rep, dict) and rep.get("code"):
            out[str(rep["code"])] = rep
    return out


def _hist_available(root: Path, code: str) -> bool:
    return (root / ".cache" / "history" / f"{code}0.json").is_file()


def _mom_gate(r20: float | None, r60: float | None, min_r20: float, min_r60: float) -> str:
    if r20 is None or r60 is None:
        return "unknown"
    if r20 * r60 <= 0:
        return "conflict_or_flat"
    if abs(r20) < min_r20 or abs(r60) < min_r60:
        return "below_threshold"
    return "aligned_pass"


def analyze_code(
    code: str,
    entry: dict[str, Any],
    *,
    root: Path | None = None,
    universe: dict[str, dict] | None = None,
    l1: dict[str, dict] | None = None,
    tech: dict[str, dict] | None = None,
    vol: dict[str, dict] | None = None,
    min_r20: float = 4.0,
    min_r60: float = 6.0,
) -> dict[str, Any]:
    root = root or ROOT
    universe = universe if universe is not None else _universe_map(root)
    l1 = l1 if l1 is not None else _l1_map(root)
    tech = tech if tech is not None else _tech_map(root)
    vol = vol if vol is not None else _vol_map(root)

    uni = universe.get(code)
    sig = l1.get(code)
    ts = tech.get(code)
    ve = vol.get(code)
    hist_ok = _hist_available(root, code)

    r20 = float(sig["r20"]) if sig and sig.get("r20") is not None else None
    r60 = float(sig["r60"]) if sig and sig.get("r60") is not None else None
    gate = _mom_gate(r20, r60, min_r20, min_r60)

    readiness = {
        "in_formal_universe": uni is not None,
        "history_cache": hist_ok,
        "l1_signal_row": sig is not None,
        "tech_score_row": ts is not None,
        "vol_engine_row": ve is not None,
    }

    # Research entry-condition (NOT a live/paper entry order).
    blockers: list[str] = []
    if not readiness["in_formal_universe"]:
        blockers.append("out_of_formal_universe")
    if not readiness["history_cache"]:
        blockers.append("no_local_history_cache")
    if not readiness["l1_signal_row"]:
        blockers.append("no_l1_row")
    if sig:
        if sig.get("core_status") == "blocked":
            blockers.append(f"l1_blocked:{sig.get('action')}")
        if gate in {"conflict_or_flat", "below_threshold"}:
            blockers.append(f"momentum:{gate}")
        if sig.get("selected") is False and sig.get("core_status") == "ok":
            blockers.append("l1_ok_but_not_selected_caps")

    atr_ratio = (entry.get("metrics") or {}).get("atr_diff_ratio")
    if atr_ratio is not None and float(atr_ratio) > 2.0:
        blockers.append("workbook_atr_diff_gt_2")

    horizon_tag = str(entry.get("horizon_tag") or "")
    # Long-trend candidates: record facts only; no entry-condition conclusions.
    if horizon_tag == HORIZON_LONG_CAND:
        entry_condition = {
            "meaning": "deferred_until_n1_slow_trend",
            "conclusions": None,
            "note": (
                "horizon_tag=long_trend_candidate (sheet hypothesis). "
                "No entry-condition conclusions here; N1-a prereg will pick its own pool."
            ),
            "observed_facts_only": {
                "path_a_direction": (sig or {}).get("direction"),
                "path_a_action": (sig or {}).get("action"),
                "path_a_core_status": (sig or {}).get("core_status"),
                "r20": r20,
                "r60": r60,
                "tech_merge_signal": (ts or {}).get("合并信号"),
                "vol_matrix_tag": ((ve or {}).get("matrix") or {}).get("tag") if ve else None,
                "readiness_blockers_observed": blockers,
            },
            "research_ready": False,
            "blockers": ["horizon_long_trend_deferred_to_n1"],
        }
    else:
        entry_condition = {
            "meaning": "research_entry_condition_only_short_trend",
            "momentum_gate": gate,
            "path_a_direction": (sig or {}).get("direction"),
            "path_a_action": (sig or {}).get("action"),
            "path_a_core_status": (sig or {}).get("core_status"),
            "path_a_selected": (sig or {}).get("selected"),
            "seat": (sig or {}).get("seat"),
            "carry_gap_pct": (sig or {}).get("carry_gap_pct"),
            "carry_bypass": (sig or {}).get("carry_bypass"),
            "tech_merge_signal": (ts or {}).get("合并信号"),
            "tech_score": (ts or {}).get("评分"),
            "vol_matrix_tag": ((ve or {}).get("matrix") or {}).get("tag") if ve else None,
            "blockers": blockers,
            "research_ready": len(blockers) == 0,
        }

    core = {
        "code": code,
        "name": entry.get("name"),
        "workbook_layer": entry.get("layer"),
        "workbook_tier": entry.get("tier"),
        "workbook_sector": entry.get("sector"),
        "workbook_baskets": entry.get("baskets"),
        "horizon_tag": horizon_tag or None,
        "horizon_tag_note": entry.get("horizon_tag_note"),
        "fail_reason": entry.get("fail_reason"),
        "hist_evidence": entry.get("hist_evidence"),
        "conservative_2x_atr20": (entry.get("metrics") or {}).get("conservative_2x_atr20_yuan"),
        "conservative_margin_1lot": (entry.get("metrics") or {}).get("conservative_margin_1lot_yuan"),
        "adv_3y_yi": (entry.get("metrics") or {}).get("adv_3y_yi_wind"),
        "adv_12m_yi": (entry.get("metrics") or {}).get("adv_12m_yi_wind"),
        "position": entry.get("position") or {},
        "universe": {
            "in_universe": uni is not None,
            "bucket": (uni or {}).get("bucket"),
            "mult": (uni or {}).get("mult"),
            "name": (uni or {}).get("name"),
        },
        "l1": {
            "present": sig is not None,
            "asof": (sig or {}).get("date"),
            "close": (sig or {}).get("close"),
            "atr": (sig or {}).get("atr"),
            "r20": r20,
            "r60": r60,
            "risk_per_lot": (sig or {}).get("risk_per_lot"),
            "lots_l1": (sig or {}).get("lots_l1"),
            "sleeve": (sig or {}).get("sleeve"),
        },
        "tech": ts,
        "vol_engine": {
            "present": ve is not None,
            "vol_state": ((ve or {}).get("vol_state") or {}).get("label") if ve else None,
            "vol_pricing": ((ve or {}).get("vol_pricing") or {}).get("label") if ve else None,
            "matrix_tag": ((ve or {}).get("matrix") or {}).get("tag") if ve else None,
            "reason": ((ve or {}).get("matrix") or {}).get("reason") if ve else None,
        },
        "readiness": readiness,
        "entry_condition": entry_condition,
    }
    return core


def _soft_score(row: dict[str, Any], entry: dict[str, Any]) -> tuple[float, list[str]]:
    """Higher = more suitable as a research core openable candidate.

    Soft score only ranks among codes that already pass hard gates in
    ``rank_core_candidates``. Reasons are human-readable.
    """
    score = 0.0
    reasons: list[str] = []
    metrics = entry.get("metrics") or {}
    pos = entry.get("position") or {}
    ec = row.get("entry_condition") or {}
    l1 = row.get("l1") or {}
    # Prefer short-trend entry fields; fall back to observed facts for long_trend_candidate.
    facts = ec.get("observed_facts_only") if ec.get("meaning") == "deferred_until_n1_slow_trend" else None
    facts = facts if isinstance(facts, dict) else {}

    adv3 = float(metrics.get("adv_3y_yi_wind") or 0)
    adv12 = float(metrics.get("adv_12m_yi_wind") or 0)
    liq = min(adv3, adv12)
    if liq >= 200:
        score += 30
        reasons.append(f"高流动性(min ADV≈{liq:.0f}亿)")
    elif liq >= 50:
        score += 18
        reasons.append(f"流动性过门槛(min ADV≈{liq:.0f}亿)")
    else:
        score += 5
        reasons.append(f"流动性偏弱(min ADV≈{liq:.0f}亿)")

    atr_ratio = metrics.get("atr_diff_ratio")
    if atr_ratio is not None:
        ar = float(atr_ratio)
        if ar <= 1.3:
            score += 12
            reasons.append(f"两家ATR接近({ar:.2f}x)")
        elif ar <= 2.0:
            score += 6
            reasons.append(f"两家ATR可接受({ar:.2f}x)")
        else:
            score -= 20
            reasons.append(f"两家ATR分歧大({ar:.2f}x)")

    loss = pos.get("rounding_loss")
    if loss is not None:
        try:
            lf = float(loss)
            if lf <= 0.10:
                score += 10
                reasons.append(f"取整损失低({lf:.1%})")
            elif lf <= 0.20:
                score += 5
                reasons.append(f"取整损失可接受({lf:.1%})")
            else:
                score -= 10
                reasons.append(f"取整损失高({lf:.1%})")
        except (TypeError, ValueError):
            pass

    lots = int(pos.get("live_lots_a_only") or 0)
    if lots >= 2:
        score += 8
        reasons.append(f"4k预算可≥2手(测算{lots}手)")
    elif lots == 1:
        score += 2
        reasons.append("4k预算仅1手")

    margin = float(metrics.get("conservative_margin_1lot_yuan") or 0)
    if 0 < margin <= 5000:
        score += 6
        reasons.append(f"单手保证金可控({margin:.0f})")
    elif margin > 10000:
        score -= 4
        reasons.append(f"单手保证金偏高({margin:.0f})")

    # Soft momentum from L1 r20/r60 (current system ranking lens).
    r20 = l1.get("r20")
    r60 = l1.get("r60")
    if r20 is not None and r60 is not None:
        if float(r20) * float(r60) <= 0:
            gate = "conflict_or_flat"
        elif abs(float(r20)) >= 4.0 and abs(float(r60)) >= 6.0:
            gate = "aligned_pass"
        else:
            gate = "below_threshold"
    else:
        gate = ec.get("momentum_gate")
    if gate == "aligned_pass":
        score += 20
        reasons.append("Path-A动量同向过门槛")
    elif gate == "below_threshold":
        score += 4
        reasons.append("动量同向但未过门槛")
    elif gate == "conflict_or_flat":
        score -= 8
        reasons.append("动量20/60冲突或走平")

    core_status = ec.get("path_a_core_status") or facts.get("path_a_core_status")
    path_action = ec.get("path_a_action") or facts.get("path_a_action")
    if core_status == "ok":
        score += 10
        reasons.append("L1 core=ok")
    elif core_status == "blocked":
        score -= 15
        reasons.append(f"L1 blocked:{path_action}")

    tech_sig = str(ec.get("tech_merge_signal") or facts.get("tech_merge_signal") or "")
    path_dir = str(ec.get("path_a_direction") or facts.get("path_a_direction") or "")
    if tech_sig and path_dir and path_dir not in {"空仓", "—", ""}:
        bull = "看涨" in tech_sig
        bear = "看跌" in tech_sig
        if (path_dir == "多" and bull) or (path_dir == "空" and bear):
            score += 8
            reasons.append(f"技术分与L1同向({tech_sig})")
        elif (path_dir == "多" and bear) or (path_dir == "空" and bull):
            score -= 6
            reasons.append(f"技术分与L1冲突({tech_sig})")

    if l1.get("risk_per_lot") is not None:
        score += 3
        reasons.append("有可算止损风险/手")

    hist = entry.get("hist_evidence")
    if hist == "偏正":
        score += 3
        reasons.append("历史证据偏正(旁证)")
    elif hist == "偏负":
        score -= 3
        reasons.append("历史证据偏负(旁证)")

    return score, reasons


def rank_core_candidates(
    analysis: dict[str, Any],
    pool: dict[str, Any],
    *,
    max_n: int = 5,
) -> list[dict[str, Any]]:
    """Short ranked list under the **current short-trend (r20/r60) system**.

    This is NOT the future long-trend core pool (deferred to N1-a prereg).

    Hard gates (all required):
    - not ``exclude_from_core_ranking`` / not shadow_only
    - workbook tier A (after decisions)
    - in formal universe.json
    - local history cache present
    - L1 + tech_score rows present
    - ATR status != 待重算 and workbook ATR diff ≤ 2
    - sheet A-layer live lots ≥ 2 (参考手数口径 sizing)
    - min(ADV 3y, ADV 12m) ≥ 50 亿
    - L1 core_status != blocked (seat reverse etc.)

    Output is an **observation label only**, not a trading/research conclusion.

    ``long_trend_candidate`` codes may still appear here for short-system ranking,
    but their entry-condition conclusions stay deferred (see analyze_code).
    """
    entries = pool.get("entries") or {}
    ranked: list[dict[str, Any]] = []
    for code, row in (analysis.get("by_code") or {}).items():
        entry = entries.get(code) or {}
        if entry.get("exclude_from_core_ranking") or entry.get("tracking_role") == "shadow_only":
            continue
        if entry.get("tier") != "A":
            continue
        if not (row.get("universe") or {}).get("in_universe"):
            continue
        ready = row.get("readiness") or {}
        if not ready.get("history_cache"):
            continue
        if not ready.get("l1_signal_row"):
            continue
        if not ready.get("tech_score_row"):
            continue
        metrics = entry.get("metrics") or {}
        if metrics.get("atr_status") == "待重算":
            continue
        atr_ratio = metrics.get("atr_diff_ratio")
        if atr_ratio is not None and float(atr_ratio) > 2.0:
            continue
        pos = entry.get("position") or {}
        if int(pos.get("live_lots_a_only") or 0) < 2:
            continue
        adv3 = float(metrics.get("adv_3y_yi_wind") or 0)
        adv12 = float(metrics.get("adv_12m_yi_wind") or 0)
        if min(adv3, adv12) < 50:
            continue
        # L1 blocked: use observed facts (path_a_core_status lives in entry_condition
        # for short_trend; for long_trend only under observed_facts_only).
        ec = row.get("entry_condition") or {}
        core_status = ec.get("path_a_core_status")
        if core_status is None:
            core_status = (ec.get("observed_facts_only") or {}).get("path_a_core_status")
        if core_status == "blocked":
            continue

        score, reasons = _soft_score(row, entry)
        horizon_tag = entry.get("horizon_tag") or row.get("horizon_tag")
        if horizon_tag == HORIZON_LONG_CAND:
            reasons = list(reasons) + ["horizon=long_trend_candidate→入场结论延后N1"]
        entry_block: dict[str, Any]
        if horizon_tag == HORIZON_LONG_CAND:
            entry_block = {
                "deferred": True,
                "meaning": ec.get("meaning"),
                "note": ec.get("note"),
                "observed_facts_only": ec.get("observed_facts_only"),
            }
        else:
            entry_block = {
                "deferred": False,
                "momentum_gate": ec.get("momentum_gate"),
                "path_a_direction": ec.get("path_a_direction"),
                "path_a_action": ec.get("path_a_action"),
                "path_a_core_status": ec.get("path_a_core_status"),
                "tech_merge_signal": ec.get("tech_merge_signal"),
                "blockers": ec.get("blockers") or [],
            }
        ranked.append(
            {
                "code": code,
                "name": row.get("name") or entry.get("name"),
                "score": round(score, 2),
                "reasons": reasons,
                "horizon_tag": horizon_tag,
                "layer": entry.get("layer"),
                "sector": entry.get("sector") or row.get("workbook_sector"),
                "ranking_system": "current_short_trend_r20_r60",
                "list_meaning": "observation_label_only_not_conclusion",
                "entry_condition": entry_block,
                "cost": {
                    "conservative_2x_atr20": metrics.get("conservative_2x_atr20_yuan"),
                    "conservative_margin_1lot": metrics.get("conservative_margin_1lot_yuan"),
                    "live_lots_a_only": pos.get("live_lots_a_only"),
                    "rounding_loss": pos.get("rounding_loss"),
                },
                "liquidity": {"adv_3y_yi": adv3, "adv_12m_yi": adv12},
            }
        )
    ranked.sort(key=lambda r: (-r["score"], r["code"]))
    for i, row in enumerate(ranked[:max_n], 1):
        row["rank"] = i
    return ranked[:max_n]


def reference_codes(
    analysis: dict[str, Any],
    core_codes: set[str],
    pool: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Low-effort one-liners for non-core pool members."""
    entries = (pool or {}).get("entries") or {}
    rows = []
    for code, row in (analysis.get("by_code") or {}).items():
        if code in core_codes:
            continue
        ec = row.get("entry_condition") or {}
        entry = entries.get(code) or {}
        why = []
        if row.get("workbook_tier") == "B" or entry.get("tier") == "B":
            why.append("B影子层")
        if entry.get("tracking_role") == "shadow_only":
            why.append("shadow_only")
        if entry.get("data_status") == "pending_per_contract":
            why.append("单合约数据pending")
        if (entry.get("metrics") or {}).get("atr_status") == "待重算":
            why.append("ATR待重算")
        if not (row.get("universe") or {}).get("in_universe"):
            why.append("不在正式宇宙")
        if row.get("fail_reason"):
            why.append(str(row["fail_reason"]))
        blockers = ec.get("blockers") or []
        if blockers and not why:
            why.append("blockers:" + ",".join(blockers[:2]))
        htag = row.get("horizon_tag") or entry.get("horizon_tag")
        if htag:
            why.append(f"horizon={htag}")
        rows.append(
            {
                "code": code,
                "name": row.get("name") or entry.get("name"),
                "tier": entry.get("tier") or row.get("workbook_tier"),
                "horizon_tag": htag,
                "tracking_role": entry.get("tracking_role"),
                "why_reference_only": why or ["未进核心短名单"],
            }
        )
    return rows


def analyze_pool(pool: dict[str, Any], *, root: Path | None = None) -> dict[str, Any]:
    root = root or ROOT
    universe = _universe_map(root)
    l1 = _l1_map(root)
    tech = _tech_map(root)
    vol = _vol_map(root)
    uni_cfg = _load_json(root / "universe.json") or {}
    min_r20 = float(uni_cfg.get("min_r20_pct") or 4.0)
    min_r60 = float(uni_cfg.get("min_r60_pct") or 6.0)

    by_code = {}
    for code, entry in sorted((pool.get("entries") or {}).items()):
        by_code[code] = analyze_code(
            code,
            entry,
            root=root,
            universe=universe,
            l1=l1,
            tech=tech,
            vol=vol,
            min_r20=min_r20,
            min_r60=min_r60,
        )

    out_of_uni = [c for c, r in by_code.items() if not r["universe"]["in_universe"]]
    a_tier = [c for c, e in (pool.get("entries") or {}).items() if e.get("tier") == "A"]
    b_tier = [c for c, e in (pool.get("entries") or {}).items() if e.get("tier") == "B"]

    draft = {
        "schema": "cta-tracking-pool-analysis-v1",
        "live_trading": False,
        "research_only": True,
        "note": UNIVERSE_CODES_NOTE,
        "horizon_note": HORIZON_NOTE,
        "ranking_system": "current_short_trend_r20_r60",
        "pool_updated_at": pool.get("updated_at"),
        "min_r20_pct": min_r20,
        "min_r60_pct": min_r60,
        "summary": {
            "n": len(by_code),
            "tier_a": a_tier,
            "tier_b": b_tier,
            "out_of_formal_universe": out_of_uni,
            "research_ready_codes": [c for c, r in by_code.items() if r["entry_condition"]["research_ready"]],
            "horizon_long_trend_candidates": [
                c for c, r in by_code.items() if r.get("horizon_tag") == HORIZON_LONG_CAND
            ],
            "horizon_short_trend": [
                c for c, r in by_code.items() if r.get("horizon_tag") == HORIZON_SHORT
            ],
        },
        "by_code": by_code,
    }
    core = rank_core_candidates(draft, pool)
    draft["core_ranked"] = core
    draft["reference"] = reference_codes(draft, {c["code"] for c in core}, pool)
    draft["summary"]["core_ranked_codes"] = [c["code"] for c in core]
    draft["summary"]["core_list_meaning"] = "observation_label_only_not_conclusion"
    draft["policy"] = pool.get("policy") or {}
    return draft


def render_markdown(analysis: dict[str, Any], pool: dict[str, Any]) -> str:
    """Focused write-up: ranked core openables + low-effort reference list."""
    lines: list[str] = []
    lines.append("# 跟踪池 · 核心可开仓短名单与入场条件（研究层）")
    lines.append("")
    lines.append("**性质**：Research only · 不下单 · 不写 `paper_book` / seats / 正式 BT。")
    lines.append("「入场条件」= 信号 / 时机 / 风险 / 就绪度诊断，**不是**实盘或纸面开仓。")
    lines.append(
        "**核心短名单 = 观察标签（observation label），不是结论**；"
        "不构成开仓/晋级建议。"
    )
    lines.append("范围：只标注当前短趋势系统下的观察短名单；其余跟踪池品种低成本对照。")
    lines.append(
        "Horizon：`horizon_tag` 仅来自工作簿假设（`short_trend` / `long_trend_candidate` / "
        "`unclassified`）。**不**在此选定长期趋势核心池或入场规则；长期轨延后到 N1。"
    )
    lines.append(
        "ATR：仓库单合约日线权威；Wind/同花顺仅交叉核对；差>2×→`待重算`并排除核心；"
        "单合约未齐前临时用 max(两家)。4000=**参考手数口径**，不映射 `risk_pct`。"
    )
    lines.append("")
    lines.append(f"- 池 `updated_at`：`{analysis.get('pool_updated_at')}`")
    lines.append(f"- 排名系统：`{analysis.get('ranking_system')}`（观察标签，非结论）")
    lines.append(
        f"- 动量门槛：`|r20|≥{analysis.get('min_r20_pct')}%` 且 "
        f"`|r60|≥{analysis.get('min_r60_pct')}%`（`universe.json`）"
    )
    s = analysis.get("summary") or {}
    lines.append(
        f"- 池内 {s.get('n')} 个 · A 层 {len(s.get('tier_a') or [])} · "
        f"观察短名单：{', '.join(s.get('core_ranked_codes') or []) or '无'}"
    )
    lines.append(
        f"- horizon 假设 · short_trend：{', '.join(s.get('horizon_short_trend') or []) or '—'} · "
        f"long_trend_candidate：{', '.join(s.get('horizon_long_trend_candidates') or []) or '—'}"
    )
    lines.append("")
    lines.append("## 观察短名单（当前短趋势系统 · 非结论）")
    lines.append("")
    lines.append(
        "硬门槛：非 shadow_only / 非 ATR待重算 ∩ 工作簿 A 层 ∩ 正式宇宙 ∩ 本地日线缓存 ∩ "
        "L1/技术分行 ∩ 两家 ATR 差≤2 ∩ 参考手数口径测算≥2 手 ∩ min(ADV3y,ADV12m)≥50 亿 ∩ "
        "L1 非 blocked。"
    )
    lines.append(
        "`long_trend_candidate` 若仍出现：只保留成本/流动性/就绪事实，"
        "**不下入场条件结论**（等 N1）。"
    )
    lines.append("")
    core = analysis.get("core_ranked") or []
    if not core:
        lines.append("（无品种同时满足硬门槛。）")
    for row in core:
        lines.append(
            f"### #{row.get('rank')} {row.get('code')} {row.get('name') or ''} · "
            f"score={row.get('score')} · horizon=`{row.get('horizon_tag')}`"
        )
        lines.append("")
        lines.append(f"- 板块：{row.get('sector')} · {row.get('layer')}")
        lines.append(f"- 理由：{'; '.join(row.get('reasons') or [])}")
        cost = row.get("cost") or {}
        liq = row.get("liquidity") or {}
        lines.append(
            f"- 成本/仓位：2×ATR20={cost.get('conservative_2x_atr20')} · "
            f"保证金/手={cost.get('conservative_margin_1lot')} · "
            f"测算手数={cost.get('live_lots_a_only')} · 取整损失={cost.get('rounding_loss')}"
        )
        lines.append(f"- 流动性：ADV3y={liq.get('adv_3y_yi')} · ADV12m={liq.get('adv_12m_yi')}")
        ec = row.get("entry_condition") or {}
        if ec.get("deferred"):
            lines.append("- 入场条件：**延后到 N1**（long_trend_candidate；此处无结论）")
            facts = ec.get("observed_facts_only") or {}
            lines.append(
                f"- 仅观察事实：L1={facts.get('path_a_direction')}/"
                f"{facts.get('path_a_core_status')} · 技术={facts.get('tech_merge_signal')} · "
                f"r20={facts.get('r20')} r60={facts.get('r60')}"
            )
        else:
            lines.append(
                f"- 入场条件：动量=`{ec.get('momentum_gate')}` · L1={ec.get('path_a_direction')}/"
                f"{ec.get('path_a_core_status')} · 技术={ec.get('tech_merge_signal')}"
            )
            lines.append(f"- L1 action：{ec.get('path_a_action')}")
            blockers = ec.get("blockers") or []
            if blockers:
                lines.append(f"- 仍存 blockers（研究提醒，非硬淘汰）：{', '.join(blockers)}")
        full = (analysis.get("by_code") or {}).get(row["code"]) or {}
        l1 = full.get("l1") or {}
        lines.append(
            f"- L1 快照：asof={l1.get('asof')} close={l1.get('close')} ATR={l1.get('atr')} "
            f"r20={l1.get('r20')} r60={l1.get('r60')} risk/手={l1.get('risk_per_lot')}"
        )
        ve = full.get("vol_engine") or {}
        if ve.get("present"):
            lines.append(
                f"- Vol：state={ve.get('vol_state')} pricing={ve.get('vol_pricing')} "
                f"tag={ve.get('matrix_tag')}"
            )
        lines.append("")

    lines.append("## 其余跟踪池（低成本对照）")
    lines.append("")
    for ref in analysis.get("reference") or []:
        lines.append(
            f"- `{ref.get('code')}` {ref.get('name') or ''} · tier={ref.get('tier')} · "
            f"horizon=`{ref.get('horizon_tag')}` · "
            f"{'; '.join(ref.get('why_reference_only') or [])}"
        )
    lines.append("")

    decisions = pool.get("needs_user_decision") or []
    lines.append("## Needs user decision")
    lines.append("")
    if not decisions:
        lines.append("（见同目录决策清单若另有口径冲突。）")
    else:
        for i, d in enumerate(decisions, 1):
            lines.append(f"{i}. `{d.get('topic')}` · {d.get('code') or ''} · {d.get('detail') or d}")
    lines.append("")
    lines.append("## N1 之后需返工的字段（预告）")
    lines.append("")
    lines.append("- `horizon_tag` / `horizon_tag_note`（假设 → N1 冻结口径）")
    lines.append("- `core_ranked` 排名系统与硬门槛（可能切到慢速趋势规则）")
    lines.append("- `entry_condition`（长趋势候选现为 deferred）")
    lines.append("- 分析侧对 `r20`/`r60`/`min_r20_pct`/`min_r60_pct` 的依赖")
    lines.append("- 工作簿 `validation_plan` 中 20/60/120/250 等权信号与 Path-A 短趋势对齐方式")
    lines.append("- `baskets` 中「趋势版」与 N1-a 自选 10–15 池的关系")
    lines.append("")
    return "\n".join(lines)
