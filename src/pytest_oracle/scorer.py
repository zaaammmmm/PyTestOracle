"""AST-node deduplication and [OWI_min, OWI_max] calculator."""

from __future__ import annotations

from pytest_oracle.extractor import ExtractedTestFunction
from pytest_oracle.models import Finding, FunctionReport
from pytest_oracle.rules import OracleNode

# Binary rules: (weight W_r, cap C_r)
BINARY_RULES: dict[str, tuple[float, float]] = {
    "W01": (70.0, 70.0),
    "W04": (40.0, 40.0),
}

# W06 subrules share a single family cap C_W06 = 50
W06_SUBRULE_WEIGHTS: dict[str, float] = {
    "W06a": 50.0,
    "W06b": 50.0,
    "W06c": 30.0,
}
W06_FAMILY_CAP = 50.0

# Proportional rules: (weight W_r, cap C_r)
PROPORTIONAL_RULES: dict[str, tuple[float, float]] = {
    "W02": (65.0, 65.0),
    "W03": (25.0, 30.0),
    "W05": (35.0, 35.0),
    "W07": (65.0, 65.0),
}

# Per-node deduplication priority: W07 > W02 > W06 > W05 > W03
NODE_DEDUP_PRIORITY: dict[str, int] = {
    "W07": 5,
    "W02": 4,
    "W06a": 3,
    "W06b": 3,
    "W06c": 3,
    "W05": 2,
    "W03": 1,
}


def deduplicate_findings(findings: list[Finding]) -> list[Finding]:
    """Apply PRD Section 4.4 deduplication rules deterministically."""
    if not findings:
        return []

    filtered = list(findings)

    # Rule 3: Swallowed oracles trigger W07 without triggering W01.
    has_w07 = any(f.rule_id == "W07" for f in filtered)
    if has_w07:
        filtered = [f for f in filtered if f.rule_id != "W01"]

    # Rule 1: Presence of W01 zeroes W04 on the same function.
    has_w01 = any(f.rule_id == "W01" for f in filtered)
    if has_w01:
        filtered = [f for f in filtered if f.rule_id != "W04"]

    # Rule 2: One oracle AST node (`node_key`) receives only the highest-priority penalty.
    keep_function_level: list[Finding] = []
    best_per_node: dict[str, Finding] = {}

    for finding in filtered:
        prio = NODE_DEDUP_PRIORITY.get(finding.rule_id)
        if prio is None:
            keep_function_level.append(finding)
            continue

        existing = best_per_node.get(finding.node_key)
        if existing is None:
            best_per_node[finding.node_key] = finding
            continue

        existing_rank = (
            NODE_DEDUP_PRIORITY[existing.rule_id],
            1 if existing.status == "certain" else 0,
            existing.confidence_q,
        )
        candidate_rank = (
            prio,
            1 if finding.status == "certain" else 0,
            finding.confidence_q,
        )
        if candidate_rank > existing_rank:
            best_per_node[finding.node_key] = finding

    result = keep_function_level + list(best_per_node.values())
    result.sort(key=lambda f: (f.lineno, f.col_offset, f.rule_id))
    return result


def _effective_q(finding: Finding, bound: str) -> float:
    if finding.status == "certain":
        return finding.confidence_q
    return 0.0 if bound == "min" else 1.0


def _compute_single_owi(findings: list[Finding], oracle_count: int, bound: str) -> float:
    total = 0.0

    # Binary rules (W01, W04)
    for rule_id, (weight, cap) in BINARY_RULES.items():
        qs = [_effective_q(f, bound) for f in findings if f.rule_id == rule_id]
        if qs:
            total += min(cap, weight * max(qs))

    # W06 binary subrules with shared family cap C_W06 = 50
    w06_sum = 0.0
    for sub_id, weight in W06_SUBRULE_WEIGHTS.items():
        qs = [_effective_q(f, bound) for f in findings if f.rule_id == sub_id]
        if qs:
            w06_sum += weight * max(qs)
    total += min(W06_FAMILY_CAP, w06_sum)

    # Proportional rules (W02, W03, W05, W07)
    n_oracle = max(1, oracle_count)
    for rule_id, (weight, cap) in PROPORTIONAL_RULES.items():
        q_sum = sum(_effective_q(f, bound) for f in findings if f.rule_id == rule_id)
        if q_sum > 0.0:
            total += min(cap, (weight / n_oracle) * q_sum)

    return round(min(100.0, total), 2)


def compute_owi(findings: list[Finding], oracle_count: int) -> tuple[float, float]:
    """Compute (owi_min, owi_max) in [0.0, 100.0] from deduplicated findings."""
    if not findings:
        return 0.0, 0.0
    owi_min = _compute_single_owi(findings, oracle_count, "min")
    owi_max = _compute_single_owi(findings, oracle_count, "max")
    return owi_min, owi_max


def score_function(
    fn: ExtractedTestFunction,
    oracles: list[OracleNode],
    raw_findings: list[Finding],
) -> FunctionReport:
    """Deduplicate findings, compute [OWI_min, OWI_max], and build a canonical FunctionReport."""
    deduped = deduplicate_findings(raw_findings)
    owi_min, owi_max = compute_owi(deduped, len(oracles))
    return FunctionReport(
        file=fn.file,
        func_name=fn.qualname,
        lineno=fn.lineno,
        paired_targets=[pt.target.qualname for pt in fn.paired_targets],
        findings=deduped,
        owi_min=owi_min,
        owi_max=owi_max,
        has_unknown=any(f.status == "unknown" for f in deduped),
    )
