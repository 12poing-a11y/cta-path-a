# -*- coding: utf-8 -*-
"""LC-4 runner: contract-lifecycle split, P/C backtests under the acceptance gate (spec §11.5).

Stages, in the mandated order (each refuses to run unless the previous stage left a passing file):

  snapshot   copy the engine-readable files from the main checkout into a manifest-hashed snapshot
  verify     re-hash the snapshot, re-hash the sources, check counts / paths / coverage / universe
  inputs     load the series and build the main map from the snapshot only (read trace must be clean)
  oos        register the OOS consumption (path_a_base, 2025-08-21..2026-12-09) and the experiment
  run        one P or C backtest with the engine ledger hook; post-run snapshot re-hash; 3-level gate
  calibrate  P/C pairing on the fixed key, bias statistics, full-sample comparison, regime / gate-2 tables

Nothing here edits the formal engine, formal configs or trading rules. Parameters are not tuned from
results. The main checkout is read-only: any write under it is refused by the IO trace.
"""
from __future__ import annotations

import argparse
import builtins
import copy
import hashlib
import io
import json
import os
import sys
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, Iterator

AUDIT_ROOT = Path(__file__).resolve().parents[3]
MAIN_ROOT = Path("D:/AI/cta-path-a")
SNAP_DIR = Path("D:/AI/cta-path-a-snapshots/lc4-cutoff-2026-12-09-s2")  # outside git on purpose (≈1.2 GB)
# S2 amendment (user-approved): S1 omitted configs/calendar/delivery_rules.json. S1 is kept unchanged.
S1_SNAPSHOT_AGGREGATE = "6c39f8c41f799c2a6a6c185c95239a1deb0695ba5a01f8188a9a40b9f6c3c990"
S1_PRIOR_OOS_ACCESSES = 1  # the single S1 access already recorded in approved/oos_access_log.jsonl
OUT_DIR = AUDIT_ROOT / "data" / "research_audit" / "lifecycle" / "lc4"
SPEC_JSON = AUDIT_ROOT / "research" / "audit" / "lifecycle" / "lifecycle_spec_draft.json"

CUTOFF = "2026-12-09"
OOS_START = "2025-08-21"
OOS_END = "2026-12-09"
STRATEGY_ID = "path_a_base"
EXPERIMENT_ID = "exp_path_a_lifecycle_split_v1"
SCENARIOS = ("stress", "base")  # Stress is primary, Base is sensitivity; Extreme needs separate approval
VARIANTS = ("P", "C")

_SNAP_R = SNAP_DIR
_MAIN_R = MAIN_ROOT
_AUDIT_R = AUDIT_ROOT
_AUDIT_CACHE_R = AUDIT_ROOT / ".cache"
_OUT_R = OUT_DIR


def _resolved(p: Path) -> Path:
    try:
        return p.resolve()
    except OSError:
        return p


# ═════════════════════════════════════════════════════════ IO trace (read-only guard)


class IOTrace:
    """Counts every ``open`` made while installed. Reads from the main checkout or from the audit
    worktree's own ``.cache`` are violations; any write under the main checkout is refused."""

    def __init__(self) -> None:
        self.counts: Counter[str] = Counter()
        self.other_paths: set[str] = set()
        self.violations: list[str] = []
        self.blocked_writes: list[str] = []

    def classify(self, p: Path) -> str:
        rp = _resolved(p)
        if rp.is_relative_to(_resolved(_SNAP_R)):
            return "snapshot"
        if rp.is_relative_to(_resolved(_MAIN_R)):
            return "main_repo"
        if rp.is_relative_to(_resolved(_AUDIT_CACHE_R)):
            return "audit_cache"
        if rp.is_relative_to(_resolved(_OUT_R)):
            return "output"
        if rp.is_relative_to(_resolved(_AUDIT_R)):
            return "audit_repo"
        return "external"

    def observe(self, p: Path, mode: str) -> None:
        if any(c in mode for c in "wax+"):
            if _resolved(p).is_relative_to(_resolved(_MAIN_R)):
                self.blocked_writes.append(str(p))
                raise PermissionError(f"write under main checkout refused: {p}")
            self.counts["write"] += 1
            return
        cls = self.classify(p)
        self.counts[cls] += 1
        if cls in ("main_repo", "audit_cache"):
            if str(p) not in self.violations:
                self.violations.append(str(p))
        elif cls in ("audit_repo", "external") and len(self.other_paths) < 400:
            self.other_paths.add(str(p))

    def summary(self) -> dict[str, Any]:
        return {
            "counts": dict(self.counts),
            "violations": self.violations[:200],
            "violation_count": len(self.violations),
            "blocked_writes": self.blocked_writes,
            "non_snapshot_paths_sample": sorted(self.other_paths)[:200],
        }


@contextmanager
def io_trace(trace: IOTrace) -> Iterator[IOTrace]:
    orig = io.open

    def _traced(file, mode="r", *args, **kwargs):
        if isinstance(file, (str, bytes, os.PathLike)):
            trace.observe(Path(os.fsdecode(file)), str(mode))
        return orig(file, mode, *args, **kwargs)

    io.open = _traced
    builtins.open = _traced
    try:
        yield trace
    finally:
        io.open = orig
        builtins.open = orig


# ═════════════════════════════════════════════════════════ helpers


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _dump(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _require(name: str, *, ok_key: str = "ok") -> dict[str, Any]:
    p = OUT_DIR / name
    if not p.is_file():
        raise SystemExit(f"stop: prerequisite {name} missing (spec §11.5 order)")
    data = _load(p)
    if data.get(ok_key) is not True:
        raise SystemExit(f"stop: prerequisite {name} did not pass")
    return data


def _log(msg: str) -> None:
    print(f"[lc4 {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _code_hashes() -> dict[str, str]:
    """Hash of the runner-side code and spec that defines this experiment."""
    lc = AUDIT_ROOT / "research" / "audit" / "lifecycle"
    files = [SPEC_JSON, lc / "run_lc4.py", lc / "trade_attribution.py", lc / "reconcile.py",
             lc / "engine_ledger.py", lc / "snapshot.py", lc / "contract_lifecycle.py"]
    return {f.name: _sha(f) for f in files if f.is_file()}


def load_series_from_snapshot() -> tuple[dict[str, Any], dict[str, Any]]:
    from research.audit.pilots.entry_consistency import load_offline_daily_series

    return load_offline_daily_series(SNAP_DIR, end_date=CUTOFF)


def _series_index(series: dict[str, Any]) -> tuple[dict[str, list[str]], dict[str, dict[str, int]]]:
    dates = {c: [str(b["date"])[:10] for b in s["hist"]] for c, s in series.items()}
    idx = {c: {d: i for i, d in enumerate(ds)} for c, ds in dates.items()}
    return dates, idx


# ═════════════════════════════════════════════════════════ stage 1: snapshot


def stage_snapshot() -> dict[str, Any]:
    from research.audit.lifecycle import snapshot as snp

    if SNAP_DIR.exists() and any(SNAP_DIR.iterdir()):
        raise SystemExit(f"stop: snapshot {SNAP_DIR} already exists; it is built once per experiment")
    _log(f"building snapshot from {MAIN_ROOT} (cutoff {CUTOFF}) -> {SNAP_DIR}")
    t0 = time.time()
    manifest = snp.build_snapshot(MAIN_ROOT, SNAP_DIR, CUTOFF, repo_root=AUDIT_ROOT)
    res = {
        "stage": "snapshot",
        "snapshot_dir": str(SNAP_DIR),
        "file_count": manifest["file_count"],
        "by_group": manifest["by_group"],
        "total_bytes": manifest["total_bytes"],
        "aggregate_sha256": manifest["aggregate_sha256"],
        "excluded": manifest["excluded"],
        "sina_dates_kept": len(manifest["sina_dates_kept"]),
        "sina_dates_after_cutoff": manifest["sina_dates_after_cutoff"],
        "universe_sha256": manifest["universe_sha256"],
        "coverage": {k: v for k, v in manifest["coverage"].items() if k != "history_date_range"},
        "seconds": round(time.time() - t0, 1),
        "ok": True,
    }
    _dump(OUT_DIR / "stage_snapshot.json", res)
    _log(f"snapshot files={manifest['file_count']} groups={manifest['by_group']}")
    return res


# ═════════════════════════════════════════════════════════ stage 2: verify


def stage_verify() -> dict[str, Any]:
    from research.audit.lifecycle import snapshot as snp

    manifest = snp.load_manifest(SNAP_DIR)
    rh = snp.rehash_snapshot(SNAP_DIR, manifest)
    src = snp.verify_against_source(MAIN_ROOT, manifest)
    plan = snp.plan_snapshot(MAIN_ROOT, CUTOFF)  # independent re-plan from the main checkout
    planned = {rel for _s, rel, _g in plan["items"]}
    listed = {e["path"] for e in manifest["entries"]}

    entry_by_path = {e["path"]: e for e in manifest["entries"]}
    uni_entry = entry_by_path.get("universe.json")
    uni_repo = _sha(AUDIT_ROOT / "universe.json") if (AUDIT_ROOT / "universe.json").is_file() else None
    universe_ok = bool(uni_entry) and uni_repo is not None and uni_entry["sha256"] == uni_repo == manifest["universe_sha256"]
    # S2 gate: the overlay's delivery rules must be present in the snapshot and equal the repo version.
    rules_entry = entry_by_path.get("configs/calendar/delivery_rules.json")
    rules_repo = _sha(AUDIT_ROOT / "configs" / "calendar" / "delivery_rules.json")
    rules_ok = bool(rules_entry) and rules_entry["sha256"] == rules_repo == manifest.get("delivery_rules_sha256")

    sina_after = [
        e["path"] for e in manifest["entries"]
        if e["group"] == "sina_monthly" and e["path"].split("/")[2] > CUTOFF
    ]
    # Provenance note (not a gate): the engine runs from the audit checkout and reads its own configs
    # (spec §11.6: universe.json is the repository version). The main checkout's config files can
    # differ, which is recorded here so the reader knows which rule set is in force.
    cfg_rows: dict[str, dict[str, str]] = {}
    names = {"research_cost.json", "execution_rules.json", "universe.json"}
    for base in (AUDIT_ROOT, MAIN_ROOT):
        for n in names:
            if (base / n).is_file():
                cfg_rows.setdefault(n, {})[base.name] = _sha(base / n)
        cdir = base / "configs"
        if cdir.is_dir():
            for f in sorted(cdir.glob("*.json")):
                cfg_rows.setdefault(f"configs/{f.name}", {})[base.name] = _sha(f)
    cfg_mismatch = {k: v for k, v in cfg_rows.items()
                    if len(v) < 2 or len(set(v.values())) != 1}
    checks = {
        "file_count_matches_entries": manifest["file_count"] == len(manifest["entries"]),
        "planned_paths_equal_manifest": planned == listed,
        "no_sina_after_cutoff": not sina_after,
        "history_files": manifest["by_group"].get("history", 0),
        "contracts_files": manifest["by_group"].get("contracts", 0),
        "gamma_daily_files": manifest["by_group"].get("gamma_raw_daily", 0),
        "sina_monthly_files": manifest["by_group"].get("sina_monthly", 0),
        "universe_matches_repo": universe_ok,
        "delivery_rules_in_snapshot_matches_repo": rules_ok,
        "provenance_config_differences_audit_vs_main": cfg_mismatch,
    }
    ok = (rh["ok"] and src["ok"] and checks["file_count_matches_entries"]
          and checks["planned_paths_equal_manifest"] and not sina_after and universe_ok and rules_ok
          and checks["history_files"] > 0 and checks["contracts_files"] > 0)
    res = {
        "stage": "verify",
        "ok": bool(ok),
        "rehash_snapshot": {k: v for k, v in rh.items() if k != "mismatches"} | {"mismatch_count": len(rh["mismatches"])},
        "source_unchanged": src,
        "checks": checks,
        "coverage": {
            "contracts_files_with_bars_after_cutoff_count": len(manifest["coverage"].get("contracts_files_with_bars_after_cutoff", [])),
            "contracts_date_max": manifest["coverage"].get("contracts_date_max"),
        },
        "note": "contract files with bars after the cutoff are copied as-is; the loader truncates the "
                "series at the cutoff and the run asserts no bar after the cutoff is used",
    }
    _dump(OUT_DIR / "verification.json", res)
    _log(f"verify ok={ok} rehash_ok={rh['ok']} source_ok={src['ok']} universe_ok={universe_ok}")
    return res


# ═════════════════════════════════════════════════════════ stage 3: inputs


def stage_inputs() -> dict[str, Any]:
    from research.data_quality.main_map import build_main_map

    _require("verification.json")
    trace = IOTrace()
    with io_trace(trace):
        series, uni = load_series_from_snapshot()
        dates, _ = _series_index(series)
        first = min(d[0] for d in dates.values() if d)
        last = max(d[-1] for d in dates.values() if d)
        mm = build_main_map(series, root=SNAP_DIR, start=first)
    bars_after = sum(1 for ds in dates.values() for d in ds if d > CUTOFF)
    matched_days = sum(1 for c in mm.maps for v in mm.maps[c].values() if v is not None)
    summary = trace.summary()
    ok = (not summary["violations"]) and bars_after == 0 and summary["counts"].get("snapshot", 0) > 0
    res = {
        "stage": "inputs",
        "ok": bool(ok),
        "codes_loaded": len(series),
        "universe_codes": len(uni.get("symbols", [])),
        "first_date": first,
        "last_date": last,
        "bars_after_cutoff": bars_after,
        "main_map_matched_days": matched_days,
        "io": summary,
    }
    _dump(OUT_DIR / "inputs_confirmation.json", res)
    _log(f"inputs ok={ok} codes={len(series)} reads={summary['counts']} violations={summary['violation_count']}")
    if not ok:
        raise SystemExit("stop: inputs not confined to the snapshot (see inputs_confirmation.json)")
    return res


# ═════════════════════════════════════════════════════════ stage 4: OOS + experiment registration


def stage_oos() -> dict[str, Any]:
    from research.audit.experiment_ledger import register_structured_experiment
    from research.audit.lifecycle import snapshot as snp
    from research.audit.oos_tracker import get_oos_status, record_oos_access

    _require("verification.json")
    _require("inputs_confirmation.json")
    if (OUT_DIR / "oos_registration.json").exists():
        raise SystemExit("stop: OOS already registered for this experiment; not re-consumed")
    before = get_oos_status(strategy_id=STRATEGY_ID, oos_start=OOS_START, oos_end=OOS_END, root=AUDIT_ROOT)
    # Only the S1 access may exist before this amendment run: exactly one more access is allowed, bound to S2.
    s1_events = [e for e in before["events"] if e.get("data_snapshot_id") == S1_SNAPSHOT_AGGREGATE]
    if before["access_count"] != S1_PRIOR_OOS_ACCESSES or len(s1_events) != S1_PRIOR_OOS_ACCESSES:
        raise SystemExit(f"stop: unexpected prior OOS accesses ({before['access_count']}, S1={len(s1_events)})")

    manifest = snp.load_manifest(SNAP_DIR)
    data_snapshot_id = manifest["aggregate_sha256"]
    if data_snapshot_id == S1_SNAPSHOT_AGGREGATE:
        raise SystemExit("stop: S2 snapshot must differ from S1")
    cfg_hash = hashlib.sha256(json.dumps(_code_hashes(), sort_keys=True).encode("utf-8")).hexdigest()
    cost_sha = _sha(MAIN_ROOT / "research_cost.json") if (MAIN_ROOT / "research_cost.json").is_file() else "missing"
    event = record_oos_access(
        strategy_id=STRATEGY_ID,
        oos_start=OOS_START,
        oos_end=OOS_END,
        data_snapshot_id=data_snapshot_id,
        experiment_id=EXPERIMENT_ID,
        accessor="lc4_runner",
        purpose="lifecycle_split_lc4_pc_backtest_s2_amendment",
        root=AUDIT_ROOT,
    )
    after = get_oos_status(strategy_id=STRATEGY_ID, oos_start=OOS_START, oos_end=OOS_END, root=AUDIT_ROOT)
    s2_events = [e for e in after["events"] if e.get("data_snapshot_id") == data_snapshot_id]
    if after["access_count"] != before["access_count"] + 1 or len(s2_events) != 1:
        raise SystemExit(f"stop: OOS registration did not record exactly one S2 access: {after['access_count']}")

    record = {
        "experiment_id": EXPERIMENT_ID,
        "name": "path_a_lifecycle_split_lc4_pc_backtest",
        "kind": "lifecycle_split_pc_comparison",
        "strategy_version": "path_a_base:mode=base:compound=False:signal_layer",
        "data_snapshot_id": data_snapshot_id,
        "config_hash": cfg_hash,
        "sample": {
            "train_start": "2018-01-01",  # full available history; no fitting happens in this run
            "train_end": OOS_START,
            "validation_start": OOS_START,
            "validation_end": OOS_END,
            "oos_start": OOS_START,
            "oos_end": OOS_END,
        },
        "n_trials": len(VARIANTS) * len(SCENARIOS),
        "cost_model_version": f"research_cost.json@sha256:{cost_sha[:16]}",
        "params": {
            "variants": list(VARIANTS),
            "scenarios": list(SCENARIOS),
            "primary_scenario": "stress",
            "mode": "base",
            "compound": False,
            "no_minute": True,
            "option_hedge": False,
            "carry_bypass": False,
            "stop_atr_mult": 0.8,
            "reward_rr": 2.0,
            "snapshot_cutoff": CUTOFF,
        },
        "notes": "LC-4 P/C lifecycle split; OOS consumption registered before any backtest; "
                 "results invalid unless the three-level reconciliation gate passes. "
                 f"S2 amendment (user-approved): snapshot adds configs/calendar/delivery_rules.json; "
                 f"amends S1 snapshot {S1_SNAPSHOT_AGGREGATE[:16]}, whose results are archived unchanged.",
    }
    reg = register_structured_experiment(record, root=OUT_DIR, status="Research")
    res = {
        "stage": "oos",
        "ok": bool(reg.get("ok") and reg.get("status") == "PASS"),
        "oos_key": after["oos_key"],
        "access_count_after": after["access_count"],
        "accessed_at": event["accessed_at"],
        "data_snapshot_id": data_snapshot_id,
        "experiment_ledger": {k: reg.get(k) for k in ("ok", "status", "recorded", "missing", "errors")},
    }
    if not res["ok"]:
        raise SystemExit(f"stop: experiment registration incomplete: {reg}")
    _dump(OUT_DIR / "oos_registration.json", res)
    _log(f"OOS registered key={after['oos_key']} snapshot_id={data_snapshot_id[:12]}")
    return res


# ═════════════════════════════════════════════════════════ stage 5: P / C runs


def _backtest_kwargs(uni: dict[str, Any]) -> dict[str, Any]:
    from research.audit.pilots.entry_consistency import BASELINE_REWARD_RR, BASELINE_STOP_ATR_MULT

    return dict(
        mode="base",
        equity0=float(uni["equity"]),
        risk_pct=float(uni["risk_pct"]),
        max_positions=int(uni["max_positions"]),
        max_gross_pct=float(uni["max_gross_exposure_pct"]),
        max_port_risk=float(uni["max_portfolio_risk_pct"]),
        max_per_bucket=int(uni["max_per_bucket"]),
        min_r20=float(uni["min_r20_pct"]),
        min_r60=float(uni["min_r60_pct"]),
        stop_atr_mult=BASELINE_STOP_ATR_MULT,
        reward_rr=BASELINE_REWARD_RR,
        option_hedge=False,
        carry_bypass={"enabled": False},
        vol_bypass={"enabled": False},
        fill_price="next_open",
        freeze_fix=True,
    )


def run_variant(variant: str, scen: str) -> dict[str, Any]:
    import historical_backtest as hb
    from book_core import PositionEngine  # noqa: F401  (import check: the hook targets this class)
    from path_a_filters import fill_cost
    from research.audit.lifecycle import reconcile as rc
    from research.audit.lifecycle import trade_attribution as ta
    from research.audit.lifecycle.engine_ledger import EngineLedger
    from research.audit.lifecycle import snapshot as snp
    from research.audit.lifecycle import contract_lifecycle as cl
    from research.audit.oos_tracker import get_oos_status
    from research.data_quality.adjusted import build_adjusted_pack
    from research.data_quality.main_map import MainMap

    if variant not in VARIANTS or scen not in SCENARIOS:
        raise SystemExit("bad variant/scenario")
    _require("verification.json")
    _require("inputs_confirmation.json")
    _require("oos_registration.json")
    st = get_oos_status(strategy_id=STRATEGY_ID, oos_start=OOS_START, oos_end=OOS_END, root=AUDIT_ROOT)
    manifest = snp.load_manifest(SNAP_DIR)
    s2_access = [e for e in st["events"] if e.get("data_snapshot_id") == manifest["aggregate_sha256"]]
    if len(s2_access) != 1:
        raise SystemExit(f"stop: S2 OOS access count is {len(s2_access)}, expected 1; refuse to run")
    pre = snp.rehash_snapshot(SNAP_DIR, manifest)
    if not pre["ok"]:
        raise SystemExit("stop: snapshot hash mismatch BEFORE run; results would be void")

    series_base, uni = load_series_from_snapshot()
    dates, idx_of = _series_index(series_base)
    symbols = [s["meta"] for s in series_base.values()]
    series = copy.deepcopy(series_base)  # the engine mutates packs in place
    pack = (series, {}, {})
    kw = _backtest_kwargs(uni)

    if variant == "P":
        ls = {"signal_layer": True, "no_minute": True, "skip_contract_overlay": True, "main_map": MainMap()}
        adjusted = False
    else:
        ls = {"signal_layer": True, "no_minute": True}
        adjusted = True

    run_dir = OUT_DIR / "runs" / f"{variant}_{scen}"
    run_dir.mkdir(parents=True, exist_ok=True)
    trace = IOTrace()
    ledger = EngineLedger()
    state_log: list[dict[str, Any]] = []
    _log(f"run {variant}/{scen} start")
    t0 = time.time()
    with io_trace(trace), ledger.install():
        out = hb.simulate(
            symbols,
            pack=pack,
            compound=False,
            cost_scenario=scen,
            long_sample=ls,
            adjusted_signals=adjusted,
            contract_root=SNAP_DIR,
            state_log=state_log,
            **kw,
        )
    secs = round(time.time() - t0, 1)
    _log(f"run {variant}/{scen} simulate done in {secs}s closed={len(out.get('closed_pnls') or [])}")

    post = snp.rehash_snapshot(SNAP_DIR, manifest)
    eng = ledger.engine
    eng_stats = dict(eng.stats) if eng is not None else {}
    trace_sum = trace.summary()

    def cost_fn_for(meta: dict[str, Any]):
        def _c(px: float, lots: int) -> float:
            return fill_cost(meta, px, lots, slippage_ticks=ledger.slippage_ticks, fee_mult=ledger.fee_mult)

        return _c

    rec_of_row = {id(r.closed_row): r for r in ledger.closed_records()}
    closed_rows = list(out.get("closed_pnls") or [])
    main_fail: list[dict[str, Any]] = []
    unpriced_fail: list[dict[str, Any]] = []
    row_problems: list[dict[str, Any]] = []
    unattr_closed = 0
    n_main = n_abn = 0
    rows_out: list[dict[str, Any]] = []
    for row in closed_rows:
        code = str(row["code"])
        meta = series_base[code]["meta"]
        cost_fn = cost_fn_for(meta)
        rec = rec_of_row.get(id(row))
        if rec is None:
            unattr_closed += 1
            continue
        # decomposition and identity use the engine's full-precision prices; the rounded row is display only
        ex, prob = EngineLedger.exact_row(row, rec)
        if prob:
            row_problems.append({"code": code, "entry_date": row.get("entry_date"), "problems": prob})
        legs = ta.decompose_trade(ex, meta, cost_fn=cost_fn)
        total = rec.realized_or_open_total
        if legs.bucket == "main":
            n_main += 1
            res = rc.reconcile_trade(total, legs)
            if not res["ok"]:
                main_fail.append({"code": code, "entry_date": row.get("entry_date"), **res})
        else:
            n_abn += 1
            ident = rc.unpriced_identity_pnl(ex, meta, cost_fn)
            res = rc.reconcile_unpriced(total, ident)
            if not res["ok"]:
                unpriced_fail.append({"code": code, "entry_date": row.get("entry_date"), **res})
        entry_date = str(row.get("entry_date") or "")[:10]
        i_e = idx_of[code].get(entry_date)
        sig = dates[code][i_e - 1] if (i_e is not None and i_e >= 1) else None
        rows_out.append({
            **{k: row.get(k) for k in ("code", "direction", "lots", "entry", "stop", "target", "exit",
                                       "entry_date", "reason", "fill_price_basis", "fill_contract",
                                       "held_contract", "entry_orig", "R", "r20", "r60", "roll_events")},
            "signal_date": sig,
            "entry_idx": i_e,
            "in_oos": entry_date >= OOS_START,
            "bucket": legs.bucket,
            "legs": {"old": legs.old_leg_points, "new": legs.new_leg_points, "rolled_n": legs.rolled_n,
                     "ledger_old": legs.ledger_old, "ledger_new": legs.ledger_new,
                     "ledger_roll": legs.ledger_roll, "net_pnl": legs.net_pnl},
            "exact": {"entry": ex["entry"], "exit": ex["exit"], "stop": ex.get("stop"),
                      "entry_orig": ex.get("entry_orig")},
            "engine_realized": total,
            "recon_ok": res["ok"],
            "recon_residual": res.get("residual"),
        })

    open_recs = ledger.open_records()
    open_rows = [{
        "code": r.code,
        "direction": r.pos.get("direction"),
        "entry_date": str(r.pos.get("entry_date") or "")[:10],
        "entry": r.pos.get("entry"),
        "lots": r.pos.get("lots"),
        "total_engine_mtm": r.realized_or_open_total,
        "roll_events": len(r.pos.get("roll_events") or []),
    } for r in open_recs]
    closed_total = float(sum(r.realized_or_open_total for r in ledger.closed_records()))
    open_total = float(sum(r.realized_or_open_total for r in open_recs))

    # ── level 2: per trade-day
    reported: dict[str, float] = {}
    prev = float(uni["equity"])
    for e in state_log:
        d = str(e["date"])[:10]
        eq = float(e["equity"])
        reported[d] = reported.get(d, 0.0) + (eq - prev)
        prev = eq
    day_rec = rc.reconcile_days(ledger.day_hooked, reported)

    # ── level 3: cumulative
    equity_end = float(state_log[-1]["equity"]) if state_log else float(uni["equity"])
    cum = rc.reconcile_cumulative(closed_total, open_total, float(uni["equity"]), equity_end)

    # ── structural assertions (spec §11.1 / §11.4)
    assertions: list[str] = []
    if out.get("errors"):
        assertions.append(f"simulate_errors={len(out['errors'])}")
    if trace_sum["violation_count"]:
        assertions.append(f"reads_outside_snapshot={trace_sum['violation_count']}")
    if trace_sum["blocked_writes"]:
        assertions.append(f"writes_under_main_refused={len(trace_sum['blocked_writes'])}")
    if row_problems:
        assertions.append(f"exact_price_vs_written_row_mismatch={len(row_problems)}")
    n_roll_ev = sum(len(r.pos.get("roll_events") or []) for r in ledger.recs.values())
    coverage_tbl: dict[str, Any] = {}
    if variant == "P":
        if n_roll_ev:
            assertions.append(f"P_roll_events={n_roll_ev}")
        if eng_stats.get("roll_shifted_n") or eng_stats.get("roll_unpriced_cont_n") or eng_stats.get("roll_unpriced_n"):
            assertions.append("P_engine_roll_counters_nonzero")
        adj_p = build_adjusted_pack(series_base, MainMap(), root=SNAP_DIR)
        for code in series_base:
            coverage_tbl[code] = _p_cov(series_base[code]["hist"], adj_p[code])
        bad = [c for c, v in coverage_tbl.items() if not (v["all_valid_days_fallback"] and v["no_roll_on_valid_days"])]
        if bad:
            assertions.append(f"P_fallback_coverage_fail={bad}")
    else:
        shifted_long = 0
        for row in closed_rows:
            if row["code"] in cl.LONG_GROUP:
                shifted_long += sum(1 for e in (row.get("roll_events") or []) if e.get("status") == "shifted")
        for r in open_recs:
            if r.code in cl.LONG_GROUP:
                shifted_long += sum(1 for e in (r.pos.get("roll_events") or []) if e.get("status") == "shifted")
        coverage_tbl = {"positive_control_shifted_long_events": shifted_long}
        if shifted_long == 0:
            assertions.append("C_positive_control_no_shifted_long_events")

    # contract-overlay self-check (added after the first C run silently fell back to continuous fills:
    # the overlay raised on a missing config and the engine carried on). C must have a clean overlay
    # AND real contract fills; P must have none.
    cp_report = dict(getattr(hb, "_LAST_PACK", {}).get("contract_pack") or {})
    n_contract_fill = sum(1 for r in closed_rows if str(r.get("fill_price_basis")) == "contract")
    if variant == "C":
        if cp_report.get("error"):
            assertions.append(f"C_contract_overlay_error={cp_report.get('error')}")
        if n_contract_fill == 0:
            assertions.append("C_no_contract_fills")
    else:
        if n_contract_fill:
            assertions.append(f"P_contract_fills_present={n_contract_fill}")

    unhooked = len(ledger.unattributed) + unattr_closed
    trade_failures = len(main_fail) + unattr_closed
    gate = rc.gate_verdict(
        trade_failures=len(main_fail) + unattr_closed,
        unpriced_failures=len(unpriced_fail),
        day_failures=len(day_rec["failures"]),
        cumulative_ok=cum["ok"],
        unhooked_increments=unhooked,
        assertion_failures=assertions,
    )
    if not post["ok"]:
        gate["status"] = "VOID"
        gate["label"] = rc.INVALID_LABEL
        gate["failures"].append("post_run_snapshot_hash_mismatch")
    if gate["status"] != "PASS":
        gate["label"] = rc.INVALID_LABEL

    summary = {
        "variant": variant,
        "scenario": scen,
        "primary": scen == "stress",
        "seconds": secs,
        "adjusted_signals": adjusted,
        "long_sample": {k: (v if k != "main_map" else "MainMap()") for k, v in ls.items()},
        "closed_n": len(closed_rows),
        "contract_fill_n": n_contract_fill,
        "contract_overlay_report": {k: v for k, v in cp_report.items() if k != "symbols"},
        "closed_main_n": n_main,
        "closed_abnormal_unpriced_n": n_abn,
        "open_n": len(open_recs),
        "engine_stats": eng_stats,
        "slippage_ticks": ledger.slippage_ticks,
        "fee_mult": ledger.fee_mult,
        "n_manage": ledger.n_manage,
        "n_fill": ledger.n_fill,
        "pre_run_snapshot_ok": pre["ok"],
        "post_run_snapshot_ok": post["ok"],
        "post_run_snapshot": {k: v for k, v in post.items() if k != "mismatches"} | {"mismatch_count": len(post["mismatches"])},
        "io": trace_sum,
        "level1": {"main_trades": n_main, "main_failures": len(main_fail),
                   "abnormal_unpriced_trades": n_abn, "abnormal_failures": len(unpriced_fail),
                   "unattributed_closed": unattr_closed,
                   "max_abs_main_residual": max((abs(r["recon_residual"] or 0.0) for r in rows_out if r["bucket"] == "main"), default=0.0),
                   "row_rounding_check_failures": len(row_problems),
                   "failures_sample": (main_fail + unpriced_fail)[:50]},
        "level2": {"days": day_rec["days"], "max_abs_residual": day_rec["max_abs_residual"],
                   "failures": len(day_rec["failures"]), "failures_sample": day_rec["failures"][:50],
                   "unhooked_increments": len(ledger.unattributed), "unhooked_sample": ledger.unattributed[:50]},
        "level3": cum,
        "assertions": assertions,
        "coverage_or_control": coverage_tbl if variant == "C" else {"n_codes": len(coverage_tbl),
                                                                  "codes_failing": [c for c, v in coverage_tbl.items()
                                                                                    if not (v["all_valid_days_fallback"] and v["no_roll_on_valid_days"])]},
        "gate": gate,
        "simulate_out_keys_sample": {k: out.get(k) for k in ("closed_n", "expectancy_r", "exits", "avg_held") if k in out},
    }

    _dump(run_dir / "run_summary.json", summary)
    _dump(run_dir / "trades.json", rows_out)
    _dump(run_dir / "open_positions.json", open_rows)
    _dump(run_dir / "equity_daily.json", [{"date": str(e["date"])[:10], "equity": float(e["equity"])} for e in state_log])
    _dump(run_dir / "io_trace.json", trace_sum)
    if variant == "C" and eng is not None:
        _dump(run_dir / "main_map.json", eng.main_map.maps)
    _log(f"run {variant}/{scen} gate={gate['status']} label={gate['label']} failures={gate['failures']}")
    return summary


def _p_cov(hist: list[dict[str, Any]], adj: Any) -> dict[str, Any]:
    from research.audit.lifecycle import reconcile as rc

    return rc.p_fallback_coverage(hist, adj)


def stage_run(variant: str | None, scen: str | None) -> dict[str, Any]:
    _require("oos_registration.json")
    pairs = [(variant, scen)] if variant and scen else [(v, s) for s in SCENARIOS for v in VARIANTS]
    res: dict[str, Any] = {"stage": "run", "runs": {}}
    for v, s in pairs:
        summ = run_variant(v, s)
        res["runs"][f"{v}_{s}"] = {"gate": summ["gate"]["status"], "label": summ["gate"]["label"],
                                  "closed_n": summ["closed_n"], "open_n": summ["open_n"],
                                  "post_run_snapshot_ok": summ["post_run_snapshot_ok"]}
    _dump(OUT_DIR / f"stage_run_{variant or 'all'}_{scen or 'all'}.json", res)
    return res


# ═════════════════════════════════════════════════════════ stage 6: calibration


def _in_group(row: dict[str, Any], group: str | None) -> bool:
    from research.audit.lifecycle import contract_lifecycle as cl

    if group is None:
        return True
    if group == "long":
        return row["code"] in cl.LONG_GROUP
    return row["code"] in cl.SHORT_GROUP


def _lifecycle_stage(code: str, idx: int, periods: list[Any]) -> str:
    from research.audit.lifecycle import contract_lifecycle as cl

    for p in periods:
        if p.start_idx <= idx and (p.roll_idx is None or idx < p.roll_idx):
            return cl.lifecycle_stage(p, idx)
    return "NO_MAIN"


def _max_drawdown(eq: list[tuple[str, float]], start: str) -> float | None:
    vals = [v for d, v in eq if d >= start]
    if not vals:
        return None
    peak = vals[0]
    mdd = 0.0
    for v in vals:
        peak = max(peak, v)
        mdd = min(mdd, v - peak)
    return mdd


def _sample_metrics(rows: list[dict[str, Any]], eq: list[tuple[str, float]], oos_days: int) -> dict[str, Any]:
    n = len(rows)
    rs = [float(r["R"]) for r in rows if r.get("R") is not None]
    wins = sum(1 for r in rows if float(r["engine_realized"]) > 0)
    return {
        "n_trades": n,
        "trades_per_year": round(n / (oos_days / 365.25), 2) if oos_days else None,
        "R_mean_net_engine": (sum(rs) / len(rs)) if rs else None,
        "win_rate": (wins / n) if n else None,
        "engine_realized_sum": float(sum(float(r["engine_realized"]) for r in rows)),
        "max_drawdown_oos": _max_drawdown(eq, OOS_START),
        "unpriced_share": (sum(1 for r in rows if r.get("bucket") != "main") / n) if n else None,
    }


def stage_calibrate() -> dict[str, Any]:
    from research.audit.lifecycle import contract_lifecycle as cl
    from research.audit.lifecycle import trade_attribution as ta
    from research.data_quality.main_map import MainMap

    for scen in SCENARIOS:
        for v in VARIANTS:
            if not (OUT_DIR / "runs" / f"{v}_{scen}" / "run_summary.json").is_file():
                raise SystemExit(f"stop: run {v}_{scen} has not been executed")
    series, _uni = load_series_from_snapshot()
    dates, _ = _series_index(series)
    cmap = json.loads((OUT_DIR / "runs" / "C_stress" / "main_map.json").read_text(encoding="utf-8"))
    cmap_base = json.loads((OUT_DIR / "runs" / "C_base" / "main_map.json").read_text(encoding="utf-8"))
    if cmap != cmap_base:
        raise SystemExit("stop: main map differs between stress and base runs")
    mm = MainMap(maps=cmap)
    oos_days = (date.fromisoformat(OOS_END) - date.fromisoformat(OOS_START)).days

    periods: dict[str, list[Any]] = {}
    switch: dict[str, int | None] = {}
    roll_idxs: dict[str, list[int]] = {}
    for code, ds in dates.items():
        mains = [mm.main(code, d) for d in ds]
        periods[code] = cl.build_periods(code, ds, mains)
        switch[code] = cl.gate1_switch_index(mains)
        roll_idxs[code] = ta.roll_indices(mains)

    def annotate(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for r in rows:
            code = r["code"]
            i = r.get("entry_idx")
            if i is None:
                continue
            rolled_n = int((r.get("legs") or {}).get("rolled_n") or 0)
            out.append({**r,
                        "regime": cl.regime_of(i, switch[code]),
                        "stage": _lifecycle_stage(code, i, periods[code]),
                        "window": ta.window_class(i, roll_idxs[code], rolled_n),
                        "gate2": cl.gate2_reason(r)})
        return out

    result: dict[str, Any] = {"schema": "lc4-calibration-v1", "oos_window": [OOS_START, OOS_END],
                              "pairing_key": ["code", "direction", "signal_date", "strategy_tag=path_a_base"],
                              "bootstrap": {"seed": ta.BOOTSTRAP_SEED, "resamples": ta.BOOTSTRAP_RESAMPLES},
                              "scenarios": {}}
    for scen in SCENARIOS:
        P_sum = _load(OUT_DIR / "runs" / f"P_{scen}" / "run_summary.json")
        C_sum = _load(OUT_DIR / "runs" / f"C_{scen}" / "run_summary.json")
        P_rows = annotate(_load(OUT_DIR / "runs" / f"P_{scen}" / "trades.json"))
        C_rows = annotate(_load(OUT_DIR / "runs" / f"C_{scen}" / "trades.json"))
        P_eq = [(e["date"], e["equity"]) for e in _load_list(OUT_DIR / "runs" / f"P_{scen}" / "equity_daily.json")]
        C_eq = [(e["date"], e["equity"]) for e in _load_list(OUT_DIR / "runs" / f"C_{scen}" / "equity_daily.json")]
        gates_ok = P_sum["gate"]["status"] == "PASS" and C_sum["gate"]["status"] == "PASS" \
            and P_sum["post_run_snapshot_ok"] and C_sum["post_run_snapshot_ok"]

        p_oos = [r for r in P_rows if r["in_oos"]]
        c_oos = [r for r in C_rows if r["in_oos"]]
        groups: dict[str, Any] = {}
        common_by_key: dict[tuple, tuple[dict, dict]] = {}
        for gname in ("long", "short", "all"):
            gp = [r for r in p_oos if _in_group(r, None if gname == "all" else gname)]
            gc = [r for r in c_oos if _in_group(r, None if gname == "all" else gname)]
            pairs, only_p, only_c = ta.pair_common(gp, gc)
            n_common = len(pairs)
            overlap = ta.overlap_ratio(n_common, len(gp), len(gc))
            bias = ta.calibration_stats([p["r_gap"] for p in pairs])
            verdict = ta.verdict(bias["mean"], overlap) if bias["mean"] is not None else "undetermined"
            # signal contamination on the common sample: raw (P) vs roll-free (C) signal values at T
            p_map = {ta._key(r, ta.STRATEGY_TAG): r for r in gp}
            c_map = {ta._key(r, ta.STRATEGY_TAG): r for r in gc}
            contam = {"flagged": 0, "unavailable": 0}
            by_regime: dict[str, list[float]] = defaultdict(list)
            for p in pairs:
                pr, cr = p_map[p["key"]], c_map[p["key"]]
                by_regime[cr["regime"]].append(p["r_gap"])
                if None in (pr.get("r20"), pr.get("r60"), cr.get("r20"), cr.get("r60")):
                    contam["unavailable"] += 1
                elif ta.signal_contaminated(pr["direction"], raw_r20=pr["r20"], raw_r60=pr["r60"],
                                            adj_r20=cr["r20"], adj_r60=cr["r60"]):
                    contam["flagged"] += 1
                common_by_key[(gname, p["key"])] = (pr, cr)
            groups[gname] = {
                "N_P": len(gp), "N_C": len(gc), "N_common": n_common,
                "only_P": only_p, "only_C": only_c,
                "overlap_min_formula": overlap,
                "bias_R_P_minus_R_C": bias,
                "entry_gap_entry_orig_P_minus_C": ta.calibration_stats([p["entry_gap"] for p in pairs]),
                "R_P_common": ta.calibration_stats([p["r_p"] for p in pairs]),
                "R_C_common": ta.calibration_stats([p["r_c"] for p in pairs]),
                "verdict_preregistered": verdict,
                "signal_contamination_common": contam,
                "bias_by_C_regime_common": {k: ta.calibration_stats(v) for k, v in sorted(by_regime.items())},
            }
        win_counts = {
            "P": dict(Counter(r["window"] for r in p_oos)),
            "C": dict(Counter(r["window"] for r in c_oos)),
        }
        result["scenarios"][scen] = {
            "primary": scen == "stress",
            "conclusion_allowed": bool(gates_ok),
            "gates": {"P": {"status": P_sum["gate"]["status"], "label": P_sum["gate"]["label"],
                            "failures": P_sum["gate"]["failures"]},
                      "C": {"status": C_sum["gate"]["status"], "label": C_sum["gate"]["label"],
                            "failures": C_sum["gate"]["failures"]}},
            "calibration_on_common_sample": groups,
            "full_sample_oos": {"P": _sample_metrics(p_oos, P_eq, oos_days),
                                "C": _sample_metrics(c_oos, C_eq, oos_days)},
            "full_sample_all_periods": {"P_n": len(P_rows), "C_n": len(C_rows)},
            "C_regime_counts_oos": dict(Counter(r["regime"] for r in c_oos)),
            "C_stage_counts_oos": dict(Counter(r["stage"] for r in c_oos)),
            "C_gate2_counts_oos": dict(Counter(r["gate2"] or "eligible" for r in c_oos)),
            "window_counts_oos": win_counts,
        }

    _dump(OUT_DIR / "calibration.json", result)
    _write_report(result)
    _log("calibration written")
    return result


def _load_list(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def _fmt(x: Any, nd: int = 4) -> str:
    if x is None:
        return "n/a"
    if isinstance(x, float):
        return f"{x:.{nd}f}"
    return str(x)


def _write_report(res: dict[str, Any]) -> None:
    lines = [
        "# LC-4 运行结果（生命周期切分，P/C 回测）",
        "",
        "> 本文件由 `research/audit/lifecycle/run_lc4.py` 自动生成。未通过三层对账门槛的运行，结论一律标记为 `invalid_for_performance_conclusion`。",
        "",
        f"OOS 窗口：{OOS_START} .. {OOS_END}（策略 `{STRATEGY_ID}`）。Bias 与全样本统计仅使用 OOS 窗口内的入场交易。",
        "",
    ]
    for scen, s in res["scenarios"].items():
        tag = "（主口径）" if s["primary"] else "（敏感性）"
        lines += [f"## 成本情景 {scen} {tag}", ""]
        lines += ["| 运行 | 门槛状态 | 标签 |", "|---|---|---|"]
        for v in VARIANTS:
            g = s["gates"][v]
            lines.append(f"| {v} | {g['status']} | `{g['label']}` |")
        lines += ["", f"结论是否允许：**{'是' if s['conclusion_allowed'] else '否'}**", ""]
        lines += ["### 共同样本校准（配对键 code/direction/signal_date/path_a_base）", "",
                  "| 组 | N_P | N_C | N_common | Overlap(min) | Bias mean | 95%CI | median | n | 预注册判读 |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for g in ("long", "short", "all"):
            c = s["calibration_on_common_sample"][g]
            b = c["bias_R_P_minus_R_C"]
            ci = b["ci95"]
            ci_s = f"[{_fmt(ci[0])}, {_fmt(ci[1])}]" if ci else "n/a"
            lines.append(f"| {g} | {c['N_P']} | {c['N_C']} | {c['N_common']} | {_fmt(c['overlap_min_formula'])} | "
                         f"{_fmt(b['mean'])} | {ci_s} | {_fmt(b['median'])} | {b['n']} | {c['verdict_preregistered']} |")
        lines += ["", "### 全样本（OOS 窗口，分开报告，不与共同样本混用）", "",
                  "| 运行 | 笔数 | 笔/年 | 净R均值(引擎) | 胜率 | 已实现合计(元) | OOS 最大回撤(元) | 非定价换月占比 |",
                  "|---|---|---|---|---|---|---|---|"]
        for v in VARIANTS:
            m = s["full_sample_oos"][v]
            lines.append(f"| {v} | {m['n_trades']} | {_fmt(m['trades_per_year'], 2)} | {_fmt(m['R_mean_net_engine'])} | "
                         f"{_fmt(m['win_rate'], 3)} | {_fmt(m['engine_realized_sum'], 2)} | {_fmt(m['max_drawdown_oos'], 2)} | "
                         f"{_fmt(m['unpriced_share'], 3)} |")
        lines += ["", f"C 版 regime 分布（OOS）：`{s['C_regime_counts_oos']}`",
                  f"C 版生命周期阶段（OOS）：`{s['C_stage_counts_oos']}`",
                  f"C 版 Gate 2（OOS）：`{s['C_gate2_counts_oos']}`", ""]
        for v in VARIANTS:
            if s["gates"][v]["failures"]:
                lines.append(f"- {v} 门槛失败项：`{s['gates'][v]['failures']}`")
        lines.append("")
    (OUT_DIR / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")


# ═════════════════════════════════════════════════════════ CLI


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["snapshot", "verify", "inputs", "oos", "run", "calibrate"])
    ap.add_argument("--variant", choices=list(VARIANTS))
    ap.add_argument("--scen", choices=list(SCENARIOS))
    args = ap.parse_args(argv)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if args.stage == "snapshot":
        stage_snapshot()
    elif args.stage == "verify":
        r = stage_verify()
        if not r["ok"]:
            print(json.dumps(r, ensure_ascii=False, indent=1, default=str))
            return 2
    elif args.stage == "inputs":
        stage_inputs()
    elif args.stage == "oos":
        stage_oos()
    elif args.stage == "run":
        stage_run(args.variant, args.scen)
    elif args.stage == "calibrate":
        stage_calibrate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
