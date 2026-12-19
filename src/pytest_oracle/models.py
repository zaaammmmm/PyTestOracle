"""Canonical data models shared by rules, scorer, criteria evaluator, and formatters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

FindingStatus = Literal["certain", "unknown"]
CriteriaKind = Literal["normal", "boundary", "negative"]
CriteriaStatus = Literal["covered", "partial", "uncovered", "unknown", "skipped"]
ReportMode = Literal["zero-config", "spec-driven"]
ExitCode = Literal[0, 1, 2]


@dataclass(frozen=True, slots=True)
class Finding:
    """Single static-analysis finding anchored to an AST node."""

    rule_id: str
    file: str
    func_name: str
    lineno: int
    end_lineno: int
    col_offset: int
    confidence_q: float
    status: FindingStatus
    reason: str
    node_key: str


@dataclass(frozen=True, slots=True)
class FunctionReport:
    """Aggregated findings and OWI interval for one test function or method."""

    file: str
    func_name: str
    lineno: int
    paired_targets: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    owi_min: float = 0.0
    owi_max: float = 0.0
    has_unknown: bool = False


@dataclass(frozen=True, slots=True)
class CriteriaResult:
    """Suite-level W08 evaluation result for one acceptance criterion."""

    id: str
    kind: CriteriaKind
    status: CriteriaStatus
    linked_tests: list[str] = field(default_factory=list)
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Report:
    """Top-level canonical report consumed by all output formatters."""

    mode: ReportMode
    base_ref: str
    threshold: float
    functions: list[FunctionReport] = field(default_factory=list)
    criteria_results: list[CriteriaResult] = field(default_factory=list)
    exit_code: ExitCode = 0
