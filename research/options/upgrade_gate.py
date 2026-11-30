# -*- coding: utf-8 -*-
"""Remind when Bid/Ask sample is enough for the next options upgrade (F2).

Does not auto-open upgrades. Soft: print / return payload for daily_update & desk.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from research.options.chain_store import load_chain_series_by_contract
from research.options.session import COUNTABLE_STATES, is_countable, is_near_expiry

# Thresholds — research only; counted in same-contract *intraday* capture days.
MIN_BIDASK_DAYS_PRIMARY = 10  # CF
MIN_BIDASK_DAYS_EACH = 5  # SR / MA
STAGE1_CODES = ("CF", "SR", "MA")
PRIMARY = "CF"

# Locked next-knife text (remind verbatim when ready or when asked).
NEXT_UPGRADE_ID = "F2a"
NEXT_UPGRADE_TITLE = "执行成本标定（原 F2：含 Bid/Ask 的信用价差研究 BT）"
NEXT_UPGRADE_BODY = (
    "用盘中采集的同合约 Bid/Ask 快照，按虚实度 × 剩余天数统计实际半价差，"
    "对照 settle_discount 滑点假设；credit_vertical（pricing_mode=bid_ask）回测只作描述，"
    "n_closed<30 不下结论，策略状态最高 WARN；不写 Path-A paper_book / 正式 BT / seats。"
)

OUT_REL = Path("data") / "options" / "upgrade_gate_latest.json"


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _is_bidask_snap(snap: dict[str, Any] | None) -> bool:
    if not snap:
        return False
    n = int(snap.get("n_with_bid_ask") or 0)
    if n > 0:
        return True
    q = snap.get("quality") or {}
    if int(q.get("n_with_bid_ask") or 0) > 0:
        return True
    src = str(snap.get("source") or "")
    return "tq_live" in src and (snap.get("quality") or {}).get("status") in {"OK", "WARN"}


def count_bidask_days(root: Path, code: str) -> dict[str, Any]:
    by_contract = load_chain_series_by_contract(root, code)
    all_dates: set[str] = set()
    union_hit: set[str] = set()
    any_capture: set[str] = set()
    by_session: dict[str, int] = {}
    near_expiry_excluded = 0
    contract_hits: dict[str, list[str]] = {}
    for contract, series in sorted(by_contract.items()):
        c_dates: list[str] = []
        for snap in series:
            asof = str(snap.get("asof") or "")[:10]
            if not asof:
                continue
            all_dates.add(asof)
            if not _is_bidask_snap(snap):
                continue
            any_capture.add(asof)
            state = str(snap.get("session_state") or "unstamped")
            by_session[state] = by_session.get(state, 0) + 1
            if state in COUNTABLE_STATES and is_near_expiry(snap):
                near_expiry_excluded += 1
            if is_countable(snap):
                union_hit.add(asof)
                c_dates.append(asof)
        contract_hits[contract] = sorted(set(c_dates))

    # Require same-contract homogeneous Bid/Ask days so an expiring series (e.g. 2701)
    # cannot combine with a new series (2705) to trigger a false F2 readiness signal.
    best_contract = None
    best_hit: list[str] = []
    for contract, c_hit in contract_hits.items():
        if len(c_hit) > len(best_hit) or (
            len(c_hit) == len(best_hit) and best_contract is not None and contract > best_contract
        ):
            best_contract = contract
            best_hit = c_hit
        elif best_contract is None:
            best_contract = contract
            best_hit = c_hit

    union_sorted = sorted(union_hit)
    return {
        "code": code,
        "n_snapshots": len(all_dates),
        "n_bidask_days": len(best_hit),
        "n_bidask_days_union": len(union_sorted),
        "best_contract": best_contract,
        "bidask_dates": best_hit,
        "bidask_dates_union": union_sorted,
        "by_contract": {k: len(v) for k, v in contract_hits.items()},
        "latest_bidask": union_sorted[-1] if union_sorted else None,
        "n_bidask_days_any_capture": len(any_capture),
        "n_near_expiry_excluded": near_expiry_excluded,
        "bidask_captures_by_session": by_session,
        "count_rule": "same_contract_intraday_non_near_expiry",
    }


def assess_upgrade_readiness(root: Path) -> dict[str, Any]:
    by_code = {c: count_bidask_days(root, c) for c in STAGE1_CODES}
    cf_n = by_code[PRIMARY]["n_bidask_days"]
    each_ok = all(by_code[c]["n_bidask_days"] >= MIN_BIDASK_DAYS_EACH for c in STAGE1_CODES)
    primary_ok = cf_n >= MIN_BIDASK_DAYS_PRIMARY
    ready = bool(primary_ok or each_ok)

    reasons: list[str] = []
    if not primary_ok:
        reasons.append(
            f"{PRIMARY} bidask_days={cf_n}/{MIN_BIDASK_DAYS_PRIMARY}"
        )
    if not each_ok:
        for c in STAGE1_CODES:
            n = by_code[c]["n_bidask_days"]
            if n < MIN_BIDASK_DAYS_EACH:
                reasons.append(f"{c} bidask_days={n}/{MIN_BIDASK_DAYS_EACH}")

    return {
        "schema": "cta-options-upgrade-gate-v2",
        "built_at": _iso_now(),
        "ready": ready,
        "next_upgrade_id": NEXT_UPGRADE_ID,
        "next_upgrade_title": NEXT_UPGRADE_TITLE,
        "next_upgrade_body": NEXT_UPGRADE_BODY,
        "thresholds": {
            "primary_code": PRIMARY,
            "min_bidask_days_primary": MIN_BIDASK_DAYS_PRIMARY,
            "min_bidask_days_each": MIN_BIDASK_DAYS_EACH,
            "codes": list(STAGE1_CODES),
        },
        "by_code": by_code,
        "gap_reasons": reasons if not ready else [],
        "reminder": (
            f"【升级提醒】样本已够 → 可开 {NEXT_UPGRADE_ID}：{NEXT_UPGRADE_TITLE}。"
            f"内容：{NEXT_UPGRADE_BODY}"
            if ready
            else (
                f"【待升级】下次确定开 {NEXT_UPGRADE_ID}：{NEXT_UPGRADE_TITLE}。"
                f"样本未够：{'; '.join(reasons)}。"
                f"内容预告：{NEXT_UPGRADE_BODY}"
            )
        ),
    }


def write_gate(root: Path, report: dict[str, Any] | None = None) -> dict[str, Any]:
    rep = report or assess_upgrade_readiness(root)
    path = Path(root) / OUT_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    rep["path"] = str(path)
    return rep


def remind_line(root: Path, *, write: bool = True) -> str:
    rep = write_gate(root) if write else assess_upgrade_readiness(root)
    return str(rep.get("reminder") or "")
