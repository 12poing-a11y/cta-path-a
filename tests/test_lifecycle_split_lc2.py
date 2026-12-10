# -*- coding: utf-8 -*-
"""LC-2: contract lifecycle, dual-gate switch dates, regime buckets (pre-registered spec v1.1).

Pure functions on synthetic main-contract sequences only. Nothing here reads the real
cache or writes to the repository.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.audit.lifecycle import contract_lifecycle as cl  # noqa: E402


def _days(n: int) -> list[str]:
    # synthetic session dates; only the index matters for the lifecycle maths
    return [f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}" for i in range(n)]


# ───────────────────────── periods ─────────────────────────


def test_main_runs_ignore_none_gaps_and_merge_same_contract():
    mains = ["A", "A", None, "A", "B", "B", None, "C"]
    assert cl.main_runs(mains) == [("A", 0, 3), ("B", 4, 5), ("C", 7, 7)]


def test_periods_mark_censored_start_and_end():
    mains = ["A"] * 5 + ["B"] * 5 + ["C"] * 3
    periods = cl.build_periods("XX", _days(len(mains)), mains)
    assert [p.contract for p in periods] == ["A", "B", "C"]
    a, b, c = periods
    assert a.complete is False  # first run: start not observed
    assert b.complete is True and b.start_idx == 5 and b.roll_idx == 10
    assert c.complete is False  # last run: roll-out not observed


def test_period_days_and_roll_day_are_consistent():
    mains = ["A"] * 4 + ["B"] * 4 + ["C"] * 4
    days = _days(len(mains))
    b = cl.build_periods("XX", days, mains)[1]
    assert b.start_day == days[4] and b.roll_day == days[8]
    assert cl.main_days(b) == 4


# ───────────────────────── lifecycle stages ─────────────────────────


def test_stages_early_mid_late_by_session_count():
    # B is main for 60 sessions (indices 20..79), then C takes over at 80
    mains = ["A"] * 20 + ["B"] * 60 + ["C"] * 20
    periods = cl.build_periods("XX", _days(len(mains)), mains)
    b = periods[1]
    assert b.start_idx == 20 and b.roll_idx == 80
    assert cl.lifecycle_stage(b, 20) == "MAIN_EARLY"      # 0th session
    assert cl.lifecycle_stage(b, 39) == "MAIN_EARLY"      # 19th session
    assert cl.lifecycle_stage(b, 40) == "MAIN_MID"        # 20th session, 40 sessions to roll
    assert cl.lifecycle_stage(b, 69) == "MAIN_MID"        # 11 sessions to roll
    assert cl.lifecycle_stage(b, 70) == "MAIN_MID"        # exactly 10 sessions (>=10 stays MID)
    assert cl.lifecycle_stage(b, 71) == "MAIN_LATE"       # 9 sessions (<10 is LATE)
    assert cl.lifecycle_stage(b, 79) == "MAIN_LATE"


def test_stage_outside_main_or_censored_is_labelled():
    mains = ["A"] * 5 + ["B"] * 5 + ["C"] * 3
    periods = cl.build_periods("XX", _days(len(mains)), mains)
    a, b, c = periods
    assert cl.lifecycle_stage(a, 2) == "CENSORED"  # no observed start
    assert cl.lifecycle_stage(b, 3) == "NOT_MAIN"  # before its own start
    assert cl.lifecycle_stage(b, 10) == "NOT_MAIN"  # on/after roll-out day
    assert cl.lifecycle_stage(c, 9) == "CENSORED"


def test_main_position_is_fraction_of_main_life():
    mains = ["A"] * 4 + ["B"] * 4 + ["C"] * 4
    b = cl.build_periods("XX", _days(len(mains)), mains)[1]
    assert cl.main_position(b, 4) == pytest.approx(0.0)
    assert cl.main_position(b, 6) == pytest.approx(0.5)
    assert cl.main_position(b, 7) == pytest.approx(0.75)


# ───────────────────────── Gate 1 / Gate 2 ─────────────────────────


def test_gate1_first_window_with_at_least_95pct_coverage():
    # 20-session window needs >= 19 matched sessions
    mains = [None] * 2 + ["A"] * 40
    idx = cl.gate1_switch_index(mains, window=20, min_matched=19)
    # first window ending at j whose 20 sessions hold >= 19 matches:
    # sessions 0..19 has 18 matched -> fails; 0..20 window starting 1 has 19 -> ok at j=20
    assert idx == 20


def test_gate1_none_when_never_covered():
    assert cl.gate1_switch_index([None] * 50) is None
    assert cl.gate1_switch_index(["A"] * 5) is None  # shorter than a full window


def test_gate2_accepts_only_priced_attributed_shifted_contract_trades():
    ok = {
        "fill_price_basis": "contract",
        "fill_contract": "XX2601",
        "held_contract": "XX2605",
        "roll_events": [{"status": "shifted", "old_open": 1.0, "new_open": 2.0}],
    }
    assert cl.gate2_reason(ok) is None
    assert cl.gate2_reason({**ok, "fill_price_basis": "continuous_proxy"}) == "not_contract_fill"
    assert cl.gate2_reason({**ok, "fill_contract": None}) == "no_fill_contract"
    assert cl.gate2_reason({**ok, "held_contract": None}) == "attribution_unknown"
    assert (
        cl.gate2_reason({**ok, "roll_events": [{"status": "unpriced_cont"}]}) == "unpriced_roll"
    )


# ───────────────────────── regime buckets ─────────────────────────


def test_regime_proxy_buffer_contract_split_around_switch():
    s = 100
    assert cl.regime_of(79, s) == "proxy"  # < s - 20
    assert cl.regime_of(80, s) == "buffer"  # s - 20 is in buffer (inclusive)
    assert cl.regime_of(100, s) == "buffer"
    assert cl.regime_of(120, s) == "buffer"  # s + 20 inclusive
    assert cl.regime_of(121, s) == "contract"
    assert cl.regime_of(50, None) == "unassigned"


# ───────────────────────── SHFE diagnostic delivery rule ─────────────────────────


def test_diagnostic_rule_fills_six_shfe_products_without_touching_formal_config():
    from research.data_quality.calendar import load_delivery_rules

    formal_before = load_delivery_rules(ROOT)
    for code in cl.SHFE_DIAG_CODES:
        rule = cl.diagnostic_rule(code)
        assert rule["last_trade_rule"] == "mid_month_15", code
        assert rule["exchange"] == "SHFE"
        assert rule["diag_status"] == "未确认"
    # product outside the diagnostic list keeps exactly the formal rule
    from research.data_quality.calendar import product_rule

    assert cl.diagnostic_rule("MA") == product_rule("MA", formal_before)
    assert load_delivery_rules(ROOT) == formal_before


def test_long_and_short_groups_are_fixed_and_disjoint():
    assert len(cl.LONG_GROUP) == 20 and len(cl.SHORT_GROUP) == 7
    assert not set(cl.LONG_GROUP) & set(cl.SHORT_GROUP)
    assert set(cl.SHORT_GROUP) == {"I", "JM", "AU", "SS", "AL", "NI", "CU"}
