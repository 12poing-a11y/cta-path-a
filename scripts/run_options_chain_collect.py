# -*- coding: utf-8 -*-
"""Collect CF/SR/MA option chain snapshots into data/options/snapshots/.

Prefers gamma_wall raw cache (offline). Soft-fails per code/date; never touches Path-A formal.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gamma_wall import OBSERVE_MONTH  # noqa: E402
from research.options.chain_store import (  # noqa: E402
    accumulate_live_bidask,
    build_from_gamma_raw_cache,
    build_from_tq_live,
    build_snapshot,
    collect_code_from_cache,
    list_raw_cache_dates,
    write_snapshot,
)


def collect_one(
    root: Path,
    code: str,
    asof: str,
    contract: str,
    *,
    write_primary: bool = True,
) -> dict:
    try:
        snap = build_from_gamma_raw_cache(root, code=code, asof=asof, futures_contract=contract)
    except FileNotFoundError:
        from gamma_wall import _fetch_czce_day, _load_exact_contract_daily, _num, _row_on_date

        frame = _fetch_czce_day(code, asof)
        option_rows = frame.to_dict("records")
        fut_rows = _load_exact_contract_daily(contract, root=root, refresh=True, need_date=asof)
        frow = _row_on_date(fut_rows, asof)
        settle = _num(frow.get("settle")) or _num(frow.get("close")) if frow else None
        fut_date = str(frow.get("date") or "")[:10] if frow else None
        from research.options.chain_store import resolve_option_expiry_meta

        meta = resolve_option_expiry_meta(root, contract, asof)
        snap = build_snapshot(
            code=code,
            asof=asof,
            futures_contract=contract,
            underlying_settle=float(settle) if settle is not None else None,
            option_rows=option_rows,
            source="czce_day_live",
            futures_date=fut_date,
            expiry=(meta or {}).get("expiry"),
        )
        if meta and snap.get("expiry"):
            snap["expiry_source"] = meta.get("source")
            if meta.get("source_url"):
                snap["expiry_source_url"] = meta["source_url"]
            if meta.get("source_asof"):
                snap["expiry_source_asof"] = meta["source_asof"]
    path = write_snapshot(
        root,
        snap,
        allow_reject=True,
        preserve_bid_ask=True,
        write_primary=write_primary,
    )
    return {
        "code": code,
        "asof": asof,
        "path": str(path),
        "quality": (snap.get("quality") or {}).get("status"),
        "n_legs": len(snap.get("legs") or []),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--codes", default="CF,SR,MA")
    ap.add_argument(
        "--month",
        default="",
        help="explicit 4-digit futures month e.g. 2701; default=dynamic active/dual main months",
    )
    ap.add_argument(
        "--dual-month",
        action="store_true",
        default=True,
        help="collect front + next main option months (e.g. 2701 and 2705) when --month is unset",
    )
    ap.add_argument(
        "--single-month",
        action="store_true",
        help="collect only primary active month instead of front+next",
    )
    ap.add_argument("--asof", default="", help="single date YYYY-MM-DD; default=all raw cache dates")
    ap.add_argument(
        "--tq-live",
        action="store_true",
        help="fetch live Tq Bid/Ask (fast path, no IV) into today's snapshot",
    )
    ap.add_argument(
        "--tq-live-only",
        action="store_true",
        help="skip gamma cache; only accumulate live Bid/Ask",
    )
    ap.add_argument("--deadline", type=float, default=45.0, help="per-code wall seconds for Tq")
    ap.add_argument(
        "--min-session",
        default="night_session",
        choices=("intraday", "night_session", "post_close", "any"),
        help="minimum session grade required to write live Bid/Ask snapshot (default: night_session)",
    )
    ap.add_argument(
        "--write-gate",
        action="store_true",
        help="also refresh data/options/upgrade_gate_latest.json after collection",
    )
    ap.add_argument("--root", type=Path, default=ROOT)
    args = ap.parse_args()
    codes = [c.strip().upper() for c in str(args.codes).split(",") if c.strip()]
    explicit_month = str(args.month or "").strip() or None
    use_dual = bool(args.dual_month and not args.single_month and explicit_month is None)
    results = []
    try:
        from research.options.official_expiry import fetch_official_expiry

        refresh_asof = str(args.asof or "")[:10] or None
        if not refresh_asof:
            from datetime import date as _date

            refresh_asof = _date.today().isoformat()
        if args.tq_live_only:
            # 盘中/夜盘 Tq 实时 Bid/Ask 模式：郑商所当日参考数据盘后才发布，盘中请求必 404。
            # 到期表由 daily_update.py 盘后刷新，这里沿用已落盘表，不重复请求。
            off = {"ok": True, "status": "skipped_tq_live_only", "source_asof": None, "n_contracts": None, "error": None}
        else:
            off = fetch_official_expiry(args.root, refresh_asof, products=codes)
        flag = off.get("status") or ("ok" if off.get("ok") else "待核")
        print(
            f"[options-expiry] official {flag} asof={off.get('source_asof')} "
            f"n={off.get('n_contracts')} err={off.get('error')}"
        )
        if not off.get("ok"):
            print("[options-expiry] 待核：官方到期日未刷新，不猜日期；沿用已落盘表（若有）")
    except Exception as exp_exc:  # noqa: BLE001
        print(f"[options-expiry] 待核 soft-fail: {exp_exc}")
    if not args.tq_live_only:
        from research.options.chain_store import candidate_option_months, primary_option_month

        for code in codes:
            if args.asof:
                months_for_asof = (
                    [explicit_month]
                    if explicit_month
                    else candidate_option_months(
                        args.asof, root=args.root, code=code, n_months=2 if use_dual else 1
                    )
                    or [OBSERVE_MONTH]
                )
                prim_m = explicit_month or primary_option_month(args.asof, root=args.root, code=code)
                for m in months_for_asof:
                    contract = f"{code}{m}"
                    try:
                        results.append(
                            collect_one(
                                args.root,
                                code,
                                args.asof,
                                contract,
                                write_primary=(m == prim_m or len(months_for_asof) == 1),
                            )
                        )
                        r = results[-1]
                        print(
                            f"[options-chain] {contract} {args.asof} "
                            f"q={r['quality']} legs={r['n_legs']}"
                        )
                    except Exception as exc:
                        print(f"[options-chain] {contract} {args.asof} soft-fail: {exc}")
            else:
                for r in collect_code_from_cache(args.root, code, month=explicit_month):
                    results.append(r)
                    tag = r.get("futures_contract") or code
                    if r.get("error"):
                        print(f"[options-chain] {tag} {r.get('asof')} soft-fail: {r['error']}")
                    else:
                        print(f"[options-chain] {tag} {r['asof']} q={r['quality']} legs={r['n_legs']}")
                if not list_raw_cache_dates(args.root, code):
                    print(f"[options-chain] {code}: no dates")
    if args.tq_live or args.tq_live_only:
        acc = accumulate_live_bidask(
            args.root,
            codes=codes,
            month=explicit_month,
            dual_month=use_dual,
            overall_deadline_s=float(args.deadline),
            min_session=str(args.min_session),
        )
        for r in acc.get("results") or []:
            results.append(r)
            tag = r.get("futures_contract") or r.get("code")
            if r.get("ok"):
                print(
                    f"[options-chain] {tag} LIVE q={r.get('quality')} "
                    f"session={r.get('session_state')} "
                    f"legs={r.get('n_legs')} bid_ask={r.get('n_with_bid_ask')} "
                    f"t={r.get('elapsed_s')}s"
                )
            elif r.get("skipped"):
                print(f"[options-chain] {tag} tq-live skipped: {r.get('error')}")
            else:
                print(f"[options-chain] {tag} tq-live soft-fail: {r.get('error')}")
        print(
            f"[options-chain] live accumulate ok={acc.get('n_ok')} "
            f"skipped={acc.get('n_skipped', 0)} fail={acc.get('n_fail')}"
        )
    if args.write_gate:
        from research.options.upgrade_gate import write_gate

        gate = write_gate(args.root)
        print(f"[options-upgrade] {gate.get('reminder')}")
    summary = {"n": len([r for r in results if not r.get("error")]), "results": results}
    out = args.root / "data" / "options" / "snapshots" / "collect_latest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[options-chain] wrote {out} n={summary['n']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
