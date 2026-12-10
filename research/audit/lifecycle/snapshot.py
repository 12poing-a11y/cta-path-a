# -*- coding: utf-8 -*-
"""LC-4 data snapshot: copy the files the engine actually reads, hash them, verify them (spec §11.5-11.6).

The source is the main checkout (read-only here). The snapshot is written once; an existing
snapshot is never overwritten. Every copied file is hashed on the source and on the copy, and
marked read-only. ``verify_snapshot`` and ``rehash_snapshot`` re-check the whole tree.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import stat
from pathlib import Path
from typing import Any

SCHEMA = "cta-lifecycle-snapshot-v1"
MANIFEST_NAME = "sha256_manifest.json"
SINA_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SINA_CONTRACT_RE = re.compile(r"^[A-Z]{1,3}\d{4}\.json$")  # single-month contract files only
HISTORY_RE = re.compile(r"^[A-Z]{1,3}0\.json$")
CONTRACTS_RE = re.compile(r"^[A-Z]{1,3}\d{4}\.json$")
GAMMA_DAILY_RE = re.compile(r"^[A-Z]{1,3}\d{4}_daily\.json$")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def plan_snapshot(main_root: Path, cutoff: str, *, universe_root: Path | None = None) -> dict[str, Any]:
    """Which files to copy: exactly the set the engine's loaders can read up to ``cutoff``.

    Data comes from ``main_root``. The ``universe.json`` config copy comes from ``universe_root``
    (the repository version the engine runs with, spec §11.6); it defaults to ``main_root``.
    """
    main_root = Path(main_root)
    cache = main_root / ".cache"
    items: list[tuple[Path, str, str]] = []  # (source, relative path in snapshot, group)
    excluded: dict[str, int] = {}

    hist_dir = cache / "history"
    for p in sorted(hist_dir.glob("*.json")):
        if HISTORY_RE.match(p.name):
            items.append((p, f".cache/history/{p.name}", "history"))
        else:
            excluded["history_non_main"] = excluded.get("history_non_main", 0) + 1

    con_dir = cache / "contracts"
    for p in sorted(con_dir.glob("*.json")):
        if CONTRACTS_RE.match(p.name):
            items.append((p, f".cache/contracts/{p.name}", "contracts"))
        else:
            excluded["contracts_non_monthly"] = excluded.get("contracts_non_monthly", 0) + 1

    gamma_dir = cache / "gamma_wall" / "raw"
    if gamma_dir.is_dir():
        for p in sorted(gamma_dir.glob("*.json")):
            if GAMMA_DAILY_RE.match(p.name):
                items.append((p, f".cache/gamma_wall/raw/{p.name}", "gamma_raw_daily"))
            else:
                excluded["gamma_raw_non_daily"] = excluded.get("gamma_raw_non_daily", 0) + 1

    sina_dir = cache / "sina"
    sina_dates_kept: list[str] = []
    sina_dates_after: list[str] = []
    for dd in sorted(x for x in sina_dir.iterdir() if x.is_dir()):
        if not SINA_DATE_RE.match(dd.name):
            continue
        if dd.name > cutoff:
            sina_dates_after.append(dd.name)
            excluded["sina_dirs_after_cutoff"] = excluded.get("sina_dirs_after_cutoff", 0) + 1
            continue
        sina_dates_kept.append(dd.name)
        for p in sorted(dd.glob("*.json")):
            if SINA_CONTRACT_RE.match(p.name):
                items.append((p, f".cache/sina/{dd.name}/{p.name}", "sina_monthly"))
            else:
                excluded["sina_continuous_or_other"] = excluded.get("sina_continuous_or_other", 0) + 1

    cfg_root = Path(universe_root or main_root)
    items.append((cfg_root / "universe.json", "universe.json", "config_copy"))
    # S2 amendment: the contract overlay reads <snapshot>/configs/calendar/delivery_rules.json.
    # S1 omitted it, so the C overlay failed silently (spec 12.3). Copied from the same config root.
    items.append((cfg_root / "configs" / "calendar" / "delivery_rules.json",
                  "configs/calendar/delivery_rules.json", "config_copy"))
    return {"items": items, "excluded": excluded, "sina_dates_kept": sina_dates_kept,
            "sina_dates_after_cutoff": sina_dates_after}


def _coverage(snap: Path, entries: list[dict[str, Any]], cutoff: str) -> dict[str, Any]:
    hist_range: dict[str, list[str]] = {}
    for e in entries:
        if e["group"] != "history":
            continue
        raw = json.loads((snap / e["path"]).read_text(encoding="utf-8"))
        bars = raw.get("bars") if isinstance(raw, dict) else raw
        dates = [str(b.get("date") or "")[:10] for b in bars or [] if b.get("date")]
        code = Path(e["path"]).name[:-6]
        hist_range[code] = [min(dates), max(dates)] if dates else [None, None]
    con_max = None
    con_min = None
    con_after = []
    for e in entries:
        if e["group"] != "contracts":
            continue
        raw = json.loads((snap / e["path"]).read_text(encoding="utf-8"))
        rows = raw if isinstance(raw, list) else (raw.get("bars") or raw.get("hist") or raw.get("data") or [])
        ds = [str(b.get("date") or b.get("datetime") or "")[:10] for b in rows if isinstance(b, dict)]
        ds = [d for d in ds if len(d) == 10]
        if not ds:
            continue
        lo, hi = min(ds), max(ds)
        con_min = lo if con_min is None or lo < con_min else con_min
        con_max = hi if con_max is None or hi > con_max else con_max
        if hi > cutoff:
            con_after.append(Path(e["path"]).name)
    return {
        "history_codes": len(hist_range),
        "history_date_range": hist_range,
        "contracts_date_min": con_min,
        "contracts_date_max": con_max,
        "contracts_files_with_bars_after_cutoff": con_after,
    }


def build_snapshot(main_root: Path, snap_dir: Path, cutoff: str, *, repo_root: Path) -> dict[str, Any]:
    """Copy, hash, and write ``sha256_manifest.json`` into ``snap_dir``. Refuses to overwrite."""
    snap_dir = Path(snap_dir)
    if snap_dir.exists() and any(snap_dir.iterdir()):
        raise FileExistsError(f"snapshot already exists and is not empty: {snap_dir}")
    snap_dir.mkdir(parents=True, exist_ok=True)
    plan = plan_snapshot(main_root, cutoff, universe_root=repo_root)
    entries: list[dict[str, Any]] = []
    for src, rel, group in plan["items"]:
        dst = snap_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        src_hash = sha256_file(src)
        dst_hash = sha256_file(dst)
        if src_hash != dst_hash:
            raise RuntimeError(f"copy hash mismatch for {rel}")
        os.chmod(dst, stat.S_IREAD)
        entries.append({"path": rel, "group": group, "size": dst.stat().st_size, "sha256": dst_hash,
                        "source": str(src)})
    entries.sort(key=lambda x: x["path"])
    by_group: dict[str, int] = {}
    for e in entries:
        by_group[e["group"]] = by_group.get(e["group"], 0) + 1
    agg = hashlib.sha256("".join(f"{e['path']}:{e['sha256']}\n" for e in entries).encode("utf-8")).hexdigest()
    manifest = {
        "schema": SCHEMA,
        "created_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_root": str(main_root),
        "cutoff": cutoff,
        "file_count": len(entries),
        "by_group": by_group,
        "total_bytes": int(sum(e["size"] for e in entries)),
        "aggregate_sha256": agg,
        "excluded": plan["excluded"],
        "sina_dates_kept": plan["sina_dates_kept"],
        "sina_dates_after_cutoff": plan["sina_dates_after_cutoff"],
        "universe_sha256": sha256_file(repo_root / "universe.json"),
        "delivery_rules_sha256": sha256_file(repo_root / "configs" / "calendar" / "delivery_rules.json"),
        "coverage": _coverage(snap_dir, entries, cutoff),
        "entries": entries,
    }
    (snap_dir / MANIFEST_NAME).write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def load_manifest(snap_dir: Path) -> dict[str, Any]:
    return json.loads((Path(snap_dir) / MANIFEST_NAME).read_text(encoding="utf-8"))


def rehash_snapshot(snap_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Re-hash every snapshot file against the manifest; report missing and extra files."""
    snap_dir = Path(snap_dir)
    mismatches: list[dict[str, str]] = []
    missing: list[str] = []
    for e in manifest["entries"]:
        p = snap_dir / e["path"]
        if not p.is_file():
            missing.append(e["path"])
            continue
        got = sha256_file(p)
        if got != e["sha256"]:
            mismatches.append({"path": e["path"], "expected": e["sha256"], "got": got})
    listed = {e["path"] for e in manifest["entries"]}
    extra: list[str] = []
    for p in snap_dir.rglob("*"):
        if p.is_file() and p.name != MANIFEST_NAME:
            rel = p.relative_to(snap_dir).as_posix()
            if rel not in listed:
                extra.append(rel)
    agg = hashlib.sha256(
        "".join(f"{e['path']}:{sha256_file(snap_dir / e['path']) if (snap_dir / e['path']).is_file() else 'MISSING'}\n"
                for e in manifest["entries"]).encode("utf-8")
    ).hexdigest()
    ok = not mismatches and not missing and not extra and agg == manifest["aggregate_sha256"]
    return {"ok": bool(ok), "files_checked": len(manifest["entries"]), "mismatches": mismatches,
            "missing": missing, "extra": extra, "aggregate_sha256_now": agg}


def verify_against_source(main_root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Re-hash the source files behind the snapshot: the source must not have changed."""
    changed: list[str] = []
    gone: list[str] = []
    for e in manifest["entries"]:
        src = Path(e["source"])
        if not src.is_file():
            gone.append(str(src))
            continue
        if sha256_file(src) != e["sha256"]:
            changed.append(str(src))
    return {"ok": not changed and not gone, "changed": changed, "gone": gone,
            "files_checked": len(manifest["entries"])}
