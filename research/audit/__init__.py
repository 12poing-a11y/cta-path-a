# -*- coding: utf-8 -*-
"""Read-only AI Research Auditor package (P0 prototype).

Design boundaries (Spec 0.3 / 5.1 / 8.3):
- Strictly read-only on execution_rules.json, universe.json, paper_book, and formal backtests.
- Never modifies strategy parameters, never writes paper_book, never places orders.
- Itemized audit verdicts only (PASS / CONDITIONAL / REJECT / INCOMPLETE); never a single score.
"""
from research.audit.auditor import (
    AUDITOR_VERSION,
    DEFAULT_ARTIFACT_SUBDIR,
    render_markdown_report,
    run_readonly_audit,
    write_audit_artifacts,
)
from research.audit.checklist import LOCALIZED_CHECKLIST, get_checklist_items
from research.audit.schemas import (
    ALLOWED_VERDICTS,
    FORBIDDEN_SCORE_KEYS,
    TRADE_R_FIELDS,
    compute_input_hash,
    validate_audit_input,
    validate_strategy_spec,
    validate_trade_r_fields,
)

__all__ = [
    "ALLOWED_VERDICTS",
    "AUDITOR_VERSION",
    "DEFAULT_ARTIFACT_SUBDIR",
    "FORBIDDEN_SCORE_KEYS",
    "LOCALIZED_CHECKLIST",
    "TRADE_R_FIELDS",
    "compute_input_hash",
    "get_checklist_items",
    "render_markdown_report",
    "run_readonly_audit",
    "validate_audit_input",
    "validate_strategy_spec",
    "validate_trade_r_fields",
    "write_audit_artifacts",
]
