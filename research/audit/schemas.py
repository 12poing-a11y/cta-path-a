# -*- coding: utf-8 -*-
"""Schemas and validators for Strategy Spec, Audit Input (5.3), Audit Output (5.4),
and reserved trade-level R fields (initial_risk_R, mfe_R, mae_R).
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Sequence

STRATEGY_SPEC_SCHEMA = "cta-strategy-spec-v1"
AUDIT_INPUT_SCHEMA = "cta-research-audit-input-v1"
AUDIT_REPORT_SCHEMA = "cta-research-audit-report-v1"

ALLOWED_VERDICTS = ("PASS", "CONDITIONAL", "REJECT", "INCOMPLETE")
ALLOWED_CHECK_STATUSES = ("PASS", "CONDITIONAL", "FAIL", "INCOMPLETE", "SKIPPED")

# Spec 5.4: Prohibits emitting any single AI/composite overall score.
FORBIDDEN_SCORE_KEYS = (
    "score",
    "overall_score",
    "total_score",
    "ai_score",
    "composite_score",
)

# Condition #5: Reserved trade-level R-multiple fields (normalized by initial stop distance).
# P0 defines schema & validates presence only; calculation belongs to P1/R9 research.
TRADE_R_FIELDS = ("initial_risk_R", "mfe_R", "mae_R")

REQUIRED_AUDIT_INPUT_FIELDS = (
    "experiment_id",
    "strategy_id",
    "strategy_version",
    "data_snapshot_id",
    "config_hash",
    "execution_rules_hash",
    "universe_version",
    "n_trials",
    "cost_model_version",
)

REQUIRED_SAMPLE_FIELDS = (
    "train_start",
    "train_end",
    "validation_start",
    "validation_end",
    "oos_start",
    "oos_end",
)

REQUIRED_STRATEGY_SPEC_FIELDS = (
    "strategy_id",
    "strategy_version",
    "hypothesis",
    "falsification_criteria",
    "universe",
    "signal_formula",
    "signal_timing",
    "fill_timing",
    "exit_rules",
    "sizing_rule",
    "cost_model_version",
    "benchmark",
    "kill_switch",
)

REQUIRED_INTRADAY_SPEC_FIELDS = (
    "fractal_confirm_k",
    "intrabar_tie_break",
    "atr_gap_policy",
    "session_schedule_ref",
    "close_today_fee_mode",
)


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    if isinstance(value, (list, dict)) and len(value) == 0:
        return True
    return False


def compute_input_hash(audit_input: dict[str, Any], strategy_spec: dict[str, Any] | None = None) -> str:
    """Deterministic SHA-256 of canonical audit input + strategy spec."""
    payload = {
        "audit_input": audit_input or {},
        "strategy_spec": strategy_spec or {},
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def validate_audit_input(audit_input: dict[str, Any] | None) -> dict[str, Any]:
    """Validate Spec 5.3 input contract. Never fabricates default values."""
    if not isinstance(audit_input, dict):
        return {
            "ok": False,
            "missing": ["audit_input"],
            "errors": ["audit_input must be a dict"],
        }
    missing: list[str] = []
    errors: list[str] = []
    for key in REQUIRED_AUDIT_INPUT_FIELDS:
        if key not in audit_input or _is_missing(audit_input.get(key)):
            missing.append(key)

    sample = audit_input.get("sample")
    if not isinstance(sample, dict):
        missing.append("sample")
    else:
        for sk in REQUIRED_SAMPLE_FIELDS:
            if sk not in sample or _is_missing(sample.get(sk)):
                missing.append(f"sample.{sk}")

    if "n_trials" in audit_input and audit_input["n_trials"] is not None:
        try:
            int(audit_input["n_trials"])
        except (TypeError, ValueError):
            errors.append("n_trials must be an integer")

    return {
        "ok": len(missing) == 0 and len(errors) == 0,
        "missing": missing,
        "errors": errors,
    }


def validate_strategy_spec(spec: dict[str, Any] | None) -> dict[str, Any]:
    """Validate Spec 6.1 (and 6.6 when is_intraday=True) Strategy Spec completeness."""
    if not isinstance(spec, dict):
        return {
            "ok": False,
            "missing": ["strategy_spec"],
            "errors": ["strategy_spec must be a dict"],
        }
    missing: list[str] = []
    for key in REQUIRED_STRATEGY_SPEC_FIELDS:
        if key not in spec or _is_missing(spec.get(key)):
            missing.append(key)

    if bool(spec.get("is_intraday")):
        for key in REQUIRED_INTRADAY_SPEC_FIELDS:
            if key not in spec or _is_missing(spec.get(key)):
                missing.append(key)

    return {
        "ok": len(missing) == 0,
        "missing": missing,
        "is_intraday": bool(spec.get("is_intraday")),
    }


def validate_trade_r_fields(trades: Sequence[dict[str, Any]] | None) -> dict[str, Any]:
    """Check presence and numeric validity of reserved R-multiple fields:
    `initial_risk_R`, `mfe_R`, `mae_R` (normalized by initial stop distance).

    P0 strictly validates schema/presence and never computes these metrics.
    """
    rows = [t for t in (trades or []) if isinstance(t, dict)]
    if not rows:
        return {
            "ok": True,
            "checked": 0,
            "missing_count": 0,
            "missing_fields_union": [],
            "invalid_count": 0,
            "note": "no_trades_provided",
        }

    missing_count = 0
    invalid_count = 0
    missing_union: set[str] = set()
    for row in rows:
        row_missing = [f for f in TRADE_R_FIELDS if row.get(f) is None]
        if row_missing:
            missing_count += 1
            missing_union.update(row_missing)
            continue
        for f in TRADE_R_FIELDS:
            try:
                float(row[f])
            except (TypeError, ValueError):
                invalid_count += 1
                break

    return {
        "ok": missing_count == 0 and invalid_count == 0,
        "checked": len(rows),
        "missing_count": missing_count,
        "missing_fields_union": sorted(missing_union),
        "invalid_count": invalid_count,
        "reserved_fields": list(TRADE_R_FIELDS),
    }
