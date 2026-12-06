# -*- coding: utf-8 -*-
"""Official CZCE option expiry table (郑商所参考数据，不猜日期)."""
from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

SCHEMA = "cta-option-expiry-official-v1"
EXPIRY_REL = Path("data") / "options" / "expiry"
OFFICIAL_FIELD = "ExpiryDt"
PRODUCT_TYPE_REGULAR = "常规期权"
URL_TMPL = (
    "https://www.czce.com.cn/cn/DFSStaticFiles/Option/{year}/{ymd}/"
    "OptionDataReferenceData.xml"
)
DEFAULT_CODES = ("CF", "SR", "MA")


def official_expiry_path(root: Path, code: str) -> Path:
    return Path(root) / EXPIRY_REL / f"{str(code).upper()}.json"


def official_url_for_asof(asof: str) -> str:
    ymd = str(asof).replace("-", "")[:8]
    if len(ymd) != 8 or not ymd.isdigit():
        raise ValueError(f"asof 须为 YYYY-MM-DD 或 YYYYMMDD: {asof}")
    return URL_TMPL.format(year=ymd[:4], ymd=ymd)


def _read_json_dict(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return obj if isinstance(obj, dict) else None


def load_official_expiry_table(root: Path, code: str) -> dict[str, Any] | None:
    return _read_json_dict(official_expiry_path(root, code))


def official_expiry_for_contract(
    root: Path, futures_contract: str
) -> dict[str, Any] | None:
    """Return official expiry record for a futures/option month, or None.

    Never guesses a date. Missing/ambiguous table entries return None (fail-closed).
    """
    contract = str(futures_contract or "").upper()
    if len(contract) < 6:
        return None
    # CF2705 → product CF; also accept already-split codes
    i = 0
    while i < len(contract) and contract[i].isalpha():
        i += 1
    if i == 0 or len(contract[i:]) != 4 or not contract[i:].isdigit():
        return None
    code = contract[:i]
    table = load_official_expiry_table(root, code)
    if not table:
        return None
    rec = (table.get("contracts") or {}).get(contract)
    if not isinstance(rec, dict):
        return None
    exp = str(rec.get("expiry") or "")[:10]
    if len(exp) != 10:
        return None
    out = dict(rec)
    out["expiry"] = exp
    out.setdefault("expiry_source", table.get("expiry_source") or "czce_official")
    out.setdefault("source_url", table.get("source_url"))
    out.setdefault("source_asof", table.get("source_asof"))
    return out


def _contract_code(prd: str, year: str, month: str) -> str | None:
    if not prd or not year.isdigit() or not month.isdigit():
        return None
    return f"{prd}{int(year) % 100:02d}{int(month):02d}"


def parse_reference_xml(
    source: Path | bytes | str,
    *,
    products: tuple[str, ...] | list[str] | None = None,
    product_type: str = PRODUCT_TYPE_REGULAR,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Parse CZCE OptionDataReferenceData.xml into per-contract official records.

    Returns (contracts, pending). Pending items are ambiguous/missing ExpiryDt (待核).
    """
    if isinstance(source, Path):
        raw = source.read_bytes()
    elif isinstance(source, bytes):
        raw = source
    else:
        raw = Path(source).read_bytes()

    want = {str(c).upper() for c in products} if products else None
    from io import BytesIO

    pending: list[dict[str, Any]] = []
    acc: dict[str, dict[str, Any]] = {}
    for _event, elem in ET.iterparse(BytesIO(raw), events=("end",)):
        if elem.tag != "Contract":
            continue
        prdtp = (elem.findtext("PrdTp") or "").strip()
        if product_type and prdtp != product_type:
            elem.clear()
            continue
        prd = (elem.findtext("PrdCd") or "").strip()
        if want is not None and prd not in want:
            elem.clear()
            continue
        contract = _contract_code(
            prd, (elem.findtext("YrCd") or "").strip(), (elem.findtext("MnthCd") or "").strip()
        )
        if not contract:
            elem.clear()
            continue
        rec = acc.setdefault(
            contract,
            {
                "prd": prd,
                "expiries": set(),
                "ltds": set(),
                "n": 0,
                "sample": None,
                "expiry_time": None,
            },
        )
        rec["expiries"].add((elem.findtext("ExpiryDt") or "").strip())
        rec["ltds"].add((elem.findtext("LstTrdDt") or "").strip())
        rec["n"] += 1
        if rec["sample"] is None:
            rec["sample"] = (elem.findtext("CtrCd") or "").strip()
            rec["expiry_time"] = (elem.findtext("ExpiryTime") or "").strip()
        elem.clear()

    contracts: dict[str, dict[str, Any]] = {}
    for contract, rec in acc.items():
        exps = {x for x in rec["expiries"] if x}
        ltds = {x for x in rec["ltds"] if x}
        if len(exps) != 1:
            pending.append(
                {
                    "contract": contract,
                    "reason": "ambiguous_or_missing_ExpiryDt",
                    "values": sorted(exps),
                    "status": "待核",
                }
            )
            continue
        expiry = next(iter(exps))
        ltd = next(iter(ltds)) if len(ltds) == 1 else None
        contracts[contract] = {
            "futures_contract": contract,
            "expiry": expiry,
            "last_trading_day": ltd,
            "product_type": product_type,
            "expiry_source": "czce_official",
            "official_fields": {
                "ExpiryDt": expiry,
                "LstTrdDt": ltd,
                "ExpiryTime": rec.get("expiry_time"),
                "PrdTp": product_type,
                "sample_CtrCd": rec["sample"],
            },
            "n_contracts_in_file": rec["n"],
        }
    return contracts, pending


def build_tables_by_code(
    contracts: dict[str, dict[str, Any]],
    *,
    source_url: str,
    source_asof: str,
    fetched_at: str,
    source_sha256: str | None = None,
) -> dict[str, dict[str, Any]]:
    by_code: dict[str, dict[str, dict[str, Any]]] = {}
    for contract, rec in contracts.items():
        i = 0
        while i < len(contract) and contract[i].isalpha():
            i += 1
        code = contract[:i]
        entry = dict(rec)
        entry["source_url"] = source_url
        entry["source_asof"] = source_asof
        entry["fetched_at"] = fetched_at
        by_code.setdefault(code, {})[contract] = entry
    tables: dict[str, dict[str, Any]] = {}
    for code, recs in by_code.items():
        tables[code] = {
            "schema": SCHEMA,
            "code": code,
            "expiry_source": "czce_official",
            "source": "郑州商品交易所参考数据 OptionDataReferenceData.xml",
            "source_url": source_url,
            "source_asof": source_asof,
            "fetched_at": fetched_at,
            "source_sha256": source_sha256,
            "product_type": PRODUCT_TYPE_REGULAR,
            "official_field": OFFICIAL_FIELD,
            "note": "官方取不到或同合约多值冲突时不写入，resolve 仍 fail-closed，不猜。不改历史快照文件。",
            "contracts": dict(sorted(recs.items())),
        }
    return tables


def write_official_expiry_tables(root: Path, tables: dict[str, dict[str, Any]]) -> list[Path]:
    written: list[Path] = []
    for code, payload in tables.items():
        path = official_expiry_path(root, code)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        written.append(path)
    return written


def fetch_official_expiry(
    root: Path,
    asof: str,
    *,
    products: tuple[str, ...] | list[str] = DEFAULT_CODES,
    timeout: float = 180.0,
    from_file: Path | None = None,
    fetched_at: str | None = None,
) -> dict[str, Any]:
    """Fetch official Option reference data and write expiry tables.

    Soft-fail: on network or parse error return ok=False and status 待核; never guesses.
    """
    asof_s = str(asof)[:10]
    if len(asof_s) == 8 and asof_s.isdigit():
        asof_s = f"{asof_s[:4]}-{asof_s[4:6]}-{asof_s[6:8]}"
    url = official_url_for_asof(asof_s)
    fetched = fetched_at or date.today().isoformat()
    try:
        if from_file is not None:
            raw = Path(from_file).read_bytes()
        else:
            req = Request(url, headers={"User-Agent": "cta-path-a-research/official-expiry"})
            with urlopen(req, timeout=float(timeout)) as resp:  # noqa: S310 — official CZCE URL
                raw = resp.read()
                # refuse HTML "当日无数据" / error pages
                if raw.lstrip()[:1] != b"<" or b"<Contracts>" not in raw[:2000] and b"<Contract>" not in raw[:4000]:
                    if b"<Contracts>" not in raw:
                        return {
                            "ok": False,
                            "status": "待核",
                            "error": "official_xml_not_contracts",
                            "source_url": url,
                            "source_asof": asof_s,
                            "fetched_at": fetched,
                        }
        sha = hashlib.sha256(raw).hexdigest()
        contracts, pending = parse_reference_xml(raw, products=products)
        if not contracts and pending:
            return {
                "ok": False,
                "status": "待核",
                "error": "no_unambiguous_official_expiry",
                "pending": pending,
                "source_url": url,
                "source_asof": asof_s,
                "source_sha256": sha,
                "fetched_at": fetched,
            }
        tables = build_tables_by_code(
            contracts,
            source_url=url,
            source_asof=asof_s,
            fetched_at=fetched,
            source_sha256=sha,
        )
        written = write_official_expiry_tables(root, tables)
        return {
            "ok": True,
            "status": "ok" if not pending else "部分待核",
            "source_url": url,
            "source_asof": asof_s,
            "source_sha256": sha,
            "fetched_at": fetched,
            "n_contracts": len(contracts),
            "n_written": len(written),
            "paths": [str(p) for p in written],
            "pending": pending,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status": "待核",
            "error": f"{type(exc).__name__}:{exc}",
            "source_url": url,
            "source_asof": asof_s,
            "fetched_at": fetched,
        }


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Fetch CZCE official option expiry (no guess)")
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--asof", required=True, help="YYYY-MM-DD of the official daily file")
    ap.add_argument("--codes", default="CF,SR,MA")
    ap.add_argument("--from-file", type=Path, default=None)
    ap.add_argument("--timeout", type=float, default=180.0)
    args = ap.parse_args()
    codes = [c.strip().upper() for c in str(args.codes).split(",") if c.strip()]
    out = fetch_official_expiry(
        args.root,
        args.asof,
        products=codes,
        timeout=float(args.timeout),
        from_file=args.from_file,
    )
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
