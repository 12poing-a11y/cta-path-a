# -*- coding: utf-8 -*-
"""3b.6 Read-only Post-trade Review reusing `research/shadow_perf/attribution.py`.

Compares paper/simulated trades against backtest trades to surface:
- Fill price & slippage deviation (in price units and exchange ticks)
- Trade-level R deviation
- Rule deviations (unmatched paper-only / backtest-only trades, exit reason mismatch, lot mismatch)

Strictly read-only; never writes paper_book or execution_rules.json; no single score.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from research.shadow_perf.attribution import build_attribution_tables, enrich_trades


def _load_ticks(root: Path) -> dict[str, float]:
    path = Path(root) / "universe.json"
    if not path.is_file():
        return {}
    try:
        uni = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    out: dict[str, float] = {}
    for row in uni.get("symbols") or []:
        if isinstance(row, dict) and row.get("code") and row.get("tick"):
            try:
                out[str(row["code"]).upper()] = float(row["tick"])
            except (TypeError, ValueError):
                continue
    return out


def _trade_key(t: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(t.get("code") or "").upper(),
        str(t.get("entry_date") or "")[:10],
        str(t.get("direction") or ""),
    )


def _adverse_slip_ticks(direction: str, paper_px: float, bt_px: float, tick: float, *, is_entry: bool) -> float | None:
    if tick <= 0:
        return None
    is_long = str(direction) in ("多", "long", "Long", "BUY")
    # Entry adverse: long fills higher, short fills lower. Exit adverse: opposite.
    if is_entry:
        adverse = (paper_px - bt_px) if is_long else (bt_px - paper_px)
    else:
        adverse = (bt_px - paper_px) if is_long else (paper_px - bt_px)
    return round(adverse / tick, 4)


def build_post_trade_review(
    *,
    paper_trades: list[dict[str, Any]],
    backtest_trades: list[dict[str, Any]],
    root: Path,
    slippage_alert_ticks: float = 2.0,
) -> dict[str, Any]:
    """Build read-only post-trade deviation review reusing shadow_perf attribution."""
    root = Path(root)
    ticks = _load_ticks(root)

    enriched_paper = enrich_trades(paper_trades, root=root)
    enriched_bt = enrich_trades(backtest_trades, root=root)
    attr_paper = build_attribution_tables(enriched_paper)
    attr_bt = build_attribution_tables(enriched_bt)

    bt_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for t in backtest_trades:
        if isinstance(t, dict):
            bt_by_key[_trade_key(t)] = t

    paper_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for t in paper_trades:
        if isinstance(t, dict):
            paper_by_key[_trade_key(t)] = t

    matched_rows: list[dict[str, Any]] = []
    slippage_alerts: list[dict[str, Any]] = []
    rule_deviations: list[dict[str, Any]] = []

    for key, pt in paper_by_key.items():
        if key not in bt_by_key:
            rule_deviations.append(
                {
                    "kind": "unmatched_paper_trade",
                    "code": key[0],
                    "entry_date": key[1],
                    "direction": key[2],
                    "reason": pt.get("reason"),
                    "detail": "模拟盘成交未出现在同窗回测记录中",
                }
            )
            continue

        bt = bt_by_key[key]
        tick = ticks.get(key[0], 0.0)
        entry_slip = None
        exit_slip = None
        if pt.get("entry") is not None and bt.get("entry") is not None:
            entry_slip = _adverse_slip_ticks(key[2], float(pt["entry"]), float(bt["entry"]), tick, is_entry=True)
        if pt.get("exit") is not None and bt.get("exit") is not None:
            exit_slip = _adverse_slip_ticks(key[2], float(pt["exit"]), float(bt["exit"]), tick, is_entry=False)

        r_diff = None
        if pt.get("R") is not None and bt.get("R") is not None:
            r_diff = round(float(pt["R"]) - float(bt["R"]), 4)

        row = {
            "code": key[0],
            "entry_date": key[1],
            "direction": key[2],
            "entry_slip_ticks": entry_slip,
            "exit_slip_ticks": exit_slip,
            "r_diff": r_diff,
            "paper_reason": pt.get("reason"),
            "bt_reason": bt.get("reason"),
            "paper_lots": pt.get("lots"),
            "bt_lots": bt.get("lots"),
        }
        matched_rows.append(row)

        if (entry_slip is not None and entry_slip > slippage_alert_ticks) or (
            exit_slip is not None and exit_slip > slippage_alert_ticks
        ):
            slippage_alerts.append(row)

        if pt.get("reason") != bt.get("reason"):
            rule_deviations.append(
                {
                    "kind": "exit_reason_mismatch",
                    "code": key[0],
                    "entry_date": key[1],
                    "detail": f"paper={pt.get('reason')} vs bt={bt.get('reason')}",
                }
            )
        if pt.get("lots") is not None and bt.get("lots") is not None and int(pt["lots"]) != int(bt["lots"]):
            rule_deviations.append(
                {
                    "kind": "lots_mismatch",
                    "code": key[0],
                    "entry_date": key[1],
                    "detail": f"paper_lots={pt.get('lots')} vs bt_lots={bt.get('lots')}",
                }
            )

    for key, bt in bt_by_key.items():
        if key not in paper_by_key:
            rule_deviations.append(
                {
                    "kind": "missed_backtest_trade",
                    "code": key[0],
                    "entry_date": key[1],
                    "direction": key[2],
                    "reason": bt.get("reason"),
                    "detail": "回测信号在模拟盘中未成交（漏单或人工干预）",
                }
            )

    unmatched_paper_n = sum(1 for d in rule_deviations if d["kind"] == "unmatched_paper_trade")
    unmatched_bt_n = sum(1 for d in rule_deviations if d["kind"] == "missed_backtest_trade")

    return {
        "schema": "cta-post-trade-review-v1",
        "live_trading": False,
        "paper_trades_n": len(paper_trades),
        "backtest_trades_n": len(backtest_trades),
        "matched_count": len(matched_rows),
        "unmatched_paper_count": unmatched_paper_n,
        "unmatched_backtest_count": unmatched_bt_n,
        "slippage_alert_threshold_ticks": float(slippage_alert_ticks),
        "slippage_alerts_count": len(slippage_alerts),
        "slippage_alerts": slippage_alerts,
        "rule_deviations_count": len(rule_deviations),
        "rule_deviations": rule_deviations,
        "matched_trades": matched_rows,
        "attribution_paper": attr_paper,
        "attribution_backtest": attr_bt,
    }
