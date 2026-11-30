# -*- coding: utf-8 -*-
"""CZCE capture-time classification for live option books (F1d).

A live Bid/Ask snapshot only counts as a sample when it was captured while the
exchange was trading. Exchange holidays are not modelled: a weekday holiday shows
up as a stale underlying quote (``quote_lag_s`` large) and is classified ``stale_quote``.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

TZ_SH = ZoneInfo("Asia/Shanghai")

# CZCE day session (CST minutes since midnight); the 10:15–10:30 break is excluded.
DAY_WINDOWS = ((9 * 60, 10 * 60 + 15), (10 * 60 + 30, 11 * 60 + 30), (13 * 60 + 30, 15 * 60))
# CF / SR / MA night session; book belongs to the next trading day.
NIGHT_WINDOW = (21 * 60, 23 * 60)
MAX_QUOTE_LAG_S = 300.0

COUNTABLE_STATES = frozenset({"intraday"})
_RANK = {"intraday": 3, "night_session": 2, "post_close": 1, "pre_open": 1, "any": 0}
NEAR_EXPIRY_DTE_DAYS = 7


def session_rank(state: str | None) -> int:
    return _RANK.get(str(state or ""), 0)


def _next_weekday(d: date) -> date:
    n = d + timedelta(days=1)
    while n.weekday() >= 5:
        n += timedelta(days=1)
    return n


def _as_cst(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=TZ_SH)
    return dt.astimezone(TZ_SH)


def classify_capture(
    captured_at: datetime,
    quote_time: datetime | None = None,
    *,
    max_quote_lag_s: float = MAX_QUOTE_LAG_S,
) -> dict[str, Any]:
    """Return ``session_state`` / ``trading_day`` / ``quote_lag_s`` for one capture."""
    cap = _as_cst(captured_at)
    qt = _as_cst(quote_time) if quote_time is not None else None
    lag = abs((cap - qt).total_seconds()) if qt is not None else None
    d = cap.date()
    minutes = cap.hour * 60 + cap.minute

    if cap.weekday() >= 5:
        state, tday = "non_trading", None
    elif any(lo <= minutes < hi for lo, hi in DAY_WINDOWS):
        state, tday = "intraday", d
    elif NIGHT_WINDOW[0] <= minutes < NIGHT_WINDOW[1]:
        state, tday = "night_session", _next_weekday(d)
    elif minutes >= 15 * 60:
        state, tday = "post_close", d
    else:
        state, tday = "pre_open", d

    if state in {"intraday", "night_session"} and lag is not None and lag > float(max_quote_lag_s):
        state = "stale_quote"

    return {
        "session_state": state,
        "trading_day": tday.isoformat() if tday else None,
        "captured_at": cap.isoformat(timespec="seconds"),
        "quote_time": qt.isoformat(timespec="seconds") if qt is not None else None,
        "quote_lag_s": round(lag, 1) if lag is not None else None,
    }


def is_near_expiry(snap: dict[str, Any] | None, *, dte_limit: int = NEAR_EXPIRY_DTE_DAYS) -> bool:
    """True when snapshot is within ``dte_limit`` calendar days of option expiry (excluded from F2a gate)."""
    if not snap:
        return False
    if snap.get("near_expiry") is True:
        return True
    asof_s = str(snap.get("asof") or "")[:10]
    exp_s = str(snap.get("expiry") or "")[:10]
    if len(asof_s) == 10 and len(exp_s) == 10:
        try:
            dte = (date.fromisoformat(exp_s) - date.fromisoformat(asof_s)).days
            return dte <= int(dte_limit)
        except ValueError:
            return False
    return False


def is_countable(snap: dict[str, Any] | None) -> bool:
    """Gate counting: only snapshots explicitly stamped as intraday captures and not near-expiry."""
    return (
        bool(snap)
        and str(snap.get("session_state") or "") in COUNTABLE_STATES
        and not is_near_expiry(snap)
    )
