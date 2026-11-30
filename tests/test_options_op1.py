# -*- coding: utf-8 -*-
"""O-P1 offline unit tests: CRR-CV American pricing, clean OTM risk surface, Rank/Pct, Term Structure."""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from research.options.chain_store import write_snapshot
from research.options.pricing import (
    american_greeks,
    american_implied_vol,
    american_price,
    black76_price,
    deamericanize_quote,
    early_exercise_premium,
)
from research.options.volatility import (
    build_daily_vol_report,
    build_iv_surface,
    build_otm_risk_surface,
    compute_iv_rank_percentile,
    compute_iv_term_structure,
)


def test_american_equals_black76_when_zero_rate() -> None:
    """For futures options with r = 0, early exercise has zero advantage (martingale payoff)."""
    F, K, T, iv = 15200.0, 14600.0, 0.25, 0.22
    for side in ("C", "P"):
        am = american_price(F, K, T, 0.0, iv, side, steps=128)
        eu = black76_price(F, K, T, 0.0, iv, side)
        assert abs(am - eu) < 1e-4


def test_american_early_exercise_bounds_and_put_call_inequality() -> None:
    """With r > 0, deep ITM American futures option strictly exceeds discounted European Black-76."""
    F, K_itm_put, T, r, iv = 15000.0, 16500.0, 0.50, 0.03, 0.18
    am_p = american_price(F, K_itm_put, T, r, iv, "P", steps=128)
    eu_p = black76_price(F, K_itm_put, T, r, iv, "P")
    intrinsic_p = K_itm_put - F
    assert am_p >= intrinsic_p - 1e-9
    assert am_p > eu_p + 5.0
    eep = early_exercise_premium(F, K_itm_put, T, r, iv, "P", steps=128)
    assert math.isclose(eep, am_p - eu_p, rel_tol=1e-9, abs_tol=1e-9)

    # American futures put-call inequality: F*e^{-rT} - K <= C_A - P_A <= F - K*e^{-rT}
    df = math.exp(-r * T)
    for K in (14200.0, 15000.0, 15800.0):
        c_a = american_price(F, K, T, r, iv, "C", steps=128)
        p_a = american_price(F, K, T, r, iv, "P", steps=128)
        diff = c_a - p_a
        lo = F * df - K - 1e-3
        hi = F - K * df + 1e-3
        assert lo <= diff <= hi


def test_american_iv_roundtrip_and_greeks_signs() -> None:
    F, K, T, r, true_iv = 15200.0, 14800.0, 45.0 / 365.25, 0.02, 0.215
    px = american_price(F, K, T, r, true_iv, "P", steps=128)
    solved_iv = american_implied_vol(px, F, K, T, r, "P", steps=128)
    assert abs(solved_iv - true_iv) < 1e-5

    deam = deamericanize_quote(px, F, K, T, r, "P", steps=128)
    assert abs(deam["iv"] - true_iv) < 1e-5
    assert deam["american_price"] >= deam["european_equiv_price"] - 1e-8

    g_call = american_greeks(F, 15200.0, T, r, true_iv, "C", steps=128)
    g_put = american_greeks(F, 15200.0, T, r, true_iv, "P", steps=128)
    assert 0.4 < g_call["delta"] < 0.6
    assert -0.6 < g_put["delta"] < -0.4
    assert g_call["gamma"] > 0 and g_put["gamma"] > 0
    assert g_call["vega"] > 0 and math.isclose(g_call["vega_per_1pct"], 0.01 * g_call["vega"], rel_tol=1e-5)
    assert g_call["theta_per_calendar_day"] < 0


def test_iv_surface_isolates_live_mid_from_stale_settle() -> None:
    """Reproduces 2026-11-23 bug: live F=15375 with deep ITM put settle=580 (from EOD F=15415) must SKIP, not FAIL."""
    F_live = 15375.0
    T = 18.0 / 365.25
    r = 0.02
    atm_c = american_price(F_live, 15400.0, T, r, 0.16, "C")
    atm_p = american_price(F_live, 15400.0, T, r, 0.16, "P")
    snap = {
        "code": "CF",
        "futures_contract": "CF2701",
        "asof": "2026-11-23",
        "expiry": "2026-12-11",
        "source": "akshare_daily+gamma_iv+tq_live_bidask",
        "underlying_settle": 15415.0,
        "live_underlying_last": F_live,
        "quality": {"quality": "OK", "n_legs": 3, "n_with_bid_ask": 2},
        "legs": [
            {"symbol": "CF701C15400", "strike": 15400.0, "side": "C", "bid": atm_c - 1.0, "ask": atm_c + 1.0, "settle": atm_c},
            {"symbol": "CF701P15400", "strike": 15400.0, "side": "P", "bid": atm_p - 1.0, "ask": atm_p + 1.0, "settle": atm_p},
            # Deep ITM put K=16000 with no bid/ask; EOD settle from F=15415 is 585 < intrinsic(15375)=625!
            {"symbol": "CF701P16000", "strike": 16000.0, "side": "P", "bid": None, "ask": None, "settle": 585.0},
        ],
    }
    surf = build_iv_surface(snap, rate=r)
    assert surf["ok"] is True
    assert surf["n_fail"] == 0
    by_sym = {p["symbol"]: p for p in surf["points"]}
    assert by_sym["CF701P16000"]["status"] == "SKIP"
    assert by_sym["CF701P16000"]["reason"] == "quote_timestamp_mismatch_no_mid"


def _make_skewed_chain_snap(
    *,
    asof: str = "2026-11-30",
    contract: str = "CF2705",
    expiry: str = "2027-04-13",
    F: float = 15200.0,
    atm_iv: float = 0.18,
    skew_slope: float = -0.35,
    curvature: float = 1.2,
    r: float = 0.02,
) -> dict:
    from datetime import date

    years = (date.fromisoformat(expiry) - date.fromisoformat(asof)).days / 365.25
    strikes = [13800, 14200, 14600, 14800, 15000, 15200, 15400, 15600, 15800, 16200, 16600]
    legs = []
    for K in strikes:
        km = math.log(K / F)
        iv_k = max(0.08, atm_iv + skew_slope * km + curvature * km * km)
        for side in ("C", "P"):
            px = american_price(F, float(K), years, r, iv_k, side, steps=128)
            legs.append(
                {
                    "symbol": f"{contract}{side}{K}",
                    "strike": float(K),
                    "side": side,
                    "bid": round(max(1.0, px - 1.0), 2),
                    "ask": round(px + 1.0, 2),
                    "settle": round(px, 2),
                }
            )
    return {
        "code": "CF",
        "futures_contract": contract,
        "asof": asof,
        "expiry": expiry,
        "source": "tq_live",
        "underlying_settle": F,
        "live_underlying_last": F,
        "quality": {"quality": "OK", "n_legs": len(legs), "n_with_bid_ask": len(legs)},
        "legs": legs,
    }


def test_clean_otm_surface_skew_metrics_and_arb_rejection() -> None:
    # Negative skew_slope => downside puts carry higher IV than upside calls (RR_25d > 0, BF_25d > 0)
    snap = _make_skewed_chain_snap(atm_iv=0.18, skew_slope=-0.35, curvature=1.4)
    res = build_otm_risk_surface(snap)
    assert res["ok"] is True
    assert res["quality_state"] == "PASS"
    assert res["surface_tier"] == "PCHIP_TOTAL_VARIANCE"
    m = res["metrics"]
    assert abs(m["atm_iv"] - 0.18) < 0.003
    assert m["put_25d_iv"] > m["atm_iv"] > m["call_25d_iv"]
    assert m["rr_25d"] > 0.01
    assert m["bf_25d"] > 0.0
    assert m["downside_risk_premium"] > 0.0
    assert m["upside_risk_premium"] < 0.0

    # Inject blatant call monotonicity arbitrage on OTM call wing (K=15800 priced above K=15600)
    bad = _make_skewed_chain_snap()
    for lg in bad["legs"]:
        if lg["side"] == "C" and lg["strike"] == 15800.0:
            lg["bid"] = 500.0
            lg["ask"] = 502.0
    res_bad = build_otm_risk_surface(bad)
    assert res_bad["ok"] is False
    assert res_bad["surface_tier"] == "RAW_POINTS_ARB_VIOLATION"
    assert res_bad["arbitrage_violations"]
    assert res_bad["metrics"]["rr_25d"] is None


def test_iv_rank_vs_percentile_strict_separation() -> None:
    """One historical spike (0.50) compresses IV Rank while IV Percentile stays high."""
    # 19 quiet days at 0.15..0.19 plus 1 extreme spike at 0.50; current = 0.22
    hist = [0.15 + 0.002 * i for i in range(19)] + [0.50]
    stats = compute_iv_rank_percentile(hist, 0.22, min_obs=10)
    assert stats["sufficient"] is True
    # Range rank: (0.22 - 0.15) / (0.50 - 0.15) = 20.0%
    assert abs(stats["iv_rank"] - 20.0) < 0.1
    # Empirical percentile: 19 out of 20 observations < 0.22 => 95.0%
    assert abs(stats["iv_percentile"] - 95.0) < 0.1


def test_dual_month_term_structure_and_daily_report(tmp_path: Path) -> None:
    snap_front = _make_skewed_chain_snap(
        asof="2026-11-30", contract="CF2701", expiry="2026-12-11", atm_iv=0.16
    )
    snap_back = _make_skewed_chain_snap(
        asof="2026-11-30", contract="CF2705", expiry="2027-04-13", atm_iv=0.195
    )
    write_snapshot(tmp_path, snap_front, write_primary=True)
    write_snapshot(tmp_path, snap_back, write_primary=False)

    ts = compute_iv_term_structure(tmp_path, "CF", "2026-11-30")
    assert ts["n_tenors"] == 2
    assert ts["structure"] == "contango"
    assert ts["back_minus_front_iv"] > 0.02

    rep = build_daily_vol_report(tmp_path, codes=["CF"], asof="2026-11-30", write=False)
    assert rep["ok"] is True
    assert rep["model_version"] == "vol_engine_v1.4"
    assert rep["surface_version"] == "o_p1_american_otm_v1"
    prod = rep["products"][0]
    assert prod["otm_surface"]["ok"] is True
    assert prod["term_structure"]["structure"] == "contango"
    assert "american" in prod["legs"][0]
