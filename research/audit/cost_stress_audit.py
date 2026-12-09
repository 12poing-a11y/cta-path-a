# -*- coding: utf-8 -*-
"""3b.5 Cost-stress audit reading `research_cost.json` (Base / Stress / Extreme).

Reuses `research.execution.cost_model.list_cost_scenarios` & `load_cost_scenario`.
Rule (Spec 6.3 / A.2 / A.10):
- Missing Base or Stress metrics -> INCOMPLETE
- Positive edge ONLY under Base (Stress <= 0) -> CONDITIONAL (cannot promote)
- Non-positive even under Base -> FAIL
- Positive under Base AND Stress (with Extreme reported) -> PASS
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from research.execution.cost_model import list_cost_scenarios, load_cost_scenario


def _extract_edge(metrics: dict[str, Any] | None) -> float | None:
    """Return primary net performance metric (`expectancy_R` if present else `ret_pct`)."""
    if not isinstance(metrics, dict):
        return None
    for key in ("expectancy_R", "ret_pct"):
        val = metrics.get(key)
        if val is not None:
            try:
                return float(val)
            except (TypeError, ValueError):
                continue
    return None


def audit_cost_stress(
    *,
    root: Path,
    scenario_metrics: dict[str, dict[str, Any]] | None,
) -> dict[str, Any]:
    """Audit Base / Stress / Extreme cost sensitivity against `research_cost.json`."""
    root = Path(root)
    scenarios_loaded: dict[str, Any] = {}
    try:
        names = list_cost_scenarios(root=root)
        for name in names:
            scenarios_loaded[name] = load_cost_scenario(name, root=root)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "INCOMPLETE",
            "summary": f"无法读取 research_cost.json 成本情景: {exc}",
            "cost_scenarios_loaded": {},
            "edge_only_in_base": False,
        }

    sm = {str(k).lower(): v for k, v in (scenario_metrics or {}).items() if isinstance(v, dict)}
    base_edge = _extract_edge(sm.get("base"))
    stress_edge = _extract_edge(sm.get("stress"))
    extreme_edge = _extract_edge(sm.get("extreme"))

    missing_scenarios = [s for s in ("base", "stress") if _extract_edge(sm.get(s)) is None]
    if missing_scenarios:
        return {
            "status": "INCOMPLETE",
            "summary": f"缺少必填成本情景指标: {missing_scenarios}",
            "missing_scenarios": missing_scenarios,
            "cost_scenarios_loaded": scenarios_loaded,
            "edges": {"base": base_edge, "stress": stress_edge, "extreme": extreme_edge},
            "edge_only_in_base": False,
        }

    assert base_edge is not None and stress_edge is not None
    edge_only_in_base = base_edge > 0.0 and stress_edge <= 0.0

    if base_edge <= 0.0:
        status = "FAIL"
        summary = "即便在 Base 成本下净收益/期望值仍 <= 0"
    elif edge_only_in_base:
        status = "CONDITIONAL"
        summary = "结论仅在 Base 成本下成立，Stress 成本下失效（判 CONDITIONAL，不得晋级）"
    elif extreme_edge is None:
        status = "CONDITIONAL"
        summary = "Base 与 Stress 成本下均为正，但缺少 Extreme 成本情景生存检验"
    else:
        status = "PASS"
        summary = "Base 与 Stress 成本下净优势均成立，且已披露 Extreme 情景结果"

    return {
        "status": status,
        "summary": summary,
        "missing_scenarios": [] if extreme_edge is not None else ["extreme"],
        "cost_scenarios_loaded": scenarios_loaded,
        "edges": {"base": base_edge, "stress": stress_edge, "extreme": extreme_edge},
        "edge_only_in_base": edge_only_in_base,
    }
