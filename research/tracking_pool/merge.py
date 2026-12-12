# -*- coding: utf-8 -*-
"""Timestamp merge: newer updated_at wins; superseded entries append to history.jsonl."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from research.tracking_pool.schema import (
    HISTORY_REL,
    POOL_REL,
    SCHEMA,
    content_fingerprint,
    empty_pool,
    parse_ts,
    shanghai_now_iso,
    ts_iso,
)

ROOT = Path(__file__).resolve().parents[2]


def load_pool(root: Path | None = None) -> dict[str, Any]:
    root = root or ROOT
    path = root / POOL_REL
    if not path.is_file():
        return empty_pool()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return empty_pool()
    data.setdefault("entries", {})
    data.setdefault("conflicts", [])
    data.setdefault("needs_user_decision", [])
    return data


def save_pool(pool: dict[str, Any], root: Path | None = None) -> Path:
    root = root or ROOT
    path = root / POOL_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    pool = dict(pool)
    pool["schema"] = SCHEMA
    pool["live_trading"] = False
    pool["research_only"] = True
    path.write_text(json.dumps(pool, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def append_history(rows: list[dict[str, Any]], root: Path | None = None) -> Path:
    root = root or ROOT
    path = root / HISTORY_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    return path


def merge_entries(
    current: dict[str, Any],
    incoming: dict[str, Any],
    *,
    merged_at: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """Merge incoming workbook payload into current pool.

    Rules (per code):
    - newer ``updated_at`` wins; previous entry → history (superseded)
    - older incoming → skip (keep current)
    - equal timestamp + equal content fingerprint → no-op (idempotent)
    - equal timestamp + different content → conflict (keep current; record needs_user_decision)

    Returns (new_pool, history_rows, stats).
    """
    merged_at = merged_at or shanghai_now_iso()
    pool = empty_pool(updated_at=merged_at)
    # carry forward non-entry tables from current, then overwrite from incoming when present
    for key in ("account", "baskets", "correlation", "validation_plan", "data_issues", "meta"):
        if current.get(key):
            pool[key] = current.get(key)
    if incoming.get("account"):
        pool["account"] = incoming["account"]
    if incoming.get("baskets") is not None:
        pool["baskets"] = incoming["baskets"]
    if incoming.get("correlation"):
        pool["correlation"] = incoming["correlation"]
    if incoming.get("validation_plan"):
        pool["validation_plan"] = incoming["validation_plan"]
    if incoming.get("data_issues") is not None:
        pool["data_issues"] = incoming["data_issues"]

    pool["meta"] = {
        **(current.get("meta") or {}),
        "last_merge_at": merged_at,
        "last_source_workbook": incoming.get("source_workbook"),
        "last_source_asof": incoming.get("source_asof"),
        "last_title": incoming.get("title"),
        "notes_01": incoming.get("notes_01") or (current.get("meta") or {}).get("notes_01") or [],
    }

    cur_entries: dict[str, Any] = dict(current.get("entries") or {})
    inc_entries: dict[str, Any] = dict(incoming.get("entries") or {})
    history: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    stats = {
        "inserted": 0,
        "updated": 0,
        "unchanged": 0,
        "skipped_older": 0,
        "conflicts": 0,
        "codes": sorted(set(cur_entries) | set(inc_entries)),
    }

    all_codes = sorted(set(cur_entries) | set(inc_entries))
    out: dict[str, Any] = {}
    for code in all_codes:
        cur = cur_entries.get(code)
        inc = inc_entries.get(code)
        if inc is None:
            out[code] = cur
            continue
        if cur is None:
            out[code] = dict(inc)
            stats["inserted"] += 1
            continue

        t_cur = parse_ts(cur.get("updated_at"))
        t_inc = parse_ts(inc.get("updated_at"))
        if t_cur is None and t_inc is None:
            # treat as conflict rather than guessing
            conflicts.append(
                {
                    "code": code,
                    "reason": "both_missing_updated_at",
                    "kept": "current",
                }
            )
            out[code] = cur
            stats["conflicts"] += 1
            continue
        if t_inc is None:
            conflicts.append({"code": code, "reason": "incoming_missing_updated_at", "kept": "current"})
            out[code] = cur
            stats["conflicts"] += 1
            continue
        if t_cur is None or t_inc > t_cur:
            history.append(
                {
                    "event": "superseded",
                    "code": code,
                    "superseded_at": merged_at,
                    "previous_updated_at": cur.get("updated_at"),
                    "incoming_updated_at": inc.get("updated_at"),
                    "entry": cur,
                }
            )
            out[code] = dict(inc)
            stats["updated" if cur is not None and t_cur is not None else "inserted"] += 1
            continue
        if t_inc < t_cur:
            out[code] = cur
            stats["skipped_older"] += 1
            continue

        # equal timestamps
        if content_fingerprint(cur) == content_fingerprint(inc):
            out[code] = cur
            stats["unchanged"] += 1
        else:
            conflicts.append(
                {
                    "code": code,
                    "reason": "same_updated_at_different_content",
                    "kept": "current",
                    "current_fp": content_fingerprint(cur),
                    "incoming_fp": content_fingerprint(inc),
                }
            )
            out[code] = cur
            stats["conflicts"] += 1

    pool["entries"] = out
    pool["conflicts"] = conflicts
    # preserve prior open decisions unless cleared by caller
    prior_decisions = list(current.get("needs_user_decision") or [])
    pool["needs_user_decision"] = prior_decisions
    if conflicts:
        for c in conflicts:
            item = {
                "topic": "merge_conflict",
                "code": c["code"],
                "detail": c,
            }
            if item not in pool["needs_user_decision"]:
                pool["needs_user_decision"].append(item)
    return pool, history, stats


def apply_merge(
    incoming: dict[str, Any],
    *,
    root: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    root = root or ROOT
    current = load_pool(root)
    pool, history, stats = merge_entries(current, incoming)
    result = {"stats": stats, "conflicts": pool.get("conflicts") or [], "pool_path": str(root / POOL_REL)}
    if dry_run:
        result["dry_run"] = True
        result["history_n"] = len(history)
        return result
    save_pool(pool, root)
    if history:
        append_history(history, root)
    result["history_n"] = len(history)
    result["entries_n"] = len(pool.get("entries") or {})
    return result
