# -*- coding: utf-8 -*-
"""O-P2 (narrowed): single-lot futures hedge cost card x price/IV shock matrix, plus a
dynamic delta-hedge replication study. Read-only research artifact.

Hard fence: no Path-A formal writes (paper_book / formal BT / seats); no RBU (needs a
user-defined risk budget); no trade instructions (live_trading=False, promote_path_a=False).

Pricing uses the O-P1 American CRR tree (`american_price`) for the card; the replication study
uses European Black-76 (documented bias: ignores early-exercise value).
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from research.options.chain_store import list_snapshot_dates, load_snapshot
from research.options.pricing.american_tree import american_greeks, american_price
from research.options.pricing.black76 import black76_delta, black76_price
from research.options.specs import get_spec
from research.options.volatility.iv_surface import build_iv_surface

SCHEMA = "cta-options-op2-v1"
OUT_REL = Path("data") / "options" / "op2" / "op2_latest.json"
DEFAULT_CODES = ("CF", "SR", "MA")
STRIKE_PCTS = (0.0, 0.03, 0.05, 0.10)  # protective strike distance below(long)/above(short) F
SHOCK_F = (-0.10, -0.05, -0.03, -0.01, 0.0, 0.01, 0.03, 0.05, 0.10)
SHOCK_IV = (-0.05, 0.0, 0.05, 0.10)  # absolute vol points
HORIZON_DAYS = 5
MIN_OK_POINTS = 6
SUCCESS_BAND = 0.25  # |hedge error| <= 25% of ATM premium
DAILY_HISTORY = {"CF": Path("data") / "cotton" / "cf0_daily_20211112_20261111.csv"}


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- cost card


def _hedge_side(direction: str) -> tuple[str, float]:
    """long futures -> protective put below F; short futures -> protective call above F."""
    d = direction.lower()
    if d == "long":
        return "P", -1.0
    if d == "short":
        return "C", 1.0
    raise ValueError("direction must be long|short")


def _nearest_point(points: list[dict[str, Any]], side: str, target_k: float) -> dict[str, Any] | None:
    cand = [
        p
        for p in points
        if p.get("status") == "OK" and p.get("iv") is not None and str(p.get("side")).upper() == side
    ]
    if not cand:
        return None
    return min(cand, key=lambda p: abs(float(p["strike"]) - target_k))


def _entry_premium(point: dict[str, Any], leg_by_sym: dict[str, dict[str, Any]], model: float, tick: float):
    """Buy price: live ask when two-sided; else model value + 1 option tick (conservative)."""
    leg = leg_by_sym.get(str(point.get("symbol")))
    if leg and leg.get("bid") and leg.get("ask") and float(leg["ask"]) >= float(leg["bid"]) > 0:
        return float(leg["ask"]), "ask"
    return model + tick, "model_plus_tick"


def hedge_cost_card(
    snap: dict[str, Any],
    *,
    direction: str = "long",
    rate: float = 0.02,
    horizon_days: int = HORIZON_DAYS,
    strike_pcts: Sequence[float] = STRIKE_PCTS,
    shock_f: Sequence[float] = SHOCK_F,
    shock_iv: Sequence[float] = SHOCK_IV,
) -> dict[str, Any]:
    side, sign = _hedge_side(direction)
    surf = build_iv_surface(snap, rate=rate)
    if not surf.get("ok"):
        return {"ok": False, "error": surf.get("error") or "surface_empty", "direction": direction}
    F = float(surf["futures"])
    years = float(surf["years"])
    pts = surf.get("points") or []
    n_ok_side = sum(1 for p in pts if p.get("status") == "OK" and str(p.get("side")).upper() == side)
    if n_ok_side < MIN_OK_POINTS // 2:
        return {"ok": False, "error": "too_few_ok_points", "direction": direction, "n_ok_side": n_ok_side}
    code = str(snap.get("code") or "")
    spec = get_spec(code)
    mult = float(spec.multiplier)
    tick = float(spec.option_tick)
    leg_by_sym = {str(l.get("symbol")): l for l in snap.get("legs") or []}
    h_years = min(horizon_days / 252.0, years * 0.8)
    years_after = max(years - h_years, 1e-6)
    notional = F * mult

    rows: list[dict[str, Any]] = []
    for pct in strike_pcts:
        pt = _nearest_point(pts, side, F * (1.0 + sign * pct))
        if pt is None:
            continue
        K = float(pt["strike"])
        iv = float(pt["iv"])
        model = float(american_price(F, K, years, rate, iv, side))
        entry, basis = _entry_premium(pt, leg_by_sym, model, tick)
        g = american_greeks(futures=F, strike=K, years=years, rate=rate, iv=iv, side=side)
        cost_cny = entry * mult
        floor_pts = abs(F - K) + entry  # worst-case per-ton loss at expiry (futures to strike + premium)
        matrix: list[dict[str, Any]] = []
        for dv in shock_iv:
            iv_s = max(iv + dv, 0.01)
            row_vals = []
            for sf in shock_f:
                Fs = F * (1.0 + sf)
                val = float(american_price(Fs, K, years_after, rate, iv_s, side))
                fut_pnl = (Fs - F) * mult * (1.0 if direction == "long" else -1.0)
                net = fut_pnl + (val - entry) * mult
                row_vals.append(round(net, 1))
            matrix.append({"iv_shock": dv, "net_pnl_cny_by_price_shock": row_vals})
        rows.append(
            {
                "strike_pct_from_F": pct,
                "strike": K,
                "iv": round(iv, 4),
                "premium_model": round(model, 2),
                "entry_premium": round(entry, 2),
                "entry_basis": basis,
                "cost_cny_per_lot": round(cost_cny, 1),
                "cost_pct_notional": round(cost_cny / notional, 5),
                "cost_bps_notional": round(10000 * cost_cny / notional, 1),
                "breakeven_move_pct": round(entry / F, 5),
                "max_loss_floor_cny_per_lot": round(floor_pts * mult, 1),
                "max_loss_floor_pct": round(floor_pts / F, 5),
                "delta": round(float(g.get("delta", float("nan"))), 4),
                "theta_cny_per_trading_day": round(float(g["theta_per_trading_day"]) * mult, 2)
                if g.get("theta_per_trading_day") is not None
                else None,
                "matrix": matrix,
            }
        )
    return {
        "ok": bool(rows),
        "direction": direction,
        "hedge_side": side,
        "code": code,
        "futures_contract": snap.get("futures_contract"),
        "asof": snap.get("asof"),
        "futures": F,
        "years": round(years, 5),
        "horizon_days": horizon_days,
        "horizon_years_used": round(h_years, 5),
        "multiplier": mult,
        "notional_cny": round(notional, 1),
        "shock_f": list(shock_f),
        "shock_iv": list(shock_iv),
        "quality": surf.get("quality"),
        "session_state": snap.get("session_state") or "unstamped",
        "warnings": list(surf.get("warnings") or []),
        "rows": rows,
        "model": "american_crr_cv",
    }


# ----------------------------------------------------- dynamic replication


def dynamic_hedge_replication(
    prices: Sequence[float],
    *,
    t_days: int = 60,
    strike_pct: float = 0.0,
    vol_mode: str = "lb60",
    rebal_days: int = 1,
    trade_cost: float = 0.0,
    rate: float = 0.02,
    start_step: int = 5,
    side: str = "P",
    success_band: float = SUCCESS_BAND,
) -> dict[str, Any]:
    """Short a Black-76 option, delta-hedge with futures; error normalized by ATM premium.

    vol_mode: lb20 / lb60 (trailing realized vol; real-time knowable) | oracle (look-ahead upper bound).
    `trade_cost` is per-ton cost per unit of futures traded (e.g. 1 futures tick).
    """
    F = [float(x) for x in prices if x is not None and not math.isnan(float(x))]
    n = len(F)
    lr = [math.log(F[i + 1] / F[i]) for i in range(n - 1)]

    def _std(a: list[float]) -> float:
        m = sum(a) / len(a)
        return math.sqrt(sum((x - m) ** 2 for x in a) / max(len(a) - 1, 1))

    errs: list[float] = []
    for i0 in range(60, n - t_days - 1, start_step):
        path = F[i0 : i0 + t_days + 1]
        if vol_mode == "lb20":
            w = lr[max(0, i0 - 20) : i0]
            need = 15
        elif vol_mode == "lb60":
            w = lr[max(0, i0 - 60) : i0]
            need = 40
        elif vol_mode == "oracle":
            w = [math.log(path[k + 1] / path[k]) for k in range(t_days)]
            need = 2
        else:
            raise ValueError("vol_mode")
        if len(w) < need:
            continue
        sig = max(_std(w) * math.sqrt(252.0), 0.05)
        K = path[0] * (1.0 + strike_pct)
        T0 = t_days / 252.0
        prem = black76_price(path[0], K, T0, rate, sig, side)
        atm = black76_price(path[0], path[0], T0, rate, sig, side)
        pos = cash = costs = 0.0
        for t in range(t_days):
            if t % rebal_days == 0:
                d = black76_delta(path[t], K, (t_days - t) / 252.0, rate, sig, side)
                trade = d - pos
                cash -= trade * path[t]
                costs += abs(trade) * trade_cost
                pos = d
        cash += pos * path[-1]
        pay = max(0.0, K - path[-1]) if side == "P" else max(0.0, path[-1] - K)
        errs.append((prem - pay + cash - costs) / atm)
    if not errs:
        return {"n": 0}
    errs_s = sorted(errs)
    m = sum(errs) / len(errs)
    sd = _std(errs) if len(errs) > 1 else 0.0
    q5 = errs_s[int(0.05 * (len(errs_s) - 1))]
    return {
        "n": len(errs),
        "n_eff_nonoverlap": max(1, int(len(errs) * start_step / t_days)),
        "mean_err": round(m, 4),
        "std_err": round(sd, 4),
        "p_within_band": round(sum(1 for e in errs if abs(e) <= success_band) / len(errs), 4),
        "p_ge0": round(sum(1 for e in errs if e >= 0) / len(errs), 4),
        "p5": round(q5, 4),
        "worst": round(errs_s[0], 4),
    }


def load_daily_settle(root: Path, code: str) -> list[float] | None:
    rel = DAILY_HISTORY.get(code.upper())
    if rel is None or not (Path(root) / rel).is_file():
        return None
    import csv

    out: list[float] = []
    with open(Path(root) / rel, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            try:
                v = float(r.get("settle") or "nan")
            except ValueError:
                continue
            if not math.isnan(v) and v > 0:
                out.append(v)
    return out


def replication_table(prices: Sequence[float], *, tick_cost: float, success_band: float = SUCCESS_BAND):
    rows = []
    for strike_pct, lab in ((0.0, "ATM"), (-0.05, "OTM5")):
        for vm in ("lb20", "lb60", "oracle"):
            for rebal in (1, 2, 5):
                for cost in (0.0, tick_cost):
                    r = dynamic_hedge_replication(
                        prices,
                        strike_pct=strike_pct,
                        vol_mode=vm,
                        rebal_days=rebal,
                        trade_cost=cost,
                        success_band=success_band,
                    )
                    rows.append({"strike": lab, "vol_mode": vm, "rebal_days": rebal, "trade_cost": cost, **r})
    return rows


# ------------------------------------------------------------------ report


def build_op2_report(
    root: Path,
    *,
    codes: Sequence[str] | None = None,
    asof: str | None = None,
    rate: float = 0.02,
    write: bool = True,
) -> dict[str, Any]:
    root = Path(root)
    products: list[dict[str, Any]] = []
    for code in [c.upper() for c in (codes or DEFAULT_CODES)]:
        dates = list_snapshot_dates(root, code)
        if asof:
            dates = [d for d in dates if d <= str(asof)[:10]]
        snap = None
        used = None
        for d in reversed(dates[-5:]):
            s = load_snapshot(root, code, d)
            if s is None:
                continue
            surf = build_iv_surface(s, rate=rate)
            n_ok = sum(1 for p in surf.get("points") or [] if p.get("status") == "OK")
            if surf.get("ok") and n_ok >= MIN_OK_POINTS:
                snap, used = s, d
                break
        if snap is None:
            products.append({"code": code, "ok": False, "error": "no_usable_snapshot"})
            continue
        cards = {dr: hedge_cost_card(snap, direction=dr, rate=rate) for dr in ("long", "short")}
        prod: dict[str, Any] = {"code": code, "ok": any(c.get("ok") for c in cards.values()), "asof": used, "cards": cards}
        prices = load_daily_settle(root, code)
        if prices:
            tick = float(get_spec(code).futures_tick)
            prod["replication"] = {
                "history": str(DAILY_HISTORY[code]).replace("\\", "/"),
                "n_days": len(prices),
                "t_days": 60,
                "success_band": SUCCESS_BAND,
                "tick_cost_per_ton": tick,
                "model": "black76_european_short_option_delta_hedge",
                "caveats": [
                    "overlapping_windows_n_eff_small",
                    "continuous_contract_roll_jumps_included",
                    "no_historical_market_iv_vol_forecast_error_only",
                    "european_bias_ignores_early_exercise",
                ],
                "rows": replication_table(prices, tick_cost=tick),
            }
        else:
            prod["replication"] = {"ok": False, "error": "no_daily_history"}
        products.append(prod)
    report = {
        "schema": SCHEMA,
        "built_at": _iso_now(),
        "n_ok": sum(1 for p in products if p.get("ok")),
        "products": products,
        "rbu": "not_defined_needs_user_risk_budget",
        "live_trading": False,
        "promote_path_a": False,
        "note": "research_only_no_trade_instructions",
    }
    if write:
        out = root / OUT_REL
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        report["path"] = str(OUT_REL).replace("\\", "/")
    return report


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="O-P2 hedge cost card + replication (read-only)")
    ap.add_argument("--root", default=".")
    ap.add_argument("--codes", default="CF,SR,MA")
    ap.add_argument("--asof", default=None)
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    rep = build_op2_report(Path(a.root), codes=[c for c in a.codes.split(",") if c], asof=a.asof, write=not a.no_write)
    print(json.dumps({"n_ok": rep["n_ok"], "path": rep.get("path"), "live_trading": False, "promote_path_a": False}))
    return 0 if rep["n_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
