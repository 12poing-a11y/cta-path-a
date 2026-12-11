# -*- coding: utf-8 -*-
"""T3 dual-source sync tests: universe.json <-> execution_rules.json (IRP-DEC-0003)."""
from __future__ import annotations

import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.modules and str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def assert_bypass_switches_consistent(exec_rules: dict, universe: dict) -> None:
    """Guard: keep bypass enabled flags synchronized across execution_rules.json & universe.json."""
    for key in ("lab_edge_bypass", "vol_bypass", "carry_bypass"):
        e_val = bool((exec_rules.get(key) or {}).get("enabled"))
        u_val = bool((universe.get(key) or {}).get("enabled"))
        if e_val != u_val:
            raise AssertionError(
                f"Bypass switch drift detected for '{key}': "
                f"execution_rules.json enabled={e_val} != universe.json enabled={u_val}. "
                f"Both SSOT files must stay in sync."
            )


def _git_diff_changed_lines(ref: str, rel_path: str) -> tuple[list[str], list[str]] | None:
    """Return (removed_lines, added_lines) vs git ref, or None if ref unavailable."""
    chk = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", ref],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    if chk.returncode != 0:
        return None
    proc = subprocess.run(
        ["git", "diff", "-U0", ref, "--", rel_path],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    removed, added = [], []
    for line in proc.stdout.splitlines():
        if line.startswith(("--- ", "+++ ", "@@ ")):
            continue
        if line.startswith("-"):
            removed.append(line[1:])
        elif line.startswith("+"):
            added.append(line[1:])
    return removed, added


def test_both_ssot_files_disable_lab_edge_and_keep_vol_and_carry():
    exec_rules = json.loads((ROOT / "execution_rules.json").read_text(encoding="utf-8"))
    universe = json.loads((ROOT / "universe.json").read_text(encoding="utf-8"))

    assert exec_rules["lab_edge_bypass"]["enabled"] is False
    assert universe["lab_edge_bypass"]["enabled"] is False
    assert "IRP-DEC-0003" in str(universe["lab_edge_bypass"].get("note") or "")

    assert exec_rules["vol_bypass"]["enabled"] is True
    assert universe["vol_bypass"]["enabled"] is True
    assert exec_rules["carry_bypass"]["enabled"] is True
    assert universe["carry_bypass"]["enabled"] is True

    assert_bypass_switches_consistent(exec_rules, universe)


def test_consistency_guard_catches_drift_with_readable_message():
    base_e = {
        "lab_edge_bypass": {"enabled": False},
        "vol_bypass": {"enabled": True},
        "carry_bypass": {"enabled": True},
    }
    base_u = {
        "lab_edge_bypass": {"enabled": False},
        "vol_bypass": {"enabled": True},
        "carry_bypass": {"enabled": True},
    }
    assert_bypass_switches_consistent(base_e, base_u)

    drifted_u = dict(base_u, lab_edge_bypass={"enabled": True})
    with pytest.raises(AssertionError, match=r"lab_edge_bypass.*execution_rules\.json.*universe\.json"):
        assert_bypass_switches_consistent(base_e, drifted_u)

    drifted_e = dict(base_e, lab_edge_bypass={"enabled": True})
    with pytest.raises(AssertionError, match=r"lab_edge_bypass.*execution_rules\.json.*universe\.json"):
        assert_bypass_switches_consistent(drifted_e, base_u)


def test_only_lab_edge_bypass_lines_changed_vs_origin_main():
    """On a PR branch: only lab_edge_bypass lines may differ from origin/main.

    After T3 lands on main the diff is empty — that is success (skip), not failure.
    """
    uni_diff = _git_diff_changed_lines("origin/main", "universe.json")
    if uni_diff is not None:
        rem, add = uni_diff
        if not rem and not add:
            # Already merged: working tree matches origin/main.
            pass
        else:
            # Exactly 2 lines changed in universe.json: enabled + note inside lab_edge_bypass
            assert len(rem) == 2 and len(add) == 2, f"Unexpected universe.json diff: -{rem} +{add}"
            assert '"enabled": true,' in rem[0] and '"enabled": false,' in add[0]
            assert '"note":' in rem[1] and '"note":' in add[1] and "IRP-DEC-0003" in add[1]

    exec_diff = _git_diff_changed_lines("origin/main", "execution_rules.json")
    if exec_diff is not None:
        rem, add = exec_diff
        if not rem and not add:
            pass
        else:
            # Exactly 3 lines changed in execution_rules.json: enabled, note, summary_zh
            assert len(rem) == 3 and len(add) == 3, f"Unexpected execution_rules.json diff: -{rem} +{add}"
            assert '"enabled": true,' in rem[0] and '"enabled": false,' in add[0]
            assert '"note":' in rem[1] and '"note":' in add[1]
            assert '"summary_zh":' in rem[2] and '"summary_zh":' in add[2]


def test_all_readers_behave_disabled_on_synthetic_extreme_disagree(tmp_path: Path, monkeypatch):
    universe = json.loads((ROOT / "universe.json").read_text(encoding="utf-8"))
    cfg_raw = universe["lab_edge_bypass"]

    # 1. lab_signal.py
    import lab_signal

    cfg = lab_signal.lab_edge_bypass_cfg(cfg_raw)
    assert cfg["enabled"] is False
    synthetic_pack = {
        "ok": True,
        "date": "2026-12-09",
        "n_codes": 20,
        "scores": {"RB": -3.5, "CF": 3.5},
        "percentiles": {"RB": 0.01, "CF": 0.99},  # extreme disagree for 多(RB) and 空(CF)
        "members": ["m1"],
        "reason": None,
    }
    res_long = lab_signal.lab_edge_decision("多", "RB", synthetic_pack, cfg_raw)
    res_short = lab_signal.lab_edge_decision("空", "CF", synthetic_pack, cfg_raw)
    for res in (res_long, res_short):
        assert res["enabled"] is False
        assert res["force_observe"] is False
        assert res["block"] is None
        assert res["label"] == "旁路关闭"

    # 2. daily_update.py helper (no full pipeline run)
    if "ifind_call" not in sys.modules:
        stub = types.ModuleType("ifind_call")
        stub.active_slot = lambda *a, **k: None
        stub.call = lambda *a, **k: {}
        stub.usage_report = lambda: {"count": 0, "calls": []}
        monkeypatch.setitem(sys.modules, "ifind_call", stub)
    import daily_update

    du_cfg = daily_update._lab_edge_bypass()
    assert du_cfg["enabled"] is False
    assert daily_update._vol_bypass()["enabled"] is True
    assert daily_update._carry_bypass()["enabled"] is True

    # 3. desk/decision.py (_lab_edge_status)
    from desk import decision as desk_decision

    (tmp_path / "universe.json").write_text((ROOT / "universe.json").read_text(encoding="utf-8"), encoding="utf-8")
    sig_dir = tmp_path / "lab" / "research" / "signals"
    sig_dir.mkdir(parents=True, exist_ok=True)
    (sig_dir / "latest.json").write_text(
        json.dumps(
            {
                "ok": True,
                "panel_date": "2026-12-09",
                "n_codes": 20,
                "scores": synthetic_pack["scores"],
                "percentiles": synthetic_pack["percentiles"],
                "members": ["m1"],
            }
        ),
        encoding="utf-8",
    )
    dec_lab = desk_decision._lab_edge_status(tmp_path, "RB", direction="多")
    assert dec_lab["enabled"] is False
    assert dec_lab["force_observe"] is False
    assert dec_lab["block"] is None
    assert dec_lab["label"] == "旁路关闭"

    # 4. desk/lab_panel.py (_render_today_lab_edge)
    from desk import lab_panel

    captions: list[str] = []

    class _FakeSt:
        def button(self, *_a, **_k):
            return False

        def markdown(self, *_a, **_k):
            pass

        def caption(self, text, *_a, **_k):
            captions.append(str(text))

        def success(self, *_a, **_k):
            pass

        def error(self, *_a, **_k):
            pass

        def rerun(self):
            pass

        def dataframe(self, *_a, **_k):
            raise AssertionError("Should return early when lab_edge_bypass is disabled")

    monkeypatch.setattr(lab_panel, "st", _FakeSt())
    monkeypatch.setattr(lab_panel, "write_button", lambda *a, **k: False, raising=False)
    lab_panel._render_today_lab_edge(tmp_path, key_sfx="t3_test")
    assert any("lab_edge_bypass 关闭" in c for c in captions)
