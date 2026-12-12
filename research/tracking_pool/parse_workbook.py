# -*- coding: utf-8 -*-
"""Parse CTA 合并核验与跟踪池.xlsx into typed research entries."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from research.tracking_pool.schema import (
    HORIZON_LONG_CAND,
    HORIZON_SHORT,
    HORIZON_UNCLASSIFIED,
    parse_ts,
    ts_iso,
)

SHEET_VERIFY = "01_合并核验"
SHEET_POOL = "02_跟踪组合"
SHEET_BASKETS = "03_篮子复核"
SHEET_CORR = "04_相关矩阵"
SHEET_PLAN = "05_跟踪验证方案"
SHEET_ISSUES = "06_数据问题"

_ASOF_RE = re.compile(r"取数日\s*(\d{4}-\d{2}-\d{2})")
_CODE_RE = re.compile(r"^[A-Za-z]{1,3}$")


def _cell_rows(ws) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in ws.iter_rows(values_only=True)]


def _f(v: Any) -> float | None:
    if v is None or v == "" or v == "—":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _s(v: Any) -> str:
    if v is None:
        return ""
    return str(v).strip()


def _tier_from_layer(layer: str) -> str:
    if layer.startswith("A"):
        return "A"
    if layer.startswith("B"):
        return "B"
    return layer or "unknown"


def _split_baskets(raw: str) -> list[str]:
    if not raw:
        return []
    parts = re.split(r"[、,，/]", raw)
    return [p.strip() for p in parts if p.strip()]


def hypothesize_horizon_tag(*, tier: str, baskets: list[str]) -> tuple[str, str]:
    """Sheet-only horizon hypothesis. Does NOT select the N1 long-trend core pool.

    Rules (explicitly provisional):
    - ``long_trend_candidate`` if the code appears in the workbook 「趋势版」 basket
      (sheet used near-1y ER60 / multi-horizon framing there).
    - ``short_trend`` if workbook A-tier and not in 「趋势版」 — operable under the
      current Path-A r20/r60 desk system for today's core list.
    - ``unclassified`` otherwise (typically B-shadow without 趋势版 cue).
    """
    in_trend_basket = any("趋势" in b for b in (baskets or []))
    if in_trend_basket:
        return (
            HORIZON_LONG_CAND,
            "hypothesis: sheet basket includes 趋势版; not an N1 pool decision",
        )
    if tier == "A":
        return (
            HORIZON_SHORT,
            "hypothesis: sheet A-tier outside 趋势版; current-system (r20/r60) core lens",
        )
    return (
        HORIZON_UNCLASSIFIED,
        "hypothesis: no clear sheet horizon cue (usually B-shadow)",
    )


def detect_source_asof(title: str, fallback: str = "2026-12-11") -> str:
    m = _ASOF_RE.search(title or "")
    return m.group(1) if m else fallback


def parse_workbook(
    path: str | Path,
    *,
    updated_at: str | None = None,
    source_workbook: str | None = None,
) -> dict[str, Any]:
    """Return a merge payload: entries + side tables + meta."""
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("openpyxl is required to parse the tracking-pool workbook") from exc

    path = Path(path)
    wb = openpyxl.load_workbook(path, data_only=True)
    for required in (SHEET_VERIFY, SHEET_POOL):
        if required not in wb.sheetnames:
            raise ValueError(f"missing sheet {required!r}; have {wb.sheetnames}")

    verify_rows = _cell_rows(wb[SHEET_VERIFY])
    title = _s(verify_rows[0][0]) if verify_rows else ""
    source_asof = detect_source_asof(title)
    dt = parse_ts(updated_at or source_asof)
    if dt is None:
        raise ValueError(f"invalid updated_at={updated_at!r}")
    upd = ts_iso(dt)
    src_name = source_workbook or path.name

    # --- 01_合并核验 ---
    header = verify_rows[1] if len(verify_rows) > 1 else ()
    col = { _s(h): i for i, h in enumerate(header) if _s(h) }

    def col_get(row: tuple, name: str) -> Any:
        i = col.get(name)
        return row[i] if i is not None and i < len(row) else None

    entries: dict[str, dict[str, Any]] = {}
    notes_01: list[str] = []
    for row in verify_rows[2:]:
        code = _s(col_get(row, "代码")).upper()
        if not code or not _CODE_RE.match(code):
            text = _s(row[0]) if row else ""
            if text:
                notes_01.append(text)
            continue
        name = _s(col_get(row, "品种"))
        if not name:
            continue
        layer = _s(col_get(row, "分层"))
        tier = _tier_from_layer(layer)
        baskets = _split_baskets(_s(col_get(row, "出现在哪些篮子")))
        horizon_tag, horizon_note = hypothesize_horizon_tag(tier=tier, baskets=baskets)
        entry = {
            "code": code,
            "name": name,
            "sector": _s(col_get(row, "板块")),
            "layer": layer,
            "tier": tier,
            "baskets": baskets,
            "horizon_tag": horizon_tag,
            "horizon_tag_note": horizon_note,
            "fail_reason": _s(col_get(row, "未通过原因")) or None,
            "hist_evidence": _s(col_get(row, "历史证据")) or None,
            "metrics": {
                "wind_2x_atr20_yuan": _f(col_get(row, "Wind 1手2×ATR20(元)")),
                "ths_2x_atr20_yuan": _f(col_get(row, "同花顺 1手2×ATR20(元)")),
                "atr_diff_ratio": _f(col_get(row, "两家ATR差(倍)")),
                "conservative_2x_atr20_yuan": _f(col_get(row, "保守 1手2×ATR20(元)")),
                "conservative_margin_rate_pct": _f(col_get(row, "保守保证金率(%)")),
                "conservative_margin_1lot_yuan": _f(col_get(row, "保守 1手保证金(元)")),
                "adv_3y_yi_wind": _f(col_get(row, "近3年日均成交额(亿,Wind)")),
                "adv_12m_yi_wind": _f(col_get(row, "近12月日均成交额(亿,Wind)")),
                "roll_cost_bp": _f(col_get(row, "换月成本(bp)")),
                "limit_days": _f(col_get(row, "涨跌停天数")),
                "sharpe_20": _f(col_get(row, "夏普20")),
                "sharpe_60": _f(col_get(row, "夏普60")),
                "sharpe_120": _f(col_get(row, "夏普120")),
                "sharpe_250": _f(col_get(row, "夏普250")),
                "positive_sharpe_windows_of_4": _f(col_get(row, "正夏普窗口数(/4)")),
                "sharpe60_2016_20": _f(col_get(row, "60日夏普 2016-20")),
                "sharpe60_2021_25": _f(col_get(row, "60日夏普 2021-25")),
                "er60_1y_ths": _f(col_get(row, "ER60 近1年(同花顺)")),
            },
            "position": {},
            "notes": [],
            "source": "merge_verify_workbook",
            "source_asof": source_asof,
            "source_workbook": src_name,
            "updated_at": upd,
        }
        entries[code] = entry

    # --- 02_跟踪组合 ---
    pool_rows = _cell_rows(wb[SHEET_POOL])
    account: dict[str, Any] = {}
    for row in pool_rows:
        label = _s(row[0]) if row else ""
        if label == "账户规模(元)":
            account["equity_yuan"] = _f(row[1])
        elif label == "单品种风险预算(元)":
            # Sheet label kept for parse fidelity; decisions layer renames to 参考手数口径.
            account["reference_lot_budget_yuan"] = _f(row[1])
            account["reference_lot_budget_label"] = "参考手数口径"
            account["reference_lot_budget_note"] = (
                "工作簿字段原名「单品种风险预算」；语义=参考手数口径，不映射 risk_pct。"
            )
        elif label == "单品种保证金上限(元)":
            account["per_symbol_margin_cap_yuan"] = _f(row[1])

    # find header row for positions
    header_i = None
    for i, row in enumerate(pool_rows):
        if _s(row[0] if row else None) == "代码" and _s(row[1] if len(row) > 1 else None) == "品种":
            header_i = i
            break
    if header_i is not None:
        ph = { _s(h): j for j, h in enumerate(pool_rows[header_i]) if _s(h) }

        def pget(row: tuple, name: str) -> Any:
            j = ph.get(name)
            return row[j] if j is not None and j < len(row) else None

        for row in pool_rows[header_i + 1 :]:
            code = _s(pget(row, "代码")).upper()
            if not code or not _CODE_RE.match(code):
                continue
            if code not in entries:
                # position-only row still recorded under needs later
                layer2 = _s(pget(row, "分层"))
                tier2 = _tier_from_layer(layer2)
                htag, hnote = hypothesize_horizon_tag(tier=tier2, baskets=[])
                entries[code] = {
                    "code": code,
                    "name": _s(pget(row, "品种")),
                    "sector": _s(pget(row, "板块")),
                    "layer": layer2,
                    "tier": tier2,
                    "baskets": [],
                    "horizon_tag": htag,
                    "horizon_tag_note": hnote,
                    "fail_reason": None,
                    "hist_evidence": None,
                    "metrics": {},
                    "position": {},
                    "notes": ["present_in_02_only"],
                    "source": "merge_verify_workbook",
                    "source_asof": source_asof,
                    "source_workbook": src_name,
                    "updated_at": upd,
                }
            loss_raw = pget(row, "取整损失")
            loss = None if _s(loss_raw) in {"", "—"} else _f(loss_raw)
            entries[code]["position"] = {
                "conservative_2x_atr20_yuan": _f(pget(row, "保守 1手2×ATR20(元)")),
                "conservative_margin_1lot_yuan": _f(pget(row, "保守 1手保证金(元)")),
                "live_lots_a_only": int(_f(pget(row, "实盘手数(仅A层)")) or 0),
                "live_risk_yuan": _f(pget(row, "实盘风险(元)")),
                "live_margin_yuan": _f(pget(row, "实盘保证金(元)")),
                "rounding_loss": loss,
                "shadow_risk_units": _f(pget(row, "影子账本风险单位")),
            }

    # --- 03_篮子复核 ---
    baskets: list[dict[str, Any]] = []
    if SHEET_BASKETS in wb.sheetnames:
        brows = _cell_rows(wb[SHEET_BASKETS])
        bh_i = next((i for i, r in enumerate(brows) if _s(r[0]) == "篮子"), None)
        if bh_i is not None:
            bh = { _s(h): j for j, h in enumerate(brows[bh_i]) if _s(h) }

            def bget(row: tuple, name: str) -> Any:
                j = bh.get(name)
                return row[j] if j is not None and j < len(row) else None

            for row in brows[bh_i + 1 :]:
                name = _s(bget(row, "篮子"))
                if not name:
                    continue
                baskets.append(
                    {
                        "name": name,
                        "symbols": _s(bget(row, "品种")),
                        "orig_risk_pct": _s(bget(row, "原表风险(%)")),
                        "orig_margin_pct": _s(bget(row, "原表保证金(%)")),
                        "cons_risk_10k_pct": _f(bget(row, "保守口径 1万预算 风险(%)")),
                        "cons_margin_10k_pct": _f(bget(row, "保守口径 1万预算 保证金(%)")),
                        "cons_risk_4k_pct": _f(bget(row, "保守口径 4千预算 风险(%)")),
                        "cons_margin_4k_pct": _f(bget(row, "保守口径 4千预算 保证金(%)")),
                        "avg_corr": _f(bget(row, "日收益平均相关")),
                        "max_corr": _f(bget(row, "日收益最高相关")),
                        "a_count": _f(bget(row, "A层品种数")),
                        "n": _f(bget(row, "品种数")),
                    }
                )

    # --- 04_相关矩阵 ---
    correlation: dict[str, Any] = {"title": "", "matrix": {}, "notes": []}
    if SHEET_CORR in wb.sheetnames:
        crows = _cell_rows(wb[SHEET_CORR])
        correlation["title"] = _s(crows[0][0]) if crows else ""
        ch_i = next((i for i, r in enumerate(crows) if _s(r[0]) == "代码"), None)
        if ch_i is not None:
            codes = [_s(x).upper() for x in crows[ch_i][1:] if _s(x)]
            for row in crows[ch_i + 1 :]:
                rc = _s(row[0]).upper()
                if not rc or rc not in codes and len(rc) > 3:
                    text = _s(row[0])
                    if text:
                        correlation["notes"].append(text)
                    continue
                if not rc:
                    continue
                correlation["matrix"][rc] = {
                    codes[j]: _f(row[j + 1]) if j + 1 < len(row) else None
                    for j in range(len(codes))
                }

    # --- 05_跟踪验证方案 ---
    validation_plan: dict[str, Any] = {"phases": [], "sample_years": [], "notes": []}
    if SHEET_PLAN in wb.sheetnames:
        prows = _cell_rows(wb[SHEET_PLAN])
        ph_i = next((i for i, r in enumerate(prows) if _s(r[0]) == "阶段"), None)
        if ph_i is not None:
            for row in prows[ph_i + 1 :]:
                stage = _s(row[0])
                if not stage:
                    # likely blank or next section
                    if any(_s(x) for x in row):
                        if _s(row[0]) == "" and "假设" not in _s(row[0]):
                            pass
                    break
                if stage.startswith("假设") or stage.startswith("含义"):
                    break
                validation_plan["phases"].append(
                    {
                        "stage": stage,
                        "when": _s(row[1]) if len(row) > 1 else "",
                        "check": _s(row[2]) if len(row) > 2 else "",
                        "pass": _s(row[3]) if len(row) > 3 else "",
                        "fail_action": _s(row[4]) if len(row) > 4 else "",
                    }
                )
        # sample table
        sh_i = next((i for i, r in enumerate(prows) if _s(r[0]) == "假设单品种夏普"), None)
        if sh_i is not None:
            for row in prows[sh_i + 1 :]:
                if _f(row[0]) is None:
                    text = _s(row[0])
                    if text:
                        validation_plan["notes"].append(text)
                    continue
                validation_plan["sample_years"].append(
                    {
                        "assumed_symbol_sharpe": _f(row[0]),
                        "n_symbols": _f(row[1]),
                        "avg_corr": _f(row[2]),
                        "portfolio_sharpe": _f(row[3]),
                        "years_needed_t2": _f(row[4]),
                    }
                )
        for row in prows:
            text = _s(row[0])
            if text.startswith("纪律") or text.startswith("含义"):
                validation_plan["notes"].append(text)

    # --- 06_数据问题 ---
    data_issues: list[dict[str, Any]] = []
    if SHEET_ISSUES in wb.sheetnames:
        irows = _cell_rows(wb[SHEET_ISSUES])
        ih_i = next((i for i, r in enumerate(irows) if _s(r[0]) == "来源"), None)
        if ih_i is not None:
            for row in irows[ih_i + 1 :]:
                src = _s(row[0])
                if not src:
                    continue
                data_issues.append(
                    {
                        "source": src,
                        "issue": _s(row[1]) if len(row) > 1 else "",
                        "impact": _s(row[2]) if len(row) > 2 else "",
                        "handling": _s(row[3]) if len(row) > 3 else "",
                    }
                )

    return {
        "updated_at": upd,
        "source_asof": source_asof,
        "source_workbook": src_name,
        "title": title,
        "account": account,
        "entries": entries,
        "baskets": baskets,
        "correlation": correlation,
        "validation_plan": validation_plan,
        "data_issues": data_issues,
        "notes_01": notes_01,
    }


def parse_payload_dict(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize a JSON payload already shaped like parse_workbook output."""
    if "entries" not in payload:
        raise ValueError("payload missing entries")
    return payload
