"""Deterministic multi-format reporters: Rich CLI (lazy-import), OASIS SARIF v2.1.0, Markdown, JSON."""

from __future__ import annotations

import json
from dataclasses import asdict
from io import StringIO
from typing import Any

from pytest_oracle import __version__
from pytest_oracle.models import Report

SARIF_SCHEMA_URL = "https://json.schemastore.org/sarif-2.1.0.json"

RULE_METADATA: dict[str, dict[str, str]] = {
    "W01": {
        "name": "NoOracle",
        "short": "Test function has no assertion or oracle construct",
        "hint": "Add a specific `assert` or `with pytest.raises(...)` verifying expected behavior.",
    },
    "W02": {
        "name": "ConstantOrTupleAssert",
        "short": "Assertion evaluates a truthy constant, non-empty tuple, or identical literals",
        "hint": "Remove outer parentheses around `assert (cond, msg)` and assert a real computed value.",
    },
    "W03": {
        "name": "ShallowCheck",
        "short": "Oracle only verifies presence, type, length, or broad Exception",
        "hint": "Assert exact expected output value or specific exception type with `match=`.",
    },
    "W04": {
        "name": "UnverifiedTarget",
        "short": "Changed production target is called without verifying its result",
        "hint": "Capture the target return value or state change and assert it explicitly.",
    },
    "W05": {
        "name": "TautologyIndicator",
        "short": "Assertion compares two syntactically identical expressions",
        "hint": "Compare the actual output against an independent expected value.",
    },
    "W06a": {
        "name": "UncalledMockAssert",
        "short": "Mock assertion attribute accessed without calling `()`",
        "hint": "Add parentheses `()` to invoke the mock assertion method.",
    },
    "W06b": {
        "name": "OverMockingTarget",
        "short": "Mock patch replaces the changed production target itself",
        "hint": "Mock external dependencies only; call the real production target under test.",
    },
    "W06c": {
        "name": "MockOnlyOnNonVoidTarget",
        "short": "Test asserts only mock interactions while ignoring a non-void target return value",
        "hint": "Assert the non-void return value of the target in addition to mock checks.",
    },
    "W07": {
        "name": "SwallowedOracle",
        "short": "Oracle inside try/suppress block is silently swallowed",
        "hint": "Move `assert` outside broad `try/except` or re-raise `AssertionError`.",
    },
    "W08": {
        "name": "UncoveredCriteria",
        "short": "Acceptance criterion lacks a linked test with adequate AST oracle",
        "hint": "Link a pytest test with a strong oracle via `criteria.yaml` or `@pytest.mark.criteria`.",
    },
}


def render_json(report: Report) -> str:
    """Render canonical Report as deterministic JSON (no runtime timestamps)."""
    return json.dumps(asdict(report), indent=2, sort_keys=True) + "\n"


def render_sarif(report: Report, *, criteria_uri: str = "criteria.yaml") -> str:
    """Render canonical Report as deterministic OASIS SARIF v2.1.0 JSON."""
    results: list[dict[str, Any]] = []
    used_rules: set[str] = set()

    for fn in report.functions:
        for finding in fn.findings:
            used_rules.add(finding.rule_id)
            if finding.status == "unknown":
                level = "note"
            elif fn.owi_min >= report.threshold:
                level = "error"
            else:
                level = "warning"

            results.append(
                {
                    "ruleId": finding.rule_id,
                    "level": level,
                    "message": {
                        "text": (
                            f"[{fn.func_name}] {finding.reason} "
                            f"(OWI=[{fn.owi_min:.1f}, {fn.owi_max:.1f}])"
                        )
                    },
                    "locations": [
                        {
                            "physicalLocation": {
                                "artifactLocation": {"uri": finding.file},
                                "region": {
                                    "startLine": max(1, finding.lineno),
                                    "endLine": max(1, finding.end_lineno),
                                    "startColumn": max(1, finding.col_offset + 1),
                                },
                            }
                        }
                    ],
                    "properties": {
                        "confidence_q": finding.confidence_q,
                        "func_name": fn.func_name,
                        "owi_max": fn.owi_max,
                        "owi_min": fn.owi_min,
                        "status": finding.status,
                    },
                }
            )

    for crit in report.criteria_results:
        if crit.status == "uncovered" and crit.kind in {"boundary", "negative"}:
            used_rules.add("W08")
            results.append(
                {
                    "ruleId": "W08",
                    "level": "error",
                    "message": {"text": f"[{crit.id} ({crit.kind})] {crit.reason}"},
                    "locations": [
                        {
                            "physicalLocation": {
                                "artifactLocation": {"uri": criteria_uri},
                                "region": {"startLine": 1, "startColumn": 1},
                            }
                        }
                    ],
                    "properties": {
                        "criterion_id": crit.id,
                        "kind": crit.kind,
                        "status": crit.status,
                    },
                }
            )

    rules_list: list[dict[str, Any]] = []
    for rule_id in sorted(used_rules):
        meta = RULE_METADATA.get(
            rule_id,
            {"name": rule_id, "short": rule_id, "hint": "Strengthen the test oracle."},
        )
        rules_list.append(
            {
                "id": rule_id,
                "name": meta["name"],
                "shortDescription": {"text": meta["short"]},
                "help": {"text": meta["hint"]},
            }
        )

    sarif_doc: dict[str, Any] = {
        "$schema": SARIF_SCHEMA_URL,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "PyTestOracle",
                        "version": __version__,
                        "informationUri": "https://github.com/zaaammmmm/PyTestOracle",
                        "rules": rules_list,
                    }
                },
                "results": results,
            }
        ],
    }
    return json.dumps(sarif_doc, indent=2, sort_keys=True) + "\n"


def _md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _collect_hints(findings: list[Any]) -> str:
    seen: list[str] = []
    for finding in findings:
        hint = RULE_METADATA.get(finding.rule_id, {}).get("hint")
        if hint and hint not in seen:
            seen.append(hint)
    return "; ".join(seen) if seen else "-"


def render_markdown(report: Report) -> str:
    """Render canonical Report as deterministic GitHub-Flavored Markdown."""
    status_label = "PASS" if report.exit_code == 0 else "FAIL"
    lines: list[str] = [
        f"# PyTestOracle Report ({status_label})",
        "",
        f"- **Mode:** `{report.mode}`",
        f"- **Base Ref:** `{report.base_ref}`",
        f"- **Threshold:** `{report.threshold:g}`",
        f"- **Exit Code:** `{report.exit_code}`",
        "",
        "## Functions",
        "",
    ]

    if not report.functions:
        lines.append("_No changed test functions analyzed._")
    else:
        lines.append("| Location | Function | OWI [min, max] | Findings | Hint |")
        lines.append("| --- | --- | --- | --- | --- |")
        for fn in report.functions:
            loc = f"`{fn.file}:{fn.lineno}`"
            owi = f"`[{fn.owi_min:.1f}, {fn.owi_max:.1f}]`"
            if not fn.findings:
                lines.append(f"| {loc} | `{fn.func_name}` | {owi} | clean | - |")
            else:
                rules = ", ".join(f"`{f.rule_id}` ({f.status})" for f in fn.findings)
                hints = _md_cell(_collect_hints(fn.findings))
                lines.append(f"| {loc} | `{_md_cell(fn.func_name)}` | {owi} | {rules} | {hints} |")

    if report.criteria_results:
        lines.extend(
            [
                "",
                "## Criteria (W08)",
                "",
                "| ID | Kind | Status | Linked Tests | Reason |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for crit in report.criteria_results:
            linked = ", ".join(f"`{_md_cell(t)}`" for t in crit.linked_tests) if crit.linked_tests else "-"
            lines.append(
                f"| `{_md_cell(crit.id)}` | `{crit.kind}` | `{crit.status}` | {linked} | {_md_cell(crit.reason)} |"
            )

    return "\n".join(lines) + "\n"


def render_rich(report: Report, *, use_color: bool = False) -> str:
    """Render Report using lazy-imported Rich tables (falls back to plain text if unavailable)."""
    try:
        from rich.console import Console
        from rich.table import Table
    except ImportError:
        return render_markdown(report)

    buf = StringIO()
    console = Console(
        file=buf,
        width=120,
        force_terminal=use_color,
        color_system="standard" if use_color else None,
    )

    status = "[bold green]PASS[/bold green]" if report.exit_code == 0 else "[bold red]FAIL[/bold red]"
    console.print(
        f"[bold]pytest-oracle[/bold] | status={status} | mode={report.mode} "
        f"| base={report.base_ref} | threshold={report.threshold:g}"
    )

    table = Table(title=f"Analyzed Test Functions ({len(report.functions)})")
    table.add_column("Location", no_wrap=True)
    table.add_column("Function")
    table.add_column("OWI [min, max]", justify="right", no_wrap=True)
    table.add_column("Findings")
    table.add_column("Suggestion")

    for fn in report.functions:
        loc = f"{fn.file}:{fn.lineno}"
        owi_text = f"[{fn.owi_min:.1f}, {fn.owi_max:.1f}]"
        if fn.owi_min >= report.threshold:
            owi = f"[bold red]{owi_text}[/bold red]"
        elif fn.owi_max > 0.0 or fn.has_unknown:
            owi = f"[yellow]{owi_text}[/yellow]"
        else:
            owi = f"[green]{owi_text}[/green]"

        if not fn.findings:
            table.add_row(loc, fn.func_name, owi, "[green]clean[/green]", "-")
        else:
            rules = ", ".join(f"{f.rule_id}({f.status})@{f.lineno}" for f in fn.findings)
            hint = _collect_hints(fn.findings)
            table.add_row(loc, fn.func_name, owi, rules, hint)

    console.print(table)

    if report.criteria_results:
        ctable = Table(title=f"Criteria W08 ({len(report.criteria_results)})")
        ctable.add_column("ID", no_wrap=True)
        ctable.add_column("Kind", no_wrap=True)
        ctable.add_column("Status", no_wrap=True)
        ctable.add_column("Reason")
        for crit in report.criteria_results:
            color = {"covered": "green", "uncovered": "red", "partial": "yellow", "unknown": "yellow"}.get(
                crit.status, "dim"
            )
            ctable.add_row(crit.id, crit.kind, f"[{color}]{crit.status}[/{color}]", crit.reason)
        console.print(ctable)

    return buf.getvalue()


def format_report(
    report: Report,
    fmt: str,
    *,
    criteria_uri: str = "criteria.yaml",
    use_color: bool = False,
) -> str:
    """Dispatch canonical Report to the requested output formatter."""
    if fmt == "json":
        return render_json(report)
    if fmt == "sarif":
        return render_sarif(report, criteria_uri=criteria_uri)
    if fmt == "md":
        return render_markdown(report)
    return render_rich(report, use_color=use_color)
