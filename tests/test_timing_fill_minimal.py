# -*- coding: utf-8 -*-
"""Spec 9.1 (daily fill timing) & 9.4 (intraday T1-T6) minimal tests.

Note on helper isolation: any synthetic reference helper lives ONLY in this
test module and is never imported by `research/`.
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

import historical_backtest as hb
from book_core import PositionEngine
from lab.lsp.levels import atr_series, detect_swing_levels
from wyckoff_pullback import apply_stop_target


# ---------------------------------------------------------------------------
# Test-only helpers (never imported by research/)
# ---------------------------------------------------------------------------

def _make_4bar_series() -> dict[str, dict[str, Any]]:
    """Spec 9.1 synthetic 4-bar daily series:
    D1: open=100, close=100
    D2: open=105, close=110
    D3: open=120, close=121
    D4: open=112, close=110
    """
    hist = [
        {"date": "2026-01-05", "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 1000},
        {"date": "2026-01-06", "open": 105.0, "high": 110.0, "low": 105.0, "close": 110.0, "volume": 1000},
        {"date": "2026-01-07", "open": 120.0, "high": 121.0, "low": 120.0, "close": 121.0, "volume": 1000},
        {"date": "2026-01-08", "open": 112.0, "high": 112.0, "low": 110.0, "close": 110.0, "volume": 1000},
    ]
    meta = {
        "code": "TEST",
        "mult": 10.0,
        "tick": 1.0,
        "fee_yuan": 0.0,
        "fee_rate": 0.0,
        "bucket": "test",
    }
    return {"TEST": {"hist": hist, "meta": meta}}


def _naive_qtlib_shift1_returns(closes: list[float], weights: list[float]) -> list[float]:
    """Reference reproduction of external qtlib.py pattern:
    held = weights.shift(1).fillna(0.0); gross = held * prices.pct_change().fillna(0.0).
    """
    out = [0.0]
    for t in range(1, len(closes)):
        ret_t = closes[t] / closes[t - 1] - 1.0
        held_t = weights[t - 1]
        out.append(held_t * ret_t)
    return out


# ---------------------------------------------------------------------------
# Spec 9.1: Daily fill timing & PnL attribution consistency
# ---------------------------------------------------------------------------

def test_9_1_next_open_fill_excludes_overnight_gap_before_fill():
    """D1 close signal -> D2 open fill (105).
    Must NOT earn D1 Close (100) -> D2 Open (105).
    D2 PnL = (110 - 105) * 10 = +50; D3 = (121 - 110) * 10 = +110; D4 = (110 - 121) * 10 = -110.
    """
    series = _make_4bar_series()
    eng = PositionEngine(
        series=series,
        mode="base",
        freeze_fix=True,
        delivery_guard=False,
        fill_price="next_open",
        slippage_ticks=0.0,
        fee_mult=0.0,
        enforce_tradability=False,
    )
    eng._load_minute = None

    pos: dict[str, dict[str, Any]] = {}
    cand = {
        "code": "TEST",
        "direction": "多",
        "lots": 1,
        "close": 100.0,
        "entry": 100.0,
        "stop": 50.0,    # far stop so it doesn't trigger
        "target": 200.0, # far target so it doesn't trigger
        "atr": 5.0,
        "r20": 10.0,
        "r60": 10.0,
        "bucket": "test",
        "reason": "test_9_1",
    }

    # Signal on D1 close -> filled at D2 open (105.0)
    acc_d1 = {"price_pnl": 0.0, "day_cost": 0.0}
    entered, _ = eng.fill_selected([cand], pos, "2026-01-05", acc=acc_d1)
    assert entered == ["TEST"]
    assert acc_d1["price_pnl"] == 0.0
    assert pos["TEST"]["entry_date"] == "2026-01-06"
    assert pos["TEST"]["entry"] == pytest.approx(105.0)
    assert pos["TEST"]["mark_from"] == pytest.approx(105.0)

    # D2: held from D2 open (105) to D2 close (110) -> +50 (NOT +100!)
    acc_d2 = {"price_pnl": 0.0, "day_cost": 0.0}
    eng.manage("TEST", pos["TEST"], "2026-01-06", prev_d="2026-01-05", nxt="2026-01-07", acc=acc_d2)
    assert acc_d2["price_pnl"] == pytest.approx(50.0)

    # D3: D2 close (110) -> D3 close (121) -> +110
    acc_d3 = {"price_pnl": 0.0, "day_cost": 0.0}
    eng.manage("TEST", pos["TEST"], "2026-01-07", prev_d="2026-01-06", nxt="2026-01-08", acc=acc_d3)
    assert acc_d3["price_pnl"] == pytest.approx(110.0)

    # D4: D3 close (121) -> D4 close (110) -> -110
    acc_d4 = {"price_pnl": 0.0, "day_cost": 0.0}
    eng.manage("TEST", pos["TEST"], "2026-01-08", prev_d="2026-01-07", nxt=None, acc=acc_d4)
    assert acc_d4["price_pnl"] == pytest.approx(-110.0)

    total_pnl = acc_d2["price_pnl"] + acc_d3["price_pnl"] + acc_d4["price_pnl"]
    assert total_pnl == pytest.approx((110.0 - 105.0) * 10.0)


def test_9_1_d2_close_fill_excludes_d1_to_d2_return():
    """If fill rule is D2 close (110), D1 Close -> D2 Close gain (+10) must NOT be attributed.
    First attributable PnL starts after D2 Close: D3 (+110), D4 (-110).
    """
    series = _make_4bar_series()
    eng = PositionEngine(
        series=series,
        mode="base",
        freeze_fix=True,
        delivery_guard=False,
        fill_price="close",
        slippage_ticks=0.0,
        fee_mult=0.0,
        enforce_tradability=False,
    )
    eng._load_minute = None

    pos: dict[str, dict[str, Any]] = {}
    cand = {
        "code": "TEST",
        "direction": "多",
        "lots": 1,
        "close": 110.0,
        "entry": 110.0,
        "mark_from": 110.0,
        "stop": 50.0,
        "target": 200.0,
        "atr": 5.0,
        "r20": 10.0,
        "r60": 10.0,
        "bucket": "test",
        "reason": "test_9_1_close",
    }

    # Filled at D2 close (2026-01-06)
    acc_d2 = {"price_pnl": 0.0, "day_cost": 0.0}
    entered, _ = eng.fill_selected([cand], pos, "2026-01-06", acc=acc_d2)
    assert entered == ["TEST"]
    assert acc_d2["price_pnl"] == 0.0
    assert pos["TEST"]["entry_date"] == "2026-01-06"
    assert pos["TEST"]["entry"] == pytest.approx(110.0)

    # First attributable return is D2 close (110) -> D3 close (121) = +110
    acc_d3 = {"price_pnl": 0.0, "day_cost": 0.0}
    eng.manage("TEST", pos["TEST"], "2026-01-07", prev_d="2026-01-06", nxt="2026-01-08", acc=acc_d3)
    assert acc_d3["price_pnl"] == pytest.approx(110.0)

    # D3 close (121) -> D4 close (110) = -110
    acc_d4 = {"price_pnl": 0.0, "day_cost": 0.0}
    eng.manage("TEST", pos["TEST"], "2026-01-08", prev_d="2026-01-07", nxt=None, acc=acc_d4)
    assert acc_d4["price_pnl"] == pytest.approx(-110.0)
    assert acc_d3["price_pnl"] + acc_d4["price_pnl"] == pytest.approx(0.0)


def test_9_1_qtlib_shift1_mismatch_demonstration():
    """Demonstrate Spec 3.1: naive weights.shift(1) * close.pct_change() attributes
    +10% (D1 close 100 -> D2 close 110) on D2, which disagrees with both:
    - D2 open fill (true D2 return = 110/105 - 1 = +4.7619%)
    - D2 close fill (true D2 return = 0.0%).
    """
    closes = [100.0, 110.0, 121.0, 110.0]
    weights = [1.0, 1.0, 1.0, 1.0]  # long signal formed at D1 close
    naive = _naive_qtlib_shift1_returns(closes, weights)

    assert naive[1] == pytest.approx(0.10)  # D1 close -> D2 close
    true_d2_open_ret = 110.0 / 105.0 - 1.0
    true_d2_close_ret = 0.0
    assert naive[1] != pytest.approx(true_d2_open_ret)
    assert naive[1] != pytest.approx(true_d2_close_ret)


# ---------------------------------------------------------------------------
# Spec 9.4: Intraday fill timing tests (T1 - T6)
# ---------------------------------------------------------------------------

def test_t1_structure_level_confirmation_lag():
    """T1: 5m bars B1..B5 with lows [100, 98, 95, 97, 99], right confirmation = 2.
    Directly tests lab/lsp/levels.py::detect_swing_levels.
    B3 low (95, index=2) is confirmed ONLY at B5 close (confirmed_index=4),
    so B3 (idx=2) and B4 (idx=3) cannot use 95 as stop reference.
    """
    bars = [
        {"datetime": "2026-01-05 09:05:00", "open": 102.0, "high": 103.0, "low": 100.0, "close": 101.0},
        {"datetime": "2026-01-05 09:10:00", "open": 101.0, "high": 101.5, "low": 98.0, "close": 99.0},
        {"datetime": "2026-01-05 09:15:00", "open": 99.0, "high": 99.5, "low": 95.0, "close": 96.0},
        {"datetime": "2026-01-05 09:20:00", "open": 96.0, "high": 98.5, "low": 97.0, "close": 98.0},
        {"datetime": "2026-01-05 09:25:00", "open": 98.0, "high": 100.5, "low": 99.0, "close": 100.0},
    ]
    levels = detect_swing_levels(bars, swing_left=2, swing_right=2)
    lows = [lv for lv in levels if lv.kind == "low"]
    assert len(lows) == 1
    assert lows[0].index == 2
    assert lows[0].price == pytest.approx(95.0)
    assert lows[0].confirmed_index == 4

    # Causal visibility check: usable at bar t iff confirmed_index <= t
    usable_at_b3 = [lv for lv in lows if lv.confirmed_index <= 2]
    usable_at_b4 = [lv for lv in lows if lv.confirmed_index <= 3]
    usable_at_b5 = [lv for lv in lows if lv.confirmed_index <= 4]
    assert usable_at_b3 == []
    assert usable_at_b4 == []
    assert len(usable_at_b5) == 1 and usable_at_b5[0].price == pytest.approx(95.0)


def test_t2_intrabar_dual_trigger_default_stop_first():
    """T2 (default branch): Long entry=100, stop=97, target=106; bar high=107, low=96.
    Default conservative convention must record stop at 97 (loss = 3 pts).
    """
    bar = {"open": 100.0, "high": 107.0, "low": 96.0, "close": 102.0}
    reason, px = apply_stop_target("多", 100.0, 97.0, 106.0, bar)
    assert reason == "stop"
    assert px == pytest.approx(97.0)
    assert (px - 100.0) == pytest.approx(-3.0)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "主引擎已知缺口(Spec 6.6/9.4 T2): wyckoff_pullback.apply_stop_target_intraday (L524-555) "
        "与 book_core.PositionEngine.manage (L348-387) 仅按单周期分钟线(15m)顺次判定，"
        "不支持在提供 1m 数据时按实际先后复核并输出保守/1m 两种口径差异。"
    ),
)
def test_t2_intrabar_dual_trigger_1m_disambiguation_gap():
    """T2 (1m disambiguation branch): expects main engine to accept 1m bars and report diff."""
    import wyckoff_pullback as wp

    assert hasattr(wp, "apply_stop_target_with_1m_diff")


def test_t3_gap_through_stop_fill_price():
    """T3 (fill price): Long stop=97, post-break/night open=93.
    Must fill at 93 (NOT 97).
    """
    bar = {"open": 93.0, "high": 95.0, "low": 92.0, "close": 94.0}
    reason, px = apply_stop_target("多", 100.0, 97.0, 106.0, bar)
    assert reason == "stop"
    assert px == pytest.approx(93.0)
    assert px != pytest.approx(97.0)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "主引擎已知缺口(Spec 6.6/9.4 T3): book_core.PositionEngine.manage (L486-509) "
        "平仓记录未输出超出计划止损字段 (excess_stop_loss)，无法直接统计跳空穿越止损的尾部亏损(4点)。"
    ),
)
def test_t3_gap_through_stop_excess_loss_field_gap():
    """T3 (excess-stop-loss reporting): closed trade row must report excess_stop_loss = 4.0."""
    series = {
        "TEST": {
            "hist": [
                {"date": "2026-01-05", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000},
                {"date": "2026-01-06", "open": 93.0, "high": 95.0, "low": 92.0, "close": 94.0, "volume": 1000},
            ],
            "meta": {"code": "TEST", "mult": 10.0, "tick": 1.0, "fee_yuan": 0.0, "fee_rate": 0.0, "bucket": "t"},
        }
    }
    eng = PositionEngine(
        series=series,
        mode="base",
        freeze_fix=True,
        delivery_guard=False,
        fill_price="next_open",
        slippage_ticks=0.0,
        fee_mult=0.0,
        enforce_tradability=False,
    )
    eng._load_minute = None
    pos = {
        "code": "TEST",
        "direction": "多",
        "lots": 1,
        "entry": 100.0,
        "entry_date": "2026-01-05",
        "mark_from": 100.0,
        "stop": 97.0,
        "target": 106.0,
        "atr": 3.0,
        "bucket": "t",
        "reason": "test_t3",
        "fill_price_basis": "continuous_proxy",
    }
    acc = {"price_pnl": 0.0, "day_cost": 0.0}
    row = eng.manage("TEST", pos, "2026-01-06", prev_d="2026-01-05", nxt=None, acc=acc)
    assert row is not None
    assert row["exit"] == pytest.approx(93.0)
    assert row["excess_stop_loss"] == pytest.approx(4.0)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "主引擎已知缺口(Spec 6.6/9.4 T4): book_core.PositionEngine.manage (L374-386) 与 "
        "wyckoff_pullback.apply_stop_target (L442-468) 平仓/止损侧无涨跌停封板不可成交约束，"
        "触发止损即按 94 成交而不会顺延至下一交易日首个可成交价 91 并记录受阻时长。"
    ),
)
def test_t4_limit_down_locked_stop_deferral_gap():
    """T4: Long stop=97, limit-down locked at 94 until close, next session opens at 91.
    Must NOT fill during lock (neither 97 nor 94); must fill at 91 on next session.
    """
    series = {
        "TEST": {
            "hist": [
                {"date": "2026-01-05", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000},
                {
                    "date": "2026-01-06",
                    "open": 94.0,
                    "high": 94.0,
                    "low": 94.0,
                    "close": 94.0,
                    "volume": 10,
                    "limit_locked": "down",
                    "limit_status": "limit_down",
                },
                {"date": "2026-01-07", "open": 91.0, "high": 92.0, "low": 90.0, "close": 91.5, "volume": 1000},
            ],
            "meta": {"code": "TEST", "mult": 10.0, "tick": 1.0, "fee_yuan": 0.0, "fee_rate": 0.0, "bucket": "t"},
        }
    }
    eng = PositionEngine(
        series=series,
        mode="base",
        freeze_fix=True,
        delivery_guard=False,
        fill_price="next_open",
        slippage_ticks=0.0,
        fee_mult=0.0,
        enforce_tradability=True,
    )
    eng._load_minute = None
    pos = {
        "code": "TEST",
        "direction": "多",
        "lots": 1,
        "entry": 100.0,
        "entry_date": "2026-01-05",
        "mark_from": 100.0,
        "stop": 97.0,
        "target": 106.0,
        "atr": 3.0,
        "bucket": "t",
        "reason": "test_t4",
        "fill_price_basis": "continuous_proxy",
    }
    acc = {"price_pnl": 0.0, "day_cost": 0.0}
    row_locked = eng.manage("TEST", pos, "2026-01-06", prev_d="2026-01-05", nxt="2026-01-07", acc=acc)
    # Must defer while limit-down locked
    assert row_locked is None
    row_next = eng.manage("TEST", pos, "2026-01-07", prev_d="2026-01-06", nxt=None, acc=acc)
    assert row_next is not None
    assert row_next["exit"] == pytest.approx(91.0)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "主引擎已知缺口(Spec 6.6/9.4 T5): historical_backtest.simulate (L1608, L2032-2034) "
        "为日频外循环，仅在日终结算 equity，不支持基于含浮亏逐 bar 净值的日内熔断"
        "(100万净值下已实现-9000+浮亏-7000=-16000触发1.5%停开新仓)。"
    ),
)
def test_t5_intraday_circuit_breaker_unrealized_pnl_gap():
    """T5: Equity=1,000,000, stop-new-entries threshold=1.5% (15,000).
    Realized=-9,000 + unrealized=-7,000 = -16,000 must trigger circuit breaker.
    """
    assert hasattr(hb, "check_intraday_circuit_breaker")


def test_t6_atr_excludes_incomplete_entry_bar():
    """T6: At bar Bt open entry, ATR used for stop distance must only include Bt-1 and prior
    completed bars. Mutating Bt's high/low to extreme values must not change entry ATR.
    Directly tests historical_backtest.atr14 (L1154-1161) and lab.lsp.levels.atr_series (L70-89).
    """
    bars = [
        {
            "date": f"2026-01-{k + 1:02d}",
            "open": 100.0 + k * 0.5,
            "high": 102.0 + k * 0.5,
            "low": 98.0 + k * 0.5,
            "close": 100.5 + k * 0.5,
        }
        for k in range(20)
    ]
    t_entry = 19  # Bt is index 19; completed prior bar is Bt-1 = index 18

    atr_hb_before = hb.atr14(bars, t_entry - 1)
    atr_lsp_before = atr_series(bars, n=14)[t_entry - 1]
    assert atr_hb_before is not None and atr_hb_before > 0
    assert atr_lsp_before is not None and atr_lsp_before > 0

    # Mutate incomplete bar Bt to extreme values
    bars_mut = copy.deepcopy(bars)
    bars_mut[t_entry]["high"] = 99999.0
    bars_mut[t_entry]["low"] = 1.0
    bars_mut[t_entry]["close"] = 50000.0

    atr_hb_after = hb.atr14(bars_mut, t_entry - 1)
    atr_lsp_after = atr_series(bars_mut, n=14)[t_entry - 1]

    assert atr_hb_after == pytest.approx(atr_hb_before)
    assert atr_lsp_after == pytest.approx(atr_lsp_before)
