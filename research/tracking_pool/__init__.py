# -*- coding: utf-8 -*-
"""Research-only tracking pool: workbook merge by updated_at (newer wins + history).

Hard fence: never writes paper_book, seats, formal BT, or universe/execution_rules.
"""
from __future__ import annotations

from research.tracking_pool.analyze import analyze_pool, rank_core_candidates
from research.tracking_pool.merge import merge_entries, load_pool, save_pool
from research.tracking_pool.parse_workbook import parse_workbook
from research.tracking_pool.schema import SCHEMA, POOL_REL, HISTORY_REL

__all__ = [
    "SCHEMA",
    "POOL_REL",
    "HISTORY_REL",
    "parse_workbook",
    "merge_entries",
    "load_pool",
    "save_pool",
    "analyze_pool",
    "rank_core_candidates",
]
