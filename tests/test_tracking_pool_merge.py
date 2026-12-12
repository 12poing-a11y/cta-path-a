# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.tracking_pool.analyze import analyze_pool, rank_core_candidates  # noqa: E402
from research.tracking_pool.merge import apply_merge, merge_entries  # noqa: E402
from research.tracking_pool.parse_workbook import hypothesize_horizon_tag  # noqa: E402
from research.tracking_pool.schema import content_fingerprint, empty_pool  # noqa: E402


def _entry(code: str, updated_at: str, **extra):
    base = {
        "code": code,
        "name": code,
        "sector": "test",
        "layer": "A 交易候选",
        "tier": "A",
        "baskets": ["折中5"],
        "horizon_tag": "short_trend",
        "horizon_tag_note": "test",
        "fail_reason": None,
        "hist_evidence": "混合",
        "metrics": {"conservative_2x_atr20_yuan": 100.0, "atr_diff_ratio": 1.1},
        "position": {"live_lots_a_only": 2, "shadow_risk_units": 1},
        "notes": [],
        "source": "test",
        "source_asof": "2026-12-11",
        "source_workbook": "t.xlsx",
        "updated_at": updated_at,
    }
    base.update(extra)
    return base


def test_newer_wins_and_history():
    cur = empty_pool()
    cur["entries"] = {"RB": _entry("RB", "2026-12-01T00:00:00+08:00", metrics={"v": 1})}
    inc = {
        "entries": {"RB": _entry("RB", "2026-12-11T00:00:00+08:00", metrics={"v": 2})},
        "account": {"equity_yuan": 200000},
        "baskets": [],
        "correlation": {},
        "validation_plan": {},
        "data_issues": [],
        "source_workbook": "new.xlsx",
        "source_asof": "2026-12-11",
    }
    pool, hist, stats = merge_entries(cur, inc, merged_at="2026-12-11T12:00:00+08:00")
    assert stats["updated"] == 1
    assert pool["entries"]["RB"]["metrics"]["v"] == 2
    assert len(hist) == 1
    assert hist[0]["entry"]["metrics"]["v"] == 1


def test_idempotent_same_timestamp_same_content():
    e = _entry("SR", "2026-12-11T00:00:00+08:00")
    cur = empty_pool()
    cur["entries"] = {"SR": e}
    inc = {"entries": {"SR": dict(e)}, "account": {}, "baskets": [], "data_issues": []}
    pool, hist, stats = merge_entries(cur, inc)
    assert stats["unchanged"] == 1
    assert hist == []
    assert content_fingerprint(pool["entries"]["SR"]) == content_fingerprint(e)


def test_same_timestamp_different_content_is_conflict():
    cur = empty_pool()
    cur["entries"] = {"MA": _entry("MA", "2026-12-11T00:00:00+08:00", name="甲醇")}
    inc = {
        "entries": {"MA": _entry("MA", "2026-12-11T00:00:00+08:00", name="甲醇X")},
        "account": {},
        "baskets": [],
        "data_issues": [],
    }
    pool, hist, stats = merge_entries(cur, inc)
    assert stats["conflicts"] == 1
    assert hist == []
    assert pool["entries"]["MA"]["name"] == "甲醇"
    assert any(c["code"] == "MA" for c in pool["conflicts"])


def test_older_incoming_skipped():
    cur = empty_pool()
    cur["entries"] = {"JD": _entry("JD", "2026-12-11T00:00:00+08:00")}
    inc = {
        "entries": {"JD": _entry("JD", "2026-12-01T00:00:00+08:00", name="old")},
        "account": {},
        "baskets": [],
        "data_issues": [],
    }
    pool, hist, stats = merge_entries(cur, inc)
    assert stats["skipped_older"] == 1
    assert pool["entries"]["JD"]["name"] == "JD"
    assert hist == []


def test_apply_merge_roundtrip(tmp_path: Path):
    payload = {
        "entries": {
            "RB": _entry("RB", "2026-12-11T00:00:00+08:00"),
            "C": _entry("C", "2026-12-11T00:00:00+08:00", layer="A 交易候选", tier="A"),
        },
        "account": {"equity_yuan": 200000},
        "baskets": [{"name": "折中5"}],
        "correlation": {"matrix": {}},
        "validation_plan": {},
        "data_issues": [],
        "source_workbook": "wb.xlsx",
        "source_asof": "2026-12-11",
        "title": "test",
    }
    r1 = apply_merge(payload, root=tmp_path)
    assert r1["stats"]["inserted"] == 2
    r2 = apply_merge(payload, root=tmp_path)
    assert r2["stats"]["unchanged"] == 2
    assert r2["history_n"] == 0
    pool = json.loads((tmp_path / "data/tracking_pool/pool.json").read_text(encoding="utf-8"))
    assert pool["schema"] == "cta-tracking-pool-v1"
    assert pool["live_trading"] is False


def test_horizon_tag_hypothesis_from_sheet_baskets():
    assert hypothesize_horizon_tag(tier="A", baskets=["折中5"])[0] == "short_trend"
    assert hypothesize_horizon_tag(tier="A", baskets=["趋势版", "折中5"])[0] == "long_trend_candidate"
    assert hypothesize_horizon_tag(tier="B", baskets=[])[0] == "unclassified"


def test_long_trend_candidate_has_no_entry_conclusions(tmp_path: Path):
    from research.tracking_pool.analyze import analyze_code

    entry = _entry(
        "MA",
        "2026-12-11T00:00:00+08:00",
        baskets=["趋势版"],
        horizon_tag="long_trend_candidate",
        horizon_tag_note="test",
    )
    # empty root → no l1/tech; still must defer conclusions
    row = analyze_code("MA", entry, root=tmp_path, universe={}, l1={}, tech={}, vol={})
    assert row["entry_condition"]["meaning"] == "deferred_until_n1_slow_trend"
    assert row["entry_condition"]["conclusions"] is None
    assert "horizon_long_trend_deferred_to_n1" in row["entry_condition"]["blockers"]


def test_apply_user_decisions_c_y_atr_and_reference_lot(tmp_path: Path):
    from research.tracking_pool.decisions import apply_user_decisions, has_per_contract_bars
    from research.tracking_pool.schema import empty_pool

    pool = empty_pool()
    pool["account"] = {
        "equity_yuan": 200000,
        "per_symbol_risk_budget_yuan": 4000,
        "per_symbol_margin_cap_yuan": 30000,
    }
    pool["entries"] = {
        "C": _entry(
            "C",
            "2026-12-11T00:00:00+08:00",
            name="黄玉米",
            metrics={
                "wind_2x_atr20_yuan": 415,
                "ths_2x_atr20_yuan": 334,
                "atr_diff_ratio": 1.24,
                "adv_3y_yi_wind": 108.6,
                "adv_12m_yi_wind": 131.87,
            },
            position={"live_lots_a_only": 9, "shadow_risk_units": 1},
        ),
        "Y": _entry(
            "Y",
            "2026-12-11T00:00:00+08:00",
            name="大豆原油",
            tier="B",
            layer="B 仅影子跟踪",
            baskets=["趋势版"],
            horizon_tag="long_trend_candidate",
            metrics={
                "wind_2x_atr20_yuan": 2032,
                "ths_2x_atr20_yuan": 1921,
                "atr_diff_ratio": 1.05,
            },
        ),
        "FU": _entry(
            "FU",
            "2026-12-11T00:00:00+08:00",
            tier="B",
            layer="B 仅影子跟踪",
            metrics={
                "wind_2x_atr20_yuan": 1399,
                "ths_2x_atr20_yuan": 3057,
                "atr_diff_ratio": 2.18,
            },
            position={"live_lots_a_only": 0},
        ),
    }
    out = apply_user_decisions(pool, root=tmp_path)
    assert out["account"]["reference_lot_budget_label"] == "参考手数口径"
    assert out["account"]["reference_lot_budget_yuan"] == 4000
    assert "per_symbol_risk_budget_yuan" not in out["account"]
    assert out["entries"]["C"]["tracking_role"] == "shadow_only"
    assert out["entries"]["C"]["exclude_from_core_ranking"] is True
    assert out["entries"]["C"]["formal_backtest"] is False
    assert out["entries"]["C"]["data_status"] == "pending_per_contract"
    assert has_per_contract_bars(tmp_path, "C") is False
    assert out["entries"]["Y"]["name"] == "豆油"
    assert out["entries"]["Y"]["exchange"] == "DCE"
    assert out["entries"]["Y"]["name_aliases"]["wind"] == "大豆原油"
    assert out["entries"]["FU"]["metrics"]["atr_status"] == "待重算"
    assert out["entries"]["FU"]["exclude_from_core_ranking"] is True
    assert out["policy"]["core_list"]["meaning"] == "observation_label_only_not_conclusion"


def test_rank_core_prefers_a_tier_in_universe_with_liquidity():
    pool = empty_pool()
    pool["entries"] = {
        "RB": _entry(
            "RB",
            "2026-12-11T00:00:00+08:00",
            metrics={
                "adv_3y_yi_wind": 500,
                "adv_12m_yi_wind": 200,
                "atr_diff_ratio": 1.2,
                "conservative_2x_atr20_yuan": 866,
                "conservative_margin_1lot_yuan": 2375,
            },
            position={"live_lots_a_only": 4, "rounding_loss": 0.13, "shadow_risk_units": 1},
        ),
        "C": _entry(
            "C",
            "2026-12-11T00:00:00+08:00",
            metrics={
                "adv_3y_yi_wind": 100,
                "adv_12m_yi_wind": 100,
                "atr_diff_ratio": 1.2,
                "conservative_2x_atr20_yuan": 415,
                "conservative_margin_1lot_yuan": 1711,
            },
            position={"live_lots_a_only": 9, "rounding_loss": 0.06, "shadow_risk_units": 1},
        ),
        "CJ": _entry(
            "CJ",
            "2026-12-11T00:00:00+08:00",
            layer="B 仅影子跟踪",
            tier="B",
            fail_reason="流动性<50亿",
            metrics={"adv_3y_yi_wind": 30, "adv_12m_yi_wind": 30, "atr_diff_ratio": 1.4},
            position={"live_lots_a_only": 0, "shadow_risk_units": 1},
        ),
    }
    # minimal fake root with universe + empty l1/tech
    root = Path(__file__).resolve().parents[1]  # use real repo universe
    analysis = analyze_pool(pool, root=root)
    ranked = rank_core_candidates(analysis, pool)
    codes = [r["code"] for r in ranked]
    assert "RB" in codes
    assert "C" not in codes  # out of formal universe → not core openable
    assert "CJ" not in codes  # B tier reference only
