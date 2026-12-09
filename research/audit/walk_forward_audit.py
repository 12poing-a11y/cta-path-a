# -*- coding: utf-8 -*-
"""3b.3 Futures Walk-Forward time split, purge/embargo, roll-boundary & parameter-freeze audit.

Reuses `lab.validation.walk_forward.walk_forward_segments` and
`lab.validation.purge.time_split_with_purge` — does NOT rewrite statistical functions.
"""
from __future__ import annotations

from typing import Any, Collection, Sequence

from lab.validation.purge import time_split_with_purge
from lab.validation.walk_forward import walk_forward_segments


def audit_walk_forward_futures(
    *,
    dates: Sequence[str],
    returns: Sequence[float],
    folds: Sequence[dict[str, Any]],
    roll_dates: Collection[str] | None = None,
    min_purge_bars: int = 1,
    min_embargo_bars: int = 0,
    n_segments: int = 5,
) -> dict[str, Any]:
    """Validate futures walk-forward discipline:
    1. Reuses `walk_forward_segments` & `time_split_with_purge` for baseline diagnostics.
    2. Checks every fold's chronological order and purge+embargo bar gap.
    3. Checks whether fold boundaries (`train_end` / `oos_start`) land on futures roll dates
       without explicit roll-handling disclosure.
    4. Checks in-window parameter freeze (every bar in OOS fold must keep the exact
       `params_hash_train` frozen at training end).
    """
    date_list = [str(d)[:10] for d in dates]
    date_idx = {d: i for i, d in enumerate(date_list)}
    roll_set = {str(d)[:10] for d in (roll_dates or ())}

    wf_seg = walk_forward_segments(returns, n_folds=n_segments)
    purge_ref = time_split_with_purge(
        len(returns),
        purge=max(0, int(min_purge_bars)),
        embargo=max(0, int(min_embargo_bars)),
    )

    if not folds:
        return {
            "status": "INCOMPLETE",
            "summary": "未提供 Walk-forward 折次配置，无法核验时间切分与参数冻结",
            "issues": [{"fold": None, "code": "missing_folds", "detail": "folds is empty"}],
            "folds_checked": 0,
            "walk_forward_segments": wf_seg,
            "purge_reference": purge_ref,
        }

    issues: list[dict[str, Any]] = []
    min_gap = max(0, int(min_purge_bars)) + max(0, int(min_embargo_bars))

    for idx_f, fold in enumerate(folds):
        fid = fold.get("fold", idx_f + 1)
        tr_s = str(fold.get("train_start") or "")[:10]
        tr_e = str(fold.get("train_end") or "")[:10]
        oo_s = str(fold.get("oos_start") or "")[:10]
        oo_e = str(fold.get("oos_end") or "")[:10]

        if not all((tr_s, tr_e, oo_s, oo_e)):
            issues.append(
                {"fold": fid, "severity": "INCOMPLETE", "code": "missing_fold_dates", "detail": "fold dates incomplete"}
            )
            continue

        if tr_e >= oo_s or tr_s > tr_e or oo_s > oo_e:
            issues.append(
                {
                    "fold": fid,
                    "severity": "FAIL",
                    "code": "train_oos_overlap_or_unsorted",
                    "detail": f"train=[{tr_s},{tr_e}] oos=[{oo_s},{oo_e}]",
                }
            )
        elif tr_e in date_idx and oo_s in date_idx:
            gap_bars = date_idx[oo_s] - date_idx[tr_e] - 1
            if gap_bars < min_gap:
                issues.append(
                    {
                        "fold": fid,
                        "severity": "FAIL",
                        "code": "insufficient_purge_embargo_gap",
                        "detail": f"gap_bars={gap_bars} < required purge+embargo={min_gap}",
                    }
                )

        # Roll-boundary check
        roll_hits = [b for b in (tr_e, oo_s) if b in roll_set]
        if roll_hits and not bool(fold.get("roll_boundary_handled")):
            issues.append(
                {
                    "fold": fid,
                    "severity": "CONDITIONAL",
                    "code": "boundary_on_roll_date",
                    "detail": f"fold boundary lands on roll date(s) {roll_hits} without explicit roll handling",
                }
            )

        # Parameter freeze check within OOS window
        train_hash = fold.get("params_hash_train")
        oos_hashes = fold.get("params_hash_oos_bars")
        if not train_hash or not oos_hashes:
            issues.append(
                {
                    "fold": fid,
                    "severity": "INCOMPLETE",
                    "code": "missing_param_freeze_evidence",
                    "detail": "params_hash_train and params_hash_oos_bars are required",
                }
            )
        else:
            unique_oos = {str(h) for h in oos_hashes}
            if unique_oos != {str(train_hash)}:
                issues.append(
                    {
                        "fold": fid,
                        "severity": "FAIL",
                        "code": "params_not_frozen_in_oos",
                        "detail": f"train_hash={train_hash}, observed_oos_hashes={sorted(unique_oos)}",
                    }
                )

    severities = {i["severity"] for i in issues}
    if "FAIL" in severities:
        status = "FAIL"
    elif "INCOMPLETE" in severities:
        status = "INCOMPLETE"
    elif "CONDITIONAL" in severities:
        status = "CONDITIONAL"
    else:
        status = "PASS"

    return {
        "status": status,
        "summary": "Walk-forward 期货切分、purge/embargo、换月边界与窗口内参数冻结核验完成",
        "folds_checked": len(folds),
        "min_purge_bars": int(min_purge_bars),
        "min_embargo_bars": int(min_embargo_bars),
        "issues": issues,
        "walk_forward_segments": wf_seg,
        "purge_reference": purge_ref,
    }
