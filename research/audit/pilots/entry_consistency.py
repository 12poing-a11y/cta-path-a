# -*- coding: utf-8 -*-
"""Pre-run entry consistency audit & small-sample verifier for the daily stop pilot.

Strictly read-only with respect to formal engine/config files:
- Never modifies `historical_backtest.py`, `book_core.py`, `signal_core.py`,
  `execution_rules.json`, `universe.json`, or `paper_book_latest.json`.
- Wraps `historical_backtest.path_a_candidate` inside an in-process RLock and
  always restores it in `finally:`.
- Enforces Option A (sentinel unreachable target, option_hedge=False) and
  C3 skip rules (no confirmed level / stop_dist < 0.4*ATR14 / > 3.0*ATR14).
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
import json
import math
from pathlib import Path
import statistics
import threading
from typing import Any, Iterator

import historical_backtest as hb
import signal_core
from lab.lsp.levels import SwingLevel, detect_swing_levels

SENTINEL_TARGET_ATR_MULT = 1e6
C3_MIN_STOP_ATR = 0.4
C3_MAX_STOP_ATR = 3.0
BASELINE_STOP_ATR_MULT = 0.8
BASELINE_REWARD_RR = 2.0

_PATCH_LOCK = threading.RLock()

# Complete catalog of engine locations that read target, reward_rr, or stop_dist
# at entry / ranking / sizing / portfolio-cap stages.
ENGINE_STOP_TARGET_ENTRY_INTERACTIONS: tuple[dict[str, Any], ...] = (
    {
        "id": "ENG-01-TARGET-RR-NO-ENTRY-FILTER",
        "field": "target / reward_rr",
        "locations": [
            "signal_core.py:69-89 (sizing 仅用 reward_rr*stop_dist 算 target，不影响 lots/status)",
            "position_rules.py:23-25, 131-299 (apply_portfolio_caps 按 |r20|+|r60| 排序，完全不读 target/reward_rr)",
            "historical_backtest.py:1721-1763 (R8b entry_filters 不读 target/reward_rr)",
            "book_core.py:543, 635 & historical_backtest.py:142, 326 (仅要求 target 可 float() 与平移，不筛入场)",
            "historical_backtest.py:2102 (breakeven_wr 仅输出统计)",
        ],
        "affects_signal_layer_entries": False,
        "affects_portfolio_layer_entries": (
            "间接路径依赖：禁用 2R 止盈后原止盈单持仓变长，占用 code in pos / max_positions / bucket / 额度，"
            "会改变后续交易日组合层入场；在 signal_layer=True 下零影响。"
        ),
    },
    {
        "id": "ENG-02-LOTS0-DROP",
        "field": "stop_dist -> risk_per_lot -> lots == 0",
        "locations": [
            "signal_core.py:77-88 (risk_per_lot = stop_dist * mult; lots = floor(day_risk / risk_per_lot))",
            "signal_core.py:285-287 (if sz['lots'] <= 0: status = 'lots0' 直接丢弃候选)",
            "historical_backtest.py:1719-1720 (if _st != 'ok': continue，连 signal_layer=True 也受此拦截)",
        ],
        "affects_signal_layer_entries": (
            "若直接改 stop_atr_mult 会改变入场集合（宽止损丢弃大面值品种，窄止损多出原本 lots0 品种）；"
            "因此包装器在 signal_layer 层必须先以基线 0.8*ATR 判定入场资格再替换止损，才能保持入场严格一致。"
        ),
        "affects_portfolio_layer_entries": (
            "直接影响所有非基线变体（C1 全部、C2 k!=0.8、C3 全部）：宽止损增加 lots0 丢弃，窄止损可能新增原本 lots0 信号。"
        ),
    },
    {
        "id": "ENG-03-PORTFOLIO-CAPS-SCALING-REFILL",
        "field": "stop_dist -> lots -> apply_portfolio_caps",
        "locations": [
            "position_rules.py:159-275 (名义暴露 50% 帽与 ATR 风险 8% 帽按候选 lots 缩放，缩至 0 被剔除并触发 refill/topup)",
            "historical_backtest.py:1782-1828 (组合帽应用与在仓占用扣减)",
        ],
        "affects_signal_layer_entries": False,
        "affects_portfolio_layer_entries": (
            "直接影响组合层全部 C1/C2/C3 变体：止损距变化改变请求手数 lots，从而改变总名义暴露与总 ATR 风险的缩放比例与补位顺序。"
        ),
    },
    {
        "id": "ENG-04-PATH-DEPENDENCE-SLOT-OCCUPANCY",
        "field": "stop_dist / target -> 持仓时长 -> 槽位与动态复利",
        "locations": [
            "historical_backtest.py:1635-1643 (compound_equity, slots_left = max_positions - len(pos), if code in pos: continue)",
            "historical_backtest.py:1782-1804 (held_buckets / used_g / used_r 扣减)",
        ],
        "affects_signal_layer_entries": False,
        "affects_portfolio_layer_entries": (
            "直接影响组合层全部变体：不同止损触发不同离场日，进而改变后续交易日的空余槽位、板块占用与复利权益。"
        ),
    },
    {
        "id": "ENG-05-OPTIONAL-R8B-AND-ROLL-MODE",
        "field": "risk_per_lot (R8b filter_unit_risk_budget) & mode=='roll'",
        "locations": [
            "historical_backtest.py:1728 & research/execution/entry_filters.py:43-45 (filter_unit_risk_budget 默认 False，不触发)",
            "historical_backtest.py:1918-1928 (仅 mode=='roll' 闲置槽展期使用 stop_atr_mult，Path-A 试点不走该分支)",
        ],
        "affects_signal_layer_entries": False,
        "affects_portfolio_layer_entries": "默认配置下关闭 / 不经过，零影响。",
    },
    {
        "id": "ENG-06-COMPOUND-EQUITY-IN-SIGNAL-LAYER",
        "field": "compound=True -> equity 漂移 -> day_risk -> lots0",
        "locations": [
            "historical_backtest.py:1635-1636 (即使 signal_layer=True，仍按 compound_equity(equity, equity0, compound) 算 day_risk)",
            "historical_backtest.py:1625-1628 (signal_layer 持仓盈亏更新 equity)",
            "signal_core.py:78, 285-287 (day_risk 随各变体盈亏漂移导致同一基线信号在部分变体下 lots0 被丢弃)",
        ],
        "affects_signal_layer_entries": (
            "小样本实测证实：signal_layer=True 若保留 compound=True，C1_wide/C2_k20 会因净值漂移分别漏掉 47/23 笔入场；"
            "改为 compound=False（固定 day_risk）后，11 个 C1/C2 变体达到 481/481（0 多出、0 缺失）100% 严格一致。"
        ),
        "affects_portfolio_layer_entries": "组合层开启复利时固有存在，属路径依赖的一部分。",
    },
)


def _round_to_tick(dist: float, tick: float) -> float:
    t = float(tick) if tick and float(tick) > 0 else 1.0
    n_ticks = max(1, int(round(float(dist) / t)))
    return round(n_ticks * t, 6)


def compute_train_median_atr(
    series: dict[str, dict[str, Any]],
    *,
    train_start: str,
    train_end: str,
) -> dict[str, float]:
    """Compute per-symbol median ATR14 strictly on bars within [train_start, train_end]."""
    out: dict[str, float] = {}
    for code, s in series.items():
        hist = s.get("hist") or []
        vals: list[float] = []
        for i, b in enumerate(hist):
            d = str(b.get("date") or "")[:10]
            if d < train_start or d > train_end:
                continue
            a = hb.atr14(hist, i)
            if a is not None and a > 0:
                vals.append(float(a))
        if vals:
            out[code] = float(statistics.median(vals))
    return out


def build_15_variant_specs(
    *,
    train_median_atr: dict[str, float],
    tick_by_code: dict[str, float],
) -> list[dict[str, Any]]:
    """Build the 15 pre-registered Option-A stop variants (C1×4, C2×7, C3×4)."""
    specs: list[dict[str, Any]] = []

    # C1: Fixed distance (per-symbol train-median ATR calibrated to tick + 2% price)
    for label, mult in (("C1_tight", 0.6), ("C1_mid", 1.0), ("C1_wide", 1.5)):
        pts = {
            code: _round_to_tick(med * mult, tick_by_code.get(code, 1.0))
            for code, med in train_median_atr.items()
        }
        specs.append(
            {
                "name": label,
                "group": "C1",
                "stop_kind": "fixed_points",
                "train_atr_mult": mult,
                "fixed_points_by_code": pts,
                "target_mode": "option_a_disabled_sentinel",
                "option_hedge": False,
            }
        )
    specs.append(
        {
            "name": "C1_pct2",
            "group": "C1",
            "stop_kind": "fixed_pct",
            "pct": 0.02,
            "target_mode": "option_a_disabled_sentinel",
            "option_hedge": False,
        }
    )

    # C2: k * ATR14 (7 variants)
    for k in (0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0):
        specs.append(
            {
                "name": f"C2_k{int(round(k * 10)):02d}",
                "group": "C2",
                "stop_kind": "atr_mult",
                "k": k,
                "target_mode": "option_a_disabled_sentinel",
                "option_hedge": False,
            }
        )

    # C3: Causal fractal structure stop via lab/lsp/levels.py (4 variants)
    for k in (2, 3):
        for buf in (0.0, 0.25):
            buf_tag = "0" if buf == 0.0 else "025"
            specs.append(
                {
                    "name": f"C3_k{k}_b{buf_tag}",
                    "group": "C3",
                    "stop_kind": "structure",
                    "swing_k": k,
                    "buffer_atr": buf,
                    "min_stop_atr": C3_MIN_STOP_ATR,
                    "max_stop_atr": C3_MAX_STOP_ATR,
                    "target_mode": "option_a_disabled_sentinel",
                    "option_hedge": False,
                }
            )

    assert len(specs) == 15
    return specs


def precompute_causal_swings(
    series: dict[str, dict[str, Any]],
    *,
    swing_ks: tuple[int, ...] = (2, 3),
) -> dict[tuple[str, int], list[SwingLevel]]:
    """Precompute causal swing levels once per (code, swing_k).

    Each SwingLevel carries confirmed_index = pivot_index + swing_k, so filtering
    `lvl.confirmed_index <= i` is mathematically identical to running on hist[:i+1].
    """
    cache: dict[tuple[str, int], list[SwingLevel]] = {}
    for code, s in series.items():
        hist = s.get("hist") or []
        for k in swing_ks:
            cache[(code, k)] = detect_swing_levels(hist, swing_left=k, swing_right=k)
    return cache


def _resolve_structure_stop_dist(
    *,
    code: str,
    close: float,
    atr: float,
    direction: str,
    bar_idx: int,
    swing_k: int,
    buffer_atr: float,
    swings: list[SwingLevel],
) -> tuple[float | None, str | None]:
    """Return (stop_dist, skip_reason) obeying C3 skip rules (never clamp)."""
    want_kind = "low" if direction == "多" else "high"
    buf = float(buffer_atr) * float(atr)

    # Latest confirmed level on the protective side of close
    chosen_dist: float | None = None
    for lvl in reversed(swings):
        if lvl.confirmed_index > bar_idx:
            continue
        if lvl.kind != want_kind:
            continue
        if direction == "多":
            stop_px = lvl.price - buf
            if stop_px < close:
                chosen_dist = close - stop_px
                break
        else:
            stop_px = lvl.price + buf
            if stop_px > close:
                chosen_dist = stop_px - close
                break

    if chosen_dist is None or chosen_dist <= 0:
        return None, "no_confirmed_level"
    if chosen_dist < C3_MIN_STOP_ATR * atr:
        return None, "below_min_stop_atr"
    if chosen_dist > C3_MAX_STOP_ATR * atr:
        return None, "above_max_stop_atr"
    return float(chosen_dist), None


@contextmanager
def scoped_variant_path_a_candidate(
    variant: dict[str, Any],
    *,
    swing_cache: dict[tuple[str, int], list[SwingLevel]] | None = None,
    baseline_stop_atr_mult: float = BASELINE_STOP_ATR_MULT,
    baseline_reward_rr: float = BASELINE_REWARD_RR,
    preserve_baseline_eligibility: bool = True,
    stats_out: dict[str, Any] | None = None,
) -> Iterator[None]:
    """Temporarily wrap `historical_backtest.path_a_candidate` for one stop variant.

    - Calls real unmodified `signal_core.path_a_candidate` with baseline stop/RR first,
      guaranteeing identical signal qualification and zero extra entries.
    - Applies Option A unreachable sentinel target (`1e6 * ATR14`).
    - When `preserve_baseline_eligibility=True` (signal_layer mode), preserves
      `lots >= 1` so `signal_core.py:285` lots0 gate does not alter the entry set.
    - When `preserve_baseline_eligibility=False` (portfolio layer), recomputes lots
      from the variant's stop_dist so risk-parity sizing & portfolio caps reflect it.
    """
    real_fn = signal_core.path_a_candidate
    stats = stats_out if stats_out is not None else {}
    stats.setdefault("baseline_ok_n", 0)
    stats.setdefault("variant_ok_n", 0)
    stats.setdefault("skipped_n", 0)
    stats.setdefault("skip_reasons", Counter())
    stats.setdefault("lots0_dropped_n", 0)

    def _wrapped(code: str, hist: list[dict], i: int, **kwargs: Any) -> dict[str, Any]:
        orig_params = dict(kwargs.get("params") or {})
        base_params = dict(orig_params)
        base_params["stop_atr_mult"] = baseline_stop_atr_mult
        base_params["reward_rr"] = baseline_reward_rr
        call_kw = dict(kwargs)
        call_kw["params"] = base_params

        res = real_fn(code, hist, i, **call_kw)
        if res.get("status") != "ok" or res.get("candidate") is None:
            return res

        stats["baseline_ok_n"] += 1
        cand = dict(res["candidate"])
        sz = dict(res["sizing"] or {})
        atr = float(res["atr"])
        close = float(cand["close"])
        direction = str(cand["direction"])
        meta = kwargs.get("meta") or {}
        tick = float(meta.get("tick") or 1.0)
        mult = float(meta.get("mult") or cand.get("mult") or 1.0)

        kind = variant["stop_kind"]
        stop_dist: float | None = None
        skip_reason: str | None = None

        if kind == "fixed_points":
            pts_map = variant.get("fixed_points_by_code") or {}
            if code in pts_map and pts_map[code] > 0:
                stop_dist = float(pts_map[code])
            else:
                stop_dist = _round_to_tick(atr, tick)
        elif kind == "fixed_pct":
            stop_dist = _round_to_tick(close * float(variant["pct"]), tick)
        elif kind == "atr_mult":
            stop_dist = float(variant["k"]) * atr
        elif kind == "structure":
            swings = (swing_cache or {}).get((code, int(variant["swing_k"])), [])
            stop_dist, skip_reason = _resolve_structure_stop_dist(
                code=code,
                close=close,
                atr=atr,
                direction=direction,
                bar_idx=i,
                swing_k=int(variant["swing_k"]),
                buffer_atr=float(variant["buffer_atr"]),
                swings=swings,
            )
        else:
            raise ValueError(f"Unknown stop_kind: {kind}")

        if skip_reason is not None or stop_dist is None or stop_dist <= 0:
            stats["skipped_n"] += 1
            reason_key = skip_reason or "invalid_stop_dist"
            stats["skip_reasons"][reason_key] += 1
            out = dict(res)
            out["status"] = "blocked"
            out["blocked"] = f"c3_skip:{reason_key}"
            out["block_kind"] = "c3_stop_bound"
            out["lots"] = 0
            out["candidate"] = None
            return out

        target_dist = SENTINEL_TARGET_ATR_MULT * atr
        if direction == "多":
            stop_px = close - stop_dist
            target_px = close + target_dist
        else:
            stop_px = close + stop_dist
            target_px = close - target_dist

        risk_per_lot = stop_dist * mult
        if preserve_baseline_eligibility:
            lots = int(cand["lots"])
        else:
            day_risk = float(orig_params.get("day_risk") or 0.0)
            carry = res.get("carry") or {}
            carry_mult = float(carry.get("mult") or 1.0)
            lots = int(math.floor(day_risk / risk_per_lot)) if risk_per_lot > 0 else 0
            if carry_mult < 1.0 and lots > 0:
                lots = int(math.floor(lots * carry_mult))
            min_lots = int(orig_params.get("min_lots") or 0)
            if min_lots > 0 and lots < min_lots:
                lots = min_lots
            if lots <= 0:
                stats["lots0_dropped_n"] += 1
                out = dict(res)
                out["status"] = "lots0"
                out["lots"] = 0
                out["candidate"] = None
                return out

        sz["stop_dist"] = stop_dist
        sz["target_dist"] = target_dist
        sz["stop"] = stop_px
        sz["target"] = target_px
        sz["risk_per_lot"] = risk_per_lot
        sz["lots"] = lots

        cand["stop"] = stop_px
        cand["target"] = target_px
        cand["lots"] = lots

        stats["variant_ok_n"] += 1
        out = dict(res)
        out["sizing"] = sz
        out["lots"] = lots
        out["candidate"] = cand
        return out

    with _PATCH_LOCK:
        old_fn = hb.path_a_candidate
        try:
            hb.path_a_candidate = _wrapped
            yield
        finally:
            hb.path_a_candidate = old_fn


def extract_entry_keys(sim_out: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    """Extract sorted list of (entry_date, code, contract_or_basis, direction) from simulate()."""
    keys: list[tuple[str, str, str, str]] = []
    # Closed trades (present in both signal_layer and portfolio runs under 'closed_pnls')
    closed = sim_out.get("closed_pnls") if sim_out.get("closed_pnls") is not None else (sim_out.get("trades") or [])
    for t in closed:
        ed = str(t.get("entry_date") or "")[:10]
        code = str(t.get("code") or "")
        contract = str(t.get("fill_contract") or t.get("fill_price_basis") or "continuous_proxy")
        direction = str(t.get("direction") or "")
        keys.append((ed, code, contract, direction))

    # Open positions at end of sample (signal_layer)
    sl = ((sim_out.get("long_sample") or {}).get("signal_layer") or {})
    for p in sl.get("open_at_end") or []:
        ed = str(p.get("entry_date") or "")[:10]
        code = str(p.get("code") or "")
        contract = str(p.get("fill_contract") or p.get("fill_price_basis") or "continuous_proxy")
        direction = str(p.get("direction") or "")
        keys.append((ed, code, contract, direction))

    # Open positions at end of sample (portfolio layer: dict {code: row})
    final_pos = sim_out.get("final_positions") or {}
    pos_iter = final_pos.values() if isinstance(final_pos, dict) else final_pos
    for p in pos_iter:
        if isinstance(p, dict):
            ed = str(p.get("entry_date") or "")[:10]
            code = str(p.get("code") or "")
            contract = str(p.get("fill_contract") or p.get("fill_price_basis") or "continuous_proxy")
            direction = str(p.get("direction") or "")
            keys.append((ed, code, contract, direction))

    return sorted(keys)


def verify_entry_consistency(
    *,
    baseline_keys: list[tuple[str, str, str, str]],
    variant_keys_by_name: dict[str, list[tuple[str, str, str, str]]],
    variant_groups: dict[str, str],
    skip_stats_by_name: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify exact entry-set invariance across C1/C2 and strict-subset invariant for C3."""
    base_ctr = Counter(baseline_keys)
    base_n = len(baseline_keys)
    per_variant: dict[str, dict[str, Any]] = {}
    all_ok = True

    common_ctr = Counter(base_ctr)
    for name, vkeys in variant_keys_by_name.items():
        grp = variant_groups.get(name, "UNKNOWN")
        v_ctr = Counter(vkeys)
        extra = list((v_ctr - base_ctr).elements())
        missing = list((base_ctr - v_ctr).elements())
        common_ctr &= v_ctr

        if grp in ("C1", "C2"):
            ok = (len(extra) == 0) and (len(missing) == 0)
        elif grp == "C3":
            ok = len(extra) == 0
        else:
            ok = len(extra) == 0

        if not ok:
            all_ok = False

        st = (skip_stats_by_name or {}).get(name) or {}
        skipped_signals = int(st.get("skipped_n") or 0)
        skip_reasons = dict(st.get("skip_reasons") or {})
        per_variant[name] = {
            "group": grp,
            "ok": ok,
            "entries_n": len(vkeys),
            "baseline_n": base_n,
            "extra_n": len(extra),
            "missing_n": len(missing),
            "skip_rate": round(len(missing) / base_n, 4) if base_n else 0.0,
            "skipped_signals_n": skipped_signals,
            "skip_reasons": skip_reasons,
        }

    common_keys = sorted(common_ctr.elements())
    return {
        "ok": all_ok,
        "baseline_entries_n": base_n,
        "variants_checked_n": len(variant_keys_by_name),
        "common_subset_n": len(common_keys),
        "common_subset_share_of_baseline": round(len(common_keys) / base_n, 4) if base_n else 0.0,
        "per_variant": per_variant,
    }


def load_offline_daily_series(
    root: Path,
    *,
    codes: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Load local `.cache/history/{CODE}0.json` strictly offline (zero network, zero writes)."""
    uni = json.loads((root / "universe.json").read_text(encoding="utf-8"))
    meta_by_code = {s["code"]: s for s in uni["symbols"]}
    target_codes = codes or [s["code"] for s in uni["symbols"]]
    series: dict[str, dict[str, Any]] = {}
    for code in target_codes:
        if code not in meta_by_code:
            continue
        p = root / ".cache" / "history" / f"{code}0.json"
        if not p.is_file():
            continue
        raw = json.loads(p.read_text(encoding="utf-8"))
        bars = raw.get("bars") if isinstance(raw, dict) else raw
        filtered = []
        for b in bars:
            d = str(b.get("date") or "")[:10]
            if start_date and d < start_date:
                continue
            if end_date and d > end_date:
                continue
            filtered.append(dict(b))
        if filtered:
            series[code] = {"meta": dict(meta_by_code[code]), "hist": filtered}
    return series, uni
