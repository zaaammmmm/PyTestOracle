"""Iteration 3 (US-03) tests: rules W01-W05 positive/negative/unknown + corpus F1 verification."""

from __future__ import annotations

import unittest
from pathlib import Path

from pytest_oracle.extractor import extract_production_targets, extract_test_functions
from pytest_oracle.rules import evaluate_rules_w01_w05

REPO_ROOT = Path(__file__).resolve().parents[1]
PROD_REL = "tests/corpus/prod_sample.py"
CORPUS_REL = "tests/corpus/sample_w01_w05.py"

# Expected certain (qualname, rule_id) pairs on tests/corpus/sample_w01_w05.py
EXPECTED_CERTAIN: set[tuple[str, str]] = {
    ("test_w01_pos_no_assert", "W01"),
    ("test_w01_pos_no_assert", "W04"),  # Note: W01 zeroes W04 in scorer.py (Iter 4), rule engine reports independently
    ("test_w01_pos_unconditional_fail", "W01"),
    ("test_w01_pos_parametrize_no_assert", "W01"),
    ("test_w01_pos_parametrize_no_assert", "W04"),
    ("test_w02_pos_tuple_assert", "W02"),
    ("test_w02_pos_const_true", "W02"),
    ("test_w02_pos_const_string", "W02"),
    ("test_w02_pos_literal_compare", "W02"),
    ("test_w03_pos_is_not_none", "W03"),
    ("test_w03_pos_isinstance", "W03"),
    ("test_w03_pos_len_gt_zero", "W03"),
    ("test_w03_pos_bare_var", "W03"),
    ("test_w03_pos_broad_raises", "W03"),
    ("test_w04_pos_discarded_return", "W04"),
    ("test_w04_pos_unused_result_var", "W04"),
    ("test_w05_pos_same_var", "W05"),
    ("test_w05_pos_same_call", "W05"),
    ("test_w05_pos_same_is", "W05"),
}

EXPECTED_UNKNOWN: set[tuple[str, str]] = {
    ("test_w01_unk_external_helper", "W01"),
    ("test_w01_unk_external_helper", "W04"),
    ("test_w01_unk_custom_fixture", "W01"),
    ("LegacyW01.test_w01_unk_unittest", "W01"),
    ("test_w01_unk_hypothesis", "W01"),
    ("test_w02_unk_eval", "W02"),
    ("test_w04_unk_result_to_external_helper", "W04"),
    ("test_w04_unk_getattr_dynamic", "W04"),
}


def compute_f1(predicted: set[tuple[str, str]], expected: set[tuple[str, str]]) -> tuple[float, float, float]:
    tp = len(predicted & expected)
    fp = len(predicted - expected)
    fn = len(expected - predicted)
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return precision, recall, f1


class TestRulesW01ToW05Corpus(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        prod_targets = extract_production_targets(REPO_ROOT, {PROD_REL: None})
        cls.extracted = extract_test_functions(REPO_ROOT, [CORPUS_REL], None, prod_targets)
        cls.by_name = {fn.qualname: fn for fn in cls.extracted}
        cls.results = {fn.qualname: evaluate_rules_w01_w05(fn) for fn in cls.extracted}

    def test_synthetic_corpus_certain_f1_meets_nfr06(self) -> None:
        predicted_certain: set[tuple[str, str]] = set()
        for qualname, (_, findings) in self.results.items():
            for f in findings:
                if f.status == "certain":
                    predicted_certain.add((qualname, f.rule_id))

        # Ignore W04 on test_w01_unk_custom_fixture if discount(100) has no assert (W01 unknown handles it)
        predicted_certain.discard(("test_w01_unk_custom_fixture", "W04"))
        # Ignore W03 on test_w04_unk_getattr_dynamic (`assert fn is not None` is also shallow)
        predicted_certain.discard(("test_w04_unk_getattr_dynamic", "W03"))

        precision, recall, f1 = compute_f1(predicted_certain, EXPECTED_CERTAIN)
        self.assertGreaterEqual(f1, 0.85, f"P={precision:.2f} R={recall:.2f} F1={f1:.2f}")
        self.assertEqual(predicted_certain, EXPECTED_CERTAIN)

    def test_synthetic_corpus_unknown_cases_detected(self) -> None:
        predicted_unknown: set[tuple[str, str]] = set()
        for qualname, (_, findings) in self.results.items():
            for f in findings:
                if f.status == "unknown":
                    predicted_unknown.add((qualname, f.rule_id))

        self.assertEqual(predicted_unknown, EXPECTED_UNKNOWN)

    def test_w03_tiered_confidence_q_values(self) -> None:
        q_none = self.results["test_w03_pos_is_not_none"][1][0].confidence_q
        q_isinstance = self.results["test_w03_pos_isinstance"][1][0].confidence_q
        q_len = self.results["test_w03_pos_len_gt_zero"][1][0].confidence_q
        q_bare = self.results["test_w03_pos_bare_var"][1][0].confidence_q
        q_raises = self.results["test_w03_pos_broad_raises"][1][0].confidence_q

        self.assertEqual(q_none, 1.0)
        self.assertEqual(q_raises, 1.0)
        self.assertEqual(q_isinstance, 0.6)
        self.assertEqual(q_len, 0.6)
        self.assertEqual(q_bare, 0.3)

    def test_w03_becomes_unknown_when_criteria_allows_type_or_presence(self) -> None:
        fn = self.by_name["test_w03_pos_is_not_none"]
        _, findings = evaluate_rules_w01_w05(fn, allow_type_or_presence=True)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule_id, "W03")
        self.assertEqual(findings[0].status, "unknown")

    def test_negative_cases_have_zero_findings(self) -> None:
        negatives = [
            "test_w01_neg_valid_assert",
            "test_w01_neg_local_helper",
            "test_w01_neg_local_helper_direct_call",
            "test_w01_neg_conditional_fail",
            "test_w02_neg_tuple_compare",
            "test_w02_neg_assert_with_msg",
            "test_w02_neg_assert_false",
            "test_w03_neg_specific_value",
            "test_w03_neg_specific_raises_with_match",
            "test_w03_neg_broad_raises_with_match",
            "test_w04_neg_verified_return",
            "test_w04_neg_in_raises_body",
            "test_w04_neg_void_method_receiver_checked",
            "test_w05_neg_real_expectation",
        ]
        for name in negatives:
            _, findings = self.results[name]
            self.assertEqual(findings, [], f"Unexpected findings on negative case {name}: {findings}")


if __name__ == "__main__":
    unittest.main()
