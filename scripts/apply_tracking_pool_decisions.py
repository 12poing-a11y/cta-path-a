# -*- coding: utf-8 -*-
"""Apply 磊 decisions onto tracking pool + refresh analysis + optional ledger row."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.tracking_pool.analyze import (  # noqa: E402
    analyze_pool,
    rank_core_candidates,
    reference_codes,
    render_markdown,
)
from research.tracking_pool.decisions import apply_user_decisions, record_c_shadow_trial  # noqa: E402
from research.tracking_pool.merge import load_pool, save_pool  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--skip-ledger", action="store_true")
    args = p.parse_args(argv)

    pool = apply_user_decisions(load_pool(args.root), root=args.root)
    save_pool(pool, args.root)

    analysis = analyze_pool(pool, root=args.root)
    analysis["core_ranked"] = rank_core_candidates(analysis, pool)
    analysis["reference"] = reference_codes(
        analysis, {c["code"] for c in analysis["core_ranked"]}, pool
    )
    analysis["summary"]["core_ranked_codes"] = [c["code"] for c in analysis["core_ranked"]]

    out_json = args.root / "data" / "tracking_pool" / "analysis.json"
    out_json.write_text(
        json.dumps(analysis, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    out_md = args.root / "docs" / "tracking_pool" / "CORE_ENTRY_ANALYSIS.md"
    out_md.write_text(render_markdown(analysis, pool), encoding="utf-8")

    ledger_row = None
    if not args.skip_ledger:
        ledger_row = record_c_shadow_trial(root=args.root)

    print(
        json.dumps(
            {
                "core": analysis["summary"]["core_ranked_codes"],
                "C_data_status": (pool.get("entries") or {}).get("C", {}).get("data_status"),
                "Y_name": (pool.get("entries") or {}).get("Y", {}).get("name"),
                "account_label": (pool.get("account") or {}).get("reference_lot_budget_label"),
                "ledger": (ledger_row or {}).get("name"),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
