# -*- coding: utf-8 -*-
"""Read-only DEFECT-01 / DEFECT-02 impact quantification on train+validation (never OOS).

- DEFECT-01: `entry_fill_allowed` calls `classify_bar` without `prev_close`/`limit_pct`,
  so heuristic flat-bar limit locks are never blocked on entry.
- DEFECT-02: `book_core.PositionEngine.manage` and `wyckoff_pullback.apply_stop_target`
  perform no limit-lock deferral on stop/exit fills.

This diagnostic is strictly read-only, refuses to inspect dates >= `oos_start`,
and reports both strict flat-bar locks (`masks.classify_bar`) and broader
close-at-limit sensitivity, while explicitly documenting `limit_pct` data provenance.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from research.data_quality.masks import classify_bar

LIMIT_PCT_SOURCE_REPORT: dict[str, Any] = {
    "repo_default_limit_pct": 0.07,
    "repo_source_file": "configs/calendar/delivery_rules.json:8",
    "per_symbol_limit_table": "未确认（仓库中无按品种配置的涨跌停幅度表）",
    "per_date_exchange_limit_history": "未确认（仓库中无逐日交易所涨跌停板价格/比例序列）",
    "exchange_temporary_limit_adjustments": (
        "未确认（仓库中无节假日前后或连续涨跌停扩板等交易所临时调整记录；"
        "另见 docs/audit/VP_PHASE1_GO_NO_GO.md:60）"
    ),
    "sensitivity_bands_tested": [0.07, 0.05],
    "note": (
        "主口径使用仓库唯一现存配置 delivery_rules.json default.limit_pct=0.07，"
        "并附加 0.05 保守敏感性下界（覆盖国内部分农产品/黑色品种历史 4%–6% 常规涨跌停板）；"
        "所有历史逐日/临时扩板明细均标为未确认。"
    ),
}


def load_default_limit_pct(root: Path) -> float:
    path = root / "configs" / "calendar" / "delivery_rules.json"
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        val = (data.get("default") or {}).get("limit_pct")
        if val is not None and float(val) > 0:
            return float(val)
    return 0.07


def check_bar_limit_lock(
    bar: dict[str, Any],
    *,
    prev_close: float | None,
    limit_pct: float,
    side: str | None = None,
) -> dict[str, Any]:
    """Check strict flat-bar lock (via `masks.classify_bar`) + broader close-at-limit."""
    b_copy = dict(bar)
    b_copy.setdefault("allow_continuous_fill", True)
    q = classify_bar(b_copy, side=side, prev_close=prev_close, limit_pct=limit_pct)
    reasons = list(q.get("reasons") or [])
    flat_locked = ("flat_near_limit" in reasons) or ("limit_flag" in reasons)

    h = float(bar["high"]) if bar.get("high") is not None else None
    l = float(bar["low"]) if bar.get("low") is not None else None
    c = float(bar["close"]) if bar.get("close") is not None else None
    move_pct = None
    close_at_limit = False
    direction_hit = None
    if prev_close and prev_close > 0 and c is not None and h is not None and l is not None:
        move_pct = (c - prev_close) / prev_close
        if abs(move_pct) >= float(limit_pct) * 0.95:
            if move_pct > 0 and c >= h - 1e-9:
                close_at_limit = True
                direction_hit = "limit_up"
            elif move_pct < 0 and c <= l + 1e-9:
                close_at_limit = True
                direction_hit = "limit_down"

    # Adverse lock for exit: long wants to sell -> blocked by limit_down; short wants to buy -> blocked by limit_up
    adverse_flat = False
    adverse_close_limit = False
    if move_pct is not None:
        if side in ("多", "long"):
            adverse_flat = flat_locked and move_pct < 0
            adverse_close_limit = close_at_limit and direction_hit == "limit_down"
        elif side in ("空", "short"):
            adverse_flat = flat_locked and move_pct > 0
            adverse_close_limit = close_at_limit and direction_hit == "limit_up"
        else:
            adverse_flat = flat_locked
            adverse_close_limit = close_at_limit

    return {
        "flat_locked": flat_locked,
        "close_at_limit": close_at_limit,
        "adverse_flat_locked": adverse_flat,
        "adverse_close_at_limit": adverse_close_limit,
        "direction_hit": direction_hit,
        "move_pct": round(move_pct, 5) if move_pct is not None else None,
        "classify_reasons": reasons,
    }


def _find_next_non_locked_open(
    hist: list[dict[str, Any]],
    exit_idx: int,
    *,
    limit_pct: float,
    direction: str,
) -> tuple[float | None, int]:
    """Find next bar open after `exit_idx` that is NOT adversely flat-locked."""
    for j in range(exit_idx + 1, len(hist)):
        pc = float(hist[j - 1]["close"]) if j > 0 else None
        chk = check_bar_limit_lock(hist[j], prev_close=pc, limit_pct=limit_pct, side=direction)
        if not chk["adverse_flat_locked"]:
            px = hist[j].get("open")
            if px is None:
                px = hist[j].get("close")
            return (float(px) if px is not None else None), (j - exit_idx)
    return None, 0


def audit_trades_for_defects(
    trades: list[dict[str, Any]],
    series: dict[str, dict[str, Any]],
    *,
    limit_pct: float = 0.07,
    oos_start: str | None = None,
) -> dict[str, Any]:
    """Quantify DEFECT-01 (entry on locked bar) & DEFECT-02 (exit on locked bar) on given trades.

    Refuses any trade with entry_date or exit date >= oos_start to preserve OOS integrity.
    """
    idx_by_code = {
        code: {str(b["date"])[:10]: i for i, b in enumerate(s["hist"])}
        for code, s in series.items()
    }
    n_trades = len(trades)
    d1_flat = []
    d1_close = []
    d2_flat = []
    d2_close = []
    d2_stop_flat = []
    d2_stop_close = []
    total_pnl = 0.0
    est_deferral_pnl_delta_flat = 0.0
    est_deferral_pnl_delta_close = 0.0

    for t in trades:
        ed = str(t.get("entry_date") or "")[:10]
        xd = str(t.get("date") or "")[:10]
        if oos_start and ((ed and ed >= oos_start) or (xd and xd >= oos_start)):
            raise ValueError(f"Refusing to audit OOS trade ({ed} -> {xd}) >= oos_start={oos_start}")

        code = str(t.get("code") or "")
        direction = str(t.get("direction") or "")
        reason = str(t.get("reason") or "")
        pnl = float(t.get("pnl") or 0.0)
        lots = abs(int(t.get("lots") or 1))
        total_pnl += pnl

        s = series.get(code)
        if not s:
            continue
        hist = s["hist"]
        mult = float((s.get("meta") or {}).get("mult") or 1.0)
        sign = 1.0 if direction == "多" else -1.0

        # DEFECT-01: entry bar
        ei = idx_by_code.get(code, {}).get(ed)
        if ei is not None and ei > 0:
            pc = float(hist[ei - 1]["close"])
            chk_e = check_bar_limit_lock(hist[ei], prev_close=pc, limit_pct=limit_pct, side=direction)
            if chk_e["flat_locked"]:
                d1_flat.append({"code": code, "entry_date": ed, "direction": direction, "pnl": pnl, **chk_e})
            if chk_e["close_at_limit"]:
                d1_close.append({"code": code, "entry_date": ed, "direction": direction, "pnl": pnl, **chk_e})

        # DEFECT-02: exit bar
        xi = idx_by_code.get(code, {}).get(xd)
        if xi is not None and xi > 0:
            pc = float(hist[xi - 1]["close"])
            chk_x = check_bar_limit_lock(hist[xi], prev_close=pc, limit_pct=limit_pct, side=direction)
            exit_px = float(t.get("exit") or hist[xi]["close"])
            if chk_x["adverse_flat_locked"]:
                nxt_px, delay_days = _find_next_non_locked_open(
                    hist, xi, limit_pct=limit_pct, direction=direction
                )
                delta = (nxt_px - exit_px) * mult * lots * sign if nxt_px is not None else 0.0
                est_deferral_pnl_delta_flat += delta
                rec = {
                    "code": code,
                    "exit_date": xd,
                    "direction": direction,
                    "reason": reason,
                    "exit_px": exit_px,
                    "deferred_px": nxt_px,
                    "delay_days": delay_days,
                    "est_pnl_delta": round(delta, 2),
                    **chk_x,
                }
                d2_flat.append(rec)
                if reason == "stop":
                    d2_stop_flat.append(rec)
            if chk_x["adverse_close_at_limit"]:
                nxt_px, delay_days = _find_next_non_locked_open(
                    hist, xi, limit_pct=limit_pct, direction=direction
                )
                delta = (nxt_px - exit_px) * mult * lots * sign if nxt_px is not None else 0.0
                est_deferral_pnl_delta_close += delta
                rec = {
                    "code": code,
                    "exit_date": xd,
                    "direction": direction,
                    "reason": reason,
                    "exit_px": exit_px,
                    "deferred_px": nxt_px,
                    "delay_days": delay_days,
                    "est_pnl_delta": round(delta, 2),
                    **chk_x,
                }
                d2_close.append(rec)
                if reason == "stop":
                    d2_stop_close.append(rec)

    return {
        "limit_pct": limit_pct,
        "trades_n": n_trades,
        "total_pnl": round(total_pnl, 2),
        "defect_01_entry": {
            "flat_locked_n": len(d1_flat),
            "flat_locked_pct": round(len(d1_flat) / n_trades * 100.0, 3) if n_trades else 0.0,
            "close_at_limit_n": len(d1_close),
            "close_at_limit_pct": round(len(d1_close) / n_trades * 100.0, 3) if n_trades else 0.0,
            "flat_locked_pnl_sum": round(sum(x["pnl"] for x in d1_flat), 2),
            "samples_flat": d1_flat[:5],
        },
        "defect_02_exit": {
            "adverse_flat_locked_n": len(d2_flat),
            "adverse_flat_locked_pct": round(len(d2_flat) / n_trades * 100.0, 3) if n_trades else 0.0,
            "adverse_stop_flat_locked_n": len(d2_stop_flat),
            "adverse_close_at_limit_n": len(d2_close),
            "adverse_close_at_limit_pct": round(len(d2_close) / n_trades * 100.0, 3) if n_trades else 0.0,
            "adverse_stop_close_at_limit_n": len(d2_stop_close),
            "est_pnl_delta_flat_yuan": round(est_deferral_pnl_delta_flat, 2),
            "est_pnl_delta_close_yuan": round(est_deferral_pnl_delta_close, 2),
            "samples_flat": d2_flat[:5],
            "samples_close_limit": d2_close[:5],
        },
    }
