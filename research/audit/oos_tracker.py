# -*- coding: utf-8 -*-
"""3b.2 OOS consumption tracker (append-only under isolated data/research_audit/).

Records every access to a registered final OOS interval. Once accessed (>= 1),
the OOS window is permanently marked `consumed=True` and `untouched_holdout=False`.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from research.audit.auditor import DEFAULT_ARTIFACT_SUBDIR

APPROVED_SUBDIR = "approved"
OOS_LOG_FILENAME = "oos_access_log.jsonl"


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _oos_key(strategy_id: str, oos_start: str, oos_end: str) -> str:
    return f"{str(strategy_id).strip()}::{str(oos_start).strip()}::{str(oos_end).strip()}"


def default_oos_log_path(*, root: Path | None = None) -> Path:
    """Default git-tracked OOS access ledger path under data/research_audit/approved/."""
    base = Path(root) if root is not None else Path(__file__).resolve().parents[2]
    return base / DEFAULT_ARTIFACT_SUBDIR / APPROVED_SUBDIR / OOS_LOG_FILENAME


def _log_path(out_dir: Path | None = None, *, root: Path | None = None) -> Path:
    if out_dir is not None:
        return Path(out_dir) / OOS_LOG_FILENAME
    return default_oos_log_path(root=root)


def record_oos_access(
    *,
    strategy_id: str,
    oos_start: str,
    oos_end: str,
    data_snapshot_id: str,
    experiment_id: str,
    accessor: str,
    purpose: str = "oos_evaluation",
    out_dir: Path | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Append one immutable OOS access record to the isolated tracker log."""
    path = _log_path(out_dir=out_dir, root=root)
    path.parent.mkdir(parents=True, exist_ok=True)
    event = {
        "schema": "cta-oos-access-v1",
        "oos_key": _oos_key(strategy_id, oos_start, oos_end),
        "strategy_id": str(strategy_id),
        "oos_start": str(oos_start),
        "oos_end": str(oos_end),
        "data_snapshot_id": str(data_snapshot_id),
        "experiment_id": str(experiment_id),
        "accessor": str(accessor),
        "purpose": str(purpose),
        "accessed_at": _iso_now(),
        "live_trading": False,
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def get_oos_status(
    *,
    strategy_id: str,
    oos_start: str,
    oos_end: str,
    out_dir: Path | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Return consumption status for a given (strategy_id, oos_start, oos_end)."""
    key = _oos_key(strategy_id, oos_start, oos_end)
    path = _log_path(out_dir=out_dir, root=root)
    events: list[dict[str, Any]] = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("oos_key") == key:
                events.append(row)

    count = len(events)
    consumed = count > 0
    return {
        "oos_key": key,
        "access_count": count,
        "consumed": consumed,
        "untouched_holdout": not consumed,
        "first_accessed_at": events[0].get("accessed_at") if events else None,
        "last_accessed_at": events[-1].get("accessed_at") if events else None,
        "events": events,
    }


def audit_oos_integrity(
    *,
    strategy_id: str,
    oos_start: str,
    oos_end: str,
    claim_untouched: bool = False,
    out_dir: Path | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Audit whether OOS holdout status is honest and unconsumed.

    - Consumed + claim_untouched=True -> FAIL (misrepresented holdout)
    - Consumed + claim_untouched=False -> CONDITIONAL (no longer untouched holdout)
    - Unconsumed -> PASS
    """
    st = get_oos_status(
        strategy_id=strategy_id,
        oos_start=oos_start,
        oos_end=oos_end,
        out_dir=out_dir,
        root=root,
    )
    if st["consumed"] and claim_untouched:
        status = "FAIL"
        summary = "OOS 已被访问/消耗，严禁继续宣称为 untouched holdout"
    elif st["consumed"]:
        status = "CONDITIONAL"
        summary = f"OOS 已被访问 {st['access_count']} 次，已标记为 consumed（不再作为未触碰样本）"
    else:
        status = "PASS"
        summary = "最终 OOS 尚未被访问，仍为未触碰样本"

    return {
        "status": status,
        "summary": summary,
        "consumed": st["consumed"],
        "untouched_holdout": st["untouched_holdout"],
        "access_count": st["access_count"],
        "first_accessed_at": st["first_accessed_at"],
        "last_accessed_at": st["last_accessed_at"],
    }
