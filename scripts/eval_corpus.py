"""Reproducible corpus evaluator for NFR-06 (Precision, Recall, F1-score, Unknown per rule)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pytest_oracle.extractor import extract_production_targets, extract_test_functions
from pytest_oracle.rules import evaluate_rules
from pytest_oracle.scorer import score_function

RULES_ORDER = ("W01", "W02", "W03", "W04", "W05", "W06", "W07")


def _normalize_family(rule_id: str) -> str:
    return "W06" if rule_id.startswith("W06") else rule_id


def _metrics(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return precision, recall, f1


def evaluate_manifest(manifest_path: Path, repo_root: Path) -> int:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    prod_files: list[str] = data.get("prod_files", [])
    test_files: list[str] = data["test_files"]
    labels: list[dict] = data["labels"]

    prod_targets = extract_production_targets(repo_root, {p: None for p in prod_files})
    extracted = extract_test_functions(repo_root, test_files, None, prod_targets)

    predicted_certain: set[tuple[str, str, str]] = set()
    predicted_unknown: set[tuple[str, str, str]] = set()

    for fn in extracted:
        oracles, raw = evaluate_rules(fn, prod_targets=prod_targets)
        rep = score_function(fn, oracles, raw)
        for f in rep.findings:
            fam = _normalize_family(f.rule_id)
            if f.status == "certain":
                predicted_certain.add((fn.file, fn.qualname, fam))
            else:
                predicted_unknown.add((fn.file, fn.qualname, fam))

    expected_certain: set[tuple[str, str, str]] = set()
    expected_unknown: set[tuple[str, str, str]] = set()
    for row in labels:
        file_rel = row["file"]
        func_name = row["func_name"]
        for r in row.get("certain_rules", []):
            expected_certain.add((file_rel, func_name, _normalize_family(r)))
        for r in row.get("unknown_rules", []):
            expected_unknown.add((file_rel, func_name, _normalize_family(r)))

    print(f"# Evaluasi Korpus: `{manifest_path.as_posix()}` ({len(extracted)} fungsi uji)\n")
    print("| Aturan | TP | FP | FN | Precision | Recall | F1-score | Unknown (Pred / Exp) |")
    print("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")

    tot_tp = tot_fp = tot_fn = 0
    tot_u_pred = tot_u_exp = 0

    for rule in RULES_ORDER:
        pred_r = {x for x in predicted_certain if x[2] == rule}
        exp_r = {x for x in expected_certain if x[2] == rule}
        u_pred = len([x for x in predicted_unknown if x[2] == rule])
        u_exp = len([x for x in expected_unknown if x[2] == rule])

        tp = len(pred_r & exp_r)
        fp = len(pred_r - exp_r)
        fn = len(exp_r - pred_r)
        p, r, f1 = _metrics(tp, fp, fn)

        tot_tp += tp
        tot_fp += fp
        tot_fn += fn
        tot_u_pred += u_pred
        tot_u_exp += u_exp
        print(f"| **{rule}** | {tp} | {fp} | {fn} | {p:.2f} | {r:.2f} | {f1:.2f} | {u_pred} / {u_exp} |")

    mp, mr, mf1 = _metrics(tot_tp, tot_fp, tot_fn)
    print(f"| **Total (Micro)** | **{tot_tp}** | **{tot_fp}** | **{tot_fn}** | **{mp:.2f}** | **{mr:.2f}** | **{mf1:.2f}** | **{tot_u_pred} / {tot_u_exp}** |")

    fps = sorted(predicted_certain - expected_certain)
    fns = sorted(expected_certain - predicted_certain)
    if fps:
        print("\n## False Positives")
        for item in fps:
            print(f"- `{item[0]}::{item[1]}` -> `{item[2]}`")
    if fns:
        print("\n## False Negatives")
        for item in fns:
            print(f"- `{item[0]}::{item[1]}` -> `{item[2]}`")

    min_f1 = float(data.get("target_f1", 0.75))
    return 0 if mf1 >= min_f1 else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate PyTestOracle Precision/Recall/F1 on a labeled corpus.")
    parser.add_argument("manifest", type=Path, help="Path to JSON ground-truth manifest.")
    parser.add_argument("--root", type=Path, default=Path("."), help="Repository root for relative paths.")
    args = parser.parse_args(argv)
    return evaluate_manifest(args.manifest, args.root.resolve())


if __name__ == "__main__":
    raise SystemExit(main())
