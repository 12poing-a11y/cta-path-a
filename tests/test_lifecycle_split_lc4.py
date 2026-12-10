# -*- coding: utf-8 -*-
"""LC-4 acceptance machinery (spec §11): reconciliation gate, P-version coverage, engine ledger
hook, snapshot integrity, pairing and bias statistics. All inputs are synthetic and written to
tmp_path. Nothing here reads the real cache or the snapshot, and nothing writes to the repo.
"""
from __future__ import annotations

import json
import os
import stat
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if "ifind_call" not in sys.modules:
    stub = types.ModuleType("ifind_call")
    stub.active_slot = lambda *a, **k: None
    stub.call = lambda *a, **k: {}
    stub.usage_report = lambda: {"count": 0, "calls": []}
    sys.modules["ifind_call"] = stub

from research.audit.lifecycle import reconcile as rc  # noqa: E402
from research.audit import lifecycle as _pkg  # noqa: E402,F401
from research.audit.lifecycle import snapshot as snp  # noqa: E402
from research.audit.lifecycle import trade_attribution as ta  # noqa: E402
from research.audit.lifecycle.engine_ledger import EngineLedger  # noqa: E402

META = {"mult": 10.0, "tick": 1.0, "fee_rate": 0.0, "fee_yuan": 0.0, "bucket": "t"}


def _cost_fn(slip: float, fee: float = 1.0):
    from path_a_filters import fill_cost

    return lambda px, lots: fill_cost(META, px, lots, slippage_ticks=slip, fee_mult=fee)


# ───────────────────────── gate rules and tolerances ─────────────────────────


def test_tolerances_and_labels_match_preregistration():
    assert rc.TOL_TRADE_YUAN == 1e-6
    assert rc.TOL_DAY_YUAN == 0.005
    assert rc.TOL_CUM_YUAN == 0.005
    assert rc.INVALID_LABEL == "invalid_for_performance_conclusion"


def test_gate_passes_only_when_every_check_is_clean():
    ok = rc.gate_verdict(trade_failures=0, unpriced_failures=0, day_failures=0,
                         cumulative_ok=True, unhooked_increments=0)
    assert ok["status"] == "PASS" and ok["label"] == rc.PASS_LABEL
    for kw in ({"trade_failures": 1}, {"unpriced_failures": 1}, {"day_failures": 1},
               {"cumulative_ok": False}, {"unhooked_increments": 1}):
        base = dict(trade_failures=0, unpriced_failures=0, day_failures=0,
                    cumulative_ok=True, unhooked_increments=0)
        base.update(kw)
        bad = rc.gate_verdict(**base)
        assert bad["status"] == "FAIL" and bad["label"] == rc.INVALID_LABEL, kw


def test_gate_fails_on_structural_assertion():
    bad = rc.gate_verdict(trade_failures=0, unpriced_failures=0, day_failures=0, cumulative_ok=True,
                          unhooked_increments=0, assertion_failures=["p_version_roll_events=3"])
    assert bad["status"] == "FAIL" and "p_version_roll_events=3" in bad["failures"]


def test_reconcile_days_uses_tolerance_and_reports_max_residual():
    res = rc.reconcile_days({"d1": 10.0, "d2": 5.0}, {"d1": 10.004, "d2": 5.0})
    assert res["ok"] is True and res["max_abs_residual"] == pytest.approx(0.004)
    bad = rc.reconcile_days({"d1": 10.0}, {"d1": 10.01})
    assert bad["ok"] is False and bad["failures"][0]["date"] == "d1"
    # a day the engine reports but the hook never saw is a failure too
    assert rc.reconcile_days({}, {"d3": 1.0})["ok"] is False


def test_reconcile_cumulative_identity():
    ok = rc.reconcile_cumulative(closed_realized_total=700.0, open_mtm_total=-200.0,
                                 equity0=1000.0, equity_end=1500.0)
    assert ok["ok"] is True
    bad = rc.reconcile_cumulative(700.0, -200.0, 1000.0, 1502.0)
    assert bad["ok"] is False
    # an external cash flow must be declared, otherwise it counts as a failure
    assert rc.reconcile_cumulative(700.0, -200.0, 1000.0, 1600.0, external_flows=100.0)["ok"] is True


# ───────────────────────── three-level checks on engine-produced trades ─────────────────────────


def _engine_scenario(tmp_path, *, old_store: bool = True, new_store: bool = True,
                     n: int = 12, r: int = 5, stop: float = 2900.0):
    """Long AA, entry 3000; main moves from AA2601 to AA2605 at index r; spread +50 on the new."""
    from book_core import PositionEngine
    from research.data_quality.main_map import MainMap

    days = [f"2026-03-{i + 2:02d}" for i in range(n)]
    old = [3000.0 + 10.0 * i for i in range(n)]
    rows_old = [{"date": d, "open": c, "high": c + 5, "low": c - 5, "close": c, "volume": 1000}
                for d, c in zip(days, old)]
    rows_new = [{"date": d, "open": c + 50, "high": c + 55, "low": c + 45, "close": c + 50, "volume": 1000}
                for d, c in zip(days, old)]
    rows_new[-1]["low"] = 2890.0  # below both the raw stop (2900) and the shifted stop (2950): the last day stops out
    cont = [dict(rows_old[i] if i < r else rows_new[i]) for i in range(n)]
    series = {"AA": {"hist": cont, "meta": dict(META)}}
    mm = MainMap(maps={"AA": {d: ("AA2601" if i < r else "AA2605") for i, d in enumerate(days)}})
    cdir = tmp_path / ".cache" / "contracts"
    cdir.mkdir(parents=True, exist_ok=True)
    if old_store:
        (cdir / "AA2601.json").write_text(json.dumps(rows_old), encoding="utf-8")
    if new_store:
        (cdir / "AA2605.json").write_text(json.dumps(rows_new), encoding="utf-8")
    eng = PositionEngine(series=series, main_map=mm, adj={}, curves={}, mode="base",
                         contract_root=tmp_path, minute_root=tmp_path, freeze_fix=True,
                         slippage_ticks=1.0, fee_mult=1.0)
    eng._load_minute = None
    p = {"code": "AA", "direction": "多", "entry": 3000.0, "stop": float(stop), "target": 3600.0,
         "lots": 2, "entry_date": days[0], "fill_price_basis": "continuous_proxy",
         "fill_contract": None, "held_contract": "AA2601", "reason": "path_a", "last_mark": 3000.0}
    return eng, p, days


def _run_position(eng, p, days, ledger):
    """Manage a hand-built position. Test scaffolding: the entry fill is booked here exactly as
    ``fill_selected`` books it (one fill cost on the entry price), so the ledger is complete.
    The real fill path is exercised by the LC-4 run itself."""
    acc = {"price_pnl": 0.0, "day_cost": 0.0}
    row = None
    entry_cost = _cost_fn(1.0)(float(p["entry"]), int(p["lots"]))
    with ledger.install():
        rec = ledger._rec(p, "AA")
        acc["day_cost"] += entry_cost
        rec.add(days[0], 0.0, entry_cost, "fill")
        ledger.day_hooked[days[0]] -= entry_cost
        for k in range(1, len(days)):
            row = eng.manage("AA", p, days[k], prev_d=days[k - 1],
                             nxt=days[k + 1] if k + 1 < len(days) else None, acc=acc)
            if row is not None:
                break
    return row, acc


def test_shifted_roll_trade_reconciles_level1_with_engine_booking(tmp_path):
    eng, p, days = _engine_scenario(tmp_path)
    ledger = EngineLedger()
    row, acc = _run_position(eng, p, days, ledger)
    assert row is not None and row["reason"] == "stop"
    events = row.get("roll_events") or []
    assert [e["status"] for e in events] == ["shifted"], events
    rec = ledger.recs[id(p)]
    cost = _cost_fn(1.0)
    legs = ta.decompose_trade(row, META, cost_fn=cost)
    res = rc.reconcile_trade(rec.realized_or_open_total, legs)
    assert res["ok"], res
    assert abs(res["residual"]) <= rc.TOL_TRADE_YUAN
    # the ledger hook saw every engine increment of the position
    assert rec.realized_or_open_total == pytest.approx(acc["price_pnl"] - acc["day_cost"], abs=1e-6)
    # the shift itself is never booked as P&L: the engine's total equals the three-ledger total
    assert legs.shift_memo == pytest.approx(50.0)


def test_sub_tick_prices_reconcile_only_with_engine_exact_values(tmp_path):
    """The closed row stores round(x, 4). A stop at 2900.12345 makes the exit unrounded; the
    identity must use the engine's exact exit price, which the ledger captures from the engine's
    own exit fill-cost argument, not from the rounded row."""
    eng, p, days = _engine_scenario(tmp_path, stop=2900.12345)
    ledger = EngineLedger()
    row, _acc = _run_position(eng, p, days, ledger)
    assert row is not None and row["reason"] == "stop"
    rec = ledger.recs[id(p)]
    assert rec.exit_px is not None and rec.exit_px != row["exit"]  # rounding really happened
    # the rounded-row view is off by more than the 1e-6 tolerance
    legacy = rc.reconcile_trade(rec.realized_or_open_total, ta.decompose_trade(row, META, cost_fn=_cost_fn(1.0)))
    assert not legacy["ok"]
    # the exact-row view reconciles, and the substituted values match the engine's rounded written values
    ex, problems = EngineLedger.exact_row(row, rec)
    assert problems == []
    res = rc.reconcile_trade(rec.realized_or_open_total, ta.decompose_trade(ex, META, cost_fn=_cost_fn(1.0)))
    assert res["ok"], res


def test_unpriced_roll_is_identity_checked_not_split(tmp_path):
    # old contract has no real bar on the roll day: the engine cannot price the held leg
    eng, p, days = _engine_scenario(tmp_path, old_store=False, new_store=True)
    ledger = EngineLedger()
    row, _acc = _run_position(eng, p, days, ledger)
    assert row is not None
    events = row.get("roll_events") or []
    assert events and all(e["status"] == "unpriced_cont" for e in events)
    legs = ta.decompose_trade(row, META, cost_fn=_cost_fn(1.0))
    assert legs.bucket == "abnormal" and legs.reason == "unpriced_roll"
    identity = rc.unpriced_identity_pnl(row, META, _cost_fn(1.0))
    res = rc.reconcile_unpriced(ledger.recs[id(p)].realized_or_open_total, identity)
    assert res["ok"], res


def test_unknown_position_increments_are_unattributed(tmp_path):
    eng, p, days = _engine_scenario(tmp_path)
    ledger = EngineLedger()
    acc = {"price_pnl": 0.0, "day_cost": 0.0}
    with ledger.install():  # no _rec: the position was never registered by a fill
        eng.manage("AA", p, days[1], prev_d=days[0], nxt=days[2], acc=acc)
    assert ledger.unattributed, "increments from an unregistered position must be flagged"
    assert ledger.unattributed[0]["where"] == "manage_unknown_position"


def test_hook_is_read_only_and_restores_engine_methods(tmp_path):
    from book_core import PositionEngine

    before = (PositionEngine.manage, PositionEngine.fill_selected)
    with EngineLedger().install():
        assert PositionEngine.manage is not before[0]
    assert (PositionEngine.manage, PositionEngine.fill_selected) == before


# ───────────────────────── P-version coverage on signal-used days (spec §11.1) ─────────────────────────


def _hist(vals, *, vol=1000, gaps=(), suspended=()):
    out = []
    for i, c in enumerate(vals):
        b = {"date": f"2026-04-{i + 1:02d}", "open": c, "high": c + 2, "low": c - 2, "close": c,
             "volume": vol}
        if i in gaps:
            b["close"] = None
        if i in suspended:
            b["volume"] = 0
        out.append(b)
    return out


def test_p_coverage_counts_only_signal_used_days_and_excludes_gaps(tmp_path):
    from research.data_quality.adjusted import build_adjusted_series
    from research.data_quality.main_map import MainMap

    hist = _hist([100.0 + i for i in range(12)], gaps=(4,), suspended=(7,))
    adj = build_adjusted_series("AA", hist, MainMap(), root=tmp_path)
    cov = rc.p_fallback_coverage(hist, adj)
    assert cov["missing_bars"] == 1 and cov["suspended_bars"] == 1
    # day 4 (gap) and day 5 (its prev is the gap) and day 7 (suspended) are not valid signal days
    assert cov["valid_signal_days"] == 11 - 3
    assert cov["fallback_valid_days"] == cov["valid_signal_days"]
    assert cov["roll_valid_days"] == 0
    assert cov["all_valid_days_fallback"] and cov["no_roll_on_valid_days"]


def test_p_coverage_flags_a_roll_day_when_one_is_present(tmp_path):
    from research.data_quality.adjusted import build_adjusted_series
    from research.data_quality.main_map import MainMap

    hist = _hist([100.0 + i for i in range(6)])
    mm = MainMap(maps={"AA": {h["date"]: ("AA2601" if i < 3 else "AA2605") for i, h in enumerate(hist)}})
    adj = build_adjusted_series("AA", hist, mm, root=tmp_path)
    cov = rc.p_fallback_coverage(hist, adj)
    assert cov["roll_valid_days"] >= 1  # a populated map does register real rolls (control)


# ───────────────────────── calibration statistics and keys ─────────────────────────


def test_bootstrap_ci_is_reproducible_and_brackets_the_mean():
    vals = [0.10, -0.05, 0.02, 0.08, -0.01, 0.04, 0.00, 0.06]
    a = ta.calibration_stats(vals)
    b = ta.calibration_stats(vals)
    assert a == b  # fixed seed
    assert a["n"] == 8 and a["mean"] == pytest.approx(sum(vals) / 8)
    lo, hi = a["ci95"]
    assert lo <= a["mean"] <= hi
    assert a["q1"] <= a["median"] <= a["q3"]
    assert ta.calibration_stats([0.1])["ci95"] is None


def test_pairing_key_includes_signal_date_and_strategy():
    base = {"code": "XX", "entry_date": "2026-03-02", "direction": "多", "entry": 100.0,
            "stop": 90.0, "exit": 110.0}
    p = [{**base, "signal_date": "2026-03-01"}]
    c_same = [{**base, "signal_date": "2026-03-01", "fill_price_basis": "contract"}]
    c_other_signal = [{**base, "signal_date": "2026-02-27"}]
    pairs, only_p, only_c = ta.pair_common(p, c_same)
    assert len(pairs) == 1 and only_p == 0 and only_c == 0
    pairs, only_p, only_c = ta.pair_common(p, c_other_signal)
    assert pairs == [] and only_p == 1 and only_c == 1
    pairs, _, _ = ta.pair_common(p, c_same, strategy="other")
    assert len(pairs) == 1 and pairs[0]["key"][3] == "other"  # strategy tag is part of the key


def test_overlap_reports_min_share_and_raw_counts():
    assert ta.overlap_ratio(8, 10, 9) == pytest.approx(min(8 / 10, 8 / 9))
    assert ta.overlap_ratio(0, 5, 5) == 0.0


# ───────────────────────── snapshot integrity ─────────────────────────


def _fake_main(root: Path) -> Path:
    (root / ".cache" / "history").mkdir(parents=True)
    (root / ".cache" / "contracts").mkdir(parents=True)
    (root / ".cache" / "gamma_wall" / "raw").mkdir(parents=True)
    (root / ".cache" / "sina" / "2026-12-08").mkdir(parents=True)
    (root / ".cache" / "sina" / "2026-12-10").mkdir(parents=True)
    bars = [{"date": "2026-12-08", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 3},
            {"date": "2026-12-09", "open": 1, "high": 2, "low": 0.5, "close": 1.6, "volume": 3},
            {"date": "2026-12-10", "open": 1, "high": 2, "low": 0.5, "close": 1.7, "volume": 3}]
    (root / ".cache" / "history" / "AA0.json").write_text(json.dumps({"bars": bars}), encoding="utf-8")
    (root / ".cache" / "history" / "notes.json").write_text("{}", encoding="utf-8")
    (root / ".cache" / "contracts" / "AA2601.json").write_text(json.dumps(bars), encoding="utf-8")
    (root / ".cache" / "contracts" / "readme.json").write_text("{}", encoding="utf-8")
    (root / ".cache" / "gamma_wall" / "raw" / "AA2601_daily.json").write_text("[]", encoding="utf-8")
    (root / ".cache" / "gamma_wall" / "raw" / "CF_2026-11-05.json").write_text("{}", encoding="utf-8")
    (root / ".cache" / "sina" / "2026-12-08" / "AA2601.json").write_text("[]", encoding="utf-8")
    (root / ".cache" / "sina" / "2026-12-08" / "AA0.json").write_text("[]", encoding="utf-8")
    (root / ".cache" / "sina" / "2026-12-10" / "AA2601.json").write_text("[]", encoding="utf-8")
    (root / "universe.json").write_text('{"symbols": []}', encoding="utf-8")
    return root


def _unlock(path: Path) -> None:
    for p in path.rglob("*"):
        if p.is_file():
            os.chmod(p, stat.S_IREAD | stat.S_IWRITE)


def test_plan_copies_only_engine_readable_files_and_excludes_after_cutoff(tmp_path):
    main = _fake_main(tmp_path / "main")
    plan = snp.plan_snapshot(main, "2026-12-09")
    rels = {rel for _src, rel, _g in plan["items"]}
    assert ".cache/history/AA0.json" in rels and "universe.json" in rels
    assert ".cache/history/notes.json" not in rels
    assert ".cache/contracts/readme.json" not in rels
    assert ".cache/gamma_wall/raw/AA2601_daily.json" in rels
    assert ".cache/gamma_wall/raw/CF_2026-11-05.json" not in rels
    assert ".cache/sina/2026-12-08/AA2601.json" in rels
    assert ".cache/sina/2026-12-08/AA0.json" not in rels  # continuous sina file, not engine input
    assert not any("2026-12-10" in rel for rel in rels)  # after cutoff
    assert plan["sina_dates_after_cutoff"] == ["2026-12-10"]


def test_build_verify_and_tamper_detection(tmp_path):
    main = _fake_main(tmp_path / "main")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "universe.json").write_text('{"symbols": []}', encoding="utf-8")
    (repo / "configs" / "calendar").mkdir(parents=True)
    (repo / "configs" / "calendar" / "delivery_rules.json").write_text('{"by_product": {}}', encoding="utf-8")
    snap = tmp_path / "snap"
    try:
        manifest = snp.build_snapshot(main, snap, "2026-12-09", repo_root=repo)
        assert manifest["file_count"] == len(manifest["entries"]) == 6
        assert manifest["by_group"]["history"] == 1
        # S2 amendment: the overlay's delivery rules are part of the snapshot and match the repo copy
        rules = next(e for e in manifest["entries"] if e["path"] == "configs/calendar/delivery_rules.json")
        assert rules["sha256"] == snp.sha256_file(repo / "configs" / "calendar" / "delivery_rules.json")
        assert manifest["delivery_rules_sha256"] == rules["sha256"]
        assert snp.rehash_snapshot(snap, manifest)["ok"] is True
        assert snp.verify_against_source(main, manifest)["ok"] is True
        # refusing to overwrite an existing snapshot
        with pytest.raises(FileExistsError):
            snp.build_snapshot(main, snap, "2026-12-09", repo_root=repo)
        # tamper with a copied file: the post-run recheck must fail
        target = snap / ".cache" / "history" / "AA0.json"
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE)
        target.write_text("tampered", encoding="utf-8")
        bad = snp.rehash_snapshot(snap, manifest)
        assert bad["ok"] is False and bad["mismatches"]
        # source changed after snapshot: verification against source must fail
        src = main / ".cache" / "contracts" / "AA2601.json"
        os.chmod(src, stat.S_IREAD | stat.S_IWRITE)
        src.write_text("[]", encoding="utf-8")
        assert snp.verify_against_source(main, manifest)["ok"] is False
    finally:
        _unlock(snap)
        _unlock(main)
