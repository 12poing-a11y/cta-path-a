# -*- coding: utf-8 -*-
"""Daily option chain snapshots under data/options/snapshots/ (research only)."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from research.options.parse import legs_from_czce_rows, product_from_contract
from research.options.quality import assess_chain_quality
from research.options.session import TZ_SH, classify_capture, session_rank
from research.options.specs import get_spec

SCHEMA = "cta-options-chain-v1"
SNAP_REL = Path("data") / "options" / "snapshots"
MAIN_MONTHS: tuple[int, ...] = (1, 5, 9)
ROLL_DTE_CALENDAR_DAYS = 7
LIVE_META_KEYS = (
    "live_underlying_last",
    "live_underlying_bid",
    "live_underlying_ask",
    "live_underlying_mid",
    "session_state",
    "trading_day",
    "captured_at",
    "quote_time",
    "quote_lag_s",
    "tq_notes",
    "bid_ask_coverage",
    "elapsed_s",
)


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _parse_ts(raw: Any) -> datetime | None:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=TZ_SH)


def _parse_iso_date(raw: str | date | None) -> date | None:
    if isinstance(raw, date):
        return raw
    s = str(raw or "").strip()[:10]
    if len(s) < 10:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def approx_czce_option_expiry_weekday(yymm: str) -> date:
    """CZCE regular option rule: 3rd-to-last weekday on/before 15th of month before delivery.

    Used ONLY for scheduling active/next contract months (01/05/09) when exchange
    metadata is not yet cached. Never written into snapshot ``expiry`` fields.
    """
    s = str(yymm).strip()
    if len(s) != 4 or not s.isdigit():
        raise ValueError(f"四位年月格式无效: {yymm}")
    deliv_year = 2000 + int(s[:2])
    deliv_month = int(s[2:])
    if not 1 <= deliv_month <= 12:
        raise ValueError(f"交割月份无效: {yymm}")
    if deliv_month == 1:
        exp_year, exp_month = deliv_year - 1, 12
    else:
        exp_year, exp_month = deliv_year, deliv_month - 1

    cur = date(exp_year, exp_month, 15)
    weekdays_found = 0
    while True:
        if cur.weekday() < 5:
            weekdays_found += 1
            if weekdays_found == 3:
                return cur
        cur -= timedelta(days=1)


def candidate_option_months(
    asof: str | date | None = None,
    *,
    root: Path | None = None,
    code: str = "CF",
    n_months: int = 2,
) -> list[str]:
    """Return upcoming alive CZCE main months (e.g. ['2701', '2705'] before 2026-12-11)."""
    ref = _parse_iso_date(asof) or date.today()
    code_u = str(code or "CF").upper()
    out: list[str] = []
    for y in range(ref.year, ref.year + 3):
        for m in MAIN_MONTHS:
            yymm = f"{y % 100:02d}{m:02d}"
            exp_str = (
                resolve_option_expiry(root, f"{code_u}{yymm}", ref.isoformat())
                if root is not None
                else None
            )
            exp_dt = _parse_iso_date(exp_str) or approx_czce_option_expiry_weekday(yymm)
            if exp_dt <= ref:
                continue
            out.append(yymm)
            if len(out) >= max(1, int(n_months)):
                return out
    return out


def primary_option_month(
    asof: str | date | None = None,
    *,
    root: Path | None = None,
    code: str = "CF",
    roll_dte_days: int = ROLL_DTE_CALENDAR_DAYS,
) -> str:
    """Return active primary month, rolling to next main month within ``roll_dte_days`` of expiry."""
    ref = _parse_iso_date(asof) or date.today()
    cands = candidate_option_months(ref, root=root, code=code, n_months=2)
    if not cands:
        from gamma_wall import OBSERVE_MONTH

        return OBSERVE_MONTH
    front = cands[0]
    if len(cands) < 2:
        return front
    exp_str = (
        resolve_option_expiry(root, f"{str(code).upper()}{front}", ref.isoformat())
        if root is not None
        else None
    )
    exp_dt = _parse_iso_date(exp_str) or approx_czce_option_expiry_weekday(front)
    if (exp_dt - ref).days <= int(roll_dte_days):
        return cands[1]
    return front


def snapshots_root(root: Path) -> Path:
    d = Path(root) / SNAP_REL
    d.mkdir(parents=True, exist_ok=True)
    return d


def snapshot_path(
    root: Path,
    code: str,
    asof: str,
    *,
    futures_contract: str | None = None,
) -> Path:
    code_u = str(code).upper()
    ymd = str(asof)[:10]
    if futures_contract:
        contract_u = str(futures_contract).strip().upper()
        return snapshots_root(root) / code_u / "contracts" / contract_u / f"{ymd}.json"
    return snapshots_root(root) / code_u / f"{ymd}.json"


def _snap_bidask_count(snap: dict[str, Any] | None) -> int:
    if not isinstance(snap, dict):
        return 0
    top = int(snap.get("n_with_bid_ask") or 0)
    q = int(((snap.get("quality") or {}).get("n_with_bid_ask")) or 0)
    return max(top, q)


def merge_preserve_bid_ask(
    existing: dict[str, Any],
    incoming: dict[str, Any],
) -> dict[str, Any]:
    """Merge same-contract same-date snapshots without clobbering live Bid/Ask or EOD settle.

    - If ``existing`` has Bid/Ask and ``incoming`` is settle-only (e.g. ``czce_day_gamma_cache``),
      retain per-leg ``bid``/``ask`` and live quote metadata while updating official EOD
      ``settle``/``close``/``oi``/``volume``/``exchange_iv``/``delta``.
    - If ``incoming`` has fresh Bid/Ask and ``existing`` has EOD fields where ``incoming`` is
      missing ``volume``/``exchange_iv``/``delta``, enrich ``incoming`` legs without overwriting
      fresh ``bid``/``ask``.
    """
    ex_contract = str(existing.get("futures_contract") or "").upper()
    in_contract = str(incoming.get("futures_contract") or "").upper()
    if not ex_contract or ex_contract != in_contract:
        return incoming

    ex_ba = _snap_bidask_count(existing)
    in_ba = _snap_bidask_count(incoming)
    if ex_ba == 0 and in_ba == 0:
        return incoming

    ex_by_key: dict[tuple[str, float], dict[str, Any]] = {}
    for lg in existing.get("legs") or []:
        if isinstance(lg, dict) and lg.get("side") and lg.get("strike") is not None:
            ex_by_key[(str(lg["side"]).upper(), round(float(lg["strike"]), 4))] = lg

    in_by_key: dict[tuple[str, float], dict[str, Any]] = {}
    for lg in incoming.get("legs") or []:
        if isinstance(lg, dict) and lg.get("side") and lg.get("strike") is not None:
            in_by_key[(str(lg["side"]).upper(), round(float(lg["strike"]), 4))] = lg

    all_keys = sorted(set(ex_by_key) | set(in_by_key))
    merged_legs: list[dict[str, Any]] = []
    # A later, lower-grade capture (post-close / stale) must not replace an intraday book.
    incoming_has_fresh_ba = in_ba > 0 and (
        ex_ba == 0
        or session_rank(incoming.get("session_state")) >= session_rank(existing.get("session_state"))
    )
    for key in all_keys:
        ex_lg = ex_by_key.get(key)
        in_lg = in_by_key.get(key)
        if ex_lg is None:
            only_in = dict(in_lg)  # type: ignore[arg-type]
            if not incoming_has_fresh_ba:
                only_in["bid"] = None
                only_in["ask"] = None
            merged_legs.append(only_in)
            continue
        if in_lg is None:
            merged_legs.append(dict(ex_lg))
            continue

        base = dict(in_lg)
        if not incoming_has_fresh_ba and in_ba > 0:
            base["bid"] = ex_lg.get("bid")
            base["ask"] = ex_lg.get("ask")
        if incoming_has_fresh_ba:
            # Incoming is live Tq: keep fresh bid/ask, backfill missing EOD fields from existing
            if base.get("bid") is None and ex_lg.get("bid") is not None:
                base["bid"] = ex_lg.get("bid")
            if base.get("ask") is None and ex_lg.get("ask") is not None:
                base["ask"] = ex_lg.get("ask")
            for eod_k in ("oi", "volume", "exchange_iv", "delta"):
                if base.get(eod_k) is None and ex_lg.get(eod_k) is not None:
                    base[eod_k] = ex_lg.get(eod_k)
        else:
            # Incoming is EOD settle-only: NEVER wipe existing live bid/ask!
            if ex_lg.get("bid") is not None:
                base["bid"] = ex_lg.get("bid")
            if ex_lg.get("ask") is not None:
                base["ask"] = ex_lg.get("ask")
            for k_keep in ("settle", "close", "oi", "volume", "exchange_iv", "delta"):
                if base.get(k_keep) is None and ex_lg.get(k_keep) is not None:
                    base[k_keep] = ex_lg.get(k_keep)
        merged_legs.append(base)

    asof_s = str(incoming.get("asof") or existing.get("asof") or "")[:10]
    # Prefer official EOD settle when incoming comes from czce_day*, while retaining live_underlying_last
    in_src = str(incoming.get("source") or "")
    ex_src = str(existing.get("source") or "")
    incoming_is_eod = in_ba == 0
    if incoming_is_eod and incoming.get("underlying_settle") is not None:
        u_settle = float(incoming["underlying_settle"])
        fut_date = incoming.get("futures_date") or existing.get("futures_date")
    else:
        u_raw = (
            existing.get("underlying_settle")
            if (incoming_is_eod or "czce_day" in ex_src)
            and existing.get("underlying_settle") is not None
            else incoming.get("underlying_settle")
        )
        u_settle = float(u_raw) if u_raw is not None else None
        fut_date = incoming.get("futures_date") or existing.get("futures_date")

    quality = assess_chain_quality(
        merged_legs,
        asof=asof_s,
        underlying_settle=u_settle,
        futures_date=fut_date,
    )
    out = dict(incoming)
    out["underlying_settle"] = u_settle
    out["futures_date"] = fut_date
    exp_merged = incoming.get("expiry") or existing.get("expiry")
    out["expiry"] = exp_merged
    asof_dt = _parse_iso_date(asof_s)
    exp_dt = _parse_iso_date(exp_merged)
    if asof_dt is not None and exp_dt is not None:
        dte = (exp_dt - asof_dt).days
        out["dte_days"] = dte
        out["near_expiry"] = dte <= ROLL_DTE_CALENDAR_DAYS
    out["legs"] = merged_legs
    out["quality"] = quality
    out["pricing_note"] = quality.get("pricing_note")
    out["n_with_bid_ask"] = quality.get("n_with_bid_ask")

    live_snap = incoming if incoming_has_fresh_ba else existing
    for meta_k in LIVE_META_KEYS:
        out.pop(meta_k, None)
        if live_snap.get(meta_k) is not None:
            out[meta_k] = live_snap.get(meta_k)

    if not incoming_has_fresh_ba and ex_ba > 0 and "+bidask_preserved" not in in_src:
        out["source"] = f"{in_src}+bidask_preserved"
    return out


def build_snapshot(
    *,
    code: str,
    asof: str,
    futures_contract: str,
    underlying_settle: float | None,
    option_rows: list[dict[str, Any]],
    source: str = "czce_day",
    futures_date: str | None = None,
    expiry: str | None = None,
) -> dict[str, Any]:
    code_u = str(code).upper()
    product, _ = product_from_contract(futures_contract)
    if product != code_u:
        raise ValueError(f"code {code_u} 与合约 {futures_contract} 品种不一致")
    month, legs = legs_from_czce_rows(option_rows, futures_contract=futures_contract)
    quality = assess_chain_quality(
        legs,
        asof=str(asof)[:10],
        underlying_settle=underlying_settle,
        futures_date=futures_date,
    )
    try:
        spec = get_spec(code_u, include_observe=True)
        mult = spec.multiplier
    except KeyError:
        mult = None
    asof_dt = _parse_iso_date(str(asof)[:10])
    exp_dt = _parse_iso_date(expiry)
    dte_days = (exp_dt - asof_dt).days if (asof_dt is not None and exp_dt is not None) else None
    return {
        "schema": SCHEMA,
        "code": code_u,
        "asof": str(asof)[:10],
        "underlying": month,
        "futures_contract": futures_contract.upper(),
        "underlying_settle": float(underlying_settle) if underlying_settle is not None else None,
        "futures_date": futures_date,
        "expiry": expiry,
        "dte_days": dte_days,
        "near_expiry": (dte_days <= ROLL_DTE_CALENDAR_DAYS) if dte_days is not None else False,
        "source": source,
        "multiplier": mult,
        "quality": quality,
        "legs": legs,
        "pricing_note": quality.get("pricing_note"),
        "built_at": _iso_now(),
    }


def _read_json_dict(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return obj if isinstance(obj, dict) else None


def write_snapshot(
    root: Path,
    snap: dict[str, Any],
    *,
    allow_reject: bool = True,
    preserve_bid_ask: bool = True,
    write_primary: bool = True,
) -> Path:
    """Persist snapshot to contract-scoped store and (when eligible) legacy primary path.

    Never overwrites an existing live Bid/Ask snapshot with a settle-only rebuild.
    """
    q = (snap.get("quality") or {}).get("status")
    if q == "REJECT" and not allow_reject:
        raise RuntimeError(
            "chain quality REJECT; not written: "
            + ";".join((snap.get("quality") or {}).get("reasons") or [])
        )

    code_u = str(snap["code"]).upper()
    asof_s = str(snap["asof"])[:10]
    contract_u = str(snap.get("futures_contract") or "").strip().upper()

    to_write_contract = snap
    c_path: Path | None = None
    if contract_u:
        c_path = snapshot_path(root, code_u, asof_s, futures_contract=contract_u)
        if preserve_bid_ask:
            ex_c = _read_json_dict(c_path)
            if ex_c is not None:
                to_write_contract = merge_preserve_bid_ask(ex_c, snap)
        c_path.parent.mkdir(parents=True, exist_ok=True)
        c_path.write_text(
            json.dumps(to_write_contract, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

    p_path = snapshot_path(root, code_u, asof_s)
    if write_primary:
        ex_p = _read_json_dict(p_path)
        to_write_primary: dict[str, Any] | None = to_write_contract
        if ex_p is not None and preserve_bid_ask:
            ex_p_contract = str(ex_p.get("futures_contract") or "").upper()
            if ex_p_contract == contract_u:
                to_write_primary = merge_preserve_bid_ask(ex_p, to_write_contract)
            else:
                # Different contract at legacy top-level path:
                # Never let a settle-only snapshot clobber an existing Bid/Ask primary snapshot.
                ex_ba = _snap_bidask_count(ex_p)
                in_ba = _snap_bidask_count(to_write_contract)
                if ex_ba > 0 and in_ba == 0:
                    to_write_primary = None
                else:
                    prim_month = primary_option_month(asof_s, root=root, code=code_u)
                    prim_contract = f"{code_u}{prim_month}"
                    if ex_p_contract == prim_contract and contract_u != prim_contract:
                        to_write_primary = None
        if to_write_primary is not None:
            p_path.parent.mkdir(parents=True, exist_ok=True)
            p_path.write_text(
                json.dumps(to_write_primary, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
            return p_path

    return c_path if c_path is not None else p_path


def resolve_option_expiry_meta(
    root: Path, futures_contract: str, asof: str
) -> dict[str, Any] | None:
    """Resolve option expiry and its source. Never guesses a date.

    Order: Gamma Wall snapshots, then contract-scoped option snapshots that
    already captured exchange ``expiry``, then the official CZCE expiry table
    (``data/options/expiry/{code}.json``, field ExpiryDt). Returns None when
    none of these sources have a date (fail-closed).
    """
    contract = str(futures_contract or "").upper()
    if not contract:
        return None
    asof_s = str(asof)[:10]

    gdir = Path(root) / "data" / "gamma_wall" / contract
    if gdir.is_dir():
        exact = gdir / f"{asof_s}.json"
        others = sorted((p for p in gdir.glob("*.json") if p != exact), reverse=True)
        for path in ([exact] if exact.is_file() else []) + others:
            g = _read_json_dict(path)
            exp = str((g or {}).get("expiry") or "")[:10] if g else ""
            if len(exp) == 10:
                return {"expiry": exp, "source": "gamma_wall_snapshot"}

    try:
        product, _ = product_from_contract(contract)
    except ValueError:
        product = None
    if product:
        cdir = Path(root) / SNAP_REL / product / "contracts" / contract
        if cdir.is_dir():
            exact_c = cdir / f"{asof_s}.json"
            others_c = sorted((p for p in cdir.glob("*.json") if p != exact_c), reverse=True)
            for path in ([exact_c] if exact_c.is_file() else []) + others_c:
                s = _read_json_dict(path)
                exp = str((s or {}).get("expiry") or "")[:10] if s else ""
                if len(exp) == 10:
                    return {"expiry": exp, "source": "option_snapshot"}

    from research.options.official_expiry import official_expiry_for_contract

    rec = official_expiry_for_contract(root, contract)
    if rec and rec.get("expiry"):
        return {
            "expiry": rec["expiry"],
            "source": rec.get("expiry_source") or "czce_official",
            "source_url": rec.get("source_url"),
            "source_asof": rec.get("source_asof"),
        }
    return None


def resolve_option_expiry(root: Path, futures_contract: str, asof: str) -> str | None:
    """Option last-trading / expiry day. Returns YYYY-MM-DD or None (never guesses)."""
    meta = resolve_option_expiry_meta(root, futures_contract, asof)
    return str(meta["expiry"]) if meta and meta.get("expiry") else None


def load_snapshot(
    root: Path,
    code: str,
    asof: str,
    *,
    futures_contract: str | None = None,
) -> dict[str, Any] | None:
    path = snapshot_path(root, code, asof, futures_contract=futures_contract)
    data = _read_json_dict(path)
    if data is None:
        return None
    # Older gamma-cache snapshots were written without ``expiry``; the IV surface
    # then fails closed (bad_or_expired_tenor). Backfill in memory only — never
    # rewrite committed snapshot files. Official CZCE table is a valid source;
    # still no calendar-rule guess.
    if not data.get("expiry"):
        meta = resolve_option_expiry_meta(
            root, str(data.get("futures_contract") or futures_contract or ""),
            str(data.get("asof") or asof),
        )
        if meta and meta.get("expiry"):
            data["expiry"] = meta["expiry"]
            data["expiry_source"] = meta.get("source") or "resolved"
            if meta.get("source_url"):
                data["expiry_source_url"] = meta["source_url"]
            if meta.get("source_asof"):
                data["expiry_source_asof"] = meta["source_asof"]
    return data


def list_snapshot_dates(
    root: Path,
    code: str,
    *,
    futures_contract: str | None = None,
) -> list[str]:
    if futures_contract:
        d = snapshots_root(root) / str(code).upper() / "contracts" / str(futures_contract).upper()
    else:
        d = snapshots_root(root) / str(code).upper()
    if not d.is_dir():
        return []
    return [p.stem for p in sorted(d.glob("*.json"))]


def load_chain_series(
    root: Path,
    code: str,
    *,
    futures_contract: str | None = None,
) -> list[dict[str, Any]]:
    rows = []
    for asof in list_snapshot_dates(root, code, futures_contract=futures_contract):
        snap = load_snapshot(root, code, asof, futures_contract=futures_contract)
        if snap:
            rows.append(snap)
    return rows


def load_chain_series_by_contract(root: Path, code: str) -> dict[str, list[dict[str, Any]]]:
    """Load homogeneous per-contract snapshot series (unions legacy top-level + contracts/*)."""
    code_u = str(code).upper()
    bucket: dict[str, dict[str, dict[str, Any]]] = {}

    for snap in load_chain_series(root, code_u):
        contract = str(snap.get("futures_contract") or "UNKNOWN").upper()
        asof = str(snap.get("asof") or "")[:10]
        if asof:
            bucket.setdefault(contract, {})[asof] = snap

    contracts_root = snapshots_root(root) / code_u / "contracts"
    if contracts_root.is_dir():
        for cdir in sorted(contracts_root.iterdir()):
            if not cdir.is_dir():
                continue
            contract = cdir.name.upper()
            for asof in list_snapshot_dates(root, code_u, futures_contract=contract):
                snap_c = load_snapshot(root, code_u, asof, futures_contract=contract)
                if not snap_c:
                    continue
                prev = bucket.setdefault(contract, {}).get(asof)
                if prev is None:
                    bucket[contract][asof] = snap_c
                else:
                    bucket[contract][asof] = merge_preserve_bid_ask(prev, snap_c)

    return {
        contract: [ by_date[d] for d in sorted(by_date) ]
        for contract, by_date in sorted(bucket.items())
    }


def list_raw_cache_dates(root: Path, code: str) -> list[str]:
    raw = Path(root) / ".cache" / "gamma_wall" / "raw"
    if not raw.is_dir():
        return []
    out = []
    for p in sorted(raw.glob(f"{str(code).upper()}_????-??-??.json")):
        out.append(p.stem.split("_", 1)[-1])
    return out


def collect_code_from_cache(
    root: Path,
    code: str,
    *,
    month: str | None = None,
    asof_list: list[str] | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Build+write snapshots from gamma raw cache without clobbering existing Bid/Ask."""
    from gamma_wall import OBSERVE_MONTH

    code_u = str(code).upper()
    dates = asof_list if asof_list is not None else list_raw_cache_dates(root, code_u)
    if limit is not None:
        dates = dates[-int(limit) :]
    results: list[dict[str, Any]] = []
    for asof in dates:
        months_for_day = (
            [month]
            if month
            else candidate_option_months(asof, root=root, code=code_u, n_months=2)
            or [OBSERVE_MONTH]
        )
        prim_m = month or primary_option_month(asof, root=root, code=code_u)
        for m in months_for_day:
            contract = f"{code_u}{m}"
            is_primary = m == prim_m
            try:
                snap = build_from_gamma_raw_cache(
                    root, code=code_u, asof=asof, futures_contract=contract
                )
                # Skip empty or missing-underlying secondary months quietly if no futures cache yet
                if not is_primary and (
                    not snap.get("legs") or snap.get("underlying_settle") is None
                ):
                    continue
                path = write_snapshot(
                    root,
                    snap,
                    allow_reject=True,
                    preserve_bid_ask=True,
                    write_primary=is_primary,
                )
                results.append(
                    {
                        "code": code_u,
                        "futures_contract": contract,
                        "asof": asof,
                        "path": str(path),
                        "quality": (snap.get("quality") or {}).get("status"),
                        "n_legs": len(snap.get("legs") or []),
                        "n_with_bid_ask": _snap_bidask_count(_read_json_dict(path)),
                    }
                )
            except Exception as exc:
                if is_primary:
                    results.append({"code": code_u, "futures_contract": contract, "asof": asof, "error": str(exc)})
    return results


def build_from_tq_live(
    root: Path,
    *,
    code: str,
    futures_contract: str | None = None,
    max_options: int = 80,
    compute_iv: bool = False,
    overall_deadline_s: float = 60.0,
) -> dict[str, Any]:
    """Live Tq chain → research snapshot (includes Bid/Ask when quote has them).

    Default is **fast Bid/Ask** (no per-leg IV) so daily accumulate cannot hang.
    Soft path: if no credentials / empty chain, raises RuntimeError for caller to soft-fail.
    Does not promote strategy_state; historical BT remains settle_discount/WARN.
    """
    from tqsdk_client import fetch_option_chain_snapshot

    code_u = str(code).upper()
    if futures_contract:
        contract = futures_contract.upper()
    else:
        m = primary_option_month(date.today(), root=Path(root), code=code_u)
        contract = f"{code_u}{m}"
    raw = fetch_option_chain_snapshot(
        contract,
        root=Path(root),
        max_options=max_options,
        compute_iv=compute_iv,
        overall_deadline_s=overall_deadline_s,
    )
    rows = raw.get("rows") or []
    if not rows:
        notes = raw.get("notes") or []
        raise RuntimeError(f"tq live empty for {contract}: {';'.join(map(str, notes))}")

    captured = _parse_ts(raw.get("captured_at")) or datetime.now(tz=TZ_SH)
    session = classify_capture(captured, _parse_ts(raw.get("underlying_quote_time")))
    asof = session.get("trading_day") or str(raw.get("asof") or "")[:10]
    if len(asof) < 10:
        asof = captured.date().isoformat()
    settle = raw.get("underlying_last")
    expiry = None
    for r in rows:
        if r.get("到期日"):
            expiry = str(r["到期日"])[:10]
            break

    snap = build_snapshot(
        code=code_u,
        asof=asof,
        futures_contract=contract,
        underlying_settle=float(settle) if settle is not None else None,
        option_rows=rows,
        source="tq_live_fast" if not compute_iv else "tq_live",
        futures_date=asof,
        expiry=expiry,
    )
    snap.update(session)
    if settle is not None and raw.get("underlying_last_is_live", True):
        snap["live_underlying_last"] = float(settle)
    u_bid, u_ask = raw.get("underlying_bid"), raw.get("underlying_ask")
    if u_bid is not None and u_ask is not None and 0 < float(u_bid) <= float(u_ask):
        snap["live_underlying_bid"] = float(u_bid)
        snap["live_underlying_ask"] = float(u_ask)
        snap["live_underlying_mid"] = 0.5 * (float(u_bid) + float(u_ask))
    snap["tq_notes"] = raw.get("notes") or []
    snap["bid_ask_coverage"] = raw.get("bid_ask_coverage")
    snap["n_with_bid_ask"] = raw.get("n_with_bid_ask")
    snap["elapsed_s"] = raw.get("elapsed_s")
    return snap


def accumulate_live_bidask(
    root: Path,
    *,
    codes: list[str] | None = None,
    month: str | None = None,
    months: list[str] | None = None,
    dual_month: bool = False,
    max_options: int = 80,
    overall_deadline_s: float = 45.0,
    min_session: str = "night_session",
) -> dict[str, Any]:
    """Soft daily accumulate: live Bid/Ask snapshots per code (set ``dual_month=True`` for front+next).

    Books captured below ``min_session`` (post-close, weekends, stale feed) are not written,
    so late cron runs cannot overwrite or masquerade as intraday samples.
    """
    codes_u = [c.upper() for c in (codes or ["CF", "SR", "MA"])]
    results: list[dict[str, Any]] = []
    today = date.today()
    for code in codes_u:
        if months:
            target_months = [str(x).strip() for x in months if str(x).strip()]
        elif month:
            target_months = [str(month).strip()]
        else:
            target_months = candidate_option_months(
                today, root=Path(root), code=code, n_months=2 if dual_month else 1
            )
        prim_m = month or primary_option_month(today, root=Path(root), code=code)
        for m in target_months:
            contract = f"{code}{m}"
            is_primary = (m == prim_m) or (len(target_months) == 1)
            try:
                snap = build_from_tq_live(
                    root,
                    code=code,
                    futures_contract=contract,
                    max_options=max_options,
                    compute_iv=False,
                    overall_deadline_s=overall_deadline_s,
                )
                state = str(snap.get("session_state") or "")
                if session_rank(state) < session_rank(min_session):
                    results.append(
                        {
                            "code": code,
                            "futures_contract": contract,
                            "asof": snap.get("asof"),
                            "ok": False,
                            "skipped": True,
                            "error": f"skipped_session:{state}",
                            "captured_at": snap.get("captured_at"),
                        }
                    )
                    continue
                path = write_snapshot(
                    root,
                    snap,
                    allow_reject=True,
                    preserve_bid_ask=True,
                    write_primary=is_primary,
                )
                results.append(
                    {
                        "code": code,
                        "futures_contract": contract,
                        "asof": snap.get("asof"),
                        "path": str(path),
                        "quality": (snap.get("quality") or {}).get("status"),
                        "n_legs": len(snap.get("legs") or []),
                        "n_with_bid_ask": snap.get("n_with_bid_ask"),
                        "elapsed_s": snap.get("elapsed_s"),
                        "is_primary": is_primary,
                        "session_state": state,
                        "ok": True,
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "code": code,
                        "futures_contract": contract,
                        "is_primary": is_primary,
                        "ok": False,
                        "error": str(exc),
                    }
                )
    return {
        "n_ok": sum(1 for r in results if r.get("ok")),
        "n_fail": sum(1 for r in results if not r.get("ok") and not r.get("skipped")),
        "n_skipped": sum(1 for r in results if r.get("skipped")),
        "results": results,
    }


def _load_exact_futures_settle_offline_first(
    contract: str,
    asof_s: str,
    *,
    root: Path,
) -> tuple[float | None, str | None]:
    """Read exact-contract futures settle from gamma cache or .cache/contracts without network."""
    from gamma_wall import _load_exact_contract_daily, _num, _row_on_date

    fut_rows = _load_exact_contract_daily(contract, root=root, refresh=False, need_date=asof_s)
    frow = _row_on_date(fut_rows, asof_s)
    if frow:
        return _num(frow.get("settle")) or _num(frow.get("close")), str(frow.get("date") or "")[:10]

    # Also check Path-A exact contract cache (.cache/contracts/<CONTRACT>.json)
    c_cache = root / ".cache" / "contracts" / f"{contract.upper()}.json"
    if c_cache.is_file():
        try:
            raw_c = json.loads(c_cache.read_text(encoding="utf-8"))
            bars = raw_c.get("bars") if isinstance(raw_c, dict) else raw_c
            if isinstance(bars, list):
                for b in bars:
                    if isinstance(b, dict) and str(b.get("date") or "")[:10] == asof_s:
                        return _num(b.get("settle")) or _num(b.get("close")), asof_s
        except (OSError, json.JSONDecodeError):
            pass
    return None, None


def build_from_gamma_raw_cache(
    root: Path,
    *,
    code: str,
    asof: str,
    futures_contract: str | None = None,
    expiry: str | None = None,
) -> dict[str, Any]:
    """Build from gamma_wall raw cache when present (offline-friendly)."""
    from gamma_wall import MULTIPLIERS, OBSERVE_MONTH, _num

    code_u = str(code).upper()
    asof_s = str(asof)[:10]
    contract = (futures_contract or f"{code_u}{OBSERVE_MONTH}").upper()
    raw_op = Path(root) / ".cache" / "gamma_wall" / "raw" / f"{code_u}_{asof_s}.json"
    if not raw_op.is_file():
        raise FileNotFoundError(f"missing gamma raw option cache: {raw_op}")
    option_rows = json.loads(raw_op.read_text(encoding="utf-8"))
    if not isinstance(option_rows, list):
        raise RuntimeError("option raw cache is not a list")

    settle, futures_date = _load_exact_futures_settle_offline_first(
        contract, asof_s, root=Path(root)
    )
    # Fallback: read settle from existing gamma snapshot
    if settle is None:
        gpath = Path(root) / "data" / "gamma_wall" / contract / f"{asof_s}.json"
        if gpath.is_file():
            try:
                g = json.loads(gpath.read_text(encoding="utf-8"))
                settle = _num(g.get("futures_price"))
                expiry = expiry or g.get("expiry")
            except (OSError, json.JSONDecodeError):
                pass

    expiry_meta = None
    if not expiry:
        expiry_meta = resolve_option_expiry_meta(root, contract, asof_s)
        if expiry_meta:
            expiry = expiry_meta.get("expiry")

    snap = build_snapshot(
        code=code_u,
        asof=asof_s,
        futures_contract=contract,
        underlying_settle=float(settle) if settle is not None else None,
        option_rows=option_rows,
        source="czce_day_gamma_cache",
        futures_date=futures_date,
        expiry=expiry,
    )
    if expiry_meta and snap.get("expiry"):
        snap["expiry_source"] = expiry_meta.get("source")
        if expiry_meta.get("source_url"):
            snap["expiry_source_url"] = expiry_meta["source_url"]
        if expiry_meta.get("source_asof"):
            snap["expiry_source_asof"] = expiry_meta["source_asof"]
    if snap.get("multiplier") is None and code_u in MULTIPLIERS:
        snap["multiplier"] = float(MULTIPLIERS[code_u])
    return snap
