# -*- coding: utf-8 -*-
"""CLI: merge CTA 合并核验与跟踪池 workbook into research tracking pool.

Usage:
  python scripts/merge_tracking_pool.py --xlsx PATH [--updated-at ISO] [--dry-run]
  python scripts/merge_tracking_pool.py --json PATH

Never writes paper_book / seats / formal BT / universe.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.tracking_pool.merge import apply_merge, load_pool, save_pool  # noqa: E402
from research.tracking_pool.parse_workbook import parse_workbook  # noqa: E402
from research.tracking_pool.schema import IMPORTS_REL, shanghai_now_iso  # noqa: E402


def _write_import_snapshot(payload: dict, root: Path) -> Path:
    out_dir = root / IMPORTS_REL
    out_dir.mkdir(parents=True, exist_ok=True)
    asof = str(payload.get("source_asof") or "unknown")
    stamp = shanghai_now_iso().replace(":", "").replace("+", "p")
    path = out_dir / f"merge_verify_{asof}_{stamp}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    # also refresh a stable pointer (not named *_latest.json)
    stable = out_dir / "last_import.json"
    stable.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--xlsx", type=Path, help="Workbook path")
    src.add_argument("--json", type=Path, help="Pre-parsed payload JSON")
    p.add_argument("--updated-at", default=None, help="Override entry updated_at (ISO or YYYY-MM-DD)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--root", type=Path, default=ROOT)
    args = p.parse_args(argv)

    if args.xlsx:
        payload = parse_workbook(args.xlsx, updated_at=args.updated_at)
        if not args.dry_run:
            snap = _write_import_snapshot(payload, args.root)
            print(f"import_snapshot={snap}")
    else:
        payload = json.loads(args.json.read_text(encoding="utf-8"))
        if args.updated_at:
            for e in (payload.get("entries") or {}).values():
                e["updated_at"] = args.updated_at
            payload["updated_at"] = args.updated_at

    result = apply_merge(payload, root=args.root, dry_run=args.dry_run)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
