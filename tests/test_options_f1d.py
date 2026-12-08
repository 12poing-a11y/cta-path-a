# -*- coding: utf-8 -*-
"""F1d verification suite:
1. Session classification (intraday / night_session->next_weekday / post_close / weekend / stale_quote)
   and near-expiry exclusion in upgrade_gate; merge_preserve_bid_ask rank protection.
2. Data-driven option_tick integer-multiple check across all real CF/SR/MA snapshots in repo
   (proving CF=1.0, SR=0.5, MA=0.5 with real half-integer MA quotes).
3. Homogeneous IV Rank/Percentile separation (czce_vw vs czce_vw; own_atm_iv intraday>=60)
   and simultaneous futures quote degradation (mid_vs_settle_F -> DEGRADED, still using mid quotes).
4. Three INDEPENDENT O-P1 pricing benchmarks (non-circular):
   (a) Tree convergence: N=128 vs N=2048 within <= 0.1 * option_tick across CF/SR/MA strikes & tenors;
   (b) Barone-Adesi & Whaley (1987) quadratic analytic free-boundary approximation cross-check;
   (c) Real CZCE official settlement exchange_iv & delta cross-check on tracked CF/SR/MA snapshots.
5. Windows Task Scheduler XML generator sanity check (14:30 + 14:50 CST, StartWhenAvailable=false).
"""
from __future__ import annotations

import json
import math
import statistics
from datetime import date, datetime
from pathlib import Path

from research.options.chain_store import (
    approx_czce_option_expiry_weekday,
    build_snapshot,
    merge_preserve_bid_ask,
    write_snapshot,
)
from research.options.install_tasks import TASKS, task_xml
from research.options.pricing import (
    american_greeks,
    american_implied_vol,
    american_price,
    black76_price,
)
from research.options.session import TZ_SH, classify_capture, is_countable, is_near_expiry
from research.options.specs import get_spec
from research.options.upgrade_gate import assess_upgrade_readiness
from research.options.volatility import (
    build_otm_risk_surface,
    czce_vw_rank_percentile,
    own_atm_iv_rank_percentile,
)
from research.options.volatility.iv_surface import years_to_expiry

REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Standalone Barone-Adesi & Whaley (1987) quadratic approximation (b = 0 futures)
# ---------------------------------------------------------------------------
def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _baw_futures_american(
    F: float, X: float, T: float, r: float, sigma: float, side: str
) -> float:
    """Independent Barone-Adesi & Whaley (1987, JF 42(2)) approximation for futures options."""
    side_u = side.upper()
    euro = black76_price(F, X, T, r, sigma, side_u)
    if r <= 1e-10:
        return euro
    df = math.exp(-r * T)
    k_t = 1.0 - df
    m = 2.0 * r / (sigma * sigma)
    q = math.sqrt(m / k_t)  # q2 = +q, q1 = -q when cost-of-carry b = 0
    vol_t = sigma * math.sqrt(T)

    if side_u == "C":
        # Solve F* - X = c(F*) + (F* / q) * (1 - df * N(d1(F*))) via bisection on [X, 5*X]
        def obj_c(fs: float) -> float:
            d1 = (math.log(fs / X) + 0.5 * sigma * sigma * T) / vol_t
            rhs = black76_price(fs, X, T, r, sigma, "C") + (fs / q) * (1.0 - df * _norm_cdf(d1))
            return (fs - X) - rhs

        lo, hi = X, X * 6.0
        while obj_c(hi) < 0 and hi < X * 50.0:
            hi *= 2.0
        for _ in range(70):
            mid = 0.5 * (lo + hi)
            if obj_c(mid) < 0:
                lo = mid
            else:
                hi = mid
        f_star = 0.5 * (lo + hi)
        if F >= f_star:
            return F - X
        d1_s = (math.log(f_star / X) + 0.5 * sigma * sigma * T) / vol_t
        a2 = (f_star / q) * (1.0 - df * _norm_cdf(d1_s))
        return euro + a2 * ((F / f_star) ** q)

    # Put: solve X - F** = p(F**) + (F** / q) * (1 - df * N(-d1(F**))) on [0.05*X, X]
    def obj_p(fs: float) -> float:
        d1 = (math.log(fs / X) + 0.5 * sigma * sigma * T) / vol_t
        rhs = black76_price(fs, X, T, r, sigma, "P") + (fs / q) * (1.0 - df * _norm_cdf(-d1))
        return (X - fs) - rhs

    lo, hi = X * 0.05, X
    while obj_p(lo) < 0 and lo > X * 1e-4:
        lo *= 0.5
    for _ in range(70):
        mid = 0.5 * (lo + hi)
        if obj_p(mid) > 0:
            lo = mid
        else:
            hi = mid
    f_star = 0.5 * (lo + hi)
    if F <= f_star:
        return X - F
    d1_s = (math.log(f_star / X) + 0.5 * sigma * sigma * T) / vol_t
    a1 = (f_star / q) * (1.0 - df * _norm_cdf(-d1_s))
    return euro + a1 * ((F / f_star) ** (-q))


# ---------------------------------------------------------------------------
# 1. Session classification, rank protection & near-expiry gate exclusion
# ---------------------------------------------------------------------------
def test_session_classification_and_stale_quote_detection() -> None:
    # Intraday 14:35 CST with fresh quote (lag 3s) -> intraday
    cap = datetime(2026, 12, 1, 14, 35, 10, tzinfo=TZ_SH)
    qt = datetime(2026, 12, 1, 14, 35, 7, tzinfo=TZ_SH)
    s_in = classify_capture(cap, qt)
    assert s_in["session_state"] == "intraday"
    assert s_in["trading_day"] == "2026-12-01"

    # Holiday masquerading as weekday: 14:35 CST capture but quote_time is yesterday -> stale_quote
    qt_old = datetime(2026, 11, 30, 14, 59, 58, tzinfo=TZ_SH)
    s_stale = classify_capture(cap, qt_old)
    assert s_stale["session_state"] == "stale_quote"

    # Friday night session 21:30 CST -> belongs to next Monday trading_day
    fri_night = datetime(2026, 12, 4, 21, 30, 0, tzinfo=TZ_SH)
    s_night = classify_capture(fri_night, fri_night)
    assert s_night["session_state"] == "night_session"
    assert s_night["trading_day"] == "2026-12-07"

    # Post-close 17:43 CST & Sunday 18:38 CST
    assert classify_capture(datetime(2026, 11, 30, 17, 43, 0, tzinfo=TZ_SH))["session_state"] == "post_close"
    assert classify_capture(datetime(2026, 11, 15, 18, 38, 0, tzinfo=TZ_SH))["session_state"] == "non_trading"


def test_post_close_cannot_overwrite_intraday_and_near_expiry_excluded_from_gate(tmp_path: Path) -> None:
    rows_intraday = [
        {"合约代码": "CF705P15000", "买价": 120.0, "卖价": 122.0, "今结算": 121.0, "持仓量": 100},
        {"合约代码": "CF705C15000", "买价": 130.0, "卖价": 132.0, "今结算": 131.0, "持仓量": 100},
    ]
    rows_post_close = [
        {"合约代码": "CF705P15000", "买价": 50.0, "卖价": 90.0, "今结算": 121.0, "持仓量": 100},
        {"合约代码": "CF705C15000", "买价": 60.0, "卖价": 95.0, "今结算": 131.0, "持仓量": 100},
    ]
    s1 = build_snapshot(
        code="CF",
        asof="2026-12-04",
        futures_contract="CF2705",
        underlying_settle=15000.0,
        option_rows=rows_intraday,
        source="tq_live_fast",
        expiry="2027-04-13",
    )
    s1["session_state"] = "intraday"
    s2 = build_snapshot(
        code="CF",
        asof="2026-12-04",
        futures_contract="CF2705",
        underlying_settle=15005.0,
        option_rows=rows_post_close,
        source="tq_live_fast",
        expiry="2027-04-13",
    )
    s2["session_state"] = "post_close"
    merged = merge_preserve_bid_ask(s1, s2)
    assert merged["session_state"] == "intraday"
    by_sym = {lg["symbol"]: lg for lg in merged["legs"]}
    assert by_sym["CF705P15000"]["bid"] == 120.0
    assert by_sym["CF705P15000"]["ask"] == 122.0

    # Near-expiry CF2701 on 2026-12-04 (expiry 2026-12-11 => DTE=7 <= 7) must NOT count toward F2a gate
    s_expiring = build_snapshot(
        code="CF",
        asof="2026-12-04",
        futures_contract="CF2701",
        underlying_settle=15000.0,
        option_rows=[
            {"合约代码": "CF701P15000", "买价": 40.0, "卖价": 42.0, "今结算": 41.0, "持仓量": 100}
        ],
        source="tq_live_fast",
        expiry="2026-12-11",
    )
    s_expiring["session_state"] = "intraday"
    assert is_near_expiry(s_expiring) is True
    assert is_countable(s_expiring) is False

    write_snapshot(tmp_path, s_expiring, write_primary=False)
    rep = assess_upgrade_readiness(tmp_path)
    assert rep["by_code"]["CF"]["n_bidask_days"] == 0
    assert rep["by_code"]["CF"]["n_near_expiry_excluded"] == 1


# ---------------------------------------------------------------------------
# 2. Data-driven option_tick check on all tracked real snapshots
# ---------------------------------------------------------------------------
def test_real_snapshots_quotes_are_exact_multiples_of_option_tick() -> None:
    snap_root = REPO_ROOT / "data" / "options" / "snapshots"
    assert get_spec("CF").option_tick == 1.0
    assert get_spec("SR").option_tick == 0.5
    assert get_spec("MA").option_tick == 0.5

    ma_half_ticks = 0
    total_checked = 0
    for code in ("CF", "SR", "MA"):
        tick = get_spec(code).option_tick
        for p in sorted((snap_root / code).rglob("*.json")):
            if p.name == "collect_latest.json":
                continue
            obj = json.loads(p.read_text(encoding="utf-8"))
            for lg in obj.get("legs") or []:
                for fld in ("bid", "ask", "settle"):
                    val = lg.get(fld)
                    if val is None or float(val) <= 0:
                        continue
                    vf = float(val)
                    ratio = vf / tick
                    assert abs(ratio - round(ratio)) < 1e-5, (
                        f"{code} {p.name} {lg.get('symbol')} {fld}={vf} not multiple of tick={tick}"
                    )
                    total_checked += 1
                    if code == "MA" and abs(vf - round(vf)) > 0.2:
                        ma_half_ticks += 1
    assert total_checked > 500
    assert ma_half_ticks >= 30, "Real MA snapshots must contain x.5 quotes proving tick=0.5"


# ---------------------------------------------------------------------------
# 3. Homogeneous IV Rank/Pct & simultaneous futures quote degradation
# ---------------------------------------------------------------------------
def test_homogeneous_iv_rank_and_mid_vs_settle_f_degradation(tmp_path: Path) -> None:
    # Seed czce_vw cache
    iv_dir = tmp_path / ".cache" / "akshare" / "option_iv" / "CF"
    iv_dir.mkdir(parents=True, exist_ok=True)
    for i in range(15):
        d_s = f"202611{i+1:02d}"
        (iv_dir / f"{d_s}.json").write_text(
            json.dumps({"series": "czce_vw", "iv": 13.0 + 0.2 * i}), encoding="utf-8"
        )
    (iv_dir / "20261120.json").write_text(
        json.dumps({"series": "czce_vw", "iv": 14.5}), encoding="utf-8"
    )
    vw_stats = czce_vw_rank_percentile(tmp_path, "CF", "2026-11-20")
    assert vw_stats["sufficient"] is True
    assert vw_stats["series"] == "czce_vw"
    assert 40.0 < vw_stats["iv_rank"] < 65.0

    # Own ATM IV requires >=60 intraday snapshots before becoming sufficient
    own_stats = own_atm_iv_rank_percentile(tmp_path, "CF", "2026-11-20", 0.11)
    assert own_stats["sufficient"] is False
    assert own_stats["iv_rank"] is None

    # Live option Bid/Ask WITHOUT simultaneous live_underlying_last/mid must still use option mid
    # (even when settle is None!) and mark quality_state == DEGRADED with warning
    F = 15200.0
    T = 60.0 / 365.25
    legs = []
    for K in (14400, 14800, 15000, 15200, 15400, 15600, 16000):
        for side in ("C", "P"):
            px = american_price(F, float(K), T, 0.02, 0.18, side)
            legs.append(
                {
                    "symbol": f"CF705{side}{K}",
                    "strike": float(K),
                    "side": side,
                    "bid": round(max(1.0, px - 1.0), 2),
                    "ask": round(px + 1.0, 2),
                    "settle": None,  # untraded intraday leg with live two-sided book
                }
            )
    snap_no_live_f = {
        "code": "CF",
        "futures_contract": "CF2705",
        "asof": "2026-12-01",
        "expiry": "2027-01-30",
        "underlying_settle": F,
        "session_state": "intraday",
        "legs": legs,
    }
    surf = build_otm_risk_surface(snap_no_live_f)
    assert surf["ok"] is True
    assert surf["quote_mode"] == "mid_vs_settle_F"
    assert "no_simultaneous_futures_price" in surf["warnings"]
    assert surf["quality_state"] == "DEGRADED"
    assert abs(surf["metrics"]["atm_iv"] - 0.18) < 0.005


# ---------------------------------------------------------------------------
# 4. Three INDEPENDENT O-P1 pricing benchmarks
# ---------------------------------------------------------------------------
def test_op1_benchmark_1_tree_convergence_128_vs_2048() -> None:
    """|V(N=128) - V(N=2048)| <= 0.1 * option_tick across CF, SR, MA strikes and tenors."""
    cases = [
        ("CF", 15500.0, [14200.0, 15000.0, 15500.0, 16000.0, 16800.0], 0.18),
        ("SR", 5200.0, [4800.0, 5050.0, 5200.0, 5350.0, 5600.0], 0.15),
        ("MA", 3160.0, [2800.0, 3050.0, 3160.0, 3300.0, 3550.0], 0.42),
    ]
    for code, F, strikes, iv in cases:
        tick = get_spec(code).option_tick
        tol = 0.1 * tick
        for T in (14.0 / 365.25, 120.0 / 365.25):
            for K in strikes:
                for side in ("C", "P"):
                    p128 = american_price(F, K, T, 0.02, iv, side, steps=128)
                    p2048 = american_price(F, K, T, 0.02, iv, side, steps=2048)
                    assert abs(p128 - p2048) <= tol, (
                        f"{code} {side} K={K} T={T:.3f}: |{p128:.4f}-{p2048:.4f}| > {tol}"
                    )


def test_op1_benchmark_2_barone_adesi_whaley_cross_check() -> None:
    """Cross-check CRR-CV against independent Barone-Adesi & Whaley (1987) analytic approximation."""
    F = 15000.0
    for T in (30.0 / 365.25, 180.0 / 365.25):
        for r in (0.015, 0.035):
            for iv in (0.16, 0.28):
                for K in (13800.0, 14600.0, 15000.0, 15400.0, 16200.0):
                    for side in ("C", "P"):
                        p_crr = american_price(F, K, T, r, iv, side, steps=128)
                        p_baw = _baw_futures_american(F, K, T, r, iv, side)
                        # BAW (1987) quadratic approximation itself has ~O(0.1%-0.3% of EEP) error
                        assert abs(p_crr - p_baw) <= max(1.2, 0.004 * p_baw), (
                            f"BAW mismatch {side} K={K} T={T:.3f} r={r}: CRR={p_crr:.4f} vs BAW={p_baw:.4f}"
                        )


def _snapshot_dte_days(obj: dict) -> int | None:
    dte = obj.get("dte_days")
    if dte is not None:
        try:
            return int(dte)
        except (TypeError, ValueError):
            return None
    if obj.get("expiry") and obj.get("asof"):
        return (
            date.fromisoformat(str(obj["expiry"])[:10])
            - date.fromisoformat(str(obj["asof"])[:10])
        ).days
    return None


def _exchange_iv_benchmark_eligible(obj: dict) -> bool:
    n_ex = sum(
        1
        for lg in (obj.get("legs") or [])
        if lg.get("exchange_iv") is not None and lg.get("settle") is not None
    )
    dte = _snapshot_dte_days(obj)
    # DTE<14 amplifies settle-tick rounding into IV error (tiny vega).
    return bool(n_ex >= 15 and obj.get("underlying_settle") and (dte is None or dte >= 14))


def _exchange_iv_benchmark_preferred(obj: dict) -> bool:
    """Prefer live/bidask-preserved books.

    Pure ``czce_day_gamma_cache`` overwrites can keep option settle + exchange_iv while swapping
    ``underlying_settle`` to a mismatched F, which systematically blows the IV inversion check.
    """
    src = str(obj.get("source") or "")
    n_ba = int(
        obj.get("n_with_bid_ask")
        or (obj.get("quality") or {}).get("n_with_bid_ask")
        or 0
    )
    return obj.get("session_state") == "intraday" or "bidask" in src or n_ba > 0


def test_op1_benchmark_3_czce_official_exchange_iv_and_delta() -> None:
    """Compare O-P1 American IV & Delta against real CZCE clearinghouse published values."""
    snap_root = REPO_ROOT / "data" / "options" / "snapshots"
    for code in ("CF", "SR", "MA"):
        candidates = [
            p
            for p in sorted((snap_root / code).glob("*.json"))
            if p.name != "collect_latest.json"
        ]
        chosen = None
        eligible: list[dict] = []
        for p in reversed(candidates):
            obj = json.loads(p.read_text(encoding="utf-8"))
            if not _exchange_iv_benchmark_eligible(obj):
                continue
            eligible.append(obj)
            if _exchange_iv_benchmark_preferred(obj):
                chosen = obj
                break
        if chosen is None:
            # Settle-only fallback: front-month tenor only (14..45 DTE). Far-month gamma
            # books often carry a mismatched underlying_settle vs exchange_iv.
            for obj in eligible:
                dte = _snapshot_dte_days(obj)
                if dte is not None and 14 <= dte <= 45:
                    chosen = obj
                    break
        assert chosen is not None, f"No snapshot with official CZCE exchange_iv found for {code}"
        F = float(chosen["underlying_settle"])
        exp_s = chosen.get("expiry") or approx_czce_option_expiry_weekday(
            str(chosen["futures_contract"])[-4:]
        ).isoformat()
        T = years_to_expiry(chosen["asof"], exp_s)
        assert T is not None and T > 0
        iv_diffs: list[float] = []
        delta_diffs: list[float] = []
        for lg in chosen["legs"]:
            K = float(lg["strike"])
            px = lg.get("settle")
            ex_iv = lg.get("exchange_iv")
            ex_d = lg.get("delta")
            if not px or not ex_iv or abs(K - F) / F > 0.08:
                continue
            iv = american_implied_vol(float(px), F, K, T, 0.015, lg["side"])
            g = american_greeks(F, K, T, 0.015, iv, lg["side"])
            iv_diffs.append(abs(iv - float(ex_iv)))
            if ex_d is not None:
                delta_diffs.append(abs(float(g["delta"]) - float(ex_d)))
        assert len(iv_diffs) >= 15
        assert statistics.median(iv_diffs) < 0.002  # < 0.20 vol points median error!
        assert max(iv_diffs) < 0.006  # < 0.60 vol points max error across near-ATM band!
        assert statistics.median(delta_diffs) < 0.002


# ---------------------------------------------------------------------------
# 5. Scheduled task XML sanity
# ---------------------------------------------------------------------------
def test_install_tasks_xml_uses_intraday_and_disables_late_start() -> None:
    assert set(TASKS) == {"CTA_Options_Intraday_1430", "CTA_Options_Intraday_1450"}
    xml = task_xml("14:30", "test")
    assert "<StartWhenAvailable>false</StartWhenAvailable>" in xml
    assert "--min-session intraday" in xml
    assert "--dual-month" in xml
    assert "T14:30:00" in xml
