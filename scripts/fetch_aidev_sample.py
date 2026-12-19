"""Fetch a small, AST-valid pytest sample from Hugging Face `hao-li/AIDev` (pr_commit_details).

Uses Python stdlib `urllib.request` only (zero extra dependencies, no multi-GB parquet download).
Inclusion criteria (documented for NFR-06):
  1. File status == "added" (self-contained new test file in unified diff patch).
  2. Filename matches `test_*.py` or `*_test.py`.
  3. Reconstructed Python source parses cleanly with `ast.parse()` (Python 3.11+).
  4. Contains at least one `test_*` function or method.
"""

from __future__ import annotations

import argparse
import ast
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from pytest_oracle.extractor import extract_test_functions
from pytest_oracle.rules import evaluate_rules
from pytest_oracle.scorer import score_function

HF_ROWS_URL = "https://datasets-server.huggingface.co/rows"


def is_pytest_filename(filename: str) -> bool:
    base = filename.rsplit("/", 1)[-1]
    return base.endswith(".py") and (base.startswith("test_") or base.endswith("_test.py"))


def reconstruct_added_file(patch: str) -> str | None:
    """Reconstruct full file contents from a git unified diff patch of an added file."""
    if not patch:
        return None
    lines: list[str] = []
    for line in patch.splitlines():
        if line.startswith("@@ ") or line.startswith("\\ No newline"):
            continue
        if line.startswith("+"):
            lines.append(line[1:])
        elif line.startswith(" "):
            lines.append(line[1:])
    source = "\n".join(lines).strip()
    return (source + "\n") if source else None


def fetch_hf_page(dataset: str, config: str, split: str, offset: int, length: int) -> list[dict]:
    params = urllib.parse.urlencode(
        {
            "dataset": dataset,
            "config": config,
            "split": split,
            "offset": offset,
            "length": length,
        }
    )
    url = f"{HF_ROWS_URL}?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": "pytest-oracle-eval/0.1"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return [item["row"] for item in payload.get("rows", [])]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch a curated pytest sample from hao-li/AIDev.")
    parser.add_argument("--dataset", default="hao-li/AIDev")
    parser.add_argument("--config", default="pr_commit_details")
    parser.add_argument("--split", default="train")
    parser.add_argument("--target-files", type=int, default=15, help="Number of valid pytest files to collect.")
    parser.add_argument("--max-rows", type=int, default=2000, help="Maximum dataset rows to scan.")
    parser.add_argument("--out-dir", type=Path, default=Path("eval/aidev_sample"))
    parser.add_argument("--manifest", type=Path, default=Path("eval/aidev_labels.json"))
    args = parser.parse_args(argv)

    repo_root = Path(".").resolve()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    args.manifest.parent.mkdir(parents=True, exist_ok=True)

    stats = {
        "rows_scanned": 0,
        "skipped_non_added": 0,
        "skipped_non_pytest_name": 0,
        "skipped_empty_or_syntax_error": 0,
        "skipped_no_test_funcs": 0,
        "accepted_files": 0,
        "accepted_functions": 0,
    }
    saved_files: list[str] = []
    label_rows: list[dict] = []
    seen_pr_files: set[tuple[str, str]] = set()

    page_size = 100
    offset = 0
    while offset < args.max_rows and stats["accepted_files"] < args.target_files:
        try:
            rows = fetch_hf_page(args.dataset, args.config, args.split, offset, page_size)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            print(f"Fetch stopped at offset={offset}: {exc}")
            break
        if not rows:
            break

        for row in rows:
            stats["rows_scanned"] += 1
            if stats["accepted_files"] >= args.target_files:
                break

            status = str(row.get("status") or "")
            filename = str(row.get("filename") or "")
            pr_id = str(row.get("pr_id") or offset)
            patch = str(row.get("patch") or "")

            if status != "added":
                stats["skipped_non_added"] += 1
                continue
            if not is_pytest_filename(filename):
                stats["skipped_non_pytest_name"] += 1
                continue

            dedup_key = (pr_id, filename)
            if dedup_key in seen_pr_files:
                continue
            seen_pr_files.add(dedup_key)

            source = reconstruct_added_file(patch)
            if not source:
                stats["skipped_empty_or_syntax_error"] += 1
                continue
            try:
                ast.parse(source)
            except SyntaxError:
                stats["skipped_empty_or_syntax_error"] += 1
                continue

            base = filename.rsplit("/", 1)[-1]
            out_file = args.out_dir / f"pr_{pr_id}_{base}"
            out_file.write_text(source, encoding="utf-8")
            rel_posix = out_file.resolve().relative_to(repo_root).as_posix()

            extracted = extract_test_functions(repo_root, [rel_posix], None, [])
            if not extracted:
                out_file.unlink(missing_ok=True)
                stats["skipped_no_test_funcs"] += 1
                continue

            saved_files.append(rel_posix)
            stats["accepted_files"] += 1
            for fn in extracted:
                oracles, raw = evaluate_rules(fn)
                rep = score_function(fn, oracles, raw)
                draft_certain = sorted(
                    {"W06" if f.rule_id.startswith("W06") else f.rule_id for f in rep.findings if f.status == "certain"}
                )
                draft_unknown = sorted(
                    {"W06" if f.rule_id.startswith("W06") else f.rule_id for f in rep.findings if f.status == "unknown"}
                )
                label_rows.append(
                    {
                        "file": rel_posix,
                        "func_name": fn.qualname,
                        "pr_id": pr_id,
                        "source_filename": filename,
                        "certain_rules": [],
                        "unknown_rules": [],
                        "draft_predicted_certain": draft_certain,
                        "draft_predicted_unknown": draft_unknown,
                        "reviewed": False,
                    }
                )
                stats["accepted_functions"] += 1

        offset += page_size

    manifest_doc = {
        "target_f1": 0.75,
        "dataset": f"{args.dataset} ({args.config}/{args.split})",
        "sampling_stats": stats,
        "prod_files": [],
        "test_files": sorted(saved_files),
        "labels": label_rows,
    }
    args.manifest.write_text(json.dumps(manifest_doc, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2))
    print(f"Manifest template written to {args.manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
