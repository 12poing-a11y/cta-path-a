# -*- coding: utf-8 -*-
"""T3 formal sign-off & composite_eval cleanup verification (IRP-DEC-0003)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from research.execution import rule_lock as rl

ROOT = Path(__file__).resolve().parents[1]

# Pre-T3 (origin/main 7e50b77) canonical parameter group SHA256 hashes — must remain invariant.
EXPECTED_PARAM_HASHES = {
    "entry_filter": (
        ["entry_filter", "min_r20_pct", "min_r60_pct", "fill_price", "availability_lag_days"],
        "f72440002c1dc592f27b077efb1727b2f52965766a7742c5f506fa0621b0e98d",
    ),
    "stop_tp": (
        ["stop_atr_mult", "reward_rr"],
        "dc0dd43dc3dad594c1d2263e8cb98169b59df4c27f9b0382e568ae16b9eb1dc4",
    ),
    "sizing": (
        ["equity", "risk_pct", "max_positions", "max_per_bucket", "max_gross_exposure_pct", "max_portfolio_risk_pct"],
        "43e6601507700f715575c4954d0215a445dd441ca66886c691ad8fa654365057",
    ),
    "bypasses_kept": (
        ["carry_bypass", "vol_bypass"],
        "0e37953f1061eaccb748dde7ae870c16bafec011d93a98492bf4af959238e95b",
    ),
}


def _canonical_hash(obj: dict) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def test_t3_rule_lock_signed_and_preserves_r7b():
    info = rl.check_rules(ROOT)
    assert info["execution_rules_sha256_lf"] == "0ff80d5f6cd673a2d84b76e5e7bd78d978df7992cf652fea411335bca7de52d6"
    lock = rl.load_lock(ROOT)
    signed = lock.get("signed_off", "")
    assert "R7b 2026-11-25 磊 (option A: formal window end 2026-11-25)" in signed
    assert "T3 2026-12-09 磊 (lab_edge_bypass disabled; vol_bypass kept; IRP-DEC-0003)" in signed
    assert "PENDING" not in (lock.get("note") or "")


def test_t3_only_disables_lab_edge_bypass_and_keeps_core_param_hashes():
    rules = json.loads((ROOT / "execution_rules.json").read_text(encoding="utf-8"))
    assert rules["lab_edge_bypass"]["enabled"] is False
    assert rules["vol_bypass"]["enabled"] is True
    assert rules["carry_bypass"]["enabled"] is True
    assert rules["paper_only"] is True
    for group, (keys, want_sha) in EXPECTED_PARAM_HASHES.items():
        got_sha = _canonical_hash({k: rules.get(k) for k in keys})
        assert got_sha == want_sha, f"Parameter group {group} hash drifted: {got_sha} != {want_sha}"


def test_composite_eval_removes_lab_gate_panel():
    src = (ROOT / "desk" / "composite_eval.py").read_text(encoding="utf-8")
    assert "render_lab_gate_panel(" not in src
    assert "from desk.lab_panel" not in src
