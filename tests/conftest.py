# -*- coding: utf-8 -*-
"""Session-level repository write guard for pytest (T11 Part A)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def git_status_entries(repo_root: Path) -> set[str] | None:
    """Return raw porcelain lines for tracked changes & non-ignored untracked files.

    Returns None if ``repo_root`` is not a git repository or git is unavailable.
    """
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=normal"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
    except Exception:  # noqa: BLE001
        return None
    entries: set[str] = set()
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        path = line[3:].strip().strip('"')
        if "__pycache__" in path or path.endswith(".pyc"):
            continue
        entries.add(line)
    return entries


def find_new_repo_writes(before: set[str] | None, after: set[str] | None) -> list[str]:
    """Compute newly modified tracked or newly created non-ignored untracked entries."""
    if before is None or after is None:
        return []
    return sorted(after - before)


@pytest.fixture(scope="session", autouse=True)
def _guard_no_repo_writes():
    """Fail the pytest session if any test dirties tracked or non-ignored repo files."""
    before = git_status_entries(REPO_ROOT)
    yield
    after = git_status_entries(REPO_ROOT)
    new_dirty = find_new_repo_writes(before, after)
    if new_dirty:
        joined = "\n  ".join(new_dirty)
        pytest.fail(
            "Tests wrote to the repository working tree (tracked or non-ignored untracked):\n"
            f"  {joined}\n"
            "Redirect test writes to tmp_path / monkeypatch."
        )
