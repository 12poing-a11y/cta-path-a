# -*- coding: utf-8 -*-
"""TDD regression tests for RISK-OPEN (desk/local_bars.py & downstream open handling)."""
from __future__ import annotations

import json
import logging
import math
from datetime import date, timedelta
from pathlib import Path

import pytest

from desk.chart_board import _bars_frame
from desk.local_bars import load_local_bars
from desk.tech_score import _ohlc_frame
from research.arbitrage_backtest import backtest_pair
from research.arbitrage_volatility import align_pair_bars


def _write_history(root: Path, code: str, rows: list[dict]) -> Path:
    p = root / ".cache" / "history" / f"{code}0.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return p


def _synthetic_pair_series(n: int = 160, *, include_open: bool = True) -> tuple[list[dict], list[dict]]:
    """Deterministic cointegrated pair with strong mean-reverting z swings and distinct open != close."""
    start = date(2025, 1, 2)
    ba: list[dict] = []
    bb: list[dict] = []
    d = start
    idx = 0
    while len(ba) < n:
        if d.weekday() < 5:
            # Base trend + sharp spikes so rolling spread |z| reliably crosses z_enter=1.5 and reverts
            base = 3000.0 + 3.0 * idx + 40.0 * math.sin(idx * 0.17)
            spike = 0.0
            if idx in (95, 96, 125, 126):
                spike = 180.0
            elif idx in (110, 111, 140, 141):
                spike = -180.0
            ca = round(base + spike + 5.0 * math.cos(idx * 0.7), 2)
            cb = round(base, 2)
            # Distinct open (gap vs prior close & body != 0)
            oa = round(ca - 25.0, 2)
            ob = round(cb + 20.0, 2)
            ra = {
                "date": d.isoformat(),
                "high": max(ca, oa) + 15.0,
                "low": min(ca, oa) - 15.0,
                "close": ca,
                "volume": 10000.0,
                "open_interest": 50000.0,
            }
            rb = {
                "date": d.isoformat(),
                "high": max(cb, ob) + 15.0,
                "low": min(cb, ob) - 15.0,
                "close": cb,
                "volume": 10000.0,
                "open_interest": 50000.0,
            }
            if include_open:
                ra["open"] = oa
                rb["open"] = ob
            ba.append(ra)
            bb.append(rb)
            idx += 1
        d += timedelta(days=1)
    return ba, bb


class TestLoadLocalBarsOpen:
    def test_preserves_exact_open_and_existing_fields(self, tmp_path: Path):
        rows = [
            {
                "date": "2026-01-05",
                "open": 13510.0,
                "high": 13620.0,
                "low": 13480.0,
                "close": 13595.0,
                "volume": 12345.0,
                "open_interest": 67890.0,
            },
            {
                "date": "2026-01-06",
                "open": 13680.0,
                "high": 13710.0,
                "low": 13550.0,
                "close": 13560.0,
                "volume": 23456.0,
                "open_interest": 68000.0,
            },
        ]
        _write_history(tmp_path, "CF", rows)

        bars, src = load_local_bars(tmp_path, "CF")
        assert src == ".cache/history/CF0.json"
        assert len(bars) == 2
        assert bars[0]["open"] == 13510.0
        assert bars[1]["open"] == 13680.0
        # Backward compatibility: all prior keys still present with exact values
        assert bars[0]["close"] == 13595.0
        assert bars[0]["high"] == 13620.0
        assert bars[0]["low"] == 13480.0
        assert bars[0]["volume"] == 12345.0
        assert bars[0]["open_interest"] == 67890.0

    def test_missing_or_non_positive_open_returns_none_never_close(self, tmp_path: Path):
        rows = [
            {
                "date": "2026-01-05",
                "high": 13620.0,
                "low": 13480.0,
                "close": 13595.0,
                "volume": 1000.0,
                "open_interest": 5000.0,
            },
            {
                "date": "2026-01-06",
                "open": 0.0,
                "high": 13710.0,
                "low": 13550.0,
                "close": 13600.0,
                "volume": 1000.0,
                "open_interest": 5000.0,
            },
            {
                "date": "2026-01-07",
                "open": -10.0,
                "high": 13710.0,
                "low": 13550.0,
                "close": 13610.0,
                "volume": 1000.0,
                "open_interest": 5000.0,
            },
        ]
        _write_history(tmp_path, "CF", rows)

        bars, _ = load_local_bars(tmp_path, "CF")
        assert len(bars) == 3
        for b in bars:
            assert "open" in b
            assert b["open"] is None
            assert b["open"] != b["close"]


class TestArbitrageBacktestOpenHandling:
    SPEC = {"mult": 10.0, "tick": 1.0, "fee_yuan": 2.0, "fee_rate": 0.0001, "limit_pct": 0.07}

    def test_uses_real_open_when_present_zero_fallback(self, tmp_path: Path, caplog):
        ba_raw, bb_raw = _synthetic_pair_series(160, include_open=True)
        _write_history(tmp_path, "RB", ba_raw)
        _write_history(tmp_path, "HC", bb_raw)

        ba, _ = load_local_bars(tmp_path, "RB")
        bb, _ = load_local_bars(tmp_path, "HC")
        aligned = align_pair_bars(ba, bb)
        assert aligned["ok"]
        # Confirm open survived load_local_bars -> align_pair_bars
        assert aligned["rows"][0].get("leg_a_open") == ba_raw[0]["open"]
        assert aligned["rows"][0].get("leg_b_open") == bb_raw[0]["open"]

        with caplog.at_level(logging.WARNING, logger="research.arbitrage_backtest"):
            res_open = backtest_pair(
                aligned["rows"],
                spec_a=self.SPEC,
                spec_b=self.SPEC,
                mode="fixed_lots",
                require_cointegration=False,
            )

        assert res_open["ok"]
        assert res_open["trades"] > 0
        assert res_open["fill_policy"] == "next_open_else_close"
        assert res_open["open_fill_count"] > 0
        assert res_open["close_fallback_count"] == 0
        assert res_open["open_fallback_degraded"] is False
        assert not caplog.records

        # Verify cost actually used open prices (not close): bump leg_a_open way up and confirm cost changes
        bumped = [dict(r, leg_a_open=r["leg_a_open"] * 1.03) for r in aligned["rows"]]
        res_bumped = backtest_pair(
            bumped,
            spec_a=self.SPEC,
            spec_b=self.SPEC,
            mode="fixed_lots",
            require_cointegration=False,
        )
        assert res_bumped["cost_yuan"] != res_open["cost_yuan"]

    def test_missing_open_records_fallback_count_and_logs_warning(self, tmp_path: Path, caplog):
        ba_raw, bb_raw = _synthetic_pair_series(160, include_open=False)
        _write_history(tmp_path, "RB", ba_raw)
        _write_history(tmp_path, "HC", bb_raw)

        ba, _ = load_local_bars(tmp_path, "RB")
        bb, _ = load_local_bars(tmp_path, "HC")
        aligned = align_pair_bars(ba, bb)
        assert aligned["ok"]

        with caplog.at_level(logging.WARNING, logger="research.arbitrage_backtest"):
            res = backtest_pair(
                aligned["rows"],
                spec_a=self.SPEC,
                spec_b=self.SPEC,
                mode="fixed_lots",
                require_cointegration=False,
            )

        assert res["ok"]
        assert res["trades"] > 0
        assert res["open_fill_count"] == 0
        assert res["close_fallback_count"] >= res["trades"]
        assert res["open_fallback_degraded"] is True
        assert any("close" in rec.getMessage().lower() and "open" in rec.getMessage().lower() for rec in caplog.records)


class TestTechScoreAndChartBoardOpen:
    def test_tech_score_candle_body_nonzero_when_open_present(self, tmp_path: Path):
        rows = [
            {"date": "2026-01-05", "open": 3100.0, "high": 3160.0, "low": 3080.0, "close": 3150.0},
            {"date": "2026-01-06", "open": 3180.0, "high": 3200.0, "low": 3110.0, "close": 3120.0},
        ]
        _write_history(tmp_path, "RB", rows)

        bars, _ = load_local_bars(tmp_path, "RB")
        df = _ohlc_frame(bars)
        bodies = (df["close"] - df["open"]).abs().tolist()
        assert bodies == [50.0, 60.0]
        assert all(b > 0 for b in bodies)
        assert df.attrs.get("open_fallback_count") == 0

    def test_chart_board_uses_real_open_and_preserves_overnight_gaps(self, tmp_path: Path):
        rows = [
            {"date": "2026-01-05", "open": 3100.0, "high": 3160.0, "low": 3080.0, "close": 3150.0, "volume": 100.0},
            # Overnight gap UP of +50 (prev_close=3150 -> open=3200)
            {"date": "2026-01-06", "open": 3200.0, "high": 3240.0, "low": 3190.0, "close": 3220.0, "volume": 120.0},
            # Overnight gap DOWN of -60 (prev_close=3220 -> open=3160)
            {"date": "2026-01-07", "open": 3160.0, "high": 3175.0, "low": 3100.0, "close": 3110.0, "volume": 140.0},
        ]
        _write_history(tmp_path, "RB", rows)

        bars, _ = load_local_bars(tmp_path, "RB")
        df = _bars_frame(bars)
        assert df["open"].tolist() == [3100.0, 3200.0, 3160.0]
        # Verify overnight gaps are preserved (open[t] != close[t-1])
        assert df["open"].iloc[1] - df["close"].iloc[0] == pytest.approx(50.0)
        assert df["open"].iloc[2] - df["close"].iloc[1] == pytest.approx(-60.0)
        assert df.attrs.get("open_fallback_count") == 0

    def test_chart_board_missing_open_falls_back_to_prev_close_with_counter(self, tmp_path: Path):
        rows = [
            {"date": "2026-01-05", "high": 3160.0, "low": 3080.0, "close": 3150.0, "volume": 100.0},
            {"date": "2026-01-06", "high": 3240.0, "low": 3140.0, "close": 3220.0, "volume": 120.0},
        ]
        _write_history(tmp_path, "RB", rows)

        bars, _ = load_local_bars(tmp_path, "RB")
        df = _bars_frame(bars)
        assert df["open"].tolist() == [3150.0, 3150.0]
        assert df.attrs.get("open_fallback_count") == 2
