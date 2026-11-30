# -*- coding: utf-8 -*-
"""O-P1 De-Americanized OTM Volatility Surface, Skew/Tail Metrics, IV Rank/Pct & Term Structure.

Implements the A1 + A3 Risk Pricing Surface layer on top of CRR-CV American pricing:
1. Timestamp-clean quote selection: pure ``mid(bid,ask)`` against ``live_underlying_last``
   when two-sided quotes are available; otherwise ``settle`` against ``underlying_settle``
   marked ``DEGRADED``. Never mixes intraday mid with EOD settle on the same smile.
2. OTM splice with American de-Americanization: OTM puts (K < F), OTM calls (K > F), and
   ATM average (K == F), filtering inverted or excessively wide wing spreads.
3. Discrete no-arbitrage gate (call-equivalent monotonicity + butterfly convexity):
   if violated beyond tick tolerance, refuses smooth curve fitting and degrades to raw points.
4. Shape-preserving monotone cubic Hermite (PCHIP) interpolation on total variance w(k) = σ²T
   strictly inside observed log-moneyness [k_min, k_max] (no wing extrapolation).
5. Skew & tail metrics: ATM IV, 25D Put/Call IV, 10D Put/Call IV, 25D Risk Reversal,
   25D Butterfly, Downside/Upside Risk Premium, strict separation of IV Rank vs IV Percentile,
   and multi-month IV Term Structure.

Research / Shadow only; never writes Path-A formal layer.
"""
from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path
from typing import Any

from research.options.chain_store import load_chain_series_by_contract
from research.options.pricing.american_tree import DEFAULT_STEPS, deamericanize_quote
from research.options.pricing.black76 import black76_delta
from research.options.specs import get_spec
from research.options.volatility.iv_surface import DEFAULT_RATE, years_to_expiry

SCHEMA = "cta-otm-risk-surface-v1"
MODEL_VERSION = "o_p1_american_otm_v1"


def _pchip_slopes(xs: list[float], ys: list[float]) -> list[float]:
    """Fritsch-Carlson monotone piecewise cubic Hermite slopes."""
    n = len(xs)
    if n < 2:
        return [0.0] * n
    h = [xs[i + 1] - xs[i] for i in range(n - 1)]
    delta = [(ys[i + 1] - ys[i]) / h[i] for i in range(n - 1)]
    if n == 2:
        return [delta[0], delta[0]]

    d = [0.0] * n
    for i in range(1, n - 1):
        if delta[i - 1] * delta[i] <= 0.0:
            d[i] = 0.0
        else:
            w1 = 2.0 * h[i] + h[i - 1]
            w2 = h[i] + 2.0 * h[i - 1]
            d[i] = (w1 + w2) / (w1 / delta[i - 1] + w2 / delta[i])

    # Endpoint slopes (shape-preserving one-sided three-point formula)
    d0 = ((2.0 * h[0] + h[1]) * delta[0] - h[0] * delta[1]) / (h[0] + h[1])
    if d0 * delta[0] <= 0.0:
        d0 = 0.0
    elif delta[0] * delta[1] < 0.0 and abs(d0) > 3.0 * abs(delta[0]):
        d0 = 3.0 * delta[0]
    d[0] = d0

    dn = ((2.0 * h[-1] + h[-2]) * delta[-1] - h[-1] * delta[-2]) / (h[-1] + h[-2])
    if dn * delta[-1] <= 0.0:
        dn = 0.0
    elif delta[-1] * delta[-2] < 0.0 and abs(dn) > 3.0 * abs(delta[-1]):
        dn = 3.0 * delta[-1]
    d[-1] = dn
    return d


def pchip_eval(xs: list[float], ys: list[float], slopes: list[float], x: float) -> float | None:
    """Evaluate PCHIP strictly inside [xs[0], xs[-1]] (returns None outside domain)."""
    n = len(xs)
    if n == 0:
        return None
    if x < xs[0] - 1e-12 or x > xs[-1] + 1e-12:
        return None
    if n == 1 or abs(x - xs[0]) <= 1e-12:
        return ys[0]
    if abs(x - xs[-1]) <= 1e-12:
        return ys[-1]
    for i in range(n - 1):
        if xs[i] <= x <= xs[i + 1]:
            h = xs[i + 1] - xs[i]
            if h <= 1e-15:
                return ys[i]
            t = (x - xs[i]) / h
            t2 = t * t
            t3 = t2 * t
            h00 = 2.0 * t3 - 3.0 * t2 + 1.0
            h10 = t3 - 2.0 * t2 + t
            h01 = -2.0 * t3 + 3.0 * t2
            h11 = t3 - t2
            return h00 * ys[i] + h10 * h * slopes[i] + h01 * ys[i + 1] + h11 * h * slopes[i + 1]
    return None


def check_call_equiv_no_arbitrage(
    nodes: list[dict[str, Any]],
    *,
    futures: float,
    years: float,
    rate: float,
    opt_tick: float = 1.0,
) -> list[str]:
    """Check discrete monotonicity & butterfly convexity on de-Americanized call-equiv curve."""
    if len(nodes) < 3:
        return []
    df = math.exp(-float(rate) * float(years))
    tol_px = max(2.0 * float(opt_tick), 1.5)
    # Convert every OTM node to European Call equivalent via discounted parity: C - P = df*(F - K)
    strikes: list[float] = []
    calls: list[float] = []
    for nd in sorted(nodes, key=lambda r: float(r["strike"])):
        k = float(nd["strike"])
        c_eq = float(nd["call_equiv_price"])
        strikes.append(k)
        calls.append(c_eq)

    violations: list[str] = []
    for i in range(len(strikes) - 1):
        dk = strikes[i + 1] - strikes[i]
        if dk <= 0:
            continue
        dc = calls[i + 1] - calls[i]
        # Call must be non-increasing: C(K_{i+1}) - C(K_i) <= tol_px
        if dc > tol_px:
            violations.append(
                f"call_monotonicity:{strikes[i]:.0f}->{strikes[i+1]:.0f}(+{dc:.2f})"
            )
        # Slope >= -df (allow tick noise)
        if dc / dk < -df - (tol_px / dk):
            violations.append(
                f"call_lower_slope:{strikes[i]:.0f}->{strikes[i+1]:.0f}({dc/dk:.3f})"
            )

    # Butterfly convexity: slope_{i} >= slope_{i-1} - butterfly_tol
    for i in range(1, len(strikes) - 1):
        dk_l = strikes[i] - strikes[i - 1]
        dk_r = strikes[i + 1] - strikes[i]
        if dk_l <= 0 or dk_r <= 0:
            continue
        slope_l = (calls[i] - calls[i - 1]) / dk_l
        slope_r = (calls[i + 1] - calls[i]) / dk_r
        # Equivalent to butterfly value at K_i >= -2*tol_px / avg_dk
        avg_dk = 0.5 * (dk_l + dk_r)
        bf_tol = (3.0 * tol_px) / max(avg_dk, 1.0)
        if slope_r - slope_l < -bf_tol:
            violations.append(
                f"negative_butterfly@{strikes[i]:.0f}(d_slope={slope_r - slope_l:.4f})"
            )
    return violations


def _solve_iv_at_target_delta(
    *,
    target_delta: float,
    side: str,
    futures: float,
    years: float,
    rate: float,
    ks: list[float],
    ws: list[float],
    slopes: list[float],
) -> float | None:
    """Find IV where Black-76 European-equiv delta == target_delta strictly inside observed domain."""
    if len(ks) < 2:
        return None
    side_u = side.upper()
    # Sample dense grid across observed log-moneyness [ks[0], ks[-1]]
    n_grid = 160
    k_lo, k_hi = ks[0], ks[-1]
    if side_u == "P":
        # Restrict to put wing k <= 0.05
        k_hi = min(k_hi, 0.05)
        if k_lo >= k_hi:
            return None
    else:
        k_lo = max(k_lo, -0.05)
        if k_lo >= k_hi:
            return None

    prev_k = None
    prev_diff = None
    for idx in range(n_grid + 1):
        km = k_lo + (k_hi - k_lo) * (idx / n_grid)
        w = pchip_eval(ks, ws, slopes, km)
        if w is None or w <= 0:
            continue
        iv = math.sqrt(w / years)
        strike = futures * math.exp(km)
        d = black76_delta(futures, strike, years, rate, iv, side_u)
        diff = d - target_delta
        if abs(diff) < 1e-6:
            return iv
        if prev_diff is not None and prev_k is not None and diff * prev_diff <= 0.0:
            # Bisect on [prev_k, km]
            a, b = prev_k, km
            fa = prev_diff
            for _ in range(40):
                m = 0.5 * (a + b)
                wm = pchip_eval(ks, ws, slopes, m)
                if wm is None or wm <= 0:
                    break
                iv_m = math.sqrt(wm / years)
                dm = black76_delta(futures, futures * math.exp(m), years, rate, iv_m, side_u) - target_delta
                if abs(dm) < 1e-7:
                    return iv_m
                if fa * dm <= 0.0:
                    b = m
                else:
                    a = m
                    fa = dm
            wm = pchip_eval(ks, ws, slopes, 0.5 * (a + b))
            return math.sqrt(wm / years) if wm and wm > 0 else None
        prev_k = km
        prev_diff = diff
    return None


def build_otm_risk_surface(
    snap: dict[str, Any],
    *,
    rate: float = DEFAULT_RATE,
    steps: int = DEFAULT_STEPS,
    max_rel_spread: float = 0.35,
    max_abs_spread_ticks: float = 80.0,
    min_bidask_legs_for_mid: int = 6,
) -> dict[str, Any]:
    """Build O-P1 de-Americanized OTM surface + skew/tail metrics for one snapshot."""
    code = str(snap.get("code") or "").upper()
    asof = str(snap.get("asof") or "")[:10]
    expiry = snap.get("expiry")
    contract = snap.get("futures_contract")
    years = years_to_expiry(asof, expiry)

    try:
        spec = get_spec(code, include_observe=True)
        opt_tick = float(spec.option_tick)
    except KeyError:
        opt_tick = 1.0

    if years is None:
        return {
            "schema": SCHEMA,
            "model_version": MODEL_VERSION,
            "ok": False,
            "quality_state": "FAIL",
            "surface_tier": "REJECTED_TENOR",
            "code": code,
            "futures_contract": contract,
            "asof": asof,
            "error": "bad_or_expired_tenor",
            "metrics": {},
            "nodes": [],
            "live_trading": False,
            "promote_path_a": False,
        }

    legs = [lg for lg in (snap.get("legs") or []) if isinstance(lg, dict)]
    valid_mid_legs = [
        lg
        for lg in legs
        if lg.get("bid") is not None
        and lg.get("ask") is not None
        and float(lg["bid"]) > 0
        and float(lg["ask"]) >= float(lg["bid"])
    ]
    use_mid = len(valid_mid_legs) >= int(min_bidask_legs_for_mid)
    warnings: list[str] = []
    f_live = snap.get("live_underlying_mid") or snap.get("live_underlying_last")
    if use_mid and f_live is not None:
        quote_mode = "mid"
        f_raw = f_live
    elif use_mid:
        quote_mode = "mid_vs_settle_F"
        f_raw = snap.get("underlying_settle")
        warnings.append("no_simultaneous_futures_price")
    else:
        quote_mode = "settle"
        f_raw = snap.get("underlying_settle")
    if use_mid and snap.get("session_state") not in (None, "intraday"):
        warnings.append(f"capture_session:{snap.get('session_state')}")

    try:
        F = float(f_raw) if f_raw is not None else None
    except (TypeError, ValueError):
        F = None
    if F is None or F <= 0:
        return {
            "schema": SCHEMA,
            "model_version": MODEL_VERSION,
            "ok": False,
            "quality_state": "FAIL",
            "surface_tier": "REJECTED_MISSING_FUTURES",
            "code": code,
            "futures_contract": contract,
            "asof": asof,
            "error": "missing_futures",
            "metrics": {},
            "nodes": [],
            "live_trading": False,
            "promote_path_a": False,
        }

    df = math.exp(-float(rate) * float(years))
    max_abs_spread = float(max_abs_spread_ticks) * opt_tick
    by_strike: dict[float, dict[str, dict[str, Any]]] = {}
    skipped: list[dict[str, Any]] = []

    for lg in legs:
        side = str(lg.get("side") or "").upper()
        if side not in {"C", "P"} or lg.get("strike") is None:
            continue
        K = float(lg["strike"])
        if K <= 0:
            continue
        # OTM selection (allow small 0.5% overlap band near ATM so exact/near ATM averages C & P)
        rel_m = (K - F) / F
        if side == "P" and rel_m > 0.005:
            continue
        if side == "C" and rel_m < -0.005:
            continue

        if quote_mode in {"mid", "mid_vs_settle_F"}:
            bid = lg.get("bid")
            ask = lg.get("ask")
            if bid is None or ask is None:
                skipped.append({"strike": K, "side": side, "reason": "missing_bid_or_ask"})
                continue
            bid_f, ask_f = float(bid), float(ask)
            if bid_f <= 0 or ask_f <= 0 or bid_f > ask_f:
                skipped.append({"strike": K, "side": side, "reason": "invalid_or_inverted_book"})
                continue
            prem = 0.5 * (bid_f + ask_f)
            spread = ask_f - bid_f
            if spread > max_abs_spread and (spread / prem) > float(max_rel_spread):
                skipped.append(
                    {"strike": K, "side": side, "reason": "wide_bid_ask_spread", "spread": spread}
                )
                continue
        else:
            s_px = lg.get("settle") if lg.get("settle") is not None else lg.get("close")
            if s_px is None or float(s_px) <= 0:
                skipped.append({"strike": K, "side": side, "reason": "missing_settle"})
                continue
            prem = float(s_px)
            spread = None

        try:
            deam = deamericanize_quote(prem, F, K, years, rate, side, steps=steps)
        except Exception as exc:  # noqa: BLE001
            skipped.append({"strike": K, "side": side, "reason": f"solver_fail:{str(exc)[:60]}"})
            continue

        euro_px = deam["european_equiv_price"]
        call_eq = euro_px if side == "C" else (euro_px + df * (F - K))
        by_strike.setdefault(K, {})[side] = {
            "strike": K,
            "side": side,
            "log_moneyness": math.log(K / F),
            "american_price": round(prem, 6),
            "european_equiv_price": round(euro_px, 6),
            "early_exercise_premium": round(deam["early_exercise_premium"], 6),
            "call_equiv_price": round(call_eq, 6),
            "iv": round(deam["iv"], 8),
            "european_delta": round(deam["european_delta"], 8),
            "spread": round(spread, 4) if spread is not None else None,
            "quote_mode": quote_mode,
        }

    nodes: list[dict[str, Any]] = []
    for K in sorted(by_strike):
        pair = by_strike[K]
        if "C" in pair and "P" in pair:
            iv_avg = 0.5 * (pair["C"]["iv"] + pair["P"]["iv"])
            c_eq_avg = 0.5 * (pair["C"]["call_equiv_price"] + pair["P"]["call_equiv_price"])
            eep_avg = 0.5 * (
                pair["C"]["early_exercise_premium"] + pair["P"]["early_exercise_premium"]
            )
            nodes.append(
                {
                    "strike": K,
                    "side": "ATM_BLEND",
                    "log_moneyness": math.log(K / F),
                    "american_price": round(
                        0.5 * (pair["C"]["american_price"] + pair["P"]["american_price"]), 6
                    ),
                    "european_equiv_price": round(c_eq_avg, 6),
                    "early_exercise_premium": round(eep_avg, 6),
                    "call_equiv_price": round(c_eq_avg, 6),
                    "iv": round(iv_avg, 8),
                    "quote_mode": quote_mode,
                }
            )
        else:
            only = pair.get("P") or pair.get("C")
            if only:
                nodes.append(only)

    arb_violations = check_call_equiv_no_arbitrage(
        nodes, futures=F, years=years, rate=rate, opt_tick=opt_tick
    )
    has_put_wing = any(float(n["strike"]) < F for n in nodes)
    has_call_wing = any(float(n["strike"]) > F for n in nodes)

    metrics: dict[str, float | None] = {
        "atm_iv": None,
        "put_25d_iv": None,
        "call_25d_iv": None,
        "put_10d_iv": None,
        "call_10d_iv": None,
        "rr_25d": None,
        "bf_25d": None,
        "downside_risk_premium": None,
        "upside_risk_premium": None,
    }

    if arb_violations:
        surface_tier = "RAW_POINTS_ARB_VIOLATION"
        quality_state = "FAIL"
        formal_ok = False
    elif len(nodes) < 4 or not (has_put_wing and has_call_wing):
        surface_tier = "RAW_POINTS_SPARSE"
        quality_state = "DEGRADED"
        formal_ok = len(nodes) > 0
        if nodes:
            nearest = min(nodes, key=lambda n: abs(float(n["log_moneyness"])))
            if abs(float(nearest["log_moneyness"])) <= 0.04:
                metrics["atm_iv"] = round(float(nearest["iv"]), 6)
    else:
        surface_tier = "PCHIP_TOTAL_VARIANCE"
        quality_state = "PASS" if (quote_mode == "mid" and not warnings) else "DEGRADED"
        formal_ok = True
        ks = [float(n["log_moneyness"]) for n in nodes]
        ws = [float(n["iv"]) * float(n["iv"]) * float(years) for n in nodes]
        slopes = _pchip_slopes(ks, ws)

        w_atm = pchip_eval(ks, ws, slopes, 0.0)
        atm_iv = math.sqrt(w_atm / years) if (w_atm is not None and w_atm > 0) else None
        p25 = _solve_iv_at_target_delta(
            target_delta=-0.25,
            side="P",
            futures=F,
            years=years,
            rate=rate,
            ks=ks,
            ws=ws,
            slopes=slopes,
        )
        c25 = _solve_iv_at_target_delta(
            target_delta=0.25,
            side="C",
            futures=F,
            years=years,
            rate=rate,
            ks=ks,
            ws=ws,
            slopes=slopes,
        )
        p10 = _solve_iv_at_target_delta(
            target_delta=-0.10,
            side="P",
            futures=F,
            years=years,
            rate=rate,
            ks=ks,
            ws=ws,
            slopes=slopes,
        )
        c10 = _solve_iv_at_target_delta(
            target_delta=0.10,
            side="C",
            futures=F,
            years=years,
            rate=rate,
            ks=ks,
            ws=ws,
            slopes=slopes,
        )

        metrics["atm_iv"] = round(atm_iv, 6) if atm_iv is not None else None
        metrics["put_25d_iv"] = round(p25, 6) if p25 is not None else None
        metrics["call_25d_iv"] = round(c25, 6) if c25 is not None else None
        metrics["put_10d_iv"] = round(p10, 6) if p10 is not None else None
        metrics["call_10d_iv"] = round(c10, 6) if c10 is not None else None
        if p25 is not None and c25 is not None:
            metrics["rr_25d"] = round(p25 - c25, 6)
        if p25 is not None and c25 is not None and atm_iv is not None:
            metrics["bf_25d"] = round(0.5 * (p25 + c25) - atm_iv, 6)
        if p25 is not None and atm_iv is not None:
            metrics["downside_risk_premium"] = round(p25 - atm_iv, 6)
        if c25 is not None and atm_iv is not None:
            metrics["upside_risk_premium"] = round(c25 - atm_iv, 6)

    dte_days = (date.fromisoformat(str(expiry)[:10]) - date.fromisoformat(asof)).days
    return {
        "schema": SCHEMA,
        "model_version": MODEL_VERSION,
        "ok": formal_ok,
        "quality_state": quality_state,
        "surface_tier": surface_tier,
        "quote_mode": quote_mode,
        "warnings": warnings,
        "session_state": snap.get("session_state"),
        "code": code,
        "futures_contract": contract,
        "asof": asof,
        "expiry": str(expiry)[:10],
        "dte_days": dte_days,
        "years": round(years, 8),
        "futures": F,
        "rate": rate,
        "n_nodes": len(nodes),
        "n_skipped": len(skipped),
        "arbitrage_violations": arb_violations,
        "metrics": metrics,
        "nodes": nodes,
        "skipped": skipped,
        "live_trading": False,
        "promote_path_a": False,
    }


def compute_iv_rank_percentile(
    history_iv: list[float],
    current_iv: float | None,
    *,
    min_obs: int = 10,
) -> dict[str, Any]:
    """Strictly separate IV Rank (range position) vs IV Percentile (empirical CDF < current).

    ``history_iv`` must contain ONLY observations strictly prior to ``asof`` (no lookahead).
    """
    clean = [float(x) for x in history_iv if x is not None and math.isfinite(float(x)) and float(x) > 0]
    n = len(clean)
    if current_iv is None or not math.isfinite(float(current_iv)) or float(current_iv) <= 0:
        return {
            "n_obs": n,
            "sufficient": False,
            "current_iv": None,
            "min_iv": min(clean) if clean else None,
            "max_iv": max(clean) if clean else None,
            "iv_rank": None,
            "iv_percentile": None,
        }
    cur = float(current_iv)
    if n < int(min_obs):
        return {
            "n_obs": n,
            "sufficient": False,
            "current_iv": round(cur, 6),
            "min_iv": round(min(clean), 6) if clean else None,
            "max_iv": round(max(clean), 6) if clean else None,
            "iv_rank": None,
            "iv_percentile": None,
        }
    lo, hi = min(clean), max(clean)
    iv_rank = ((cur - lo) / (hi - lo)) * 100.0 if hi > lo + 1e-12 else 50.0
    iv_rank = min(100.0, max(0.0, iv_rank))
    below = sum(1 for x in clean if x < cur)
    iv_pct = (below / n) * 100.0
    return {
        "n_obs": n,
        "sufficient": True,
        "current_iv": round(cur, 6),
        "min_iv": round(lo, 6),
        "max_iv": round(hi, 6),
        "iv_rank": round(iv_rank, 2),
        "iv_percentile": round(iv_pct, 2),
    }


def load_czce_vw_series(root: Path, code: str) -> list[tuple[str, float]]:
    """Exchange volume-weighted chain IV (``czce_vw``) per day from ``.cache/akshare/option_iv``."""
    iv_dir = Path(root) / ".cache" / "akshare" / "option_iv" / str(code).upper()
    out: list[tuple[str, float]] = []
    if not iv_dir.is_dir():
        return out
    for p in sorted(iv_dir.glob("*.json")):
        ymd = p.stem[:8]
        if not ymd.isdigit():
            continue
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(obj, dict):
            continue
        series = str(obj.get("series") or "czce_vw")
        if series != "czce_vw":
            continue
        try:
            vf = float(obj.get("iv"))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(vf) or vf <= 0:
            continue
        if vf > 3.0:
            vf = vf / 100.0
        out.append((f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}", vf))
    return out


def load_prior_iv_history(
    root: Path,
    code: str,
    *,
    before_asof: str,
    lookback: int = 252,
) -> tuple[list[float], str]:
    """Strictly prior (< before_asof) ``czce_vw`` values; compare only against ``czce_vw`` too."""
    cutoff = str(before_asof)[:10]
    vals = [v for d, v in load_czce_vw_series(root, code) if d < cutoff]
    if vals:
        return vals[-int(lookback) :], "czce_vw"
    return [], "none"


def czce_vw_rank_percentile(
    root: Path,
    code: str,
    asof: str,
    *,
    lookback: int = 252,
    min_obs: int = 10,
) -> dict[str, Any]:
    """IV Rank / Percentile of today's ``czce_vw`` against its own prior history (same definition)."""
    asof_s = str(asof)[:10]
    series = load_czce_vw_series(root, code)
    current = next((v for d, v in series if d == asof_s), None)
    prior = [v for d, v in series if d < asof_s][-int(lookback) :]
    stats = compute_iv_rank_percentile(prior, current, min_obs=min_obs)
    stats["series"] = "czce_vw"
    stats["history_source"] = "czce_vw" if prior else "none"
    if current is None:
        stats["note"] = "czce_vw_missing_for_asof"
    return stats


def own_atm_iv_rank_percentile(
    root: Path,
    code: str,
    asof: str,
    current_atm_iv: float | None,
    *,
    min_obs: int = 60,
    lookback: int = 252,
    rate: float = DEFAULT_RATE,
) -> dict[str, Any]:
    """Rank this repo's de-Americanized ATM IV against prior intraday-stamped snapshots only."""
    asof_s = str(asof)[:10]
    hist: list[float] = []
    for _contract, snaps in sorted(load_chain_series_by_contract(root, code).items()):
        for snap in snaps:
            d = str(snap.get("asof") or "")[:10]
            if not d or d >= asof_s or snap.get("session_state") != "intraday":
                continue
            surf = build_otm_risk_surface(snap, rate=rate)
            atm = (surf.get("metrics") or {}).get("atm_iv")
            if surf.get("quality_state") == "PASS" and atm is not None:
                hist.append(float(atm))
    stats = compute_iv_rank_percentile(hist[-int(lookback) :], current_atm_iv, min_obs=min_obs)
    stats["series"] = "own_otm_atm_intraday"
    stats["note"] = "mixed_tenor_until_constant_maturity"
    return stats


def compute_iv_term_structure(
    root: Path,
    code: str,
    asof: str,
    *,
    rate: float = DEFAULT_RATE,
) -> dict[str, Any]:
    """Compute ATM IV term structure across all alive contract snapshots on ``asof``."""
    code_u = str(code).upper()
    asof_s = str(asof)[:10]
    by_contract = load_chain_series_by_contract(root, code_u)
    tenors: list[dict[str, Any]] = []
    for contract, series in sorted(by_contract.items()):
        for snap in series:
            if str(snap.get("asof") or "")[:10] != asof_s:
                continue
            surf = build_otm_risk_surface(snap, rate=rate)
            atm = (surf.get("metrics") or {}).get("atm_iv")
            if atm is None or surf.get("dte_days") is None:
                continue
            tenors.append(
                {
                    "futures_contract": contract,
                    "expiry": surf.get("expiry"),
                    "dte_days": int(surf["dte_days"]),
                    "atm_iv": float(atm),
                    "quote_mode": surf.get("quote_mode"),
                    "quality_state": surf.get("quality_state"),
                }
            )
    tenors.sort(key=lambda r: int(r["dte_days"]))
    if len(tenors) < 2:
        return {
            "code": code_u,
            "asof": asof_s,
            "n_tenors": len(tenors),
            "structure": "single_month_only" if len(tenors) == 1 else "empty",
            "back_minus_front_iv": None,
            "tenors": tenors,
        }
    slope = float(tenors[1]["atm_iv"]) - float(tenors[0]["atm_iv"])
    if abs(slope) < 0.002:
        structure = "flat"
    elif slope > 0:
        structure = "contango"
    else:
        structure = "backwardation"
    return {
        "code": code_u,
        "asof": asof_s,
        "n_tenors": len(tenors),
        "structure": structure,
        "back_minus_front_iv": round(slope, 6),
        "tenors": tenors,
    }
