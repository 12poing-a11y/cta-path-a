# -*- coding: utf-8 -*-
"""T2.5c: free-source path may refresh only the same-day row when cache already ends there.

Historical rows (< expected session) must stay append-only; rows newer than the cache are appended.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

import historical_backtest as hb
import market_data as md


def _bar(d: str, close: float) -> dict:
    return {
        "date": d,
        "open": close - 1.0,
        "high": close + 2.0,
        "low": close - 2.0,
        "close": close,
        "volume": 1000.0,
        "open_interest": 5000.0,
        "settle": close,
    }


def _run_fetch(monkeypatch, tmp_path, cached: list[dict], free: list[dict]):
    hist_dir = tmp_path / ".cache" / "history"
    hist_dir.mkdir(parents=True)
    (hist_dir / "CF0.json").write_text(json.dumps(cached, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(hb, "ROOT", tmp_path)
    monkeypatch.setattr(md, "ROOT", tmp_path)
    monkeypatch.setattr(md, "load_free_bars", lambda code: (list(free), {"source": "sina", "sina_n": len(free)}))
    monkeypatch.setattr(md, "fill_main_with_tqsdk", lambda code, bars, **kw: (bars, {"tqsdk": False}))
    monkeypatch.setattr(hb, "_fetch_ifind_recent_history", lambda *a, **k: [])
    monkeypatch.setattr(hb, "_fetch_ifind_history", lambda *a, **k: [])

    recorded: list[list[dict]] = []
    monkeypatch.setattr(md, "save_chart_history", lambda code, bars, **kw: recorded.append(list(bars)) or None)

    _bars, meta = hb.fetch_history({"code": "CF", "name": "棉花", "ticker": "CFZL.ZCE"}, n=120)
    return meta, recorded


def test_same_day_snapshot_is_refreshed_by_final_close(monkeypatch, tmp_path):
    """Cache already ends at expected session (early intraday snapshot); free source has final close."""
    expected = md.latest_expected_session_date()
    exp_iso = expected.isoformat()
    prev_iso = (expected - timedelta(days=1)).isoformat()

    history_days = [(expected - timedelta(days=i)).isoformat() for i in range(1, 221)][::-1]
    cached = [_bar(d, 100.0 + i) for i, d in enumerate(history_days)]
    cached.append(_bar(exp_iso, 150.0))  # stale intraday snapshot for expected day

    free = [_bar(d, 100.0 + i) for i, d in enumerate(history_days)]
    free.append(_bar(exp_iso, 155.5))  # final close from free source

    meta, recorded = _run_fetch(monkeypatch, tmp_path, cached, free)

    assert len(recorded) == 1
    passed = recorded[0]
    assert [b["date"] for b in passed] == [exp_iso], "only the same-day row may be refreshed"
    assert passed[0]["close"] == 155.5
    assert all(b["date"] >= exp_iso for b in passed)
    assert all(b["date"] != prev_iso for b in passed)
    assert meta.get("chart_appended") == 1


def test_historical_row_never_rewritten_by_free_source(monkeypatch, tmp_path):
    """Even if free source disagrees with cache on an older date, that row is not passed back."""
    expected = md.latest_expected_session_date()
    exp_iso = expected.isoformat()
    prev_iso = (expected - timedelta(days=1)).isoformat()

    history_days = [(expected - timedelta(days=i)).isoformat() for i in range(1, 221)][::-1]
    cached = [_bar(d, 100.0 + i) for i, d in enumerate(history_days)]
    cached.append(_bar(exp_iso, 150.0))

    free = [_bar(d, 100.0 + i) for i, d in enumerate(history_days)]
    free[-1] = _bar(prev_iso, 999.0)  # conflicting older value
    free.append(_bar(exp_iso, 155.5))

    meta, recorded = _run_fetch(monkeypatch, tmp_path, cached, free)

    assert len(recorded) == 1
    assert [b["date"] for b in recorded[0]] == [exp_iso]
    assert all(b["date"] != prev_iso for b in recorded[0])


def test_cache_behind_expected_still_appends_only_newer(monkeypatch, tmp_path):
    """Unchanged behaviour when cache ends before expected: only rows newer than cache are appended."""
    expected = md.latest_expected_session_date()
    exp_iso = expected.isoformat()
    cache_last_d = expected - timedelta(days=2)
    cache_last = cache_last_d.isoformat()
    mid_iso = (expected - timedelta(days=1)).isoformat()

    cached_days = [(cache_last_d - timedelta(days=i)).isoformat() for i in range(0, 220)][::-1]
    cached = [_bar(d, 100.0 + i) for i, d in enumerate(cached_days)]
    free_days = [(expected - timedelta(days=i)).isoformat() for i in range(0, 221)][::-1]
    free = [_bar(d, 100.0 + i) for i, d in enumerate(free_days)]

    meta, recorded = _run_fetch(monkeypatch, tmp_path, cached, free)

    assert len(recorded) == 1
    dates = [b["date"] for b in recorded[0]]
    assert dates, "expected newer rows to be persisted"
    assert all(d > cache_last for d in dates)
    assert mid_iso in dates and exp_iso in dates
    assert dates[-1] == exp_iso
