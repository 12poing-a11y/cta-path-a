# -*- coding: utf-8 -*-
"""Forward Shadow Ledger specification, append-only writer, and read-only validator.

Strictly isolated under ``data/research_audit/shadow/``.
- NEVER writes ``paper_book`` or formal execution state.
- NEVER emits trading signals (``emits_signals=False``, ``live_trading=False``).
- Enforces version discipline: any parameter or rule hash change MUST use a
  new ``version_id`` and reset ``shadow_day_index`` to 1 (timer resets to 0).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SHADOW_ENTRY_SCHEMA = "cta-shadow-ledger-entry-v1"
DEFAULT_SHADOW_REL = Path("data") / "research_audit" / "shadow"

REQUIRED_ENTRY_FIELDS: tuple[str, ...] = (
    "schema",
    "strategy_id",
    "version_id",
    "params_hash",
    "rules_hash",
    "trading_date",
    "shadow_day_index",
    "fill_convention",
    "backtest_ref_expectancy",
    "realized_pnl_yuan",
    "realized_ret_pct",
    "cost_yuan",
    "account_yuan",
    "positions_summary",
    "recorded_at",
    "live_trading",
    "emits_signals",
)


class ShadowVersionConflictError(ValueError):
    """Raised when params_hash or rules_hash mutates under an existing version_id."""


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _guard_shadow_dir(ledger_dir: Path) -> Path:
    """Reject any path targeting paper_book or formal execution configs."""
    p = Path(ledger_dir)
    norm = p.as_posix().lower()
    if "paper_book" in norm or "execution_rules" in norm:
        raise ValueError(f"Shadow ledger path forbidden (cannot target paper_book/execution_rules): {p}")
    if "shadow" not in norm:
        raise ValueError(f"Shadow ledger directory must reside under an isolated shadow/ directory: {p}")
    return p


def _ledger_path(ledger_dir: Path, strategy_id: str) -> Path:
    safe_id = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in str(strategy_id).strip())
    if not safe_id:
        raise ValueError("strategy_id must be a non-empty identifier")
    return _guard_shadow_dir(ledger_dir) / f"{safe_id}_shadow_ledger.jsonl"


def make_shadow_entry(
    *,
    strategy_id: str,
    version_id: str,
    params_hash: str,
    rules_hash: str,
    trading_date: str,
    shadow_day_index: int,
    fill_convention: str,
    backtest_ref_expectancy: float,
    realized_pnl_yuan: float,
    realized_ret_pct: float,
    cost_yuan: float,
    account_yuan: float,
    positions_summary: dict[str, Any],
    notes: str | None = None,
) -> dict[str, Any]:
    """Construct a schema-compliant forward shadow ledger entry."""
    return {
        "schema": SHADOW_ENTRY_SCHEMA,
        "strategy_id": str(strategy_id).strip(),
        "version_id": str(version_id).strip(),
        "params_hash": str(params_hash).strip(),
        "rules_hash": str(rules_hash).strip(),
        "trading_date": str(trading_date).strip()[:10],
        "shadow_day_index": int(shadow_day_index),
        "fill_convention": str(fill_convention).strip(),
        "backtest_ref_expectancy": float(backtest_ref_expectancy),
        "realized_pnl_yuan": float(realized_pnl_yuan),
        "realized_ret_pct": float(realized_ret_pct),
        "cost_yuan": float(cost_yuan),
        "account_yuan": float(account_yuan),
        "positions_summary": dict(positions_summary),
        "notes": notes,
        "recorded_at": _iso_now(),
        "live_trading": False,
        "emits_signals": False,
    }


def validate_shadow_entry(entry: dict[str, Any]) -> None:
    """Validate single shadow ledger entry schema and safety invariants."""
    if not isinstance(entry, dict):
        raise ValueError("Shadow ledger entry must be a dict")
    missing = [k for k in REQUIRED_ENTRY_FIELDS if k not in entry]
    if missing:
        raise ValueError(f"Shadow ledger entry missing required fields: {missing}")
    if entry["schema"] != SHADOW_ENTRY_SCHEMA:
        raise ValueError(f"Invalid shadow schema: {entry['schema']} != {SHADOW_ENTRY_SCHEMA}")
    if entry["live_trading"] is not False:
        raise ValueError("Shadow ledger forbids live_trading=True")
    if entry["emits_signals"] is not False:
        raise ValueError("Shadow ledger forbids emits_signals=True")
    for text_key in ("strategy_id", "version_id", "params_hash", "rules_hash", "fill_convention"):
        if not str(entry.get(text_key) or "").strip():
            raise ValueError(f"Shadow ledger field {text_key} must be non-empty")
    d = str(entry["trading_date"])
    if len(d) != 10 or d[4] != "-" or d[7] != "-":
        raise ValueError(f"Invalid trading_date format (expected YYYY-MM-DD): {d}")
    if int(entry["shadow_day_index"]) < 1:
        raise ValueError("shadow_day_index must be >= 1")
    if float(entry["account_yuan"]) <= 0:
        raise ValueError("account_yuan must be > 0")


def _load_entries(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s:
            continue
        out.append(json.loads(s))
    return out


def append_shadow_entry(ledger_dir: Path, entry: dict[str, Any]) -> Path:
    """Validate and append one entry to the strategy's isolated shadow ledger.

    Enforces:
    - Target directory is isolated under ``shadow/`` (never ``paper_book``).
    - No parameter or rule hash mutation within an existing ``version_id``.
    - A new ``version_id`` MUST reset ``shadow_day_index`` to 1 (timer reset to 0).
    - Dates and ``shadow_day_index`` strictly increase within a version.
    """
    validate_shadow_entry(entry)
    path = _ledger_path(ledger_dir, entry["strategy_id"])
    existing = _load_entries(path)

    vid = entry["version_id"]
    same_ver = [e for e in existing if e.get("version_id") == vid]
    if same_ver:
        ref = same_ver[0]
        if ref.get("params_hash") != entry["params_hash"] or ref.get("rules_hash") != entry["rules_hash"]:
            raise ShadowVersionConflictError(
                f"params_hash/rules_hash changed under version_id={vid!r}; "
                "must create a new version_id and reset shadow_day_index to 1."
            )
        if ref.get("fill_convention") != entry["fill_convention"]:
            raise ShadowVersionConflictError(
                f"fill_convention changed under version_id={vid!r}; must create a new version_id."
            )
        last = same_ver[-1]
        expected_idx = int(last["shadow_day_index"]) + 1
        if int(entry["shadow_day_index"]) != expected_idx:
            raise ValueError(
                f"shadow_day_index for version_id={vid!r} must be {expected_idx}, got {entry['shadow_day_index']}"
            )
        if str(entry["trading_date"]) <= str(last["trading_date"]):
            raise ValueError(
                f"trading_date must strictly increase ({entry['trading_date']} <= {last['trading_date']})"
            )
    else:
        if int(entry["shadow_day_index"]) != 1:
            raise ValueError(
                f"New version_id={vid!r} MUST reset shadow timer: shadow_day_index must be 1, "
                f"got {entry['shadow_day_index']}"
            )

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return path


def read_and_validate_shadow_ledger(
    ledger_dir: Path,
    strategy_id: str,
    *,
    version_id: str | None = None,
    expected_fill_convention: str | None = None,
) -> dict[str, Any]:
    """Read-only validator and summary for L2 gate evaluation."""
    path = _ledger_path(ledger_dir, strategy_id)
    if not path.is_file():
        return {
            "ok": False,
            "reason": "ledger_not_found",
            "strategy_id": strategy_id,
            "version_id": version_id,
            "shadow_trading_days": 0,
            "fill_matches_backtest": False,
            "direction_matches_backtest": False,
            "deviation_pct": None,
            "errors": [],
        }

    entries = _load_entries(path)
    errors: list[str] = []
    by_ver: dict[str, list[dict[str, Any]]] = {}
    for i, e in enumerate(entries, 1):
        try:
            validate_shadow_entry(e)
        except ValueError as exc:
            errors.append(f"line {i}: {exc}")
            continue
        by_ver.setdefault(str(e["version_id"]), []).append(e)

    if not by_ver:
        return {
            "ok": False,
            "reason": "no_valid_entries",
            "strategy_id": strategy_id,
            "version_id": version_id,
            "shadow_trading_days": 0,
            "fill_matches_backtest": False,
            "direction_matches_backtest": False,
            "deviation_pct": None,
            "errors": errors,
        }

    target_vid = version_id or list(by_ver.keys())[-1]
    rows = by_ver.get(target_vid) or []
    if not rows:
        return {
            "ok": False,
            "reason": f"version_not_found:{target_vid}",
            "strategy_id": strategy_id,
            "version_id": target_vid,
            "shadow_trading_days": 0,
            "fill_matches_backtest": False,
            "direction_matches_backtest": False,
            "deviation_pct": None,
            "errors": errors,
        }

    ref_params = rows[0]["params_hash"]
    ref_rules = rows[0]["rules_hash"]
    ref_fill = rows[0]["fill_convention"]
    prev_date = ""
    for expected_idx, row in enumerate(rows, 1):
        if row["params_hash"] != ref_params or row["rules_hash"] != ref_rules:
            errors.append(f"version {target_vid}: params/rules hash drift at day {row['shadow_day_index']}")
        if int(row["shadow_day_index"]) != expected_idx:
            errors.append(f"version {target_vid}: non-contiguous day index {row['shadow_day_index']} != {expected_idx}")
        if prev_date and row["trading_date"] <= prev_date:
            errors.append(f"version {target_vid}: non-increasing date {row['trading_date']} <= {prev_date}")
        prev_date = row["trading_date"]

    fill_ok = (len(errors) == 0) and (
        expected_fill_convention is None or ref_fill == expected_fill_convention
    )

    realized_rets = [float(r["realized_ret_pct"]) for r in rows]
    ref_exps = [float(r["backtest_ref_expectancy"]) for r in rows]
    mean_realized = sum(realized_rets) / len(realized_rets)
    mean_ref = sum(ref_exps) / len(ref_exps)
    dir_match = (mean_realized > 0 and mean_ref > 0) or (mean_realized < 0 and mean_ref < 0)
    dev_pct = (
        abs(mean_realized - mean_ref) / abs(mean_ref) * 100.0
        if abs(mean_ref) > 1e-12
        else None
    )

    return {
        "ok": len(errors) == 0,
        "strategy_id": strategy_id,
        "version_id": target_vid,
        "all_versions": list(by_ver.keys()),
        "params_hash": ref_params,
        "rules_hash": ref_rules,
        "fill_convention": ref_fill,
        "shadow_trading_days": len(rows),
        "start_date": rows[0]["trading_date"],
        "end_date": rows[-1]["trading_date"],
        "mean_realized_ret_pct": round(mean_realized, 6),
        "backtest_ref_expectancy": round(mean_ref, 6),
        "direction_matches_backtest": dir_match,
        "deviation_pct": None if dev_pct is None else round(dev_pct, 3),
        "fill_matches_backtest": fill_ok,
        "errors": errors,
        "live_trading": False,
        "emits_signals": False,
    }
