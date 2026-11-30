# -*- coding: utf-8 -*-
"""Intraday option collection health check (plan ops · read-only · never touches Path-A formal).

Run after the 14:30 / 14:50 CST collectors (e.g. 15:10 CST). Verifies, for the given trading day:
  - each CF/SR/MA contract in the active dual-month set has a snapshot stamped ``session_state=intraday``
  - that snapshot has two-sided Bid/Ask coverage
  - near-expiry flag + F2a gate counters
Writes ``data/options/intraday_health_latest.json`` and exits non-zero on any FAIL.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.options.chain_store import (  # noqa: E402
    candidate_option_months,
    load_chain_series_by_contract,
    primary_option_month,
)
from research.options.upgrade_gate import assess_upgrade_readiness  # noqa: E402

CODES = ("CF", "SR", "MA")
OUT_REL = Path("data") / "options" / "intraday_health_latest.json"
MIN_COVERAGE = 0.5


def check_day(root: Path, day: str) -> dict:
    ref = date.fromisoformat(day)
    rows: list[dict] = []
    n_fail = 0
    for code in CODES:
        months = candidate_option_months(ref, root=root, code=code, n_months=2)
        prim = primary_option_month(ref, root=root, code=code)
        by_contract = load_chain_series_by_contract(root, code)
        for m in months:
            contract = f"{code}{m}"
            snap = next(
                (s for s in by_contract.get(contract, []) if str(s.get("asof") or "")[:10] == day),
                None,
            )
            status, note = "OK", ""
            if snap is None:
                status, note = "FAIL", "no_snapshot_for_day"
            else:
                state = str(snap.get("session_state") or "unstamped")
                cov = float(snap.get("bid_ask_coverage") or 0.0)
                n_ba = int(snap.get("n_with_bid_ask") or (snap.get("quality") or {}).get("n_with_bid_ask") or 0)
                if state != "intraday":
                    status, note = "FAIL", f"session_state={state}"
                elif n_ba <= 0 or cov < MIN_COVERAGE:
                    status, note = "WARN", f"low_bid_ask_coverage n={n_ba} cov={cov}"
            if status == "FAIL":
                n_fail += 1
            rows.append(
                {
                    "contract": contract,
                    "is_primary": m == prim,
                    "status": status,
                    "note": note,
                    "near_expiry": bool(snap.get("near_expiry")) if snap else None,
                    "n_with_bid_ask": (snap or {}).get("n_with_bid_ask"),
                    "captured_at": (snap or {}).get("captured_at"),
                }
            )
    gate = assess_upgrade_readiness(root)
    return {
        "day": day,
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "ok": n_fail == 0,
        "n_fail": n_fail,
        "contracts": rows,
        "gate_ready": gate.get("ready"),
        "gate_by_code": {
            c: {
                "n_bidask_days": v.get("n_bidask_days"),
                "best_contract": v.get("best_contract"),
                "by_contract": v.get("by_contract"),
            }
            for c, v in (gate.get("by_code") or {}).items()
        },
        "live_trading": False,
        "promote_path_a": False,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--day", default=date.today().isoformat(), help="trading day YYYY-MM-DD (default today)")
    ap.add_argument("--root", type=Path, default=ROOT)
    args = ap.parse_args()
    rep = check_day(args.root, args.day)
    out = args.root / OUT_REL
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: rep[k] for k in ("day", "ok", "n_fail", "gate_ready", "gate_by_code")}, ensure_ascii=False))
    for r in rep["contracts"]:
        print(f"  {r['contract']:8s} primary={r['is_primary']!s:5s} {r['status']:4s} {r['note']}")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
