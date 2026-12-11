#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fail-closed CI staged-path whitelist validator (standard library only).

Checks `git diff --cached --name-only -z` against `configs/ci_write_whitelist.json`
before a bot workflow commits or pushes. Exits 0 if all staged paths are allowed
(or nothing is staged), and exits 2 with a human-readable violation report on any
denylist hit, out-of-whitelist path, or configuration error.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable

DEFAULT_CONFIG = Path("configs/ci_write_whitelist.json")


def normalize_rel_path(path: str) -> str:
    """Normalize a repo-relative path to POSIX forward slashes."""
    p = str(path).replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    return p


def _compile_glob(pattern: str) -> re.Pattern[str]:
    """Compile a POSIX path glob where '*' does not cross '/' and '**' crosses segments."""
    pat = normalize_rel_path(pattern)
    i = 0
    n = len(pat)
    out = ["^"]
    while i < n:
        ch = pat[i]
        if ch == "*":
            if i + 1 < n and pat[i + 1] == "*":
                # Consume any consecutive '*'
                while i + 1 < n and pat[i + 1] == "*":
                    i += 1
                if i + 1 < n and pat[i + 1] == "/":
                    # '**/': zero or more directory segments
                    out.append("(?:.+/)?")
                    i += 1
                else:
                    # trailing '**'
                    out.append(".*")
            else:
                out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(ch))
        i += 1
    out.append("$")
    return re.compile("".join(out))


def glob_match(path: str, pattern: str) -> bool:
    return _compile_glob(pattern).match(normalize_rel_path(path)) is not None


def load_whitelist(config_path: Path) -> dict:
    if not config_path.is_file():
        raise FileNotFoundError(f"Whitelist config not found: {config_path}")
    data = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Whitelist config root must be a JSON object")
    if "global_forbidden_globs" not in data or "workflows" not in data:
        raise ValueError("Whitelist config missing required keys: global_forbidden_globs, workflows")
    return data


def validate_paths(
    paths: Iterable[str],
    *,
    workflow: str,
    config: dict,
) -> dict:
    """Validate repo-relative paths for a given workflow. Pure & side-effect free."""
    workflows = config.get("workflows") or {}
    if workflow not in workflows:
        raise KeyError(f"Unknown workflow '{workflow}'. Known: {sorted(workflows)}")
    wf_cfg = workflows[workflow] or {}
    deny_globs = [str(g) for g in (config.get("global_forbidden_globs") or [])]
    allow_globs = [str(g) for g in (wf_cfg.get("allowed_globs") or [])]

    norm_paths = [normalize_rel_path(p) for p in paths if str(p).strip()]
    allowed: list[str] = []
    violations: list[dict[str, str]] = []

    for p in norm_paths:
        if p.startswith("/") or ".." in Path(p).parts:
            violations.append(
                {
                    "kind": "INVALID_PATH",
                    "path": p,
                    "rule": "must be repo-relative without '..'",
                }
            )
            continue

        hit_deny = next((g for g in deny_globs if glob_match(p, g)), None)
        if hit_deny is not None:
            violations.append(
                {
                    "kind": "DENYLIST_HIT",
                    "path": p,
                    "rule": hit_deny,
                }
            )
            continue

        hit_allow = next((g for g in allow_globs if glob_match(p, g)), None)
        if hit_allow is None:
            violations.append(
                {
                    "kind": "OUT_OF_WHITELIST",
                    "path": p,
                    "rule": f"not matched by workflows.{workflow}.allowed_globs",
                }
            )
            continue

        allowed.append(p)

    return {
        "ok": len(violations) == 0,
        "workflow": workflow,
        "total_staged": len(norm_paths),
        "allowed_count": len(allowed),
        "violation_count": len(violations),
        "allowed": allowed,
        "violations": violations,
    }


def get_staged_paths(repo_root: Path) -> list[str]:
    raw = subprocess.check_output(
        ["git", "diff", "--cached", "--name-only", "-z"],
        cwd=str(repo_root),
    )
    if not raw:
        return []
    return [chunk.decode("utf-8", errors="surrogateescape") for chunk in raw.split(b"\x00") if chunk]


def format_report(result: dict) -> str:
    lines = [
        f"[ci-whitelist] workflow={result['workflow']} "
        f"staged={result['total_staged']} allowed={result['allowed_count']} "
        f"violations={result['violation_count']}"
    ]
    if result["ok"]:
        lines.append("[ci-whitelist] PASS — all staged paths comply with write whitelist.")
        return "\n".join(lines)

    lines.append("[ci-whitelist] FAIL (exit 2) — commit & push blocked:")
    for v in result["violations"]:
        lines.append(f"  - [{v['kind']}] {v['path']}  (rule: {v['rule']})")
    lines.append(
        "[ci-whitelist] Action: inspect unexpected script writes or submit a manual PR "
        "to update configs/ci_write_whitelist.json."
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate git staged paths against CI write whitelist.")
    parser.add_argument("--workflow", required=True, help="Workflow key in configs/ci_write_whitelist.json")
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="Path to ci_write_whitelist.json (default: configs/ci_write_whitelist.json)",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path("."),
        help="Git repository root (default: current working directory)",
    )
    args = parser.parse_args(argv)

    repo = args.repo.resolve()
    cfg_path = args.config if args.config.is_absolute() else (repo / args.config)
    try:
        config = load_whitelist(cfg_path)
        staged = get_staged_paths(repo)
        result = validate_paths(staged, workflow=args.workflow, config=config)
    except Exception as exc:  # noqa: BLE001
        print(f"[ci-whitelist] ERROR (exit 2): {exc}", file=sys.stderr)
        return 2

    print(format_report(result))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
