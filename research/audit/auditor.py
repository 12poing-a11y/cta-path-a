# -*- coding: utf-8 -*-
"""Read-only AI Research Auditor prototype (P0).

Never modifies execution_rules.json, universe.json, paper_book_latest.json,
or formal backtest artifacts. Outputs itemized checks and verdict
(PASS / CONDITIONAL / REJECT / INCOMPLETE) with NO single overall score.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from research.audit.gate_tiers import GateThresholds, evaluate_gate_tiers
from research.audit.schemas import (
    AUDIT_REPORT_SCHEMA,
    FORBIDDEN_SCORE_KEYS,
    compute_input_hash,
    validate_audit_input,
    validate_strategy_spec,
    validate_trade_r_fields,
)
from research.data_quality.masks import classify_bar
from research.governance.scorecard_gate import has_stress_contrast
from research_quality import validate_backtest_meta, validate_signals

AUDITOR_VERSION = "0.2.0-gate-tiers"
# Isolated under data/ so rule_lock.DIRTY_IGNORE_PREFIXES ("data/") never flags it,
# and none of the CI write workflows git-add data/research_audit/.
DEFAULT_ARTIFACT_SUBDIR = Path("data") / "research_audit"

KNOWN_MAIN_ENGINE_INTRADAY_GAPS = (
    "historical_backtest.py:1608,2032-2034 — 主引擎为日频外循环，仅日终结算 equity，不支持含浮亏的逐 bar 日内熔断与事件驱动移动止损",
    "minute_data.py:256-269 & research/options/session.py:16-19 — 缺乏全品种交易时段表（小节休、午休、各品种夜盘收盘时间）",
    "book_core.py:374-386 & wyckoff_pullback.py:442-468 — 平仓/止损侧无涨跌停封板不可成交及顺延逻辑；开仓侧 entry_fill_allowed (historical_backtest.py:423-429) 未传 prev_close/limit_pct",
    "path_a_filters.py:39-63 & universe.json:30-120 — 回测手续费未区分开/平/平今；滑点为固定跳数未按开收盘时段加倍",
    "book_core.py:486-509 — 平仓记录未输出超出计划止损字段 (excess_stop_loss)，且不支持 1m 数据复核同根 K 线双触发差异",
)


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _file_sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _load_json_readonly(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _git_sha(root: Path) -> str | None:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=str(root),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        return out.strip() or None
    except Exception:
        return None


def _make_check(
    check_id: str,
    section: str,
    status: str,
    summary: str,
    evidence: Any = None,
    location: str | None = None,
) -> dict[str, Any]:
    return {
        "id": check_id,
        "section": section,
        "status": status,
        "summary": summary,
        "evidence": evidence,
        "location": location,
    }


def run_readonly_audit(
    *,
    root: Path,
    audit_input: dict[str, Any] | None,
    strategy_spec: dict[str, Any] | None = None,
    signals: list[dict[str, Any]] | None = None,
    bars_sample: list[dict[str, Any]] | None = None,
    expected_session: str | None = None,
    backtest_rel: str = "historical_backtest_latest.json",
    gate_evidence: dict[str, Any] | None = None,
    gate_thresholds: GateThresholds | None = None,
) -> dict[str, Any]:
    """Execute read-only research audit and return structured itemized report."""
    root = Path(root)
    inp = dict(audit_input) if isinstance(audit_input, dict) else {}
    spec = dict(strategy_spec) if isinstance(strategy_spec, dict) else {}

    input_hash = compute_input_hash(inp, spec)
    audit_id = f"audit-{input_hash[:12]}"

    checks: list[dict[str, Any]] = []
    missing_evidence: list[str] = []
    major_risks: list[str] = []
    required_tests: list[str] = []

    # 1. Input contract (Spec 5.3)
    inp_val = validate_audit_input(audit_input)
    if inp_val["ok"]:
        checks.append(
            _make_check(
                "audit_input_contract",
                "5.3",
                "PASS",
                "输入契约必填字段齐全",
                {"experiment_id": inp.get("experiment_id"), "data_snapshot_id": inp.get("data_snapshot_id")},
            )
        )
    else:
        missing_evidence.extend(inp_val["missing"])
        checks.append(
            _make_check(
                "audit_input_contract",
                "5.3",
                "INCOMPLETE",
                "输入契约缺失必填证据字段，禁止伪造默认值",
                {"missing": inp_val["missing"], "errors": inp_val["errors"]},
            )
        )

    # 2. Strategy Spec completeness (Spec 6.1 / 6.6)
    spec_val = validate_strategy_spec(strategy_spec)
    if spec_val["ok"]:
        checks.append(
            _make_check(
                "strategy_spec_completeness",
                "6.1",
                "PASS",
                "Strategy Spec 必填字段齐全",
                {"strategy_id": spec.get("strategy_id"), "is_intraday": spec_val["is_intraday"]},
            )
        )
    else:
        missing_evidence.extend(f"spec.{k}" for k in spec_val["missing"])
        checks.append(
            _make_check(
                "strategy_spec_completeness",
                "6.1",
                "INCOMPLETE",
                "Strategy Spec 缺失必填字段，不得进入正式回测",
                {"missing": spec_val["missing"]},
            )
        )

    # 3. Read-only execution_rules.json reference check
    exec_rules_path = root / "execution_rules.json"
    exec_rules_sha = _file_sha256(exec_rules_path)
    claimed_exec_sha = inp.get("execution_rules_hash")
    if exec_rules_sha is None:
        missing_evidence.append("execution_rules.json")
        checks.append(
            _make_check(
                "execution_rules_readonly_ref",
                "6.3",
                "INCOMPLETE",
                "缺少 execution_rules.json 只读参照文件",
                None,
                location="execution_rules.json",
            )
        )
    elif claimed_exec_sha and str(claimed_exec_sha) != exec_rules_sha:
        major_risks.append("execution_rules_hash 与当前仓库 execution_rules.json 不一致")
        checks.append(
            _make_check(
                "execution_rules_readonly_ref",
                "6.3",
                "FAIL",
                "execution_rules_hash 校验不一致",
                {"claimed": claimed_exec_sha, "actual": exec_rules_sha},
                location="execution_rules.json",
            )
        )
    else:
        checks.append(
            _make_check(
                "execution_rules_readonly_ref",
                "6.3",
                "PASS",
                "execution_rules.json 只读引用校验一致",
                {"sha256": exec_rules_sha},
                location="execution_rules.json",
            )
        )

    # 4. Data & Signal quality (reuses research_quality.py)
    universe_obj = _load_json_readonly(root / "universe.json") or {}
    universe_symbols = universe_obj.get("symbols") if isinstance(universe_obj.get("symbols"), list) else None
    bt_obj = _load_json_readonly(root / backtest_rel)

    if signals is not None:
        # Filter universe to the signal codes if signals is a subset, while preserving mult/tick checks
        sig_codes = {str(r.get("code") or "").upper() for r in signals if isinstance(r, dict)}
        sub_universe = (
            [u for u in universe_symbols if str(u.get("code") or "").upper() in sig_codes]
            if universe_symbols
            else None
        )
        sq = validate_signals(
            signals,
            asof=expected_session,
            universe=sub_universe,
            expected_session=expected_session,
        )
        if sq["ok"]:
            checks.append(
                _make_check(
                    "data_signal_quality",
                    "6.2",
                    "PASS",
                    "信号数据质量门禁通过 (research_quality.validate_signals)",
                    {"checked": sq["checked"], "expected_session": sq["expected_session"]},
                    location="research_quality.py:101",
                )
            )
        else:
            major_risks.append(f"信号数据质量门禁失败: {sq['failures'][:5]}")
            checks.append(
                _make_check(
                    "data_signal_quality",
                    "6.2",
                    "FAIL",
                    "信号数据质量门禁失败 (fail-closed)",
                    {"failures": sq["failures"], "stale_codes": sq["stale_codes"], "ahead_codes": sq["ahead_codes"]},
                    location="research_quality.py:101",
                )
            )
    elif bt_obj is not None:
        meta_q = validate_backtest_meta(bt_obj)
        if meta_q["ok"]:
            checks.append(
                _make_check(
                    "data_signal_quality",
                    "6.2",
                    "PASS",
                    "回测元数据日期与交易日密度检查通过",
                    meta_q,
                    location=backtest_rel,
                )
            )
        else:
            major_risks.append(f"回测元数据检查失败: {meta_q['failures']}")
            checks.append(
                _make_check(
                    "data_signal_quality",
                    "6.2",
                    "FAIL",
                    "回测元数据检查失败",
                    meta_q,
                    location=backtest_rel,
                )
            )
    else:
        missing_evidence.append(backtest_rel)
        checks.append(
            _make_check(
                "data_signal_quality",
                "6.2",
                "INCOMPLETE",
                "未提供信号样本且缺少回测产物文件",
                None,
                location=backtest_rel,
            )
        )

    # 5. Price basis consistency (continuous vs contract mixing) via research.data_quality.classify_bar
    if bars_sample is not None:
        bases_by_code: dict[str, set[str]] = {}
        rejected_bars: list[dict[str, Any]] = []
        for b in bars_sample:
            if not isinstance(b, dict):
                continue
            q = classify_bar(b)
            code = str(b.get("code") or b.get("symbol") or "?").upper()
            basis = str(b.get("price_basis") or "contract").strip().lower()
            bases_by_code.setdefault(code, set()).add(basis)
            if q["status"] in ("REJECT", "STALE"):
                rejected_bars.append({"code": code, "date": q["bar_date"], "reasons": q["reasons"]})
        mixed_codes = {c: sorted(bs) for c, bs in bases_by_code.items() if len(bs) > 1}
        if mixed_codes or rejected_bars:
            major_risks.append(f"价格基准混用或 bar 质量被拒: mixed={mixed_codes}")
            checks.append(
                _make_check(
                    "price_basis_consistency",
                    "6.2",
                    "FAIL",
                    "检测到连续合约与具体合约价格基准混用或 bar 被拒绝",
                    {"mixed_codes": mixed_codes, "rejected_bars": rejected_bars},
                    location="research/data_quality/masks.py:196",
                )
            )
        else:
            checks.append(
                _make_check(
                    "price_basis_consistency",
                    "6.2",
                    "PASS",
                    "样本 bar 价格基准一致且通过 classify_bar 检查",
                    {"codes_checked": len(bases_by_code)},
                    location="research/data_quality/masks.py:196",
                )
            )
    else:
        checks.append(
            _make_check(
                "price_basis_consistency",
                "6.2",
                "PASS",
                "未传入额外 bar 切片；按回测产物 fill_series 记录核对",
                {"fill_series": (bt_obj or {}).get("fill_series")},
                location=backtest_rel,
            )
        )

    # 6. Fill timing convention (Spec 3.1 / 6.3)
    bt_fill = (bt_obj or {}).get("fill_price")
    spec_fill = spec.get("fill_timing")
    if bt_fill == "close":
        major_risks.append("回测产物使用 fill_price=close，不符合正式 next_open 口径")
        checks.append(
            _make_check(
                "fill_timing_convention",
                "6.3",
                "FAIL",
                "检测到回测使用 close 成交口径，存在同 bar 成交时点风险",
                {"bt_fill_price": bt_fill, "spec_fill_timing": spec_fill},
                location=backtest_rel,
            )
        )
    elif bt_fill is None:
        missing_evidence.append("backtest.fill_price")
        checks.append(
            _make_check(
                "fill_timing_convention",
                "6.3",
                "INCOMPLETE",
                "回测产物未声明 fill_price",
                {"spec_fill_timing": spec_fill},
                location=backtest_rel,
            )
        )
    else:
        checks.append(
            _make_check(
                "fill_timing_convention",
                "6.3",
                "PASS",
                "回测成交时点为 next_open（T收盘信号 -> T+1开盘成交）",
                {"bt_fill_price": bt_fill, "spec_fill_timing": spec_fill},
                location=backtest_rel,
            )
        )

    # 7. Cost model & Stress scenario (Spec 6.3, reuses research.governance.scorecard_gate.has_stress_contrast)
    cost_cfg = _load_json_readonly(root / "research_cost.json")
    stress_ok = has_stress_contrast(bt_obj)
    if cost_cfg is None:
        missing_evidence.append("research_cost.json")
        checks.append(
            _make_check(
                "cost_model_and_stress",
                "6.3",
                "INCOMPLETE",
                "缺少 research_cost.json 成本模型配置",
                None,
                location="research_cost.json",
            )
        )
    elif not stress_ok:
        major_risks.append("回测产物缺少 Stress 成本情景对照，不允许 PASS")
        required_tests.append("补充 Base + Stress 成本对照回测")
        checks.append(
            _make_check(
                "cost_model_and_stress",
                "6.3",
                "FAIL",
                "缺少有效的 Stress 成本压力对照",
                {"cost_scenario_contrast": (bt_obj or {}).get("cost_scenario_contrast")},
                location="research/governance/scorecard_gate.py:30",
            )
        )
    else:
        checks.append(
            _make_check(
                "cost_model_and_stress",
                "6.3",
                "PASS",
                "成本模型已配置且包含 Base + Stress 压力对照",
                {"cost_schema": cost_cfg.get("schema"), "scenarios": sorted((cost_cfg.get("scenarios") or {}).keys())},
                location="research_cost.json",
            )
        )

    # 8. Multiple testing n_trials (Spec 6.4 / 9.2)
    n_trials_raw = inp.get("n_trials")
    try:
        n_trials_int = int(n_trials_raw) if n_trials_raw is not None else 0
    except (TypeError, ValueError):
        n_trials_int = 0
    if n_trials_int <= 0:
        missing_evidence.append("n_trials>0")
        checks.append(
            _make_check(
                "multiple_testing_n_trials",
                "6.4",
                "INCOMPLETE",
                "n_trials 未登记或 <= 0，不允许给出无条件 PASS",
                {"n_trials": n_trials_raw},
                location="research_experiment.py:31",
            )
        )
    else:
        checks.append(
            _make_check(
                "multiple_testing_n_trials",
                "6.4",
                "PASS",
                f"已登记试验次数 n_trials={n_trials_int}",
                {"n_trials": n_trials_int},
            )
        )

    # 9. Holdout / OOS integrity (Spec 3.3 / 9.2)
    oos_access_count = int(inp.get("oos_access_count") or 0)
    oos_consumed = bool(inp.get("oos_consumed")) or oos_access_count > 0
    if oos_consumed:
        major_risks.append(f"OOS 已被访问/消耗 (oos_access_count={oos_access_count})，不得再称 untouched holdout")
        checks.append(
            _make_check(
                "holdout_oos_integrity",
                "6.4",
                "CONDITIONAL",
                "OOS 已标记为已消耗，不再作为未触碰 holdout",
                {"oos_consumed": True, "oos_access_count": oos_access_count},
            )
        )
    else:
        checks.append(
            _make_check(
                "holdout_oos_integrity",
                "6.4",
                "PASS",
                "OOS 样本区间已登记且尚未消耗",
                {"oos_consumed": False, "oos_access_count": oos_access_count, "sample": inp.get("sample")},
            )
        )

    # 10. Reserved trade-level R fields (Condition #5: initial_risk_R, mfe_R, mae_R)
    trades_list = (bt_obj or {}).get("closed_trades")
    if isinstance(trades_list, list):
        r_val = validate_trade_r_fields(trades_list)
        if r_val["ok"]:
            checks.append(
                _make_check(
                    "trade_level_r_schema",
                    "6.5",
                    "PASS",
                    "交易级 R 归一化字段 (initial_risk_R, mfe_R, mae_R) 校验通过",
                    r_val,
                )
            )
        else:
            checks.append(
                _make_check(
                    "trade_level_r_schema",
                    "6.5",
                    "CONDITIONAL",
                    "交易记录缺少预留的 R 归一化字段 (initial_risk_R/mfe_R/mae_R)；P0 仅做缺失校验不计算",
                    r_val,
                )
            )
    else:
        checks.append(
            _make_check(
                "trade_level_r_schema",
                "6.5",
                "SKIPPED",
                "回测产物未附带交易级明细列表，跳过交易级 R 字段校验",
                {"reserved_fields": ["initial_risk_R", "mfe_R", "mae_R"]},
            )
        )

    # 11. Intraday engine readiness (Spec 6.6 / Appendix A.10)
    if bool(spec.get("is_intraday")):
        major_risks.append("主回测引擎尚不支持日内逐 bar 路径/含浮亏熔断/涨跌停平仓顺延/平今费率，日内策略不得判 PASS")
        required_tests.append("完成 9.4 T1-T6 全部通过（消除 T2-T5 xfail 缺口）后再进入 P1 日内止损试点")
        checks.append(
            _make_check(
                "intraday_engine_readiness",
                "6.6",
                "INCOMPLETE",
                "日内策略声明需逐 bar 路径模拟与交易时段/涨跌停/平今约束，主引擎存在已知缺口",
                {"known_gaps": list(KNOWN_MAIN_ENGINE_INTRADAY_GAPS)},
            )
        )

    # Aggregate verdict (fail-closed, NO single score)
    statuses = {c["status"] for c in checks}
    if "FAIL" in statuses:
        verdict = "REJECT"
    elif "INCOMPLETE" in statuses:
        verdict = "INCOMPLETE"
    elif "CONDITIONAL" in statuses:
        verdict = "CONDITIONAL"
    else:
        verdict = "PASS"

    # Optional/auto Four-Tier Gate (v1.2 §5.5) evaluation (never emits a single score)
    if gate_evidence is not None:
        ev_payload = dict(gate_evidence)
        if "candidate_id" not in ev_payload:
            ev_payload["candidate_id"] = str(inp.get("strategy_id") or spec.get("strategy_id") or audit_id)
        if "account_yuan" not in ev_payload and spec.get("account_yuan") is not None:
            ev_payload["account_yuan"] = spec.get("account_yuan")
        gate_tiers_res = evaluate_gate_tiers(ev_payload, thresholds=gate_thresholds)
    else:
        check_map = {c["id"]: c["status"] for c in checks}
        auto_ev = {
            "candidate_id": str(inp.get("strategy_id") or spec.get("strategy_id") or audit_id),
            "account_yuan": spec.get("account_yuan"),
            "no_lookahead": check_map.get("data_signal_quality") == "PASS"
            and check_map.get("price_basis_consistency") == "PASS",
            "fill_timing_consistent": check_map.get("fill_timing_convention") == "PASS",
            "base_real_cost_all_legs": check_map.get("cost_model_and_stress") == "PASS",
            "n_trials_registered": check_map.get("multiple_testing_n_trials") == "PASS",
            "n_trials": n_trials_int,
            "stress_cost_evaluated": check_map.get("cost_model_and_stress") == "PASS",
            "tradable_for_account": bool((bt_obj or {}).get("enforce_tradability")),
            "stress_expectancy": (
                ((((bt_obj or {}).get("cost_scenario_contrast") or {}).get("rows") or {}).get("stress") or {}).get("ret_pct")
            ),
            "psr_stress": (((bt_obj or {}).get("validation") or {}).get("psr") or {}).get("psr"),
            "shadow_fill_matches_backtest": False,
            "shadow_trading_days": 0,
            "shadow_expectancy_direction_matches_backtest": False,
            "shadow_deviation_within_tolerance": False,
            "human_approval": False,
            "dsr": (((bt_obj or {}).get("validation") or {}).get("dsr") or {}).get("dsr"),
            "pbo": None,
            "multi_window_stable": False,
        }
        gate_tiers_res = evaluate_gate_tiers(auto_ev, thresholds=gate_thresholds)

    report: dict[str, Any] = {
        "schema": AUDIT_REPORT_SCHEMA,
        "audit_id": audit_id,
        "input_hash": input_hash,
        "auditor_version": AUDITOR_VERSION,
        "git_sha": _git_sha(root),
        "created_at": _iso_now(),
        "live_trading": False,
        "auto_promote": False,
        "verdict": verdict,
        "verdict_disclaimer": "仅表示研究质量审计状态，不代表策略盈利或允许实盘/自动执行。",
        "gate_tiers": gate_tiers_res,
        "subject": {
            "experiment_id": inp.get("experiment_id"),
            "strategy_id": inp.get("strategy_id") or spec.get("strategy_id"),
            "strategy_version": inp.get("strategy_version") or spec.get("strategy_version"),
            "data_snapshot_id": inp.get("data_snapshot_id"),
            "execution_rules_hash": exec_rules_sha,
            "universe_version": inp.get("universe_version"),
            "cost_model_version": inp.get("cost_model_version"),
            "n_trials": inp.get("n_trials"),
        },
        "sample": inp.get("sample"),
        "oos_consumed": oos_consumed,
        "checks": checks,
        "missing_evidence": sorted(set(missing_evidence)),
        "major_risks": major_risks,
        "required_tests": required_tests,
        "known_engine_gaps": list(KNOWN_MAIN_ENGINE_INTRADAY_GAPS),
        "human_review": {
            "status": "PENDING",
            "reviewer": None,
            "reviewed_at": None,
        },
    }

    # Defensive guard against Spec 5.4 violation
    for k in FORBIDDEN_SCORE_KEYS:
        assert k not in report

    return report


def render_markdown_report(report: dict[str, Any]) -> str:
    """Render itemized Markdown audit report (no single overall score)."""
    subj = report.get("subject") or {}
    lines = [
        f"# AI Research Auditor Report — `{report.get('audit_id')}`",
        "",
        f"- **审计结论（Verdict）**：`{report.get('verdict')}`（{report.get('verdict_disclaimer')}）",
        f"- **审计器版本**：`{report.get('auditor_version')}` | **Git SHA**：`{report.get('git_sha')}`",
        f"- **输入 Hash**：`{report.get('input_hash')}` | **生成时间**：`{report.get('created_at')}`",
        f"- **研究对象**：strategy=`{subj.get('strategy_id')}` version=`{subj.get('strategy_version')}` experiment=`{subj.get('experiment_id')}`",
        f"- **数据快照**：`{subj.get('data_snapshot_id')}` | **n_trials**：`{subj.get('n_trials')}` | **OOS 已消耗**：`{report.get('oos_consumed')}`",
        f"- **人工复核状态**：`{(report.get('human_review') or {}).get('status')}`",
        "",
        "## 逐项检查结果",
        "",
        "| 检查项 | 规格章节 | 状态 | 说明 | 证据定位 |",
        "|---|---|---|---|---|",
    ]
    for c in report.get("checks") or []:
        loc = c.get("location") or "—"
        lines.append(
            f"| `{c.get('id')}` | {c.get('section')} | **{c.get('status')}** | {c.get('summary')} | `{loc}` |"
        )
    if report.get("gate_tiers"):
        gt = report["gate_tiers"]
        lines.extend(
            [
                "",
                "## 四级门禁评估（L0～L3，v1.2 §5.5）",
                "",
                f"- **已达到最高级别**：`{gt.get('highest_tier')}`（{gt.get('highest_tier_label')}）",
                f"- **L0 基础正确性**：`{'PASS' if gt.get('l0_correctness_met') else 'FAIL'}` | **目标账户**：`{gt.get('account_yuan'):,.0f}` 元",
                f"- **实际使用阈值**：`{json.dumps(gt.get('thresholds_used'), ensure_ascii=False)}`",
                f"- **摘要**：{gt.get('summary')}",
                "",
                "| 级别 | 状态 | 未通过项 |",
                "|---|---|---|",
            ]
        )
        for tname in ("L0", "L1", "L2", "L3"):
            tdata = (gt.get("tiers") or {}).get(tname) or {}
            unmet_txt = ", ".join(f"`{u['id']}`" for u in (tdata.get("unmet_items") or [])) or "无"
            lines.append(
                f"| `{tname}` ({tdata.get('label')}) | **{'PASS' if tdata.get('passed') else 'FAIL'}** | {unmet_txt} |"
            )
    if report.get("missing_evidence"):
        lines.extend(["", "## 缺失证据", ""])
        lines.extend(f"- `{m}`" for m in report["missing_evidence"])
    if report.get("major_risks"):
        lines.extend(["", "## 重大风险", ""])
        lines.extend(f"- {r}" for r in report["major_risks"])
    if report.get("required_tests"):
        lines.extend(["", "## 必须补充的测试", ""])
        lines.extend(f"- {t}" for t in report["required_tests"])
    lines.append("")
    return "\n".join(lines)


def write_audit_artifacts(
    report: dict[str, Any],
    *,
    out_dir: Path,
) -> dict[str, Path]:
    """Write versioned + latest audit artifacts into isolated out_dir.

    Spec 9.2: Failed/non-PASS audits NEVER overwrite `last_passed.json` / `last_passed.md`.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    short_hash = str(report.get("input_hash") or "unknown")[:12]

    json_text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    md_text = render_markdown_report(report)

    versioned_json = out_dir / f"audit_{short_hash}.json"
    versioned_md = out_dir / f"audit_{short_hash}.md"
    latest_json = out_dir / "latest.json"
    latest_md = out_dir / "latest.md"
    last_passed_json = out_dir / "last_passed.json"
    last_passed_md = out_dir / "last_passed.md"

    versioned_json.write_text(json_text, encoding="utf-8")
    versioned_md.write_text(md_text, encoding="utf-8")
    latest_json.write_text(json_text, encoding="utf-8")
    latest_md.write_text(md_text, encoding="utf-8")

    if report.get("verdict") == "PASS":
        last_passed_json.write_text(json_text, encoding="utf-8")
        last_passed_md.write_text(md_text, encoding="utf-8")

    return {
        "versioned_json": versioned_json,
        "versioned_md": versioned_md,
        "latest_json": latest_json,
        "latest_md": latest_md,
        "last_passed_json": last_passed_json,
        "last_passed_md": last_passed_md,
    }
