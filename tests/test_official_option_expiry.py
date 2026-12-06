# -*- coding: utf-8 -*-
"""Official CZCE option expiry table: no network, no guessing."""
from __future__ import annotations

import json
from pathlib import Path

from research.options.chain_store import (
    load_snapshot,
    resolve_option_expiry,
    snapshot_path,
)
from research.options.official_expiry import (
    fetch_official_expiry,
    official_expiry_for_contract,
    parse_reference_xml,
)
from research.options.volatility.iv_surface import build_iv_surface
from research.options.volatility.daily_vol_report import build_report_for_snapshot

from tests.test_vol_engine_v14 import _synth_snap, _write_chain_and_gamma

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "czce_option_ref_cf705.xml"


def test_parse_official_xml_fixture_cf2705_and_cf2701():
    contracts, pending = parse_reference_xml(FIXTURE, products=("CF",))
    assert pending == []
    assert contracts["CF2705"]["expiry"] == "2027-04-13"
    assert contracts["CF2705"]["official_fields"]["ExpiryDt"] == "2027-04-13"
    assert contracts["CF2701"]["expiry"] == "2026-12-11"
    assert contracts["CF2705"]["expiry_source"] == "czce_official"


def test_official_table_present_fills_expiry_and_surface_ok(tmp_path: Path):
    out = fetch_official_expiry(
        tmp_path, "2026-12-04", products=("CF",), from_file=FIXTURE, fetched_at="2026-12-06"
    )
    assert out["ok"] is True
    rec = official_expiry_for_contract(tmp_path, "CF2705")
    assert rec is not None
    assert rec["expiry"] == "2027-04-13"
    assert rec["expiry_source"] == "czce_official"
    assert "OptionDataReferenceData.xml" in (rec.get("source_url") or "")

    # synth CF2705 snap with expiry=null (like 2026-12-04 primary file)
    import tests.test_vol_engine_v14 as t14

    snap = t14._synth_snap(asof="2026-12-04", expiry=None)
    snap["futures_contract"] = "CF2705"
    p = snapshot_path(tmp_path, "CF", "2026-12-04")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(snap), encoding="utf-8")

    loaded = load_snapshot(tmp_path, "CF", "2026-12-04")
    assert loaded["expiry"] == "2027-04-13"
    assert loaded["expiry_source"] == "czce_official"
    assert resolve_option_expiry(tmp_path, "CF2705", "2026-12-04") == "2027-04-13"
    surf = build_iv_surface(loaded)
    assert surf["ok"] is True
    rep = build_report_for_snapshot(loaded)
    assert rep["ok"] is True


def test_no_official_table_fail_closed_no_guess(tmp_path: Path):
    _write_chain_and_gamma(tmp_path, with_gamma=False)
    snap = load_snapshot(tmp_path, "CF", "2026-11-23")
    assert snap.get("expiry") is None
    assert not official_expiry_for_contract(tmp_path, "CF2701")
    assert resolve_option_expiry(tmp_path, "CF2701", "2026-11-23") is None
    surf = build_iv_surface(snap)
    assert surf["ok"] is False
    assert surf["error"] == "bad_or_expired_tenor"


def test_ambiguous_official_expiry_is_pending_not_written(tmp_path: Path):
    xml = """<?xml version="1.0" encoding="UTF-8" ?>
<Contracts>
  <Contract>
    <CtrCd>CF705C13400</CtrCd><PrdCd>CF</PrdCd><PrdTp>常规期权</PrdTp>
    <MnthCd>05</MnthCd><YrCd>2027</YrCd><ExpiryDt>2027-04-13</ExpiryDt>
  </Contract>
  <Contract>
    <CtrCd>CF705C13600</CtrCd><PrdCd>CF</PrdCd><PrdTp>常规期权</PrdTp>
    <MnthCd>05</MnthCd><YrCd>2027</YrCd><ExpiryDt>2027-04-14</ExpiryDt>
  </Contract>
</Contracts>
"""
    fx = tmp_path / "bad.xml"
    fx.write_text(xml, encoding="utf-8")
    contracts, pending = parse_reference_xml(fx, products=("CF",))
    assert "CF2705" not in contracts
    assert pending and pending[0]["status"] == "待核"
    out = fetch_official_expiry(tmp_path, "2026-12-04", products=("CF",), from_file=fx)
    assert out["ok"] is False
    assert out["status"] == "待核"
    assert official_expiry_for_contract(tmp_path, "CF2705") is None
