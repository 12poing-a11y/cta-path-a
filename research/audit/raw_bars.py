# -*- coding: utf-8 -*-
"""Read-only raw daily bar loader (preserves `open`) and offline Sina delivery-month reader.

Built under ``research/audit/`` specifically because ``desk/local_bars.py:52-59``
strips the ``open`` field. Never modifies ``desk/`` or ``lab/data/`` and never
makes network calls.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

_CONTRACT_RE = re.compile(r"^([A-Z]+)(\d{4})$")


def load_core_20_codes(root: Path) -> list[str]:
    """Read the frozen 20 core lab symbol codes from continuous_manifest.json."""
    manifest_path = Path(root) / "lab" / "data" / "bars" / "continuous_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    return [str(item["code"]).upper() for item in (manifest.get("codes") or [])]


def _pos_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        x = float(val)
    except (TypeError, ValueError):
        return None
    return x if x > 0 else None


def load_raw_history_bars(
    root: Path,
    code: str,
    *,
    start: str | None = None,
    end: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Read raw continuous daily bars directly from ``.cache/history/{CODE}0.json``.

    Preserves ``open``, ``high``, ``low``, ``close``, ``volume``, ``open_interest``.
    Weekend phantom rows lacking ``open`` are filtered out and counted; any weekday
    missing ``open`` is explicitly recorded in ``audit["missing_weekday_open"]`` so
    callers fail closed instead of silently substituting ``close``.
    """
    code_u = str(code).upper()
    path = Path(root) / ".cache" / "history" / f"{code_u}0.json"
    if not path.is_file():
        return [], {
            "code": code_u,
            "ok": False,
            "reason": f"missing_file:{path.as_posix()}",
            "n_raw": 0,
            "n_valid": 0,
            "missing_weekday_open": -1,
            "missing_weekend_open": 0,
        }

    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        return [], {
            "code": code_u,
            "ok": False,
            "reason": "invalid_json_list",
            "n_raw": 0,
            "n_valid": 0,
            "missing_weekday_open": -1,
            "missing_weekend_open": 0,
        }

    by_date: dict[str, dict[str, Any]] = {}
    missing_wd: list[str] = []
    missing_we: list[str] = []

    for row in raw:
        if not isinstance(row, dict):
            continue
        day = str(row.get("date") or "")[:10]
        if len(day) != 10:
            continue
        if start and day < start:
            continue
        if end and day > end:
            continue
        c = _pos_float(row.get("close"))
        o = _pos_float(row.get("open"))
        if c is None:
            continue
        if o is None:
            try:
                wd = dt.date.fromisoformat(day).weekday()
            except ValueError:
                wd = 0
            if wd >= 5:
                missing_we.append(day)
            else:
                missing_wd.append(day)
            continue
        h = _pos_float(row.get("high")) or max(o, c)
        l = _pos_float(row.get("low")) or min(o, c)
        vol = float(row.get("volume") or 0.0)
        oi = float(row.get("open_interest") or row.get("hold") or 0.0)
        by_date[day] = {
            "date": day,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": vol,
            "open_interest": oi,
        }

    bars = [by_date[d] for d in sorted(by_date)]
    audit = {
        "code": code_u,
        "ok": len(bars) > 0 and len(missing_wd) == 0,
        "source": f".cache/history/{code_u}0.json",
        "n_raw": len(raw),
        "n_valid": len(bars),
        "start": bars[0]["date"] if bars else None,
        "end": bars[-1]["date"] if bars else None,
        "missing_weekday_open": len(missing_wd),
        "missing_weekday_dates": missing_wd[:20],
        "missing_weekend_open": len(missing_we),
    }
    return bars, audit


def load_offline_sina_carry(
    root: Path,
    codes: list[str],
) -> tuple[dict[str, dict[str, float]], dict[str, Any]]:
    """Build ``carry_gap_pct`` strictly from offline delivery-month caches under ``.cache/sina/``.

    Makes ZERO network calls. Matches ``public_curve.py:92-97`` front/next alive sorting
    so coverage gaps in local caches are measured accurately.
    """
    sina_dir = Path(root) / ".cache" / "sina"
    code_set = {str(c).upper() for c in codes}
    files_by_code: dict[str, dict[str, Path]] = {c: {} for c in code_set}
    pre_2025_files = 0

    if sina_dir.is_dir():
        for p in sorted(sina_dir.rglob("*.json")):
            m = _CONTRACT_RE.match(p.stem.upper())
            if not m:
                continue
            code_u, ym = m.group(1), m.group(2)
            if code_u not in code_set:
                continue
            yy = int(ym[:2])
            if yy < 25:
                pre_2025_files += 1
            # Latest dated snapshot wins if same contract appears in multiple date folders
            files_by_code[code_u][ym] = p

    carry_by_code: dict[str, dict[str, float]] = {}
    per_code_cov: dict[str, dict[str, Any]] = {}
    earliest_all: str | None = None
    latest_all: str | None = None

    for code_u in sorted(code_set):
        books: dict[str, dict[str, dict[str, Any]]] = {}
        for ym, p in sorted(files_by_code[code_u].items()):
            try:
                bs = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(bs, list) or len(bs) < 5:
                continue
            books[f"{code_u}{ym}"] = {
                str(b["date"])[:10]: b for b in bs if isinstance(b, dict) and b.get("date")
            }
        dates = sorted({d for bk in books.values() for d in bk})
        cmap: dict[str, float] = {}
        for d in dates:
            alive: list[tuple[int, float]] = []
            for sym, bk in books.items():
                bar = bk.get(d)
                if not bar:
                    continue
                oi = float(bar.get("open_interest") or 0.0)
                vol = float(bar.get("volume") or 0.0)
                if oi <= 0 and vol <= 0:
                    continue
                close_px = _pos_float(bar.get("close"))
                if close_px is None:
                    continue
                alive.append((int(sym[-4:]), close_px))
            alive.sort(key=lambda x: x[0])
            if len(alive) >= 2 and alive[1][1] > 0:
                cmap[d] = (alive[0][1] - alive[1][1]) / alive[1][1] * 100.0
        carry_by_code[code_u] = cmap
        c_dates = sorted(cmap.keys())
        c_start = c_dates[0] if c_dates else None
        c_end = c_dates[-1] if c_dates else None
        if c_start and (earliest_all is None or c_start < earliest_all):
            earliest_all = c_start
        if c_end and (latest_all is None or c_end > latest_all):
            latest_all = c_end
        per_code_cov[code_u] = {
            "contracts_found": len(books),
            "carry_days": len(cmap),
            "start": c_start,
            "end": c_end,
        }

    coverage = {
        "source": ".cache/sina (offline_only_no_network)",
        "pre_2025_contract_files": pre_2025_files,
        "earliest_carry_date": earliest_all,
        "latest_carry_date": latest_all,
        "per_code": per_code_cov,
    }
    return carry_by_code, coverage
