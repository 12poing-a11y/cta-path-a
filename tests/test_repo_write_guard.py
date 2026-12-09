# -*- coding: utf-8 -*-
"""Tests for the session-level repository write guard (tests/conftest.py)."""
from __future__ import annotations

import subprocess
from pathlib import Path

from tests.conftest import find_new_repo_writes, git_status_entries


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True)


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "guard-test")
    _git(repo, "config", "user.email", "guard-test@example.local")
    (repo / ".gitignore").write_text("ignored_dir/\n", encoding="utf-8")
    (repo / "tracked.json").write_text('{"v": 1}\n', encoding="utf-8")
    _git(repo, "add", ".gitignore", "tracked.json")
    _git(repo, "commit", "-m", "init")
    return repo


def test_guard_passes_when_repo_clean(tmp_path: Path):
    repo = _init_repo(tmp_path)
    before = git_status_entries(repo)
    after = git_status_entries(repo)
    assert find_new_repo_writes(before, after) == []


def test_guard_detects_modified_tracked_and_new_untracked(tmp_path: Path):
    repo = _init_repo(tmp_path)
    before = git_status_entries(repo)

    (repo / "tracked.json").write_text('{"v": 2}\n', encoding="utf-8")
    (repo / "leaked.txt").write_text("oops\n", encoding="utf-8")
    (repo / "ignored_dir").mkdir()
    (repo / "ignored_dir" / "ok.tmp").write_text("ignored\n", encoding="utf-8")

    after = git_status_entries(repo)
    new_dirty = find_new_repo_writes(before, after)
    assert any("tracked.json" in x for x in new_dirty)
    assert any("leaked.txt" in x for x in new_dirty)
    assert not any("ignored_dir" in x for x in new_dirty)


def test_guard_ignores_preexisting_dirty_entries(tmp_path: Path):
    repo = _init_repo(tmp_path)
    (repo / "preexisting.txt").write_text("wip\n", encoding="utf-8")
    before = git_status_entries(repo)
    after = git_status_entries(repo)
    assert find_new_repo_writes(before, after) == []
