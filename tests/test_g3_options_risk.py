# -*- coding: utf-8 -*-
"""T9-G3: 期权与风险定价 workspace (display-only).

期权机会 and Gamma 结构 share one top-level entry. Legacy names still resolve.
"""
from __future__ import annotations

import re
from pathlib import Path

from desk.nav import DESK_NAV, DESK_TOP, LEAF_BADGES, resolve_page

ROOT = Path(__file__).resolve().parents[1]


def test_options_workspace_holds_options_and_gamma():
    assert dict(DESK_NAV)["期权与风险定价"] == ("期权机会", "Gamma 结构")


def test_options_and_gamma_not_top_level_entries():
    assert "期权机会" not in DESK_TOP
    assert "Gamma 结构" not in DESK_TOP


def test_legacy_names_resolve_into_options_workspace():
    assert resolve_page("期权机会") == ("期权与风险定价", "期权机会")
    assert resolve_page("Gamma 结构") == ("期权与风险定价", "Gamma 结构")


def test_credit_vertical_freeze_badge_present():
    assert "credit_vertical" in LEAF_BADGES["期权机会"]
    assert "FREEZE" in LEAF_BADGES["期权机会"]
    assert "Bid/Ask" in LEAF_BADGES["期权机会"]


def test_no_unguarded_run_buttons_in_options_or_gamma_panels():
    # Buttons in these panels must go through the T4 write guard.
    for name in ("options_panel.py", "gamma_panel.py"):
        text = (ROOT / "desk" / name).read_text(encoding="utf-8")
        raw = re.findall(r"\bst\.button\(", text)
        assert not raw, f"{name} has raw st.button( calls: {len(raw)}"
