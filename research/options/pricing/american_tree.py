# -*- coding: utf-8 -*-
"""American futures-option pricing via CRR binomial tree + Black-76 control variate (O-P1).

CZCE commodity options (CF, SR, MA, etc.) are American-style options on futures:
- Under the risk-neutral measure Q, futures have zero drift: p = (1 - d) / (u - d).
- Option continuation values are discounted at exp(-r * dt), creating positive early-exercise
  value on ITM calls and puts whenever r > 0.
- Using Hull-White's European-tree control variate:
      V_amer_cv = V_black76_euro + max(0, V_amer_tree(N) - V_euro_tree(N))
  eliminates tree strike-sawtooth error while preserving exact non-negative early-exercise premium.

Research / Shadow only; never writes Path-A formal layer.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from research.options.pricing.black76 import (
    Side,
    _side,
    _validate_inputs,
    black76_delta,
    black76_gamma,
    black76_price,
    black76_theta,
    black76_vega,
)

DEFAULT_STEPS = 128


def _intrinsic(futures: float, strike: float, side_u: str) -> float:
    if side_u == "C":
        return max(0.0, float(futures) - float(strike))
    return max(0.0, float(strike) - float(futures))


def _crr_amer_and_euro(
    futures: float,
    strike: float,
    years: float,
    rate: float,
    iv: float,
    side_u: str,
    steps: int,
) -> tuple[float, float, np.ndarray | None, np.ndarray | None]:
    """Return (V_amer_0, V_euro_0, eep_step1, eep_step2) on an N-step CRR futures tree."""
    n = max(8, int(steps))
    dt = float(years) / n
    u = math.exp(float(iv) * math.sqrt(dt))
    d = 1.0 / u
    denom = u - d
    if denom <= 0.0 or not math.isfinite(denom):
        intr = _intrinsic(futures, strike, side_u)
        return intr, intr * math.exp(-float(rate) * float(years)), None, None
    p = (1.0 - d) / denom
    p = min(max(p, 0.0), 1.0)
    q = 1.0 - p
    df = math.exp(-float(rate) * dt)

    # Terminal futures prices at step n: F * u^(2j - n), j = 0..n
    j = np.arange(n + 1, dtype=np.float64)
    f_nodes = float(futures) * np.power(u, 2.0 * j - n)
    if side_u == "C":
        amer = np.maximum(0.0, f_nodes - float(strike))
    else:
        amer = np.maximum(0.0, float(strike) - f_nodes)
    euro = amer.copy()

    eep_step1: np.ndarray | None = None
    eep_step2: np.ndarray | None = None
    # At step n-1, f_k = F * u^(2k - (n-1)) = f_nodes[:-1] * u
    f_step = f_nodes[:-1] * u
    for step in range(n - 1, -1, -1):
        euro = df * (q * euro[:-1] + p * euro[1:])
        cont = df * (q * amer[:-1] + p * amer[1:])
        if side_u == "C":
            ex = np.maximum(0.0, f_step - float(strike))
        else:
            ex = np.maximum(0.0, float(strike) - f_step)
        amer = np.maximum(cont, ex)
        if step == 2:
            eep_step2 = np.maximum(0.0, amer - euro)
        elif step == 1:
            eep_step1 = np.maximum(0.0, amer - euro)
        if step > 0:
            f_step = f_step[:-1] * u

    return float(amer[0]), float(euro[0]), eep_step1, eep_step2


def american_price(
    futures: float,
    strike: float,
    years: float,
    rate: float,
    iv: float,
    side: Side,
    *,
    steps: int = DEFAULT_STEPS,
    control_variate: bool = True,
) -> float:
    """American futures-option point premium (yuan/ton)."""
    _validate_inputs(futures, strike, years, iv)
    side_u = _side(side)
    intr = _intrinsic(futures, strike, side_u)
    amer_tree, euro_tree, _, _ = _crr_amer_and_euro(
        futures, strike, years, rate, iv, side_u, steps
    )
    if not control_variate:
        return max(intr, amer_tree)
    euro_exact = black76_price(futures, strike, years, rate, iv, side_u)
    eep_tree = max(0.0, amer_tree - euro_tree)
    return max(intr, euro_exact + eep_tree)


def early_exercise_premium(
    futures: float,
    strike: float,
    years: float,
    rate: float,
    iv: float,
    side: Side,
    *,
    steps: int = DEFAULT_STEPS,
) -> float:
    """Non-negative early-exercise value V_american - V_black76_european."""
    _validate_inputs(futures, strike, years, iv)
    amer = american_price(futures, strike, years, rate, iv, side, steps=steps)
    euro = black76_price(futures, strike, years, rate, iv, side)
    return max(0.0, amer - euro)


def american_greeks(
    futures: float,
    strike: float,
    years: float,
    rate: float,
    iv: float,
    side: Side,
    *,
    steps: int = DEFAULT_STEPS,
) -> dict[str, Any]:
    """Hull-White CRR-CV American price + kink-free tree-node Greeks (GPT A5)."""
    _validate_inputs(futures, strike, years, iv)
    side_u = _side(side)
    n = max(8, int(steps))
    dt = float(years) / n
    u = math.exp(float(iv) * math.sqrt(dt))
    d = 1.0 / u
    F = float(futures)

    amer_0, euro_0, eep1, eep2 = _crr_amer_and_euro(
        F, strike, years, rate, iv, side_u, n
    )
    p_euro = black76_price(F, strike, years, rate, iv, side_u)
    eep0 = max(0.0, amer_0 - euro_0)
    p0 = max(_intrinsic(F, strike, side_u), p_euro + eep0)

    d_euro = black76_delta(F, strike, years, rate, iv, side_u)
    g_euro = black76_gamma(F, strike, years, rate, iv)
    t_euro = black76_theta(F, strike, years, rate, iv, side_u)

    if eep1 is not None and eep2 is not None and (u - d) > 1e-12:
        d_eep = float(eep1[1] - eep1[0]) / (F * (u - d))
        delta = d_euro + d_eep
        if side_u == "C":
            delta = min(1.0, max(0.0, delta))
        else:
            delta = max(-1.0, min(0.0, delta))

        du = F * (u * u - 1.0)
        dd = F * (1.0 - d * d)
        h2 = 0.5 * F * (u * u - d * d)
        g_eep = (
            (float(eep2[2] - eep2[1]) / du - float(eep2[1] - eep2[0]) / dd) / h2
            if (du > 1e-12 and dd > 1e-12 and h2 > 1e-12)
            else 0.0
        )
        gamma = max(0.0, g_euro + g_eep)
        theta_eep = float(eep2[1] - eep0) / (2.0 * dt)
        theta_per_year = t_euro + theta_eep
    else:
        delta = d_euro
        gamma = g_euro
        theta_per_year = t_euro

    eps_v = min(1e-3, 0.20 * float(iv))
    if eps_v > 1e-7:
        pv_up = american_price(F, strike, years, rate, iv + eps_v, side_u, steps=n)
        pv_dn = american_price(F, strike, years, rate, max(1e-6, iv - eps_v), side_u, steps=n)
        vega_per_unit = max(0.0, (pv_up - pv_dn) / ((iv + eps_v) - max(1e-6, iv - eps_v)))
    else:
        vega_per_unit = black76_vega(F, strike, years, rate, iv)

    eep = max(0.0, p0 - p_euro)
    return {
        "model": "crr_american_cv",
        "steps": int(steps),
        "price": round(float(p0), 8),
        "european_price": round(float(p_euro), 8),
        "early_exercise_premium": round(float(eep), 8),
        "delta": round(float(delta), 8),
        "gamma": round(float(gamma), 10),
        "vega": round(float(vega_per_unit), 8),
        "vega_per_1pct": round(float(vega_per_unit) * 0.01, 8),
        "theta_per_year": round(float(theta_per_year), 8),
        "theta_per_calendar_day": round(float(theta_per_year) / 365.0, 8),
        "theta_per_trading_day": round(float(theta_per_year) / 252.0, 8),
        "iv": round(float(iv), 8),
        "side": side_u,
        "strike": float(strike),
        "futures": float(futures),
        "years": float(years),
    }


def american_implied_vol(
    premium: float,
    futures: float,
    strike: float,
    years: float,
    rate: float,
    side: Side,
    *,
    steps: int = DEFAULT_STEPS,
    lo: float = 1e-4,
    hi: float = 5.0,
    tol: float = 1e-7,
    max_iter: int = 64,
) -> float:
    """Invert CRR-CV American futures-option price → σ via bisection."""
    if premium <= 0 or not math.isfinite(premium):
        raise ValueError("premium 必须为有限正数")
    if futures <= 0 or strike <= 0 or years <= 0:
        raise ValueError("F、K、T 必须大于 0")
    side_u = _side(side)
    intr = _intrinsic(futures, strike, side_u)
    if premium < intr - 1e-8:
        raise ValueError("premium 低于美式立即行权内在价值")

    p_lo = american_price(futures, strike, years, rate, lo, side_u, steps=steps)
    if abs(premium - p_lo) <= tol:
        return lo
    if premium < p_lo - 1e-8:
        raise ValueError("premium 低于最小波动率对应美式价格（近零时间价值）")

    p_hi = american_price(futures, strike, years, rate, hi, side_u, steps=steps)
    if premium > p_hi + 1e-8:
        raise ValueError("premium 超出最大波动率对应美式价格")

    a, b = lo, hi
    for _ in range(max_iter):
        mid = 0.5 * (a + b)
        pm = american_price(futures, strike, years, rate, mid, side_u, steps=steps)
        if abs(pm - premium) < tol:
            return mid
        if pm < premium:
            a = mid
        else:
            b = mid
    return 0.5 * (a + b)


def deamericanize_quote(
    premium: float,
    futures: float,
    strike: float,
    years: float,
    rate: float,
    side: Side,
    *,
    steps: int = DEFAULT_STEPS,
) -> dict[str, float]:
    """Invert American market quote → σ_amer and return European-equivalent Black-76 price."""
    side_u = _side(side)
    iv = american_implied_vol(
        premium, futures, strike, years, rate, side_u, steps=steps
    )
    euro_px = black76_price(futures, strike, years, rate, iv, side_u)
    eep = max(0.0, float(premium) - float(euro_px))
    d_euro = black76_delta(futures, strike, years, rate, iv, side_u)
    return {
        "iv": float(iv),
        "american_price": float(premium),
        "european_equiv_price": float(euro_px),
        "early_exercise_premium": float(eep),
        "european_delta": float(d_euro),
    }
