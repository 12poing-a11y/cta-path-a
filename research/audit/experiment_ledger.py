# -*- coding: utf-8 -*-
"""3b.1 Structured experiment registration wrapper (reuses research_experiment + experiment_registry).

Enforces required provenance fields before writing to the append-only ledger:
- experiment_id, strategy_version, data_snapshot_id, config_hash,
  sample.{train_start, train_end, validation_start, validation_end, oos_start, oos_end},
  n_trials (> 0), cost_model_version.

Does NOT modify `research_experiment.py` or `research/governance/experiment_registry.py`.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import threading
from typing import Any, Iterator

import research_experiment
from research.audit.schemas import REQUIRED_SAMPLE_FIELDS
from research.governance.experiment_registry import register_experiment

_LOG_DIR_LOCK = threading.RLock()

REQUIRED_STRUCTURED_EXPERIMENT_FIELDS = (
    "experiment_id",
    "name",
    "kind",
    "strategy_version",
    "data_snapshot_id",
    "config_hash",
    "n_trials",
    "cost_model_version",
)


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    if isinstance(value, (list, dict)) and len(value) == 0:
        return True
    return False


def validate_experiment_registration(record: dict[str, Any] | None) -> dict[str, Any]:
    """Validate structured experiment registration fields; missing -> INCOMPLETE."""
    if not isinstance(record, dict):
        return {
            "ok": False,
            "status": "INCOMPLETE",
            "missing": ["record"],
            "errors": ["record must be a dict"],
        }

    missing: list[str] = []
    errors: list[str] = []
    for key in REQUIRED_STRUCTURED_EXPERIMENT_FIELDS:
        if key not in record or _is_missing(record.get(key)):
            missing.append(key)

    sample = record.get("sample")
    if not isinstance(sample, dict):
        missing.append("sample")
    else:
        for sk in REQUIRED_SAMPLE_FIELDS:
            if sk not in sample or _is_missing(sample.get(sk)):
                missing.append(f"sample.{sk}")

    if "n_trials" in record and record.get("n_trials") is not None:
        try:
            nt = int(record["n_trials"])
            if nt <= 0:
                errors.append("n_trials must be > 0")
        except (TypeError, ValueError):
            errors.append("n_trials must be an integer")

    ok = len(missing) == 0 and len(errors) == 0
    return {
        "ok": ok,
        "status": "PASS" if ok else "INCOMPLETE",
        "missing": missing,
        "errors": errors,
    }


@contextmanager
def _scoped_log_dir(root: Path | None) -> Iterator[None]:
    """Keep tests/isolated roots from mutating repo's real data/experiments/ledger.jsonl.

    Known limitation: `research_experiment.record_experiment` writes to module-level
    `LOG_DIR` even when `root` is passed. Because mutating module globals is not
    concurrently safe without synchronization, we serialize redirection with an
    in-process `_LOG_DIR_LOCK` and assert the redirected path before yielding.
    """
    with _LOG_DIR_LOCK:
        if root is None or Path(root).resolve() == research_experiment.ROOT.resolve():
            yield
            return
        old_dir = research_experiment.LOG_DIR
        target_dir = Path(root) / "data" / "experiments"
        try:
            research_experiment.LOG_DIR = target_dir
            assert research_experiment.LOG_DIR == target_dir, (
                "LOG_DIR redirection mismatch under concurrent mutation"
            )
            yield
        finally:
            research_experiment.LOG_DIR = old_dir


def register_structured_experiment(
    record: dict[str, Any] | None,
    *,
    root: Path | None = None,
    status: str = "Research",
) -> dict[str, Any]:
    """Validate required fields then delegate append-only write to `experiment_registry`."""
    val = validate_experiment_registration(record)
    if not val["ok"]:
        return {
            "ok": False,
            "status": "INCOMPLETE",
            "recorded": False,
            "missing": val["missing"],
            "errors": val["errors"],
            "row": None,
        }

    assert isinstance(record, dict)
    provenance_params = {
        **(record.get("params") or {}),
        "experiment_id": record["experiment_id"],
        "strategy_version": record["strategy_version"],
        "data_snapshot_id": record["data_snapshot_id"],
        "config_hash": record["config_hash"],
        "sample": dict(record["sample"]),
        "n_trials": int(record["n_trials"]),
        "cost_model_version": record["cost_model_version"],
    }

    with _scoped_log_dir(root):
        row = register_experiment(
            name=str(record["name"]),
            kind=str(record["kind"]),
            params=provenance_params,
            metrics=record.get("metrics") or {},
            validation=record.get("validation"),
            artifact=record.get("artifact"),
            status=status,
            notes=str(record.get("notes") or ""),
            root=root,
        )

    return {
        "ok": True,
        "status": "PASS",
        "recorded": True,
        "missing": [],
        "errors": [],
        "row": row,
    }
