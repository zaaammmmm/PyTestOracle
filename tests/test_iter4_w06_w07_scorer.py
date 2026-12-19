"""Iteration 4 (US-04) tests: W06, W07, deduplication, [OWI_min, OWI_max], and exit code 1 gate."""

from __future__ import annotations

import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from pytest_oracle.cli import main
from pytest_oracle.extractor import extract_production_targets, extract_test_functions
from pytest_oracle.rules import evaluate_rules
from pytest_oracle.scorer import score_function

REPO_ROOT = Path(__file__).resolve().parents[1]
PROD_REL = "tests/corpus/prod_sample.py"
CORPUS_W01_W05 = "tests/corpus/sample_w01_w05.py"
CORPUS_W06_W07 = "tests/corpus/sample_w06_w07.py"


def _compute_f1(predicted: set[tuple[str, str]], expected: set[tuple[str, str]]) -> tuple[float, float, float]:
    tp = len(predicted & expected)
    fp = len(predicted - expected)
    fn = len(expected - predicted)
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return precision, recall, f1


class TestRulesW06W07AndScorer(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.prod_targets = extract_production_targets(REPO_ROOT, {PROD_REL: None})
        extracted_1 = extract_test_functions(REPO_ROOT, [CORPUS_W01_W05], None, cls.prod_targets)
        extracted_2 = extract_test_functions(REPO_ROOT, [CORPUS_W06_W07], None, cls.prod_targets)

        cls.reports_1 = {}
        for fn in extracted_1:
            oracles, raw = evaluate_rules(fn, prod_targets=cls.prod_targets)
            cls.reports_1[fn.qualname] = score_function(fn, oracles, raw)

        cls.reports_2 = {}
        for fn in extracted_2:
            oracles, raw = evaluate_rules(fn, prod_targets=cls.prod_targets)
            cls.reports_2[fn.qualname] = score_function(fn, oracles, raw)

    def test_w06_subrules_positive_negative_and_unknown(self) -> None:
        r_a = self.reports_2["test_w06a_pos_uncalled_attr"]
        self.assertIn("W06a", [f.rule_id for f in r_a.findings if f.status == "certain"])
        self.assertGreaterEqual(r_a.owi_min, 50.0)

        self.assertEqual(self.reports_2["test_w06a_neg_called_attr"].findings, [])

        r_b1 = self.reports_2["test_w06b_pos_patch_decorator"]
        self.assertEqual([f.rule_id for f in r_b1.findings], ["W06b"])
        self.assertEqual((r_b1.owi_min, r_b1.owi_max), (50.0, 50.0))

        r_b2 = self.reports_2["test_w06b_pos_monkeypatch_target"]
        self.assertEqual([f.rule_id for f in r_b2.findings], ["W06b"])
        self.assertEqual((r_b2.owi_min, r_b2.owi_max), (50.0, 50.0))

        self.assertEqual(self.reports_2["test_w06b_neg_patch_external_dep"].findings, [])

        r_unk = self.reports_2["test_w06b_unk_dynamic_patch"]
        self.assertEqual([(f.rule_id, f.status) for f in r_unk.findings], [("W06b", "unknown")])
        self.assertEqual((r_unk.owi_min, r_unk.owi_max), (0.0, 50.0))

        # When there are no changed production targets, dynamic patch must not emit W06b noise.
        extracted_no_prod = extract_test_functions(REPO_ROOT, [CORPUS_W06_W07], None, [])
        dyn_fn = next(fn for fn in extracted_no_prod if fn.qualname == "test_w06b_unk_dynamic_patch")
        _, raw_no_prod = evaluate_rules(dyn_fn, prod_targets=[])
        self.assertEqual([f for f in raw_no_prod if f.rule_id == "W06b"], [])

        r_c = self.reports_2["test_w06c_pos_mock_only_non_void"]
        self.assertIn("W06c", [f.rule_id for f in r_c.findings])

        # Void target (Cart.save) with mock_db.commit.assert_called_once() must NOT trigger W06c.
        self.assertNotIn("W06c", [f.rule_id for f in self.reports_2["test_w06c_neg_mock_only_void_target"].findings])

    def test_w07_swallowed_oracle_positive_and_negative(self) -> None:
        for name in (
            "test_w07_pos_except_exception_pass",
            "test_w07_pos_bare_except",
            "test_w07_pos_except_assertion_error_no_raise",
            "test_w07_pos_contextlib_suppress",
        ):
            rep = self.reports_2[name]
            self.assertEqual([f.rule_id for f in rep.findings], ["W07"], name)
            self.assertEqual((rep.owi_min, rep.owi_max), (65.0, 65.0), name)

        self.assertEqual(self.reports_2["test_w07_neg_reraises_assertion_error"].findings, [])

    def test_prd_manual_owi_examples_exact_match(self) -> None:
        # Case 1a: 2 asserts -> W02 (32.5) + W03 (12.5) = [45.0, 45.0]
        c1a = self.reports_2["test_manual_case1a_w02_plus_w03"]
        self.assertEqual((c1a.owi_min, c1a.owi_max), (45.0, 45.0))

        # Case 1b: 1 assert -> W02 = [65.0, 65.0]
        c1b = self.reports_2["test_manual_case1b_single_w02"]
        self.assertEqual((c1b.owi_min, c1b.owi_max), (65.0, 65.0))

        # Case 2: W01 unknown (external helper) -> [0.0, 70.0]
        c2 = self.reports_1["test_w01_unk_external_helper"]
        self.assertEqual((c2.owi_min, c2.owi_max), (0.0, 70.0))
        self.assertTrue(c2.has_unknown)

    def test_deduplication_rules_and_w06_family_cap(self) -> None:
        # Rule 1: W01 zeroes W04 on the same function
        r_w01 = self.reports_1["test_w01_pos_no_assert"]
        self.assertEqual([f.rule_id for f in r_w01.findings], ["W01"])
        self.assertEqual((r_w01.owi_min, r_w01.owi_max), (70.0, 70.0))

        # Rule 2: W07 > W02 on the same AST assert node
        r_dedup = self.reports_2["test_dedup_w07_beats_w02_same_node"]
        self.assertEqual([f.rule_id for f in r_dedup.findings], ["W07"])
        self.assertEqual((r_dedup.owi_min, r_dedup.owi_max), (65.0, 65.0))

        # W06 family cap C_W06 = 50 (even when W06a + W06b + W06c all trigger; plus W04=40 -> 90.0)
        r_cap = self.reports_2["test_w06_cap_multiple_subrules"]
        w06_ids = {f.rule_id for f in r_cap.findings if f.rule_id.startswith("W06")}
        self.assertEqual(w06_ids, {"W06a", "W06b", "W06c"})
        self.assertEqual(r_cap.owi_min, 90.0)

    def test_combined_w01_to_w07_f1_after_deduplication(self) -> None:
        predicted: set[tuple[str, str]] = set()
        for name, rep in self.reports_2.items():
            for f in rep.findings:
                if f.status == "certain" and name.startswith(("test_w06", "test_w07")):
                    rule_family = "W06" if f.rule_id.startswith("W06") else f.rule_id
                    if rule_family in {"W06", "W07"}:
                        predicted.add((name, rule_family))

        expected = {
            ("test_w06a_pos_uncalled_attr", "W06"),
            ("test_w06b_pos_patch_decorator", "W06"),
            ("test_w06b_pos_monkeypatch_target", "W06"),
            ("test_w06c_pos_mock_only_non_void", "W06"),
            ("test_w06_cap_multiple_subrules", "W06"),
            ("test_w07_pos_except_exception_pass", "W07"),
            ("test_w07_pos_bare_except", "W07"),
            ("test_w07_pos_except_assertion_error_no_raise", "W07"),
            ("test_w07_pos_contextlib_suppress", "W07"),
        }
        p, r, f1 = _compute_f1(predicted, expected)
        self.assertGreaterEqual(f1, 0.85, f"P={p:.2f} R={r:.2f} F1={f1:.2f}")
        self.assertEqual(predicted, expected)


class TestQualityGateExitCodes(unittest.TestCase):
    def test_cli_exit_1_when_owi_min_reaches_threshold_and_exit_0_on_unknown_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()

            # Case A: certain W02 -> OWI_min = 65 >= 50 -> exit 1
            (root / "tests" / "test_fail.py").write_text(
                "def test_bad():\n    assert (1 == 1, 'msg')\n",
                encoding="utf-8",
            )
            stdout = StringIO()
            with patch("sys.stdout", stdout):
                code = main(["--all", "--format", "json"], cwd=root)
            self.assertEqual(code, 1)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["exit_code"], 1)
            self.assertEqual(payload["functions"][0]["owi_min"], 65.0)

            # Case B: unknown-only -> OWI=[0.0, 70.0] -> exit 0 (warning only)
            (root / "tests" / "test_fail.py").write_text(
                "from helpers import verify_ok\n\ndef test_unk():\n    verify_ok(1)\n",
                encoding="utf-8",
            )
            stdout = StringIO()
            with patch("sys.stdout", stdout):
                code = main(["--all", "--format", "json"], cwd=root)
            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["exit_code"], 0)
            self.assertEqual(payload["functions"][0]["owi_min"], 0.0)
            self.assertEqual(payload["functions"][0]["owi_max"], 70.0)


if __name__ == "__main__":
    unittest.main()
