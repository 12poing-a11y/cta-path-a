# -*- coding: utf-8 -*-
"""T4 (RISK-DESK-MUTATION): Desk is read-only by default.

- Write-triggering UI buttons must go through ``desk.write_guard.write_button``.
- Raw ``.button(`` calls in desk/ are forbidden except cache-only refresh buttons.
- Any desk file that references a write-triggering call must reference the guard.
- ``sync_desk`` refuses to run git pull / daily_update when writes are disabled.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DESK = ROOT / "desk"

READ_ONLY_BUTTON_KEYS = ("decision_refresh", "regime_refresh")  # cache-clear only, no file writes

WRITE_TOKENS = (
    "refresh_paper_book(",
    "daily_update.py",
    "historical_backtest.py",
    "ensure_public_member_day(",
    "refresh_latest(",
    "_rerun_lab_reports(",
    "write_tech_score_snapshot(",
    "ingest_l1_to_inbox(",
    "create_account(",
    "rebuild_account(",
    "deposit(",
    "withdraw(",
    "open_position(",
    "close_position(",
    "set_signal_read_allowed(",
)


def _desk_py_files() -> list[Path]:
    return sorted(p for p in DESK.rglob("*.py") if p.name != "write_guard.py")


def test_desk_write_allowed_default_off(monkeypatch):
    from desk.write_guard import DESK_ALLOW_WRITE_ENV, desk_write_allowed

    monkeypatch.delenv(DESK_ALLOW_WRITE_ENV, raising=False)
    assert desk_write_allowed() is False
    monkeypatch.setenv(DESK_ALLOW_WRITE_ENV, "0")
    assert desk_write_allowed() is False
    monkeypatch.setenv(DESK_ALLOW_WRITE_ENV, "1")
    assert desk_write_allowed() is True


def test_no_raw_button_calls_outside_guard():
    offenders: list[str] = []
    for path in _desk_py_files():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\.button\(", line):
                if any(f'key="{k}"' in line for k in READ_ONLY_BUTTON_KEYS):
                    continue
                offenders.append(f"{path.relative_to(ROOT)}:{lineno}: {line.strip()}")
    assert not offenders, "raw .button( outside write_guard:\n" + "\n".join(offenders)


# Files where a token appears only inside user-facing caption text (no call path).
INFO_TEXT_ONLY = {"sentiment_panel.py"}


def test_files_with_write_calls_reference_guard():
    offenders: list[str] = []
    for path in _desk_py_files():
        if path.name in INFO_TEXT_ONLY:
            continue
        # Ignore function definitions; only call sites matter.
        code_lines = [
            ln for ln in path.read_text(encoding="utf-8").splitlines()
            if not ln.lstrip().startswith("def ")
        ]
        text = "\n".join(code_lines)
        hits = [t for t in WRITE_TOKENS if t in text]
        if not hits:
            continue
        if "write_button(" not in text and "desk_write_allowed(" not in text:
            offenders.append(f"{path.relative_to(ROOT)} uses {hits} without write guard")
    assert not offenders, "\n".join(offenders)


def test_sync_desk_refuses_when_writes_disabled(monkeypatch, tmp_path):
    import subprocess

    from desk.write_guard import DESK_ALLOW_WRITE_ENV
    from desk.sync_desk import sync_desk

    monkeypatch.delenv(DESK_ALLOW_WRITE_ENV, raising=False)

    def _boom(*a, **k):  # any subprocess = failure
        raise AssertionError("subprocess must not run in read-only mode")

    monkeypatch.setattr(subprocess, "run", _boom)
    result = sync_desk(tmp_path, pull_git=True, refresh_cache=True)
    assert result.get("ok") is False
    assert any("只读" in str(m) for m in result.get("messages") or [])
