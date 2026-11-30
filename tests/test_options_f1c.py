# -*- coding: utf-8 -*-
"""F1c: Bid/Ask non-clobbering merge, CF tick=1.0, dual-month store & roll guard (offline)."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from research.options.backtest.engine import run_credit_vertical_bt
from research.options.chain_store import (
    approx_czce_option_expiry_weekday,
    build_snapshot,
    candidate_option_months,
    collect_code_from_cache,
    load_chain_series_by_contract,
    load_snapshot,
    primary_option_month,
    write_snapshot,
)
from research.options.paper.ledger import append_trade, load_ledger, trade_fingerprint
from research.options.strategies.credit_vertical import (
    mtm_close_debit,
    select_credit_vertical,
)
from research.options.upgrade_gate import assess_upgrade_readiness


def _rows(opt_month: str, *, F: float = 15400.0, with_ba: bool = False, with_eod: bool = True) -> list[dict]:
    rows = []
    for k in range(14800, 16001, 200):
        call_mid = max(10.0, (F - k) + 180.0)
        put_mid = max(10.0, (k - F) + 180.0)
        for side, mid in (("C", call_mid), ("P", put_mid)):
            r: dict = {
                "合约代码": f"{opt_month}{side}{k}",
                "期权类型": side,
                "行权价": k,
                "持仓量": 200,
            }
            if with_eod:
                r["今结算"] = mid
                r["今收盘"] = mid
                r["成交量(手)"] = 35
                r["隐含波动率"] = 16.5
                r["DELTA"] = 0.5 if side == "C" else -0.5
            else:
                r["最新价"] = mid
            if with_ba:
                r["买价"] = mid - 1.0
                r["卖价"] = mid + 1.0
            rows.append(r)
    return rows


def test_cf_option_tick_is_1_yuan_per_ton() -> None:
    snap = build_snapshot(
        code="CF",
        asof="2026-11-30",
        futures_contract="CF2701",
        underlying_settle=15400.0,
        option_rows=_rows("CF701", F=15400.0, with_ba=False),
        futures_date="2026-11-30",
    )
    sel = select_credit_vertical(snap, kind="put_credit", width_points=200.0, slip_ticks=2.0)
    assert sel is not None
    assert sel["pricing_mode"] == "settle_discount"
    assert sel["slip_points"] == 2.0  # 2 ticks × 1.0 yuan/ton (was 10.0 before F1c)
    assert sel["futures_contract"] == "CF2701"


def test_czce_expiry_schedule_and_roll_months() -> None:
    # Verified against live TqSdk/Gamma CF2701 expiry = 2026-12-11
    assert approx_czce_option_expiry_weekday("2701") == date(2026, 12, 11)
    assert candidate_option_months("2026-11-30", code="CF") == ["2701", "2705"]
    assert primary_option_month("2026-11-30", code="CF") == "2701"
    # Within 7 calendar days of 2026-12-11, primary rolls to 2705 while 2701 stays in dual list
    assert primary_option_month("2026-12-07", code="CF") == "2705"
    assert candidate_option_months("2026-12-07", code="CF") == ["2701", "2705"]
    # After 2026-12-11 expiry, 2701 drops out and 2705+2709 become active
    assert candidate_option_months("2026-12-12", code="CF") == ["2705", "2709"]


def test_gamma_cache_rebuild_never_wipes_existing_live_bid_ask(tmp_path: Path) -> None:
    live_snap = build_snapshot(
        code="CF",
        asof="2026-11-27",
        futures_contract="CF2701",
        underlying_settle=15380.0,
        option_rows=_rows("CF701", F=15380.0, with_ba=True, with_eod=False),
        source="tq_live_fast",
        futures_date="2026-11-27",
        expiry="2026-12-11",
    )
    live_snap["n_with_bid_ask"] = live_snap["quality"]["n_with_bid_ask"]
    live_snap["live_underlying_last"] = 15380.0
    live_snap["session_state"] = "intraday"
    write_snapshot(tmp_path, live_snap)

    # Simulate next-day daily_update.py running collect_code_from_cache(limit=5)
    raw_dir = tmp_path / ".cache" / "gamma_wall" / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "CF_2026-11-27.json").write_text(
        json.dumps(_rows("CF701", F=15410.0, with_ba=False, with_eod=True), ensure_ascii=False),
        encoding="utf-8",
    )
    (raw_dir / "CF2701_daily.json").write_text(
        json.dumps([{"date": "2026-11-27", "settle": 15410.0, "close": 15405.0}]),
        encoding="utf-8",
    )

    collect_code_from_cache(tmp_path, "CF", month="2701", limit=5)

    reloaded = load_snapshot(tmp_path, "CF", "2026-11-27")
    assert reloaded is not None
    assert reloaded["quality"]["n_with_bid_ask"] >= 8
    assert "+bidask_preserved" in str(reloaded["source"])
    # Official EOD settle & exchange_iv enriched while live_underlying_last & bid/ask retained
    assert reloaded["underlying_settle"] == 15410.0
    assert reloaded["live_underlying_last"] == 15380.0
    leg0 = reloaded["legs"][0]
    assert leg0["bid"] is not None and leg0["ask"] is not None
    assert leg0["exchange_iv"] is not None

    gate = assess_upgrade_readiness(tmp_path)
    assert gate["by_code"]["CF"]["n_bidask_days"] == 1


def test_dual_month_snapshots_and_cross_contract_roll_guard(tmp_path: Path) -> None:
    # Write 2 days of CF2701 and 2 overlapping/subsequent days of CF2705
    for asof, F in (("2026-12-03", 15400.0), ("2026-12-04", 15450.0)):
        s1 = build_snapshot(
            code="CF",
            asof=asof,
            futures_contract="CF2701",
            underlying_settle=F,
            option_rows=_rows("CF701", F=F, with_ba=True),
            source="tq_live_fast",
            futures_date=asof,
            expiry="2026-12-11",
        )
        write_snapshot(tmp_path, s1, write_primary=(asof == "2026-12-03"))

    for asof, F in (("2026-12-04", 15600.0), ("2026-12-07", 15650.0)):
        s5 = build_snapshot(
            code="CF",
            asof=asof,
            futures_contract="CF2705",
            underlying_settle=F,
            option_rows=_rows("CF705", F=F, with_ba=True),
            source="tq_live_fast",
            futures_date=asof,
            expiry="2027-04-13",
        )
        write_snapshot(tmp_path, s5, write_primary=(asof == "2026-12-07"))

    by_c = load_chain_series_by_contract(tmp_path, "CF")
    assert set(by_c.keys()) == {"CF2701", "CF2705"}
    assert [s["asof"] for s in by_c["CF2701"]] == ["2026-12-03", "2026-12-04"]
    assert [s["asof"] for s in by_c["CF2705"]] == ["2026-12-04", "2026-12-07"]

    # Direct mtm_close_debit must refuse cross-contract pairing
    sel_2701 = select_credit_vertical(by_c["CF2701"][0])
    assert sel_2701 is not None
    assert mtm_close_debit(by_c["CF2705"][1], sel_2701) is None

    # BT closes 1 trade on CF2701 (12-03 -> 12-04) and 1 trade on CF2705 (12-04 -> 12-07),
    # never crossing 2701 -> 2705
    bt = run_credit_vertical_bt(tmp_path, codes=["CF"], write=False)
    closed = [t for t in bt["trades"] if t["status"] == "closed"]
    assert len(closed) == 2
    contracts_closed = {t["futures_contract"]: (t["entry_asof"], t["exit_asof"]) for t in closed}
    assert contracts_closed == {
        "CF2701": ("2026-12-03", "2026-12-04"),
        "CF2705": ("2026-12-04", "2026-12-07"),
    }


def test_gate_does_not_combine_split_contracts_for_readiness(tmp_path: Path) -> None:
    # 6 Bid/Ask days on CF2701 + 6 Bid/Ask days on CF2705 = 12 union days,
    # but neither single contract has >=10 days → gate must stay ready=False!
    for i in range(6):
        s1 = build_snapshot(
            code="CF",
            asof=f"2026-11-{10 + i:02d}",
            futures_contract="CF2701",
            underlying_settle=15400.0,
            option_rows=_rows("CF701", with_ba=True),
            source="tq_live_fast",
            futures_date=f"2026-11-{10 + i:02d}",
        )
        s1["session_state"] = "intraday"
        write_snapshot(tmp_path, s1, write_primary=False)
    for i in range(6):
        s5 = build_snapshot(
            code="CF",
            asof=f"2026-12-{14 + i:02d}",
            futures_contract="CF2705",
            underlying_settle=15600.0,
            option_rows=_rows("CF705", with_ba=True),
            source="tq_live_fast",
            futures_date=f"2026-12-{14 + i:02d}",
        )
        s5["session_state"] = "intraday"
        write_snapshot(tmp_path, s5, write_primary=False)

    rep = assess_upgrade_readiness(tmp_path)
    assert rep["ready"] is False
    assert rep["by_code"]["CF"]["n_bidask_days"] == 6
    assert rep["by_code"]["CF"]["n_bidask_days_union"] == 12
    assert rep["by_code"]["CF"]["by_contract"] == {"CF2701": 6, "CF2705": 6}


def test_ledger_legacy_dedup_and_contract_separation(tmp_path: Path) -> None:
    base_trade = {
        "strategy_id": "credit_vertical",
        "code": "CF",
        "asof": "2026-12-04",
        "kind": "put_credit",
        "short": {"strike": 15400.0},
        "long": {"strike": 15200.0},
        "credit_points": 45.0,
    }
    # Legacy row written before F1c (no futures_contract)
    r_leg = append_trade(tmp_path, base_trade, status="WARN")
    assert r_leg["deduped"] is False

    # Re-ingesting same trade WITH futures_contract="CF2701" dedups against legacy entry
    t_2701 = {**base_trade, "futures_contract": "CF2701"}
    r_dup = append_trade(tmp_path, t_2701, status="WARN")
    assert r_dup["deduped"] is True

    # Two explicit contracts on same date have distinct fingerprints
    t_2705 = {**base_trade, "futures_contract": "CF2705"}
    assert trade_fingerprint(t_2701) != trade_fingerprint(t_2705)
    assert len(load_ledger(tmp_path)) == 1
