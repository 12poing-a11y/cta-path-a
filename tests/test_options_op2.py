# -*- coding: utf-8 -*-
"""O-P2 (narrowed): hedge cost card, shock matrix, dynamic replication (read-only)."""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

import pytest

from research.options.hedge import build_op2_report, dynamic_hedge_replication, hedge_cost_card
from research.options.pricing import american_price, black76_price
from research.options.specs import get_spec

ROOT = Path(__file__).resolve().parents[1]


def _snap(code="CF", F=15000.0, iv=0.20, asof="2026-11-20", expiry="2026-12-18", ask_tick=2.0):
    from research.options.volatility.iv_surface import years_to_expiry

    years = years_to_expiry(asof, expiry)
    legs = []
    for side in ("C", "P"):
        for K in [F * x for x in (0.90, 0.95, 0.97, 1.0, 1.03, 1.05, 1.10)]:
            K = round(K / 50) * 50.0
            mid = black76_price(F, K, years, 0.02, iv, side)
            legs.append(
                {
                    "symbol": f"{code}701{side}{int(K)}",
                    "side": side,
                    "strike": K,
                    "settle": mid,
                    "close": mid,
                    "bid": max(mid - ask_tick, 0.5),
                    "ask": mid + ask_tick,
                    "oi": 10.0,
                }
            )
    return {
        "schema": "cta-options-chain-v1",
        "code": code,
        "asof": asof,
        "expiry": expiry,
        "underlying_settle": F,
        "futures_contract": f"{code}2701",
        "quality": {"status": "OK", "n_with_bid_ask": len(legs), "n_legs": len(legs)},
        "legs": legs,
    }


def test_cost_card_long_put_structure_and_monotonic_cost():
    card = hedge_cost_card(_snap(), direction="long")
    assert card["ok"] and card["hedge_side"] == "P"
    costs = [r["cost_cny_per_lot"] for r in card["rows"]]
    assert costs == sorted(costs, reverse=True), "farther OTM must cost less"
    for r in card["rows"]:
        assert r["entry_basis"] == "ask"
        assert r["max_loss_floor_cny_per_lot"] > r["cost_cny_per_lot"] * 0.99
        assert r["delta"] < 0
        assert r["cost_pct_notional"] == pytest.approx(r["cost_cny_per_lot"] / card["notional_cny"], abs=1e-5)


def test_shock_matrix_floor_and_signs():
    card = hedge_cost_card(_snap(), direction="long")
    atm = card["rows"][0]
    base_row = next(m for m in atm["matrix"] if m["iv_shock"] == 0.0)["net_pnl_cny_by_price_shock"]
    shocks = card["shock_f"]
    assert base_row[shocks.index(0.0)] < 0, "5-day theta bleed with no price move"
    # big down shock is protected: loss bounded vs the naked futures loss
    naked = -0.10 * card["futures"] * card["multiplier"]
    assert base_row[shocks.index(-0.10)] > naked * 0.3
    # up shock keeps upside net of premium
    assert base_row[shocks.index(0.10)] > 0
    # IV up helps a long put at a down shock
    hi = next(m for m in atm["matrix"] if m["iv_shock"] == 0.10)["net_pnl_cny_by_price_shock"]
    assert hi[shocks.index(-0.05)] > base_row[shocks.index(-0.05)]


def test_short_hedge_uses_calls_mirror():
    card = hedge_cost_card(_snap(), direction="short")
    assert card["ok"] and card["hedge_side"] == "C"
    assert all(r["strike"] >= card["futures"] * 0.99 for r in card["rows"])
    row = card["rows"][0]
    base = next(m for m in row["matrix"] if m["iv_shock"] == 0.0)["net_pnl_cny_by_price_shock"]
    assert base[card["shock_f"].index(0.10)] < 0 < base[card["shock_f"].index(-0.10)]


def test_entry_falls_back_to_model_plus_tick_without_bidask():
    snap = _snap()
    for l in snap["legs"]:
        l["bid"] = l["ask"] = None
    card = hedge_cost_card(snap, direction="long")
    assert card["ok"]
    for r in card["rows"]:
        assert r["entry_basis"] == "model_plus_tick"
        assert r["entry_premium"] == pytest.approx(r["premium_model"] + get_spec("CF").option_tick, abs=0.02)


def _gbm(n=900, vol=0.18, seed=7):
    rng = random.Random(seed)
    p, out = 15000.0, []
    for _ in range(n):
        p *= math.exp(rng.gauss(0, vol / math.sqrt(252)))
        out.append(p)
    return out


def test_replication_oracle_daily_is_tight_and_coarser_is_worse():
    prices = _gbm()
    d1 = dynamic_hedge_replication(prices, vol_mode="oracle", rebal_days=1)
    d5 = dynamic_hedge_replication(prices, vol_mode="oracle", rebal_days=5)
    assert d1["n"] > 50 and d1["n_eff_nonoverlap"] < d1["n"]
    assert d1["p_within_band"] >= 0.95 and abs(d1["mean_err"]) < 0.05
    assert d5["std_err"] > d1["std_err"]


def test_replication_costs_reduce_mean_and_validation():
    prices = _gbm()
    free = dynamic_hedge_replication(prices, vol_mode="lb60", rebal_days=1, trade_cost=0.0)
    paid = dynamic_hedge_replication(prices, vol_mode="lb60", rebal_days=1, trade_cost=5.0)
    assert paid["mean_err"] < free["mean_err"]
    with pytest.raises(ValueError):
        dynamic_hedge_replication(prices, vol_mode="bogus")


def test_report_on_real_snapshots_is_read_only_and_fenced(tmp_path):
    rep = build_op2_report(ROOT, codes=["CF", "SR", "MA"], write=False)
    assert rep["live_trading"] is False and rep["promote_path_a"] is False
    assert rep["rbu"].startswith("not_defined")
    assert rep["n_ok"] == 3
    cf = next(p for p in rep["products"] if p["code"] == "CF")
    assert cf["replication"]["n_days"] > 1000 and cf["replication"]["rows"]
    sr = next(p for p in rep["products"] if p["code"] == "SR")
    assert sr["replication"]["error"] == "no_daily_history"
    # write path stays inside data/options/op2
    rep2 = build_op2_report(tmp_path, codes=["CF"], write=True)
    assert rep2["n_ok"] == 0 and (tmp_path / "data/options/op2/op2_latest.json").is_file()
    json.loads((tmp_path / "data/options/op2/op2_latest.json").read_text(encoding="utf-8"))
