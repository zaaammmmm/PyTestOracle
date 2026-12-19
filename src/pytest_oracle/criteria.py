"""Suite-level W08 acceptance criteria evaluator (Zero-Config vs Spec-Driven)."""

from __future__ import annotations

from pytest_oracle.config import CriteriaSpec, CriterionSpec
from pytest_oracle.extractor import ExtractedTestFunction, ProductionTarget
from pytest_oracle.models import CriteriaResult, FunctionReport
from pytest_oracle.rules import OracleNode, evaluate_rules
from pytest_oracle.scorer import score_function

NEGATIVE_ORACLE_KINDS: frozenset[str] = frozenset({"raises", "warns", "conditional_fail"})


def zero_config_criteria_results() -> list[CriteriaResult]:
    """Return canonical skipped W08 result for Mode Zero-Config."""
    return [
        CriteriaResult(
            id="W08",
            kind="normal",
            status="skipped",
            linked_tests=[],
            reason="Zero-config mode: criteria.yaml not found",
        )
    ]


def _matches_test_selector(fn: ExtractedTestFunction, selector: str) -> bool:
    sel = selector.strip().replace("\\", "/")
    if not sel:
        return False
    if "::" in sel:
        file_part, name_part = sel.split("::", 1)
        normalized = name_part.replace("::", ".")
        return fn.file == file_part and (fn.qualname == normalized or fn.func_name == normalized)
    if "." in sel:
        return fn.qualname == sel
    return fn.func_name == sel


def find_linked_tests(
    criterion: CriterionSpec,
    suite_tests: list[ExtractedTestFunction],
) -> list[ExtractedTestFunction]:
    """Match tests linked via criteria.yaml `tests[]` and/or `@pytest.mark.criteria(id)`."""
    matched: list[ExtractedTestFunction] = []
    seen: set[tuple[str, str, int]] = set()

    for fn in suite_tests:
        by_mark = criterion.id in fn.criteria_marks
        by_yaml = any(_matches_test_selector(fn, sel) for sel in criterion.tests)
        if by_mark or by_yaml:
            key = (fn.file, fn.qualname, fn.lineno)
            if key not in seen:
                seen.add(key)
                matched.append(fn)

    matched.sort(key=lambda fn: (fn.file, fn.lineno, fn.qualname))
    return matched


def tests_allowing_type_or_presence(
    spec: CriteriaSpec,
    suite_tests: list[ExtractedTestFunction],
) -> set[tuple[str, str]]:
    """Return {(file, qualname)} of tests linked to any `oracle_kind: type_or_presence` criterion."""
    allowed: set[tuple[str, str]] = set()
    for crit in spec.criteria:
        if crit.oracle_kind != "type_or_presence":
            continue
        for fn in find_linked_tests(crit, suite_tests):
            allowed.add((fn.file, fn.qualname))
    return allowed


def _classify_linked_test(
    criterion: CriterionSpec,
    oracles: list[OracleNode],
    report: FunctionReport,
) -> tuple[str, str]:
    """Classify one linked test as covered | partial | unknown | uncovered for `criterion`."""
    certain_ids = {f.rule_id for f in report.findings if f.status == "certain"}
    unknown_ids = {f.rule_id for f in report.findings if f.status == "unknown"}

    # Certain W01 (no oracle) or W07 (swallowed oracle) fails oracle-aware coverage.
    if "W01" in certain_ids:
        return "uncovered", f"{report.func_name} has no oracle (W01)"

    swallowed_keys = {f.node_key for f in report.findings if f.rule_id == "W07" and f.status == "certain"}
    if "W07" in certain_ids and len(swallowed_keys) >= max(1, len(oracles)):
        return "uncovered", f"{report.func_name} swallows all oracles (W07)"

    # Unknown W01/W07 means static analysis cannot prove oracle existence.
    if "W01" in unknown_ids or "W07" in unknown_ids:
        return "unknown", f"{report.func_name} has unknown oracle status"

    # Negative / exception criteria require a non-swallowed raises/warns/conditional_fail oracle.
    requires_exc = criterion.kind == "negative" or criterion.oracle_kind == "exception"
    if requires_exc:
        has_exc_oracle = any(
            o.kind in NEGATIVE_ORACLE_KINDS
            and f"{o.file}:{getattr(o.node, 'lineno', 0)}:{getattr(o.node, 'col_offset', 0)}" not in swallowed_keys
            for o in oracles
        )
        if not has_exc_oracle:
            return (
                "uncovered",
                f"{report.func_name} lacks pytest.raises/warns or conditional pytest.fail for {criterion.kind} criterion",
            )

    if report.owi_min == 0.0:
        return "covered", f"Covered by {report.func_name} with clean oracle"
    return "partial", f"Linked to {report.func_name} with weak oracle (OWI_min={report.owi_min:.1f})"


def evaluate_criteria(
    spec: CriteriaSpec,
    suite_tests: list[ExtractedTestFunction],
    *,
    prod_targets: list[ProductionTarget] | None = None,
) -> list[CriteriaResult]:
    """Evaluate all acceptance criteria in `spec` against the full test suite (W08)."""
    allow_shallow = tests_allowing_type_or_presence(spec, suite_tests)
    eval_cache: dict[tuple[str, str, int], tuple[list[OracleNode], FunctionReport]] = {}

    def _get_eval(fn: ExtractedTestFunction) -> tuple[list[OracleNode], FunctionReport]:
        key = (fn.file, fn.qualname, fn.lineno)
        cached = eval_cache.get(key)
        if cached is not None:
            return cached
        oracles, raw = evaluate_rules(
            fn,
            prod_targets=prod_targets,
            allow_type_or_presence=(fn.file, fn.qualname) in allow_shallow,
        )
        scored = score_function(fn, oracles, raw)
        eval_cache[key] = (oracles, scored)
        return oracles, scored

    results: list[CriteriaResult] = []
    for crit in sorted(spec.criteria, key=lambda c: c.id):
        linked = find_linked_tests(crit, suite_tests)
        linked_labels = [f"{fn.file}::{fn.qualname}" for fn in linked]

        if not linked:
            results.append(
                CriteriaResult(
                    id=crit.id,
                    kind=crit.kind,
                    status="uncovered",
                    linked_tests=[],
                    reason="No test linked via criteria.yaml tests[] or @pytest.mark.criteria",
                )
            )
            continue

        statuses: list[tuple[str, str]] = []
        for fn in linked:
            oracles, report = _get_eval(fn)
            statuses.append(_classify_linked_test(crit, oracles, report))

        # Best-case satisfaction across linked tests: covered > partial > unknown > uncovered
        chosen_status = "uncovered"
        chosen_reason = statuses[0][1]
        for rank_status in ("covered", "partial", "unknown", "uncovered"):
            for st, reason in statuses:
                if st == rank_status:
                    chosen_status = st
                    chosen_reason = reason
                    break
            else:
                continue
            break

        results.append(
            CriteriaResult(
                id=crit.id,
                kind=crit.kind,
                status=chosen_status,  # type: ignore[arg-type]
                linked_tests=linked_labels,
                reason=chosen_reason,
            )
        )

    return results


def has_w08_gate_failure(results: list[CriteriaResult]) -> bool:
    """Return True if any boundary or negative criterion is uncovered."""
    return any(r.kind in {"boundary", "negative"} and r.status == "uncovered" for r in results)
