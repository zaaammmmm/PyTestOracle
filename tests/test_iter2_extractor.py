"""Iteration 2 (US-02) tests: AST changed-tests, non-void detection, diff-paired targets, 1-level helpers."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from pytest_oracle.cli import main
from pytest_oracle.extractor import (
    ParseError,
    extract_production_targets,
    extract_test_functions,
)


def _git(repo: Path, *args: str) -> None:
    proc = subprocess.run(["git", *args], cwd=repo, shell=False, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")


class TestProductionTargetExtraction(unittest.TestCase):
    def test_detects_non_void_and_void_functions_and_methods(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "pricing.py").write_text(
                "def discount(price):\n"
                "    return price * 0.9\n"
                "\n"
                "def log_event(msg):\n"
                "    def inner():\n"
                "        return 42\n"
                "    return None\n"
                "\n"
                "def typed_stub(x) -> int:\n"
                "    raise NotImplementedError\n"
                "\n"
                "def gen_items(n):\n"
                "    for i in range(n):\n"
                "        yield i\n"
                "\n"
                "class Cart:\n"
                "    def apply_coupon(self, code):\n"
                "        return True\n"
                "    def save(self):\n"
                "        pass\n",
                encoding="utf-8",
            )
            targets = extract_production_targets(root, {"src/pricing.py": None})
            by_name = {t.qualname: t for t in targets}

            self.assertTrue(by_name["discount"].is_non_void)
            self.assertFalse(by_name["log_event"].is_non_void)
            self.assertTrue(by_name["typed_stub"].is_non_void)
            self.assertTrue(by_name["gen_items"].is_non_void)
            self.assertTrue(by_name["Cart.apply_coupon"].is_non_void)
            self.assertFalse(by_name["Cart.save"].is_non_void)
            self.assertIn("pricing", by_name["discount"].module_candidates)


class TestExtractorChangedTestsAndResolution(unittest.TestCase):
    def test_filters_only_changed_tests_including_async_and_decorators(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_async.py").write_text(
                "import pytest\n"
                "\n"
                "def test_untouched():\n"
                "    assert 1 == 1\n"
                "\n"
                "@pytest.mark.criteria('AC-01')\n"
                "async def test_fetch_user():\n"
                "    assert 2 == 2\n",
                encoding="utf-8",
            )
            # Only line 6 (decorator of test_fetch_user) changed.
            extracted = extract_test_functions(
                root,
                ["tests/test_async.py"],
                {"tests/test_async.py": {6}},
                [],
            )
            self.assertEqual([fn.qualname for fn in extracted], ["test_fetch_user"])
            self.assertEqual(extracted[0].criteria_marks, ("AC-01",))

    def test_distinguishes_pytest_class_from_unittest_testcase_and_hypothesis(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_classes.py").write_text(
                "import unittest\n"
                "from hypothesis import given\n"
                "\n"
                "class TestPytestStyle:\n"
                "    def _helper(self, x):\n"
                "        assert x > 0\n"
                "    def test_ok(self):\n"
                "        self._helper(5)\n"
                "\n"
                "class LegacySuite(unittest.TestCase):\n"
                "    def test_legacy(self):\n"
                "        self.assertEqual(1, 1)\n"
                "\n"
                "@given()\n"
                "def test_prop():\n"
                "    assert True\n",
                encoding="utf-8",
            )
            extracted = extract_test_functions(root, ["tests/test_classes.py"], None, [])
            by_name = {fn.qualname: fn for fn in extracted}

            self.assertFalse(by_name["TestPytestStyle.test_ok"].is_unittest_case)
            self.assertEqual([h.name for h in by_name["TestPytestStyle.test_ok"].local_helpers], ["_helper"])
            self.assertTrue(by_name["LegacySuite.test_legacy"].is_unittest_case)
            self.assertTrue(by_name["test_prop"].is_hypothesis)

    def test_diff_paired_targets_direct_alias_module_method_and_1_level_helper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            (root / "src" / "pricing.py").write_text(
                "def discount(x):\n"
                "    return x * 0.9\n"
                "\n"
                "def tax(x):\n"
                "    return x * 0.1\n"
                "\n"
                "class Cart:\n"
                "    def checkout(self):\n"
                "        return 100\n"
                "    def save(self):\n"
                "        pass\n",
                encoding="utf-8",
            )
            (root / "tests" / "test_pricing.py").write_text(
                "import pricing as p\n"
                "from pricing import discount as disc, Cart\n"
                "\n"
                "def _level2(x):\n"
                "    return p.tax(x)\n"
                "\n"
                "def _level1(x):\n"
                "    _level2(x)\n"
                "    return disc(x)\n"
                "\n"
                "def test_via_helper_and_method():\n"
                "    def unused_nested():\n"
                "        return p.tax(10)\n"
                "    res = _level1(100)\n"
                "    cart = Cart()\n"
                "    total = cart.checkout()\n"
                "    assert res == 90 and total == 100\n",
                encoding="utf-8",
            )
            prod = extract_production_targets(root, {"src/pricing.py": None})
            extracted = extract_test_functions(root, ["tests/test_pricing.py"], None, prod)
            self.assertEqual(len(extracted), 1)
            fn = extracted[0]

            # `_level1` (1-level helper) pairs `discount`; `_level2` (2-level) and `unused_nested` do NOT pair `tax`.
            paired_names = [pt.target.qualname for pt in fn.paired_targets]
            self.assertEqual(paired_names, ["Cart.checkout", "discount"])
            self.assertEqual([h.name for h in fn.local_helpers], ["_level1"])

    def test_generic_method_without_class_import_is_marked_ambiguous(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            (root / "src" / "repo.py").write_text(
                "class Store:\n"
                "    def save(self):\n"
                "        pass\n",
                encoding="utf-8",
            )
            (root / "tests" / "test_repo.py").write_text(
                "import repo\n"
                "\n"
                "def test_store_save(obj):\n"
                "    obj.save()\n",
                encoding="utf-8",
            )
            prod = extract_production_targets(root, {"src/repo.py": None})
            extracted = extract_test_functions(root, ["tests/test_repo.py"], None, prod)
            self.assertEqual(len(extracted[0].paired_targets), 1)
            self.assertTrue(extracted[0].paired_targets[0].ambiguous)

    def test_dotted_module_import_and_local_import_inside_test(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            (root / "src" / "pricing.py").write_text(
                "def discount(x):\n    return x * 0.9\n\n"
                "def tax(x):\n    return x * 0.1\n",
                encoding="utf-8",
            )
            (root / "tests" / "test_imports.py").write_text(
                "import src.pricing\n"
                "\n"
                "def test_dotted_and_local():\n"
                "    from src.pricing import tax\n"
                "    assert src.pricing.discount(100) == 90\n"
                "    assert tax(100) == 10\n",
                encoding="utf-8",
            )
            prod = extract_production_targets(root, {"src/pricing.py": None})
            extracted = extract_test_functions(root, ["tests/test_imports.py"], None, prod)
            self.assertEqual([pt.target.qualname for pt in extracted[0].paired_targets], ["discount", "tax"])

    def test_syntax_error_raises_parse_error_and_cli_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_broken.py").write_text("def test_bad(:\n    pass\n", encoding="utf-8")

            with self.assertRaises(ParseError):
                extract_test_functions(root, ["tests/test_broken.py"], None, [])

            stderr = StringIO()
            with patch("sys.stderr", stderr):
                code = main(["--all"], cwd=root)
            self.assertEqual(code, 2)
            self.assertIn("SyntaxError", stderr.getvalue())


class TestCLIIteration2EndToEnd(unittest.TestCase):
    def test_cli_reports_changed_functions_and_paired_targets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _git(repo, "init", "-b", "main")
            _git(repo, "config", "user.email", "t@example.com")
            _git(repo, "config", "user.name", "T")
            (repo / "src").mkdir()
            (repo / "tests").mkdir()
            (repo / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            (repo / "tests" / "test_calc.py").write_text(
                "from src.calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "init")

            _git(repo, "checkout", "-b", "feat/sub")
            (repo / "src" / "calc.py").write_text(
                "def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n",
                encoding="utf-8",
            )
            (repo / "tests" / "test_calc.py").write_text(
                "from src.calc import add, sub\n\n"
                "def test_add():\n    assert add(1, 2) == 3\n\n"
                "def test_sub():\n    assert sub(5, 2) == 3\n",
                encoding="utf-8",
            )

            stdout = StringIO()
            with patch("sys.stdout", stdout):
                code = main(["--format", "json"], cwd=repo)

            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(len(payload["functions"]), 1)
            fn = payload["functions"][0]
            self.assertEqual(fn["func_name"], "test_sub")
            self.assertEqual(fn["paired_targets"], ["sub"])


if __name__ == "__main__":
    unittest.main()
