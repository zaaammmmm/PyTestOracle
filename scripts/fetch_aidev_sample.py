"""Fetch a curated, AST-valid pytest sample from Python repos in `hao-li/AIDev`.

Uses Python stdlib `urllib.request` only (zero extra dependencies, avoids 11.8 GB parquet):
  1. Queries Hugging Face Datasets Server (`hao-li/AIDev`, config=`repository`, split=`train`)
     for repositories with `language == "Python"`.
  2. Inspects recent PRs on those repositories via the public GitHub REST API, prioritizing
     PRs with AI coding agent signals (Copilot, Codex, Claude, Cursor, Devin, Jules, bot/agent)
     and downloading added `test_*.py` / `*_test.py` files.
  3. Validates each file with `ast.parse()` (Python 3.11+) and `extract_test_functions()`.
  4. Saves files under `eval/aidev_sample/` and writes a ground-truth template to `eval/aidev_labels.json`.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from pytest_oracle.extractor import extract_test_functions
from pytest_oracle.rules import evaluate_rules
from pytest_oracle.scorer import score_function

HF_ROWS_URL = "https://datasets-server.huggingface.co/rows"
GH_API_URL = "https://api.github.com"
AGENT_SIGNALS: tuple[str, ...] = (
    "copilot",
    "codex",
    "claude",
    "cursor",
    "devin",
    "jules",
    "swe-agent",
    "openai",
    "anthropic",
)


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


def _http_json(url: str, *, github: bool = False) -> object:
    headers = {"User-Agent": "pytest-oracle-eval/0.1"}
    if github:
        headers["Accept"] = "application/vnd.github+json"
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _detect_agent_signal(pr: dict) -> str | None:
    haystack = " ".join(
        [
            str((pr.get("user") or {}).get("login") or ""),
            str(pr.get("title") or ""),
            str((pr.get("head") or {}).get("ref") or ""),
            str(pr.get("body") or "")[:400],
        ]
    ).lower()
    for sig in AGENT_SIGNALS:
        if sig in haystack:
            return sig
    return None


def fetch_python_repos(dataset: str, max_repos: int, *, repo_offset: int = 0) -> list[str]:
    repos: list[str] = []
    skipped = 0
    offset = 0
    while len(repos) < max_repos and offset < 1000:
        params = urllib.parse.urlencode(
            {"dataset": dataset, "config": "repository", "split": "train", "offset": offset, "length": 100}
        )
        payload = _http_json(f"{HF_ROWS_URL}?{params}")
        rows = payload.get("rows", []) if isinstance(payload, dict) else []
        if not rows:
            break
        for item in rows:
            row = item.get("row", {})
            if row.get("language") == "Python" and row.get("full_name"):
                if skipped < repo_offset:
                    skipped += 1
                    continue
                repos.append(str(row["full_name"]))
                if len(repos) >= max_repos:
                    break
        offset += 100
    return repos


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch a curated pytest sample from hao-li/AIDev Python repos.")
    parser.add_argument("--dataset", default="hao-li/AIDev")
    parser.add_argument("--target-files", type=int, default=10, help="Number of valid pytest files to collect.")
    parser.add_argument("--max-repos", type=int, default=20, help="Maximum AIDev Python repositories to inspect.")
    parser.add_argument("--repo-offset", type=int, default=0, help="Skip the first N Python repos already scanned.")
    parser.add_argument(
        "--append",
        action="store_true",
        help="Merge newly fetched files into existing manifest instead of overwriting.",
    )
    parser.add_argument("--out-dir", type=Path, default=Path("eval/aidev_sample"))
    parser.add_argument("--manifest", type=Path, default=Path("eval/aidev_labels.json"))
    args = parser.parse_args(argv)

    repo_root = Path(".").resolve()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    args.manifest.parent.mkdir(parents=True, exist_ok=True)

    stats = {
        "repo_offset": args.repo_offset,
        "repos_scanned": 0,
        "prs_scanned": 0,
        "agent_prs_found": 0,
        "skipped_non_added": 0,
        "skipped_non_pytest_name": 0,
        "skipped_empty_or_syntax_error": 0,
        "skipped_no_test_funcs": 0,
        "accepted_files": 0,
        "accepted_functions": 0,
    }
    saved_files: list[str] = []
    label_rows: list[dict] = []
    existing_files: set[str] = set()
    if args.append and args.manifest.is_file():
        prev = json.loads(args.manifest.read_text(encoding="utf-8"))
        saved_files = list(prev.get("test_files", []))
        label_rows = list(prev.get("labels", []))
        existing_files = set(saved_files)

    repos = fetch_python_repos(args.dataset, args.max_repos, repo_offset=args.repo_offset)
    for full_name in repos:
        if stats["accepted_files"] >= args.target_files:
            break
        stats["repos_scanned"] += 1
        try:
            prs = _http_json(f"{GH_API_URL}/repos/{full_name}/pulls?state=all&per_page=15", github=True)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            print(f"Skipping repo {full_name}: {exc}")
            continue
        if not isinstance(prs, list):
            continue

        # Prefer PRs with explicit AI coding agent signals first.
        ranked = sorted(prs, key=lambda p: 0 if _detect_agent_signal(p) else 1)
        for pr in ranked:
            if stats["accepted_files"] >= args.target_files:
                break
            agent_sig = _detect_agent_signal(pr)
            stats["prs_scanned"] += 1
            if not agent_sig:
                continue
            stats["agent_prs_found"] += 1

            pr_num = pr.get("number")
            pr_url = str(pr.get("html_url") or "")
            try:
                files = _http_json(f"{GH_API_URL}/repos/{full_name}/pulls/{pr_num}/files?per_page=30", github=True)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
                continue
            if not isinstance(files, list):
                continue

            for fobj in files:
                if stats["accepted_files"] >= args.target_files:
                    break
                filename = str(fobj.get("filename") or "")
                if fobj.get("status") != "added":
                    stats["skipped_non_added"] += 1
                    continue
                if not is_pytest_filename(filename):
                    stats["skipped_non_pytest_name"] += 1
                    continue

                source = reconstruct_added_file(str(fobj.get("patch") or ""))
                if not source:
                    stats["skipped_empty_or_syntax_error"] += 1
                    continue
                try:
                    ast.parse(source)
                except SyntaxError:
                    stats["skipped_empty_or_syntax_error"] += 1
                    continue

                safe_repo = full_name.replace("/", "_")
                base = filename.rsplit("/", 1)[-1]
                out_file = args.out_dir / f"{safe_repo}_pr{pr_num}_{base}"
                rel_posix = out_file.resolve().relative_to(repo_root).as_posix()
                if rel_posix in existing_files:
                    continue
                out_file.write_text(source, encoding="utf-8")

                extracted = extract_test_functions(repo_root, [rel_posix], None, [])
                if not extracted:
                    out_file.unlink(missing_ok=True)
                    stats["skipped_no_test_funcs"] += 1
                    continue

                existing_files.add(rel_posix)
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
                            "repo": full_name,
                            "pr_number": pr_num,
                            "pr_url": pr_url,
                            "agent_signal": agent_sig,
                            "source_filename": filename,
                            "certain_rules": [],
                            "unknown_rules": [],
                            "draft_predicted_certain": draft_certain,
                            "draft_predicted_unknown": draft_unknown,
                            "reviewed": False,
                        }
                    )
                    stats["accepted_functions"] += 1

    manifest_doc = {
        "target_f1": 0.75,
        "dataset": f"{args.dataset} (repository -> GitHub agent PR files)",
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
