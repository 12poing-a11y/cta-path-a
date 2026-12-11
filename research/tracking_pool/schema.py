# -*- coding: utf-8 -*-
"""Schema constants for the research tracking pool (not a formal Path-A artifact)."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

SCHEMA = "cta-tracking-pool-v1"
POOL_REL = "data/tracking_pool/pool.json"
HISTORY_REL = "data/tracking_pool/history.jsonl"
IMPORTS_REL = "data/tracking_pool/imports"
TZ_SH = ZoneInfo("Asia/Shanghai")

# Hypothesis-only horizon labels from the merge workbook. Not N1 picks.
HORIZON_SHORT = "short_trend"
HORIZON_LONG_CAND = "long_trend_candidate"
HORIZON_UNCLASSIFIED = "unclassified"
HORIZON_TAGS = (HORIZON_SHORT, HORIZON_LONG_CAND, HORIZON_UNCLASSIFIED)

# Fields that participate in content equality (exclude merge metadata).
ENTRY_CONTENT_KEYS = (
    "code",
    "name",
    "sector",
    "layer",
    "tier",
    "baskets",
    "fail_reason",
    "hist_evidence",
    "metrics",
    "position",
    "horizon_tag",
    "horizon_tag_note",
    "notes",
    "source",
    "source_asof",
    "source_workbook",
)


def shanghai_now_iso() -> str:
    return datetime.now(TZ_SH).isoformat(timespec="seconds")


def parse_ts(value: Any) -> datetime | None:
    """Parse an update timestamp; date-only becomes Shanghai midnight."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            return dt.replace(tzinfo=TZ_SH)
        return dt.astimezone(TZ_SH)
    s = str(value).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        # YYYY-MM-DD
        try:
            dt = datetime.strptime(s[:10], "%Y-%m-%d")
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ_SH)
    return dt.astimezone(TZ_SH)


def ts_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ_SH)
    return dt.astimezone(TZ_SH).isoformat(timespec="seconds")


def content_fingerprint(entry: dict[str, Any]) -> str:
    payload = {k: entry.get(k) for k in ENTRY_CONTENT_KEYS}
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def empty_pool(*, updated_at: str | None = None) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "live_trading": False,
        "research_only": True,
        "note": "研究跟踪池；不下单、不写 paper_book / seats / 正式 BT。",
        "updated_at": updated_at or shanghai_now_iso(),
        "account": {},
        "entries": {},
        "baskets": [],
        "correlation": {},
        "validation_plan": {},
        "data_issues": [],
        "conflicts": [],
        "needs_user_decision": [],
        "meta": {},
    }
