"""Git repository discovery, unified diff parsing, and changed-file collection."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

GIT_TIMEOUT_SECONDS = 10
DEFAULT_BASE_CANDIDATES: tuple[str, ...] = (
    "main",
    "master",
    "origin/main",
    "origin/master",
    "develop",
    "origin/develop",
)
SKIP_DIRS: frozenset[str] = frozenset({".git", ".venv", "venv", "__pycache__", ".pytest_cache", "node_modules"})

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


class GitError(RuntimeError):
    """Raised when a Git command fails, times out, or runs outside a Git repository."""


def _run_git(args: list[str], cwd: Path, timeout: int = GIT_TIMEOUT_SECONDS) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-c", "core.quotepath=false", "-c", "diff.mnemonicPrefix=false", *args],
            cwd=cwd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitError("git executable not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git command timed out after {timeout}s: {' '.join(args)}") from exc


def find_git_root(cwd: Path) -> Path:
    """Return the top-level Git repository path for cwd, or raise GitError."""
    proc = _run_git(["rev-parse", "--show-toplevel"], cwd=cwd)
    if proc.returncode != 0:
        detail = proc.stderr.strip() or "not a git repository"
        raise GitError(f"Git repository not found from {cwd}: {detail}")
    return Path(proc.stdout.strip()).resolve()


def _ref_exists(repo_root: Path, ref: str) -> bool:
    proc = _run_git(["rev-parse", "--verify", "--quiet", ref], cwd=repo_root)
    return proc.returncode == 0


def _merge_base(repo_root: Path, ref: str) -> str | None:
    proc = _run_git(["merge-base", ref, "HEAD"], cwd=repo_root)
    if proc.returncode != 0:
        return None
    sha = proc.stdout.strip()
    return sha or None


def resolve_base_ref(repo_root: Path, explicit_base: str | None = None) -> tuple[str, str | None]:
    """Resolve (display_label, diff_target_sha_or_ref) for diffing against the working tree."""
    has_head = _ref_exists(repo_root, "HEAD")

    if explicit_base:
        if not _ref_exists(repo_root, explicit_base):
            raise GitError(f"Invalid --base reference: {explicit_base}")
        if has_head:
            mb = _merge_base(repo_root, explicit_base)
            return explicit_base, (mb or explicit_base)
        return explicit_base, explicit_base

    if not has_head:
        return "EMPTY", None

    head_sha = _run_git(["rev-parse", "HEAD"], cwd=repo_root).stdout.strip()
    for candidate in DEFAULT_BASE_CANDIDATES:
        if not _ref_exists(repo_root, candidate):
            continue
        mb = _merge_base(repo_root, candidate)
        if mb and mb != head_sha:
            return candidate, mb
        # Directly on the default branch: diff working tree against HEAD.
        return candidate, "HEAD"

    return "HEAD", "HEAD"


def parse_unified_diff(diff_text: str) -> dict[str, set[int]]:
    """Parse `git diff -U0` output into {relative_posix_path: {1-based changed line numbers}}."""
    changed: dict[str, set[int]] = {}
    current_file: str | None = None

    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            path_part = line[4:].strip()
            if path_part == "/dev/null":
                current_file = None
            elif path_part.startswith("b/"):
                current_file = path_part[2:]
            else:
                current_file = path_part
            continue

        if current_file is None or not line.startswith("@@ "):
            continue

        match = _HUNK_RE.match(line)
        if not match:
            continue
        start = int(match.group(1))
        count = int(match.group(2)) if match.group(2) is not None else 1
        if count <= 0:
            continue
        changed.setdefault(current_file, set()).update(range(start, start + count))

    return dict(sorted(changed.items()))


def _count_file_lines(path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    if not text:
        return 0
    return len(text.splitlines())


def collect_changed_lines(
    repo_root: Path,
    base_ref: str | None = None,
    *,
    cached: bool = False,
) -> tuple[str, dict[str, set[int]]]:
    """Collect changed/added line numbers per relative POSIX file path.

    Includes committed branch changes, staged + unstaged edits, and untracked `.py` files
    (unless `cached=True`, which inspects staged changes only for pre-commit hooks).
    """
    if cached:
        proc = _run_git(["diff", "--cached", "-U0", "--no-color", "--no-ext-diff"], cwd=repo_root)
        if proc.returncode != 0:
            raise GitError(proc.stderr.strip() or "git diff --cached failed")
        return "HEAD (cached)", parse_unified_diff(proc.stdout)

    label, target = resolve_base_ref(repo_root, explicit_base=base_ref)
    changed: dict[str, set[int]] = {}

    if target is not None:
        proc = _run_git(["diff", "-U0", "--no-color", "--no-ext-diff", target], cwd=repo_root)
        if proc.returncode != 0:
            raise GitError(proc.stderr.strip() or f"git diff {target} failed")
        changed.update(parse_unified_diff(proc.stdout))

    untracked_proc = _run_git(["ls-files", "--others", "--exclude-standard"], cwd=repo_root)
    if untracked_proc.returncode == 0:
        for raw_rel in untracked_proc.stdout.splitlines():
            rel = raw_rel.strip().replace("\\", "/")
            if not rel.endswith(".py"):
                continue
            full_path = repo_root / rel
            if not full_path.is_file():
                continue
            n_lines = _count_file_lines(full_path)
            if n_lines > 0:
                changed.setdefault(rel, set()).update(range(1, n_lines + 1))

    return label, dict(sorted(changed.items()))


@lru_cache(maxsize=64)
def _compile_glob(pattern: str) -> re.Pattern[str]:
    """Compile a POSIX glob (`**/`, `**`, `*`, `?`) into a full-match anchored regex."""
    parts: list[str] = ["^"]
    i = 0
    n = len(pattern)
    while i < n:
        if pattern.startswith("**/", i):
            parts.append("(?:.+/)?")
            i += 3
        elif pattern.startswith("**", i):
            parts.append(".*")
            i += 2
        elif pattern[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(pattern[i]))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


def matches_pattern(posix_path: str, pattern: str) -> bool:
    """Match a relative POSIX path against a glob pattern supporting `**`."""
    return _compile_glob(pattern).match(posix_path) is not None


def filter_test_files(paths: Iterable[str], patterns: tuple[str, ...]) -> list[str]:
    """Return deterministically sorted relative POSIX paths matching any test pattern."""
    matched = [
        p for p in paths
        if p.endswith(".py") and any(matches_pattern(p, pat) for pat in patterns)
    ]
    return sorted(set(matched))


def list_all_test_files(repo_root: Path, patterns: tuple[str, ...]) -> list[str]:
    """Walk repo_root and return all relative POSIX test file paths matching patterns."""
    found: list[str] = []
    for path in repo_root.rglob("*.py"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        rel = path.relative_to(repo_root).as_posix()
        if any(matches_pattern(rel, pat) for pat in patterns):
            found.append(rel)
    return sorted(set(found))
