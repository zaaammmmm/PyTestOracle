"""Iteration 5 (US-05) tests: Mode Zero-Config vs Spec-Driven and suite-level W08 evaluation."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from pytest_oracle.cli import main


def _git(repo: Path, *args: str) -> None:
    proc = subprocess.run(["git", *args], cwd=repo, shell=False, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")


class TestModeZeroConfigAndSpecDrivenW08(unittest.TestCase):
    def test_zero_config_marks_w08_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_clean.py").write_text(
                "def test_ok():\n    x = 1 + 1\n    assert x == 2\n",
                encoding="utf-8",
            )
            stdout = StringIO()
            with patch("sys.stdout", stdout):
                code = main(["--all", "--format", "json"], cwd=root)

            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["mode"], "zero-config")
            self.assertEqual(len(payload["criteria_results"]), 1)
            self.assertEqual(payload["criteria_results"][0]["status"], "skipped")

    def test_spec_driven_all_statuses_and_linking_formats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_suite.py").write_text(
                "import pytest\n"
                "from ext_helpers import verify_ok\n"
                "\n"
                "class TestPricing:\n"
                "    def test_valid_discount(self):\n"
                "        res = 100 * 0.9\n"
                "        assert res == 90\n"
                "\n"
                "@pytest.mark.criteria('AC-02')\n"
                "def test_negative_price():\n"
                "    with pytest.raises(ValueError, match='neg'):\n"
                "        raise ValueError('neg')\n"
                "\n"
                "def test_boundary_shallow():\n"
                "    res = 0\n"
                "    assert res is not None\n"
                "\n"
                "def test_presence_only():\n"
                "    token = 'abc'\n"
                "    assert token is not None\n"
                "\n"
                "def test_unknown_oracle():\n"
                "    verify_ok(10)\n"
                "\n"
                "def test_negative_missing_raises():\n"
                "    x = 1 + 1\n"
                "    assert x == 2\n",
                encoding="utf-8",
            )
            (root / "criteria.yaml").write_text(
                "version: 1\n"
                "criteria:\n"
                "  - id: AC-01\n"
                "    kind: normal\n"
                "    description: valid discount\n"
                "    oracle_kind: value\n"
                "    tests: ['tests/test_suite.py::TestPricing::test_valid_discount']\n"
                "  - id: AC-02\n"
                "    kind: negative\n"
                "    description: negative price raises ValueError\n"
                "    oracle_kind: exception\n"
                "  - id: AC-03\n"
                "    kind: boundary\n"
                "    description: zero price boundary\n"
                "    oracle_kind: value\n"
                "    tests: ['tests/test_suite.py::test_boundary_shallow']\n"
                "  - id: AC-04\n"
                "    kind: normal\n"
                "    description: token exists\n"
                "    oracle_kind: type_or_presence\n"
                "    tests: ['test_presence_only']\n"
                "  - id: AC-05\n"
                "    kind: boundary\n"
                "    description: external verifier\n"
                "    oracle_kind: value\n"
                "    tests: ['test_unknown_oracle']\n"
                "  - id: AC-06\n"
                "    kind: negative\n"
                "    description: negative without raises\n"
                "    oracle_kind: exception\n"
                "    tests: ['test_negative_missing_raises']\n",
                encoding="utf-8",
            )

            stdout = StringIO()
            with patch("sys.stdout", stdout):
                code = main(["--all", "--format", "json"], cwd=root)

            # AC-06 (negative) is uncovered -> exit_code == 1
            self.assertEqual(code, 1)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["mode"], "spec-driven")
            by_id = {c["id"]: c for c in payload["criteria_results"]}

            self.assertEqual(by_id["AC-01"]["status"], "covered")
            self.assertEqual(by_id["AC-02"]["status"], "covered")
            self.assertEqual(by_id["AC-03"]["status"], "partial")
            # AC-04 uses oracle_kind: type_or_presence -> W03 becomes unknown -> OWI_min=0 -> covered
            self.assertEqual(by_id["AC-04"]["status"], "covered")
            self.assertEqual(by_id["AC-05"]["status"], "unknown")
            self.assertEqual(by_id["AC-06"]["status"], "uncovered")

            # Also verify test_presence_only got W03(unknown) in FunctionReport
            fn_by_name = {f["func_name"]: f for f in payload["functions"]}
            self.assertEqual(fn_by_name["test_presence_only"]["owi_min"], 0.0)
            self.assertTrue(fn_by_name["test_presence_only"]["has_unknown"])

    def test_normal_uncovered_does_not_fail_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_ok.py").write_text(
                "def test_something():\n    x = 2 + 2\n    assert x == 4\n",
                encoding="utf-8",
            )
            (root / "criteria.yaml").write_text(
                "version: 1\n"
                "criteria:\n"
                "  - id: AC-01\n"
                "    kind: normal\n"
                "    description: unlinked normal criterion\n"
                "    oracle_kind: value\n",
                encoding="utf-8",
            )
            stdout = StringIO()
            with patch("sys.stdout", stdout):
                code = main(["--all", "--format", "json"], cwd=root)

            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["criteria_results"][0]["status"], "uncovered")

    def test_suite_level_w08_sees_unchanged_tests_while_owi_stays_on_changed_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _git(repo, "init", "-b", "main")
            _git(repo, "config", "user.email", "t@example.com")
            _git(repo, "config", "user.name", "T")
            (repo / "tests").mkdir()
            (repo / "tests" / "test_old.py").write_text(
                "import pytest\n\n"
                "@pytest.mark.criteria('AC-01')\n"
                "def test_old_boundary():\n"
                "    val = 0\n"
                "    assert val == 0\n",
                encoding="utf-8",
            )
            (repo / "criteria.yaml").write_text(
                "version: 1\n"
                "criteria:\n"
                "  - id: AC-01\n"
                "    kind: boundary\n"
                "    description: zero boundary covered in old file\n"
                "    oracle_kind: value\n"
                "  - id: AC-02\n"
                "    kind: negative\n"
                "    description: negative raises ValueError\n"
                "    oracle_kind: exception\n"
                "    tests: ['test_new_negative']\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "init")

            _git(repo, "checkout", "-b", "feat/neg")
            (repo / "tests" / "test_new.py").write_text(
                "import pytest\n\n"
                "def test_new_negative():\n"
                "    with pytest.raises(ValueError, match='neg'):\n"
                "        raise ValueError('neg')\n",
                encoding="utf-8",
            )

            stdout = StringIO()
            with patch("sys.stdout", stdout):
                code = main(["--format", "json"], cwd=repo)

            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            # OWI report only has the changed test
            self.assertEqual([f["func_name"] for f in payload["functions"]], ["test_new_negative"])
            # W08 suite-level report covers BOTH unchanged AC-01 and new AC-02
            by_id = {c["id"]: c["status"] for c in payload["criteria_results"]}
            self.assertEqual(by_id, {"AC-01": "covered", "AC-02": "covered"})


if __name__ == "__main__":
    unittest.main()
