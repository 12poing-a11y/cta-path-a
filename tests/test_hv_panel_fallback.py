# -*- coding: utf-8 -*-
"""T2.5a regression tests: desk/hv_panel.py:_closes history baseline + sina overlay."""
from __future__ import annotations

import json
from pathlib import Path

from desk.hv_panel import _closes, hv_stats


def _write_bars(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")


def test_closes_works_with_history_only(tmp_path: Path) -> None:
    """When .cache/sina is absent, _closes must load from .cache/history/*0.json."""
    rows = [
        {"date": f"2026-01-{d:02d}", "close": 100.0 + d}
        for d in range(1, 31)
    ]
    _write_bars(tmp_path / ".cache" / "history" / "RB0.json", rows)

    out = _closes(tmp_path)
    assert "RB" in out
    assert len(out["RB"]) == 30
    assert out["RB"].index[0] == "2026-01-01"
    assert out["RB"].index[-1] == "2026-01-30"
    assert float(out["RB"].iloc[-1]) == 130.0


def test_closes_overlays_newer_sina_dates_over_history(tmp_path: Path) -> None:
    """History provides baseline; newer sina folders extend and override overlapping dates."""
    hist_rows = [
        {"date": "2026-01-01", "close": 100.0},
        {"date": "2026-01-02", "close": 101.0},
        {"date": "2026-01-03", "close": 102.0},
    ]
    sina_day1 = [
        {"date": "2026-01-03", "close": 102.5},
        {"date": "2026-01-04", "close": 104.0},
    ]
    sina_day2 = [
        {"date": "2026-01-04", "close": 104.5},
        {"date": "2026-01-05", "close": 106.0},
    ]
    _write_bars(tmp_path / ".cache" / "history" / "CF0.json", hist_rows)
    _write_bars(tmp_path / ".cache" / "sina" / "2026-01-04" / "CF0.json", sina_day1)
    _write_bars(tmp_path / ".cache" / "sina" / "2026-01-05" / "CF0.json", sina_day2)

    out = _closes(tmp_path)
    assert "CF" in out
    s = out["CF"]
    assert list(s.index) == [
        "2026-01-01",
        "2026-01-02",
        "2026-01-03",
        "2026-01-04",
        "2026-01-05",
    ]
    # Earlier history preserved
    assert float(s.loc["2026-01-01"]) == 100.0
    # Overlapping dates overridden by latest sina folder
    assert float(s.loc["2026-01-03"]) == 102.5
    assert float(s.loc["2026-01-04"]) == 104.5
    # Newer sina date extends the series
    assert float(s.loc["2026-01-05"]) == 106.0


def test_closes_missing_both_or_corrupt_behaves_safely(tmp_path: Path) -> None:
    """Missing both caches returns {}; corrupt JSON and non-positive closes are skipped."""
    assert _closes(tmp_path) == {}

    bad_hist = tmp_path / ".cache" / "history" / "MA0.json"
    bad_hist.parent.mkdir(parents=True, exist_ok=True)
    bad_hist.write_text("{not valid json", encoding="utf-8")

    _write_bars(
        tmp_path / ".cache" / "history" / "SR0.json",
        [
            {"date": "2026-01-01", "close": 0},
            {"date": "2026-01-02", "close": -5.0},
            {"date": "2026-01-03", "close": None},
        ],
    )
    out = _closes(tmp_path)
    assert "MA" not in out
    # SR has no valid positive closes -> empty or absent
    assert "SR" not in out or out["SR"].empty


def test_hv_stats_computes_from_history_only_series(tmp_path: Path) -> None:
    """End-to-end check: 80 days in .cache/history/ produces valid HV20/HV60 stats."""
    import math

    rows = [
        {"date": f"2025-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}", "close": 1000.0 + 10.0 * math.sin(i * 0.3) + i}
        for i in range(80)
    ]
    _write_bars(tmp_path / ".cache" / "history" / "AU0.json", rows)
    out = _closes(tmp_path)
    st = hv_stats(out["AU"])
    assert st
    assert st["HV20%"] > 0
    assert st["HV60%"] > 0
