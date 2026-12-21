"""Iteration 1 (US-01) tests: models, config, git_diff, and Zero-Arg Smart CLI."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from pytest_oracle.cli import main
from pytest_oracle.config import ConfigError, OracleConfig, load_config, load_criteria
from pytest_oracle.git_diff import (
    GitError,
    collect_changed_lines,
    filter_test_files,
    find_git_root,
    matches_pattern,
    parse_unified_diff,
)
from pytest_oracle.models import CriteriaResult, Finding, FunctionReport, Report


def _git(repo: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo,
        shell=False,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")


def _init_repo(repo: Path) -> None:
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Tester")
    (repo / "src").mkdir()
    (repo / "tests").mkdir()
    (repo / "src" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "tests" / "test_app.py").write_text(
        "from src.app import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")


class TestModels(unittest.TestCase):
    def test_canonical_models_have_expected_fields(self) -> None:
        finding = Finding(
            rule_id="W02",
            file="tests/test_app.py",
            func_name="test_bad",
            lineno=10,
            end_lineno=10,
            col_offset=4,
            confidence_q=1.0,
            status="certain",
            reason="non-empty tuple assert",
            node_key="tests/test_app.py:10:4",
        )
        fn = FunctionReport(
            file="tests/test_app.py",
            func_name="test_bad",
            lineno=9,
            paired_targets=["add"],
            findings=[finding],
            owi_min=65.0,
            owi_max=65.0,
            has_unknown=False,
        )
        crit = CriteriaResult(
            id="AC-01",
            kind="normal",
            status="skipped",
            linked_tests=[],
            reason="zero-config mode",
        )
        report = Report(
            mode="zero-config",
            base_ref="main",
            threshold=50.0,
            functions=[fn],
            criteria_results=[crit],
            exit_code=1,
        )
        self.assertEqual(report.functions[0].findings[0].col_offset, 4)
        self.assertEqual(report.exit_code, 1)


class TestConfig(unittest.TestCase):
    def test_defaults_when_no_pyproject(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp))
            self.assertEqual(cfg, OracleConfig())

    def test_loads_valid_pyproject_section(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text(
                '[tool.pytest_oracle]\n'
                'base_branch = "master"\n'
                'threshold = 35\n'
                'test_patterns = ["tests/**/test_*.py"]\n'
                'criteria_file = "specs/criteria.yaml"\n'
                'format = "json"\n',
                encoding="utf-8",
            )
            cfg = load_config(root)
            self.assertEqual(cfg.base_branch, "master")
            self.assertEqual(cfg.threshold, 35.0)
            self.assertEqual(cfg.test_patterns, ("tests/**/test_*.py",))
            self.assertEqual(cfg.criteria_file, "specs/criteria.yaml")
            self.assertEqual(cfg.format, "json")

    def test_invalid_threshold_raises_config_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text(
                "[tool.pytest_oracle]\nthreshold = 120\n",
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_config(root)

    def test_bool_threshold_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text(
                "[tool.pytest_oracle]\nthreshold = true\n",
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_config(root)

    def test_invalid_format_raises_config_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text(
                '[tool.pytest_oracle]\nformat = "xml"\n',
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_config(root)

    def test_zero_config_does_not_import_pydantic_or_yaml(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; from pathlib import Path; "
                "from pytest_oracle.config import load_config; "
                "load_config(Path('.')); "
                "assert 'pydantic' not in sys.modules and 'yaml' not in sys.modules",
            ],
            cwd=Path(__file__).resolve().parents[1],
            env={**subprocess.os.environ, "PYTHONPATH": "src"},
            shell=False,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_load_criteria_valid_and_invalid(self) -> None:
        try:
            import pydantic  # noqa: F401
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("PyYAML/Pydantic not installed in active interpreter")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            valid = root / "criteria.yaml"
            valid.write_text(
                "version: 1\n"
                "criteria:\n"
                "  - id: AC-01\n"
                "    kind: normal\n"
                "    description: valid discount\n"
                "    oracle_kind: value\n"
                "    tests: [test_discount_valid]\n"
                "  - id: AC-02\n"
                "    kind: negative\n"
                "    description: negative price raises\n"
                "    oracle_kind: exception\n",
                encoding="utf-8",
            )
            spec = load_criteria(valid)
            self.assertEqual(spec.version, 1)
            self.assertEqual([c.id for c in spec.criteria], ["AC-01", "AC-02"])
            self.assertEqual(spec.criteria[0].tests, ("test_discount_valid",))

            dup = root / "dup.yaml"
            dup.write_text(
                "version: 1\ncriteria:\n"
                "  - {id: AC-01, kind: normal, description: a, oracle_kind: value}\n"
                "  - {id: AC-01, kind: negative, description: b, oracle_kind: exception}\n",
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_criteria(dup)

            extra = root / "extra.yaml"
            extra.write_text(
                "version: 1\nunknown_key: true\ncriteria:\n"
                "  - {id: AC-01, kind: normal, description: a, oracle_kind: value}\n",
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_criteria(extra)


class TestGitDiff(unittest.TestCase):
    def test_parse_unified_diff_handles_adds_deletes_and_removed_files(self) -> None:
        diff = (
            "diff --git a/tests/test_b.py b/tests/test_b.py\n"
            "--- a/tests/test_b.py\n"
            "+++ b/tests/test_b.py\n"
            "@@ -1,0 +2,3 @@\n"
            "+def test_new():\n"
            "+    assert True\n"
            "+\n"
            "@@ -10,2 +13,0 @@\n"
            "-old1\n"
            "-old2\n"
            "diff --git a/tests/test_deleted.py b/tests/test_deleted.py\n"
            "--- a/tests/test_deleted.py\n"
            "+++ /dev/null\n"
            "@@ -1,2 +0,0 @@\n"
            "-x\n"
            "diff --git a/tests/test_a.py b/tests/test_a.py\n"
            "--- a/tests/test_a.py\n"
            "+++ b/tests/test_a.py\n"
            "@@ -4 +4 @@\n"
            "-    assert 1 == 1\n"
            "+    assert 1 == 2\n"
        )
        parsed = parse_unified_diff(diff)
        self.assertEqual(list(parsed.keys()), ["tests/test_a.py", "tests/test_b.py"])
        self.assertEqual(parsed["tests/test_a.py"], {4})
        self.assertEqual(parsed["tests/test_b.py"], {2, 3, 4})

    def test_filter_test_files_matches_root_and_nested_tests(self) -> None:
        patterns = ("tests/**/test_*.py", "tests/**/*_test.py")
        paths = [
            "src/app.py",
            "tests/test_root.py",
            "tests/unit/test_nested.py",
            "tests/a/b/test_deep.py",
            "tests/unit/helper_test.py",
            "tests/conftest.py",
            "other/tests/test_wrong_root.py",
        ]
        self.assertEqual(
            filter_test_files(paths, patterns),
            [
                "tests/a/b/test_deep.py",
                "tests/test_root.py",
                "tests/unit/helper_test.py",
                "tests/unit/test_nested.py",
            ],
        )
        self.assertFalse(matches_pattern("tests/deep/test_x.py", "tests/test_*.py"))
        self.assertFalse(matches_pattern("foo/tests/test_x.py", "tests/test_*.py"))

    def test_feature_branch_merge_base_and_untracked_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo)
            _git(repo, "checkout", "-b", "feat/oracle")
            # Committed change on feature branch
            (repo / "tests" / "test_app.py").write_text(
                "from src.app import add\n\n"
                "def test_add():\n    assert add(1, 2) == 3\n\n"
                "def test_add_zero():\n    add(0, 0)\n",
                encoding="utf-8",
            )
            _git(repo, "add", "tests/test_app.py")
            _git(repo, "commit", "-m", "add weak test")
            # Untracked new test file (typical AI coding agent output)
            (repo / "tests" / "test_ai_new.py").write_text(
                "def test_ai():\n    assert True\n",
                encoding="utf-8",
            )

            self.assertEqual(find_git_root(repo / "tests"), repo.resolve())
            label, changed = collect_changed_lines(repo)
            self.assertEqual(label, "main")
            self.assertIn("tests/test_app.py", changed)
            self.assertEqual(changed["tests/test_ai_new.py"], {1, 2})

    def test_cached_mode_reads_only_staged_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo)
            (repo / "tests" / "test_staged.py").write_text("def test_s():\n    assert 1 == 1\n", encoding="utf-8")
            _git(repo, "add", "tests/test_staged.py")
            (repo / "tests" / "test_untracked.py").write_text("def test_u():\n    pass\n", encoding="utf-8")

            label, changed = collect_changed_lines(repo, cached=True)
            self.assertEqual(label, "HEAD (cached)")
            self.assertEqual(list(changed.keys()), ["tests/test_staged.py"])

    def test_mnemonic_prefix_git_config_does_not_corrupt_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo)
            _git(repo, "config", "diff.mnemonicPrefix", "true")
            (repo / "tests" / "test_app.py").write_text(
                "def test_add():\n    assert 1 == 1\n",
                encoding="utf-8",
            )
            _, changed = collect_changed_lines(repo)
            self.assertIn("tests/test_app.py", changed)

    def test_outside_git_repo_raises_git_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(GitError):
                find_git_root(Path(tmp))


class TestCLIIteration1(unittest.TestCase):
    def test_zero_arg_cli_in_git_repo_lists_changed_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo)
            (repo / "tests" / "test_new.py").write_text("def test_x():\n    val = 2 + 2\n    assert val == 4\n", encoding="utf-8")

            stdout = StringIO()
            with patch("sys.stdout", stdout):
                code = main(["--format", "json"], cwd=repo)

            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["mode"], "zero-config")
            self.assertEqual(payload["base_ref"], "main")
            self.assertEqual([f["file"] for f in payload["functions"]], ["tests/test_new.py"])

    def test_non_git_without_all_returns_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stderr = StringIO()
            with patch("sys.stderr", stderr):
                code = main([], cwd=Path(tmp))
            self.assertEqual(code, 2)
            self.assertIn("pytest-oracle error:", stderr.getvalue())

    def test_non_git_with_all_scans_matching_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_demo.py").write_text("def test_ok():\n    val = 2 + 2\n    assert val == 4\n", encoding="utf-8")
            out_file = root / "report.json"

            code = main(["--all", "--format", "json", "--output", str(out_file)], cwd=root)
            self.assertEqual(code, 0)
            payload = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(payload["base_ref"], "all")
            self.assertEqual([f["file"] for f in payload["functions"]], ["tests/test_demo.py"])

    def test_missing_explicit_criteria_returns_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stderr = StringIO()
            with patch("sys.stderr", stderr):
                code = main(["--all", "--criteria", "missing.yaml"], cwd=Path(tmp))
            self.assertEqual(code, 2)

    def test_paths_external_dir_skips_pycache_and_does_not_crash(self) -> None:
        with tempfile.TemporaryDirectory() as repo_tmp, tempfile.TemporaryDirectory() as ext_tmp:
            repo = Path(repo_tmp)
            _init_repo(repo)
            ext = Path(ext_tmp)
            (ext / "__pycache__").mkdir()
            (ext / "__pycache__" / "test_ignored.py").write_text("x = 1\n", encoding="utf-8")
            (ext / "test_ext.py").write_text("def test_ok():\n    val = 2 + 2\n    assert val == 4\n", encoding="utf-8")

            stdout = StringIO()
            with patch("sys.stdout", stdout):
                code = main(["--paths", str(ext), "--format", "json"], cwd=repo)

            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(len(payload["functions"]), 1)
            self.assertTrue(payload["functions"][0]["file"].endswith("test_ext.py"))

    def test_version_flag_outputs_package_version(self) -> None:
        stdout = StringIO()
        with patch("sys.stdout", stdout), self.assertRaises(SystemExit) as ctx:
            main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("pytest-oracle", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
