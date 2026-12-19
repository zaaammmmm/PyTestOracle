"""Zero-Argument Smart CLI entry point for pytest-oracle."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from pytest_oracle.config import ConfigError, OracleConfig, load_config, load_criteria
from pytest_oracle.extractor import (
    ParseError,
    extract_production_targets,
    extract_test_functions,
)
from pytest_oracle.git_diff import (
    SKIP_DIRS,
    GitError,
    collect_changed_lines,
    filter_test_files,
    find_git_root,
    list_all_test_files,
)
from pytest_oracle.models import FunctionReport, Report, ReportMode
from pytest_oracle.rules import evaluate_rules_w01_w05


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pytest-oracle",
        description="Static analyzer for test oracle weakness in Python pytest unit tests.",
    )
    parser.add_argument("--base", default=None, help="Git base reference for diff comparison.")
    parser.add_argument("--paths", nargs="+", default=None, help="Explicit Python test file paths to analyze.")
    parser.add_argument(
        "--cached",
        action="store_true",
        help="Inspect staged Git changes only (for pre-commit hooks).",
    )
    parser.add_argument("--criteria", default=None, help="Path to criteria.yaml (enables spec-driven mode).")
    parser.add_argument(
        "--format",
        choices=("rich", "json", "sarif", "md"),
        default=None,
        help="Output format (default from pyproject.toml or 'rich').",
    )
    parser.add_argument("--output", default=None, help="Write report to file instead of stdout.")
    parser.add_argument("--threshold", type=float, default=None, help="OWI_min fail threshold (0-100).")
    parser.add_argument(
        "--all",
        action="store_true",
        help="Scan all matching test files without git diff filtering.",
    )
    return parser


def _resolve_repo_root(cwd: Path, *, allow_non_git: bool) -> Path:
    try:
        return find_git_root(cwd)
    except GitError:
        if allow_non_git:
            return cwd.resolve()
        raise


def _to_report_path(path: Path, repo_root: Path) -> str:
    try:
        return path.relative_to(repo_root).as_posix()
    except ValueError:
        return path.as_posix()


def _normalize_explicit_paths(repo_root: Path, cwd: Path, raw_paths: list[str]) -> list[str]:
    result: list[str] = []
    for raw in raw_paths:
        p = Path(raw)
        resolved = p.resolve() if p.is_absolute() else (cwd / p).resolve()
        if not resolved.exists():
            raise ConfigError(f"Path not found: {raw}")
        if resolved.is_dir():
            for child in resolved.rglob("*.py"):
                if any(part in SKIP_DIRS for part in child.parts):
                    continue
                if child.is_file():
                    result.append(_to_report_path(child, repo_root))
        else:
            result.append(_to_report_path(resolved, repo_root))
    return sorted(set(result))


def _render_output(
    report: Report,
    target_files: list[str],
    fmt: str,
) -> str:
    if fmt == "json":
        payload = asdict(report)
        payload["target_files"] = target_files
        return json.dumps(payload, indent=2, sort_keys=True) + "\n"

    lines = [
        f"pytest-oracle | mode={report.mode} | base={report.base_ref} | threshold={report.threshold:g}",
        f"Changed test files ({len(target_files)}), functions ({len(report.functions)}):",
    ]
    for fn in report.functions:
        targets = ", ".join(fn.paired_targets) if fn.paired_targets else "-"
        rules = ", ".join(f"{f.rule_id}({f.status})" for f in fn.findings) if fn.findings else "clean"
        lines.append(f"  - {fn.file}:{fn.lineno} {fn.func_name} [targets: {targets}] -> {rules}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None, *, cwd: Path | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    work_dir = (cwd or Path.cwd()).resolve()

    try:
        allow_non_git = bool(args.all or args.paths)
        repo_root = _resolve_repo_root(work_dir, allow_non_git=allow_non_git)
        cfg: OracleConfig = load_config(repo_root)

        threshold = cfg.threshold if args.threshold is None else args.threshold
        if not (0.0 <= threshold <= 100.0):
            raise ConfigError("threshold must be between 0 and 100")

        fmt = args.format or cfg.format
        base_override = args.base or cfg.base_branch

        # Mode detection: Zero-Config vs Spec-Driven.
        mode: ReportMode = "zero-config"
        if args.criteria is not None:
            criteria_path = Path(args.criteria)
            if not criteria_path.is_absolute():
                criteria_path = (work_dir / criteria_path).resolve()
            load_criteria(criteria_path)
            mode = "spec-driven"
        else:
            default_criteria = repo_root / cfg.criteria_file
            if default_criteria.is_file():
                load_criteria(default_criteria)
                mode = "spec-driven"

        changed_lines_map: dict[str, set[int]] | None = None
        prod_lines_map: dict[str, set[int] | None] = {}

        if args.paths:
            base_label = "paths"
            target_files = _normalize_explicit_paths(repo_root, work_dir, args.paths)
        elif args.all:
            base_label = "all"
            target_files = list_all_test_files(repo_root, cfg.test_patterns)
        else:
            base_label, changed_lines_map = collect_changed_lines(
                repo_root,
                base_ref=base_override,
                cached=args.cached,
            )
            target_files = filter_test_files(changed_lines_map.keys(), cfg.test_patterns)
            test_file_set = set(target_files)
            prod_lines_map = {
                path: lines
                for path, lines in changed_lines_map.items()
                if path not in test_file_set and path.endswith(".py")
            }

        prod_targets = extract_production_targets(repo_root, prod_lines_map)
        extracted_tests = extract_test_functions(
            repo_root,
            target_files,
            changed_lines_map,
            prod_targets,
        )

    except (ConfigError, GitError, ParseError) as exc:
        print(f"pytest-oracle error: {exc}", file=sys.stderr)
        return 2

    function_reports: list[FunctionReport] = []
    for fn in extracted_tests:
        _, findings = evaluate_rules_w01_w05(fn)
        function_reports.append(
            FunctionReport(
                file=fn.file,
                func_name=fn.qualname,
                lineno=fn.lineno,
                paired_targets=[pt.target.qualname for pt in fn.paired_targets],
                findings=findings,
                has_unknown=any(f.status == "unknown" for f in findings),
            )
        )

    report = Report(
        mode=mode,
        base_ref=base_label,
        threshold=threshold,
        functions=function_reports,
        criteria_results=[],
        exit_code=0,
    )

    rendered = _render_output(report, target_files, fmt)
    if args.output:
        out_path = Path(args.output)
        if not out_path.is_absolute():
            out_path = work_dir / out_path
        out_path.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)

    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
