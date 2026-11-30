# -*- coding: utf-8 -*-
"""CI cache persistence: sina minute failures must not look like fresh pulls,
and free-source daily rows must reach .cache/history (append-only).

All file writes go to tmp_path; the real .cache is never touched.
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import historical_backtest as hb
import market_data as md
import minute_data as mdata


def _bar(d: str, close: float = 100.0) -> dict:
    return {"date": d, "open": close, "high": close, "low": close, "close": close, "volume": 1.0, "oi": 1.0}


def _minute_bar(dt: str, close: float = 100.0) -> dict:
    return {"datetime": dt, "date": dt[:10], "open": close, "high": close, "low": close,
            "close": close, "volume": 1.0, "hold": 1.0, "source": "x"}


# ---- minute: failure classification -------------------------------------------

def test_sina_failure_note_classification():
    assert mdata._is_sina_failure_note("sina 失败，用旧缓存：timeout") is True
    assert mdata._is_sina_failure_note("sina 失败：timeout") is True
    assert mdata._is_sina_failure_note("sina 空响应，用旧缓存") is True
    assert mdata._is_sina_failure_note("sina 空响应") is True
    assert mdata._is_sina_failure_note("sina 无有效分钟行") is True
    assert mdata._is_sina_failure_note("sina CF2701 15m n=1023") is False
    assert mdata._is_sina_failure_note("sina-cache CF2701_15_sina.json") is False


# ---- minute: ensure_minute_for_code fallbacks ----------------------------------

def _stub_minute(monkeypatch, sina_result, em_result, em_calls=None):
    monkeypatch.setattr(mdata, "resolve_dominant_contract", lambda root, code: {"symbol": "CF2701", "source": "t", "oi": 1})
    monkeypatch.setattr(mdata, "exchange_for_code", lambda root, code: "CZCE")
    monkeypatch.setattr(mdata, "fetch_minute_bars_sina", lambda *a, **k: sina_result)

    def _em(*a, **k):
        if em_calls is not None:
            em_calls.append(1)
        return em_result

    monkeypatch.setattr(mdata, "fetch_minute_bars_em", _em)


def test_fresh_sina_is_not_stale_and_skips_em(monkeypatch, tmp_path):
    fresh = [_minute_bar("2026-11-27 15:00:00")]
    calls: list[int] = []
    _stub_minute(monkeypatch, (fresh, "sina CF2701 15m n=1"), ([], "东财空"), em_calls=calls)
    pack = mdata.ensure_minute_for_code(tmp_path, "CF", "15", verify_em=False)
    assert pack["source"] == "sina"
    assert pack["stale"] is False
    assert calls == []  # verify_em False and sina fresh -> no EM call


def test_stale_sina_falls_back_to_em(monkeypatch, tmp_path):
    stale = [_minute_bar("2026-11-25 15:00:00")]
    em = [_minute_bar("2026-11-27 15:00:00")]
    _stub_minute(monkeypatch, (stale, "sina 失败，用旧缓存：timeout"), (em, "东财 CF n=1"))
    pack = mdata.ensure_minute_for_code(tmp_path, "CF", "15")
    assert pack["source"] == "em"
    assert pack["stale"] is False
    assert pack["bars"] == em
    assert "sina 未更新" in pack["note"]


def test_stale_sina_and_em_failed_is_marked_stale(monkeypatch, tmp_path):
    stale = [_minute_bar("2026-11-25 15:00:00")]
    _stub_minute(monkeypatch, (stale, "sina 失败，用旧缓存：timeout"), ([], "东财失败：x"))
    pack = mdata.ensure_minute_for_code(tmp_path, "CF", "15")
    assert pack["ok"] is True
    assert pack["source"] == "sina"
    assert pack["stale"] is True


def test_refresh_counts_stale_as_fail_not_ok(monkeypatch, tmp_path):
    def _fake_ensure(root, code, period, *, force, verify_em):
        return {"ok": True, "bars": [_minute_bar("2026-11-25 15:00:00")], "source": "sina",
                "symbol": f"{code}2701", "note": "sina 失败，用旧缓存：x", "stale": True}

    monkeypatch.setattr(mdata, "ensure_minute_for_code", _fake_ensure)
    summary = mdata.refresh_universe_minutes(tmp_path, ["CF"], periods=("15",))
    assert summary["ok"] == 0
    assert summary["fail"] == 1
    assert summary["stale"] == 1
    assert summary["rows"][0]["stale"] is True


# ---- history: free-source rows persist, append-only ----------------------------

def test_free_only_fetch_appends_only_newer_rows(monkeypatch, tmp_path):
    expected = md.latest_expected_session_date()
    # Cache ends two sessions before expected; free source covers through expected.
    cache_last = expected - timedelta(days=2)
    hist_dir = tmp_path / ".cache" / "history"
    hist_dir.mkdir(parents=True)
    cached = [_bar((cache_last - timedelta(days=i)).isoformat(), 90 + i) for i in range(200, -1, -1)]
    (hist_dir / "CF0.json").write_text(json.dumps(cached, ensure_ascii=False), encoding="utf-8")
    free = [_bar((expected - timedelta(days=i)).isoformat(), 100 + i) for i in range(220, -1, -1)]

    monkeypatch.setattr(hb, "ROOT", tmp_path)
    monkeypatch.setattr(md, "ROOT", tmp_path)
    monkeypatch.setattr(md, "load_free_bars", lambda code: (list(free), {"source": "sina", "sina_n": len(free)}))
    monkeypatch.setattr(md, "fill_main_with_tqsdk", lambda code, bars, **kw: (bars, {"tqsdk": False}))
    monkeypatch.setattr(hb, "_fetch_ifind_recent_history", lambda *a, **k: [])
    monkeypatch.setattr(hb, "_fetch_ifind_history", lambda *a, **k: [])

    recorded: list[list[dict]] = []
    monkeypatch.setattr(md, "save_chart_history", lambda code, bars, **kw: recorded.append(list(bars)) or None)

    bars, meta = hb.fetch_history({"code": "CF", "name": "棉花", "ticker": "CFZL.ZCE"}, n=120)
    assert meta.get("chart_appended", 0) > 0
    assert len(recorded) == 1
    passed = recorded[0]
    assert passed, "expected newer rows to be persisted"
    cache_last_iso = cache_last.isoformat()
    assert all(b["date"] > cache_last_iso for b in passed), "must not pass rows already in cache"
    assert passed[-1]["date"] == expected.isoformat()


# ---- akshare rename: futures_zh_minute_sina -> futures_zh_min_sina -------------

def _fake_minute_frame():
    import pandas as pd

    return pd.DataFrame(
        {
            "datetime": ["2026-11-27 14:45:00", "2026-11-27 15:00:00"],
            "open": [1.0, 2.0],
            "high": [1.0, 2.0],
            "low": [1.0, 2.0],
            "close": [1.0, 2.0],
            "volume": [1.0, 1.0],
            "hold": [1.0, 1.0],
        }
    )


def test_sina_minute_uses_new_akshare_name(monkeypatch, tmp_path):
    import types

    fake = types.SimpleNamespace(futures_zh_min_sina=lambda symbol, period: _fake_minute_frame())
    monkeypatch.setitem(__import__("sys").modules, "akshare", fake)
    bars, note = mdata.fetch_minute_bars_sina("CF2701", "15", root=tmp_path, force=True)
    assert len(bars) == 2
    assert note.startswith("sina CF2701")


def test_sina_minute_falls_back_to_old_akshare_name(monkeypatch, tmp_path):
    import types

    fake = types.SimpleNamespace(futures_zh_minute_sina=lambda symbol, period: _fake_minute_frame())
    monkeypatch.setitem(__import__("sys").modules, "akshare", fake)
    bars, _ = mdata.fetch_minute_bars_sina("CF2701", "15", root=tmp_path, force=True)
    assert len(bars) == 2


def test_sina_minute_missing_both_names_is_failure(monkeypatch, tmp_path):
    import types

    monkeypatch.setitem(__import__("sys").modules, "akshare", types.SimpleNamespace())
    bars, note = mdata.fetch_minute_bars_sina("CF2701", "15", root=tmp_path, force=True)
    assert bars == []
    assert note.startswith("sina 失败")
