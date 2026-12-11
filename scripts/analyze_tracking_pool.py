# -*- coding: utf-8 -*-
"""Render research-only core ranked analysis for the tracking pool.

Writes:
  data/tracking_pool/analysis.json
  docs/tracking_pool/CORE_ENTRY_ANALYSIS.md

Does not write paper_book / seats / formal BT / *_latest formal artifacts.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.tracking_pool.analyze import analyze_pool, render_markdown  # noqa: E402
from research.tracking_pool.merge import load_pool, save_pool  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--max-core", type=int, default=5)
    args = p.parse_args(argv)

    pool = load_pool(args.root)
    analysis = analyze_pool(pool, root=args.root)
    # re-rank with max_n if needed
    from research.tracking_pool.analyze import rank_core_candidates, reference_codes

    analysis["core_ranked"] = rank_core_candidates(analysis, pool, max_n=args.max_core)
    analysis["reference"] = reference_codes(
        analysis, {c["code"] for c in analysis["core_ranked"]}, pool
    )
    analysis["summary"]["core_ranked_codes"] = [c["code"] for c in analysis["core_ranked"]]
    analysis["summary"]["core_list_meaning"] = "observation_label_only_not_conclusion"

    out_json = args.root / "data" / "tracking_pool" / "analysis.json"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(analysis, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")

    md = render_markdown(analysis, pool)
    out_md = args.root / "docs" / "tracking_pool" / "CORE_ENTRY_ANALYSIS.md"
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(md, encoding="utf-8")
    print(json.dumps({"analysis": str(out_json), "markdown": str(out_md), "core": analysis["summary"]["core_ranked_codes"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
