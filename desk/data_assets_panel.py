# -*- coding: utf-8 -*-
"""T9-G6: 数据与研究资产 (read-only overview).

Shows freshness / file counts of data and research asset folders plus the
formal rule-lock status. Reads only; never writes any file.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

# (label, relative dir, glob)
ASSET_DIRS: tuple[tuple[str, str, str], ...] = (
    ("历史 K 线缓存", ".cache/history", "*.json"),
    ("新浪快照（按日）", ".cache/sina", "*/*.json"),
    ("研究审计产物", "data/research_audit", "**/*"),
    ("Lab 研究运行", "lab/research/runs", "*"),
    ("期权快照", "data/options/snapshots", "**/*.json"),
)


def _latest_mtime(paths: list[Path]) -> float | None:
    best = None
    for p in paths:
        try:
            m = p.stat().st_mtime
        except OSError:
            continue
        best = m if best is None else max(best, m)
    return best


def _fmt_ts(ts: float | None) -> str:
    if ts is None:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def collect_asset_rows(root: Path) -> list[dict]:
    """Read-only summary rows for each asset folder."""
    rows: list[dict] = []
    for label, rel, pattern in ASSET_DIRS:
        base = root / rel
        if not base.is_dir():
            rows.append({"资产": label, "路径": rel, "状态": "缺失", "条目数": 0, "最近修改": "—"})
            continue
        entries = list(base.glob(pattern))
        rows.append(
            {
                "资产": label,
                "路径": rel,
                "状态": "存在",
                "条目数": len(entries),
                "最近修改": _fmt_ts(_latest_mtime(entries)),
            }
        )
    return rows


def read_rule_lock_status(root: Path) -> dict:
    """formal_rule_lock.json summary (read-only). Missing/invalid -> flagged."""
    path = root / "configs" / "formal_rule_lock.json"
    if not path.is_file():
        return {"可读": False, "说明": "configs/formal_rule_lock.json 缺失"}
    try:
        lock = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"可读": False, "说明": f"读取失败：{exc}"}
    signed = str(lock.get("signed_off") or "")
    note = str(lock.get("note") or "")
    pending = "PENDING" in note
    return {
        "可读": True,
        "规则哈希": str(lock.get("execution_rules_sha256_lf") or "")[:16] + "…",
        "签署": signed or "未签署",
        "重签状态": "待签署（PENDING）" if pending else "无待签事项",
    }


def render_data_assets(root: Path) -> None:
    """Streamlit render. Read-only: no buttons, no writes."""
    import streamlit as st

    st.subheader("数据与研究资产（只读）")
    st.caption("仅读取文件元信息与规则锁摘要；本页不写入任何文件，不触发任何刷新。")
    st.dataframe(collect_asset_rows(root), use_container_width=True, hide_index=True)
    lock = read_rule_lock_status(root)
    st.markdown("**正式规则锁**")
    if not lock.get("可读"):
        st.warning(lock.get("说明", "规则锁不可读"))
    else:
        st.write(
            {
                "规则哈希（前16位）": lock.get("规则哈希"),
                "签署": lock.get("签署"),
                "重签状态": lock.get("重签状态"),
            }
        )
