# -*- coding: utf-8 -*-
"""3b.4 Multiple-testing audit integrating `lab/validation/` & `historical_backtest.n_trials_census`.

Reuses:
- `lab.validation.psr.probabilistic_sharpe_ratio`
- `lab.validation.dsr.deflated_sharpe_ratio`
- `lab.validation.effective_trials.effective_trials`, `pairwise_corr`
- `lab.validation.pbo.probability_of_backtest_overfitting`
- `historical_backtest.n_trials_census`

Never grants unconditional PASS when `n_trials` is unregistered or under-reported.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from historical_backtest import n_trials_census
from lab.validation.dsr import deflated_sharpe_ratio
from lab.validation.effective_trials import effective_trials, pairwise_corr
from lab.validation.pbo import probability_of_backtest_overfitting
from lab.validation.psr import probabilistic_sharpe_ratio


def audit_multiple_testing(
    *,
    returns: Sequence[float],
    n_trials: int | None,
    trial_matrix: Sequence[Sequence[float]] | None = None,
    root: Path | None = None,
    pbo_groups: int = 8,
    sr_benchmark: float = 0.0,
) -> dict[str, Any]:
    """Audit multiple-testing discipline using existing lab/validation statistics."""
    if n_trials is None:
        return {
            "status": "INCOMPLETE",
            "summary": "n_trials 未登记，不允许给出无条件 PASS",
            "n_trials_claimed": None,
            "n_trials_effective_used": None,
            "n_trials_underreported": False,
        }
    try:
        claimed_n = int(n_trials)
    except (TypeError, ValueError):
        return {
            "status": "INCOMPLETE",
            "summary": "n_trials 非合法整数",
            "n_trials_claimed": n_trials,
            "n_trials_effective_used": None,
            "n_trials_underreported": False,
        }
    if claimed_n <= 0:
        return {
            "status": "INCOMPLETE",
            "summary": "n_trials <= 0（未登记实际试验次数），不允许给出无条件 PASS",
            "n_trials_claimed": claimed_n,
            "n_trials_effective_used": None,
            "n_trials_underreported": False,
        }

    census = n_trials_census(root) if root is not None else None
    census_n = int((census or {}).get("n_trials") or 0)
    underreported = bool(census is not None and claimed_n < census_n)
    n_used = max(claimed_n, census_n) if underreported else claimed_n

    corr_mat = pairwise_corr(trial_matrix) if trial_matrix is not None else None
    et = effective_trials(n_used, corr_matrix=corr_mat)
    mean_abs_corr = float(et.get("mean_abs_corr") or 0.0)

    psr = probabilistic_sharpe_ratio(returns, sr_benchmark=sr_benchmark)
    dsr = deflated_sharpe_ratio(returns, n_trials=n_used, mean_abs_corr=mean_abs_corr)

    if trial_matrix is not None:
        pbo = probability_of_backtest_overfitting(trial_matrix, n_groups=pbo_groups)
    else:
        pbo = {
            "ok": False,
            "pbo": None,
            "error": "trial_matrix_required",
            "note": "未提供 T×K 试验收益矩阵，无法估计 PBO（不伪造 PBO 数值）。",
        }

    issues: list[str] = []
    if underreported:
        issues.append(
            f"申报 n_trials={claimed_n} 低于仓库台账普查下限 census={census_n}，DSR 已按 {n_used} 保守折减"
        )
    if not pbo.get("ok"):
        issues.append(f"PBO 未计算: {pbo.get('error')}")
    if not dsr.get("ok"):
        issues.append(f"DSR 计算失败: {dsr.get('error')}")

    if not dsr.get("ok"):
        status = "INCOMPLETE"
    elif underreported or not pbo.get("ok"):
        status = "CONDITIONAL"
    else:
        status = "PASS"

    return {
        "status": status,
        "summary": "多重检验审计（PSR / DSR / N_eff / PBO / n_trials 普查）完成",
        "n_trials_claimed": claimed_n,
        "n_trials_used": n_used,
        "n_trials_underreported": underreported,
        "census": census,
        "effective_trials": et,
        "psr": psr,
        "dsr": dsr,
        "pbo": pbo,
        "issues": issues,
    }
