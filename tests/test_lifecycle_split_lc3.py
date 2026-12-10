# -*- coding: utf-8 -*-
"""LC-3: per-trade three-ledger attribution, window classes, signal contamination,
P/C calibration statistics (pre-registered spec v1.1 §3.2-§4), plus the P-version
invariants that the spec requires (empty MainMap => zero rolls, zero roll-free adjustment).

All inputs are synthetic. Nothing here reads the real cache or writes to the repository.
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if "ifind_call" not in sys.modules:  # historical_backtest import without network / token
    stub = types.ModuleType("ifind_call")
    stub.active_slot = lambda *a, **k: None
    stub.call = lambda *a, **k: {}
    stub.usage_report = lambda: {"count": 0, "calls": []}
    sys.modules["ifind_call"] = stub

from research.audit.lifecycle import trade_attribution as ta  # noqa: E402

META = {"mult": 10.0, "tick": 1.0, "fee_rate": 0.0, "fee_yuan": 0.0, "bucket": "test"}
SLIP = 1.0  # ticks per fill -> 1 * 1 * 10 * 2 lots = 20 yuan per fill


def _cost(px, lots):
    from path_a_filters import fill_cost

    return fill_cost(META, px, lots, slippage_ticks=SLIP, fee_mult=1.0)


# ───────────────────────── three-ledger attribution ─────────────────────────


def _roll_trade():
    """Long 2 lots, entry 3000 on XX2601, roll at open 3050 -> 3100 (XX2605), exit 3120."""
    import historical_backtest as hb

    p = {
        "direction": "多",
        "entry": 3000.0,
        "stop": 2900.0,
        "target": 3300.0,
        "lots": 2,
        "last_mark": 3010.0,  # marks 3000 -> 3010 already booked before the roll day
        "held_contract": "XX2601",
    }
    pnl = hb.roll_position_at_open(
        p, old_open=3050.0, new_open=3100.0, new_contract="XX2605", day="2026-03-02", mult=10.0, sign=1
    )
    assert pnl == pytest.approx((3050.0 - 3010.0) * 10.0 * 2)  # engine books the old leg's last mark move
    row = {
        "code": "XX",
        "direction": "多",
        "lots": 2,
        "entry": p["entry"],  # shifted by the roll: 3000 + 50
        "entry_orig": p["entry_orig"],
        "exit": 3120.0,
        "stop": p["stop"],
        "entry_date": "2026-03-01",
        "date": "2026-03-10",
        "fill_price_basis": "contract",
        "fill_contract": "XX2601",
        "held_contract": "XX2605",
        "roll_events": p["roll_events"],
    }
    return row


def test_roll_trade_three_ledgers_reconcile_to_net_within_1e6():
    legs = ta.decompose_trade(_roll_trade(), META, cost_fn=_cost)
    assert legs.bucket == "main"
    # old leg: entry 3000 -> roll open 3050, x 20 (2 lots x 10)
    assert legs.old_leg_points == pytest.approx(50.0)
    # new leg: new open 3100 -> exit 3120
    assert legs.new_leg_points == pytest.approx(20.0)
    assert legs.roll_fill_cost == pytest.approx(_cost(3050.0, 2) + _cost(3100.0, 2))
    assert abs(legs.reconcile_residual) <= 1e-6
    # 1400 gross (70 pts x 20) less 80 costs (entry 20 + exit 20 + roll 40) = 1320
    assert legs.net_pnl == pytest.approx(1320.0)
    assert legs.ledger_old + legs.ledger_new + legs.ledger_roll == pytest.approx(legs.net_pnl)


def test_roll_shift_is_memo_only_and_never_booked_as_pnl():
    legs = ta.decompose_trade(_roll_trade(), META, cost_fn=_cost)
    assert legs.shift_memo == pytest.approx(50.0)
    # booking the 50-point spread would add 1000 yuan; the net must not contain it
    assert legs.net_pnl != pytest.approx(1320.0 + 50.0 * 20.0)
    assert legs.net_pnl == pytest.approx(1320.0)


def test_non_roll_trade_has_single_leg_and_zero_roll_ledger():
    row = {
        "code": "XX", "direction": "空", "lots": 1, "entry": 3000.0, "stop": 3100.0,
        "exit": 2950.0, "entry_date": "2026-03-01", "date": "2026-03-05",
        "fill_price_basis": "continuous_proxy", "fill_contract": None,
    }
    legs = ta.decompose_trade(row, META, cost_fn=_cost)
    assert legs.bucket == "main"
    assert legs.old_leg_points == 0.0 and legs.roll_fill_cost == 0.0 and legs.shift_memo == 0.0
    # short 1 lot, price fell 50 -> gross +500, costs 10 + 10
    assert legs.new_leg_points == pytest.approx(50.0)
    assert legs.net_pnl == pytest.approx(500.0 - 20.0)
    assert legs.ledger_roll == 0.0


def test_unpriced_roll_goes_to_abnormal_bucket_without_split():
    row = _roll_trade()
    row["roll_events"] = [{"date": "2026-03-02", "from": "XX2601", "to": "XX2605", "status": "unpriced_cont"}]
    legs = ta.decompose_trade(row, META, cost_fn=_cost)
    assert legs.bucket == "abnormal"
    assert legs.reason == "unpriced_roll"
    assert legs.ledger_old is None and legs.ledger_new is None and legs.ledger_roll is None


def test_r_gross_uses_entry_stop_risk_on_the_same_contract_basis():
    legs = ta.decompose_trade(_roll_trade(), META, cost_fn=_cost)
    # the engine translates stop with entry by the shift (50), so the R distance stays the original
    # 100 points: risk = |3050 - 2950| x 10 x 2 = 2000; gross = 1400 -> 0.7R
    assert legs.r_gross == pytest.approx(1400.0 / 2000.0)


# ───────────────────────── window classes and nearness ─────────────────────────


def test_window_class_a_c_d_and_b():
    roll_idxs = [100]
    assert ta.window_class(96, roll_idxs, 0) == "A"  # r-4
    assert ta.window_class(95, roll_idxs, 0) == "A"  # r-5 inclusive
    assert ta.window_class(94, roll_idxs, 0) == "D"  # r-6
    assert ta.window_class(100, roll_idxs, 0) == "C"  # r
    assert ta.window_class(105, roll_idxs, 0) == "C"  # r+5 inclusive
    assert ta.window_class(106, roll_idxs, 0) == "D"  # r+6
    assert ta.window_class(96, roll_idxs, 1) == "B"  # crossed a roll => B regardless


def test_near_roll_window_is_three_sessions_each_side():
    roll_idxs = [100]
    assert ta.near_roll(97, roll_idxs, 3) is True   # r-3
    assert ta.near_roll(96, roll_idxs, 3) is False  # r-4
    assert ta.near_roll(103, roll_idxs, 3) is True  # r+3
    assert ta.near_roll(104, roll_idxs, 3) is False  # r+4


def test_roll_indices_come_from_main_runs():
    mains = ["A"] * 3 + [None] + ["B"] * 2 + ["C"] * 2
    assert ta.roll_indices(mains) == [4, 6]


# ───────────────────────── signal contamination ─────────────────────────


def test_signal_exit_matches_engine_trend_rule():
    assert ta.signal_exit("多", -1.0, 2.0) is True   # r20 not > 0
    assert ta.signal_exit("多", 1.0, 2.0) is False
    assert ta.signal_exit("空", 1.0, -2.0) is True   # short_ok needs both < 0
    assert ta.signal_exit("空", -1.0, -2.0) is False
    assert ta.signal_exit("多", None, 2.0) is False  # no signal without both returns


def test_contamination_only_when_raw_triggers_and_adjusted_does_not():
    assert ta.signal_contaminated("多", raw_r20=-1.0, raw_r60=2.0, adj_r20=1.0, adj_r60=2.0) is True
    assert ta.signal_contaminated("多", raw_r20=1.0, raw_r60=2.0, adj_r20=-1.0, adj_r60=2.0) is False
    assert ta.signal_contaminated("多", raw_r20=-1.0, raw_r60=2.0, adj_r20=-1.0, adj_r60=2.0) is False
    assert ta.signal_contaminated("多", raw_r20=None, raw_r60=2.0, adj_r20=1.0, adj_r60=2.0) is False


# ───────────────────────── P/C calibration (§4) ─────────────────────────


def _trade(code, entry_date, direction, entry, stop, exit_px, *, basis="continuous_proxy", lots=1):
    return {
        "code": code, "entry_date": entry_date, "direction": direction, "lots": lots,
        "entry": entry, "stop": stop, "exit": exit_px, "date": "2026-04-01",
        "fill_price_basis": basis, "fill_contract": None,
    }


def test_common_sample_pairs_on_code_entry_date_direction_only():
    p_rows = [
        _trade("XX", "2026-03-01", "多", 100.0, 90.0, 110.0),
        _trade("XX", "2026-03-02", "多", 100.0, 90.0, 95.0),  # P only
    ]
    c_rows = [
        _trade("XX", "2026-03-01", "多", 101.0, 91.0, 109.0, basis="contract"),
        _trade("YY", "2026-03-01", "多", 100.0, 90.0, 110.0, basis="contract"),  # C only
    ]
    pairs, only_p, only_c = ta.pair_common(p_rows, c_rows)
    assert len(pairs) == 1
    assert only_p == 1 and only_c == 1
    assert pairs[0]["entry_gap"] == pytest.approx(-1.0)  # entry_P - entry_C
    assert pairs[0]["r_gap"] == pytest.approx(1.0 - 0.8)  # R_P - R_C


def test_duplicate_keys_are_refused_not_silently_merged():
    rows = [_trade("XX", "2026-03-01", "多", 100.0, 90.0, 110.0)] * 2
    with pytest.raises(ValueError):
        ta.pair_common(rows, rows[:1])


def test_bias_is_mean_of_r_gap_and_overlap_is_conservative_min():
    pairs = [{"r_gap": 0.01, "entry_gap": 0.0}, {"r_gap": 0.03, "entry_gap": 0.0}]
    stats = ta.calibration_stats([p["r_gap"] for p in pairs])
    assert stats["n"] == 2
    assert stats["mean"] == pytest.approx(0.02)
    assert ta.overlap_ratio(9, 10, 12) == pytest.approx(min(9 / 10, 9 / 12))
    assert ta.overlap_ratio(0, 0, 0) == 0.0


@pytest.mark.parametrize(
    "bias, overlap, want",
    [
        (0.01, 0.95, "usable"),
        (0.019, 0.90, "usable"),
        (0.03, 0.95, "degraded"),       # 0.02..0.05 downgrade
        (0.01, 0.85, "degraded"),       # overlap 80..90 is not pre-registered as usable
        (0.06, 0.95, "unusable"),       # > 0.05
        (0.01, 0.79, "unusable"),       # < 80% overlap
    ],
)
def test_verdict_thresholds_follow_preregistration(bias, overlap, want):
    assert ta.verdict(bias, overlap) == want


# ───────────────────────── P-version invariants (engine level) ─────────────────────────


def _synthetic_pack(days, closes, code="AA"):
    hist = []
    for d, c in zip(days, closes):
        hist.append({"date": d, "open": c, "high": c + 2.0, "low": c - 2.0, "close": c, "volume": 1000})
    return {"hist": hist, "meta": {"mult": 10.0, "tick": 1.0, "fee_rate": 0.0, "fee_yuan": 0.0,
                                   "bucket": "test", "delivery_rule": "month_day_10"}}


def test_p_version_empty_main_map_zero_roll_events_and_all_days_fallback(tmp_path):
    from research.data_quality.adjusted import build_adjusted_pack
    from research.data_quality.main_map import MainMap

    days = [f"2026-03-{d:02d}" for d in range(2, 12)]
    closes = [3000.0 + 5 * i for i in range(len(days))]
    series = {"AA": _synthetic_pack(days, closes)}
    empty = MainMap()
    assert empty.usable("AA") is False

    # roll-free adjustment: no roll day is ever detected and every day falls back to raw
    adj = build_adjusted_pack(series, empty, root=tmp_path)
    assert not any(adj["AA"].roll)
    assert adj["AA"].fallback_days() == len(days) - 1


def test_p_version_engine_never_creates_roll_events_with_empty_map(tmp_path):
    from book_core import PositionEngine
    from research.data_quality.main_map import MainMap

    days = [f"2026-03-{d:02d}" for d in range(2, 9)]
    closes = [3000.0 + 10 * i for i in range(len(days))]
    series = {"AA": _synthetic_pack(days, closes)}
    eng = PositionEngine(
        series=series, main_map=MainMap(), adj={}, curves={}, mode="base",
        contract_root=tmp_path, minute_root=tmp_path, freeze_fix=True,
    )
    p = {
        "direction": "多", "entry": closes[0], "stop": closes[0] - 500.0, "target": closes[0] + 900.0,
        "lots": 1, "entry_date": days[0], "fill_price_basis": "continuous_proxy",
        "fill_contract": None, "held_contract": "AA2605", "reason": "path_a",
        "last_mark": closes[0],
    }
    acc = {"price_pnl": 0.0, "day_cost": 0.0}
    for k in range(1, len(days)):
        eng.manage("AA", p, days[k], prev_d=days[k - 1], nxt=days[k + 1] if k + 1 < len(days) else None, acc=acc)
    assert "roll_events" not in p
    assert eng.stats["roll_shifted_n"] == 0 and eng.stats["roll_unpriced_cont_n"] == 0


def test_positive_control_nonempty_map_does_produce_roll_events(tmp_path):
    """Same engine, same bars: a populated main map that flips must register a roll event.
    Shows the P-version zero-roll assertion is not trivially true."""
    from book_core import PositionEngine
    from research.data_quality.main_map import MainMap

    days = [f"2026-03-{d:02d}" for d in range(2, 9)]
    closes = [3000.0 + 10 * i for i in range(len(days))]
    series = {"AA": _synthetic_pack(days, closes)}
    mm = MainMap(maps={"AA": {d: ("AA2601" if k < 3 else "AA2605") for k, d in enumerate(days)}})
    eng = PositionEngine(
        series=series, main_map=mm, adj={}, curves={}, mode="base",
        contract_root=tmp_path, minute_root=tmp_path, freeze_fix=True,
    )
    p = {
        "direction": "多", "entry": closes[0], "stop": closes[0] - 500.0, "target": closes[0] + 900.0,
        "lots": 1, "entry_date": days[0], "fill_price_basis": "continuous_proxy",
        "fill_contract": None, "held_contract": "AA2601", "reason": "path_a",
        "last_mark": closes[0],
    }
    acc = {"price_pnl": 0.0, "day_cost": 0.0}
    for k in range(1, len(days)):
        eng.manage("AA", p, days[k], prev_d=days[k - 1], nxt=days[k + 1] if k + 1 < len(days) else None, acc=acc)
    assert p.get("roll_events"), "populated map should record a roll (unpriced here: no contract cache)"
    assert p["roll_events"][0]["status"] == "unpriced_cont"
