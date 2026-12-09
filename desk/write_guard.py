# -*- coding: utf-8 -*-
"""Desk write guard (T4, RISK-DESK-MUTATION).

Desk is read-only by default. Any UI control that can write files, run git pull,
or call daily_update / paper_book / historical_backtest / lab / virtual portfolio
must be rendered through :func:`write_button`.

- Default (``DESK_ALLOW_WRITE`` unset or not ``1``): the button is NOT rendered;
  a caption shows the command-line alternative.
- ``DESK_ALLOW_WRITE=1``: the button appears, but stays disabled until an explicit
  per-action confirmation checkbox is ticked.
"""
from __future__ import annotations

import os
from typing import Any

DESK_ALLOW_WRITE_ENV = "DESK_ALLOW_WRITE"
READ_ONLY_NOTICE = "只读模式：写操作已停用"


def desk_write_allowed() -> bool:
    return os.environ.get(DESK_ALLOW_WRITE_ENV, "").strip() == "1"


def write_button(
    label: str,
    *,
    key: str,
    hint: str,
    container: Any = None,
    **kwargs: Any,
) -> bool:
    """Render a write-triggering button behind the desk write guard.

    ``hint`` is the command-line alternative shown when writes are disabled.
    Returns True only when writes are allowed, the confirmation box is ticked,
    and the button was clicked in this run.
    """
    import streamlit as st

    c = container if container is not None else st
    if not desk_write_allowed():
        c.caption(f"{READ_ONLY_NOTICE}（「{label}」）。命令行替代：{hint}")
        return False
    confirmed = c.checkbox(
        f"确认执行「{label}」（会写入本地文件）",
        key=f"{key}__confirm",
        value=False,
    )
    return bool(c.button(label, key=key, disabled=not confirmed, **kwargs))
