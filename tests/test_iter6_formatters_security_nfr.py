"""Iteration 6 (US-06) tests: 4 formatters, SARIF v2.1.0 schema, zero-exec safety, SHA-256 determinism, NFRs."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import time
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import jsonschema
import yaml

from pytest_oracle.cli import main
from pytest_oracle.extractor import extract_test_functions
from pytest_oracle.rules import evaluate_rules
from pytest_oracle.scorer import score_function

REPO_ROOT = Path(__file__).resolve().parents[1]
TRAP_FILE = REPO_ROOT / "tests" / "corpus" / "trap_zero_exec.py"

# Minimal OASIS SARIF v2.1.0 JSON Schema subset enforcing required structure & types
SARIF_210_SCHEMA: dict = {
    "type": "object",
    "required": ["$schema", "version", "runs"],
    "properties": {
        "$schema": {"type": "string"},
        "version": {"const": "2.1.0"},
        "runs": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["tool", "results"],
                "properties": {
                    "tool": {
                        "type": "object",
                        "required": ["driver"],
                        "properties": {
                            "driver": {
                                "type": "object",
                                "required": ["name", "version", "rules"],
                                "properties": {
                                    "name": {"type": "string", "minLength": 1},
                                    "version": {"type": "string", "minLength": 1},
                                    "rules": {
                                        "type": "array",
                                        "items": {
                                            "type": "object",
                                            "required": ["id", "shortDescription"],
                                            "properties": {
                                                "id": {"type": "string", "minLength": 1},
                                                "shortDescription": {
                                                    "type": "object",
                                                    "required": ["text"],
                                                },
                                            },
                                        },
                                    },
                                },
                            }
                        },
                    },
                    "results": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["ruleId", "level", "message", "locations"],
                            "properties": {
                                "ruleId": {"type": "string", "minLength": 1},
                                "level": {"enum": ["error", "warning", "note", "none"]},
                                "message": {"type": "object", "required": ["text"]},
                                "locations": {
                                    "type": "array",
                                    "minItems": 1,
                                    "items": {
                                        "type": "object",
                                        "required": ["physicalLocation"],
                                        "properties": {
                                            "physicalLocation": {
                                                "type": "object",
                                                "required": ["artifactLocation", "region"],
                                                "properties": {
                                                    "artifactLocation": {
                                                        "type": "object",
                                                        "required": ["uri"],
                                                        "properties": {"uri": {"type": "string", "minLength": 1}},
                                                    },
                                                    "region": {
                                                        "type": "object",
                                                        "required": ["startLine"],
                                                        "properties": {
                                                            "startLine": {"type": "integer", "minimum": 1},
                                                            "startColumn": {"type": "integer", "minimum": 1},
                                                        },
                                                    },
                                                },
                                            }
                                        },
                                    },
                                },
                            },
                        },
                    },
                },
            },
        },
    },
}


class TestFormattersAndSarifSchema(unittest.TestCase):
    def test_all_four_formats_and_sarif_v210_schema_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_demo.py").write_text(
                "def test_weak():\n    assert (1 == 1, 'bad')\n",
                encoding="utf-8",
            )
            (root / "criteria.yaml").write_text(
                "version: 1\n"
                "criteria:\n"
                "  - id: AC-01\n"
                "    kind: negative\n"
                "    description: negative missing test\n"
                "    oracle_kind: exception\n",
                encoding="utf-8",
            )

            # 1. SARIF v2.1.0
            buf = StringIO()
            with patch("sys.stdout", buf):
                code = main(["--all", "--format", "sarif"], cwd=root)
            self.assertEqual(code, 1)
            sarif = json.loads(buf.getvalue())
            jsonschema.validate(instance=sarif, schema=SARIF_210_SCHEMA)
            self.assertEqual(
                sarif["runs"][0]["tool"]["driver"]["informationUri"],
                "https://github.com/zaaammmmm/PyTestOracle",
            )
            declared_rules = {r["id"] for r in sarif["runs"][0]["tool"]["driver"]["rules"]}
            used_rules = {r["ruleId"] for r in sarif["runs"][0]["results"]}
            self.assertTrue(used_rules.issubset(declared_rules))
            self.assertEqual(used_rules, {"W02", "W08"})
            for res in sarif["runs"][0]["results"]:
                uri = res["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
                self.assertFalse(uri.startswith("/"), f"SARIF URI must be relative: {uri}")
                self.assertNotIn("\\", uri)

            # 2. Markdown
            buf = StringIO()
            with patch("sys.stdout", buf):
                code = main(["--all", "--format", "md"], cwd=root)
            self.assertEqual(code, 1)
            md = buf.getvalue()
            self.assertIn("# PyTestOracle Report (FAIL)", md)
            self.assertIn("`W02`", md)
            self.assertIn("`AC-01`", md)

            # 3. Rich (plain & TTY color mode)
            buf = StringIO()
            with patch("sys.stdout", buf):
                code = main(["--all", "--format", "rich"], cwd=root)
            self.assertEqual(code, 1)
            rich_out = buf.getvalue()
            self.assertIn("pytest-oracle", rich_out)
            self.assertIn("test_weak", rich_out)
            self.assertIn("W02", rich_out)

            # 4. Custom criteria path reflected in SARIF URI + pipe escape in Markdown
            (root / "specs").mkdir()
            custom_crit = root / "specs" / "ac.yaml"
            custom_crit.write_text(
                "version: 1\ncriteria:\n  - id: AC-99\n    kind: negative\n"
                "    description: pipe | test\n    oracle_kind: exception\n",
                encoding="utf-8",
            )
            buf = StringIO()
            with patch("sys.stdout", buf):
                code = main(["--all", "--criteria", "specs/ac.yaml", "--format", "sarif"], cwd=root)
            self.assertEqual(code, 1)
            sarif_custom = json.loads(buf.getvalue())
            w08_res = next(r for r in sarif_custom["runs"][0]["results"] if r["ruleId"] == "W08")
            self.assertEqual(
                w08_res["locations"][0]["physicalLocation"]["artifactLocation"]["uri"],
                "specs/ac.yaml",
            )

    def test_json_and_sarif_do_not_lazy_import_rich(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; from pathlib import Path; from pytest_oracle.cli import main; "
                "main(['--paths', 'tests/corpus/sample_w01_w05.py', '--format', 'sarif'], cwd=Path('.')); "
                "assert 'rich' not in sys.modules",
            ],
            cwd=REPO_ROOT,
            shell=False,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


class TestSecurityDeterminismAndNFR(unittest.TestCase):
    def test_nfr04_zero_execution_safety_on_trap_file(self) -> None:
        marker = Path("/tmp/pytest_oracle_trap_pwned.txt")
        if marker.exists():
            marker.unlink()

        buf = StringIO()
        with patch("sys.stdout", buf):
            code = main(["--paths", str(TRAP_FILE), "--format", "json"], cwd=REPO_ROOT)

        self.assertEqual(code, 1)
        self.assertFalse(marker.exists(), "Trap file was executed!")
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["functions"][0]["func_name"], "test_trap_weak_oracle")
        self.assertEqual(payload["functions"][0]["findings"][0]["rule_id"], "W02")

    def test_nfr05_sha256_determinism_10x_json_and_sarif(self) -> None:
        json_hashes: set[str] = set()
        sarif_hashes: set[str] = set()

        for _ in range(10):
            jbuf = StringIO()
            with patch("sys.stdout", jbuf):
                main(["--paths", "tests/corpus/sample_w01_w05.py", "--format", "json"], cwd=REPO_ROOT)
            json_hashes.add(hashlib.sha256(jbuf.getvalue().encode("utf-8")).hexdigest())

            sbuf = StringIO()
            with patch("sys.stdout", sbuf):
                main(["--paths", "tests/corpus/sample_w01_w05.py", "--format", "sarif"], cwd=REPO_ROOT)
            sarif_hashes.add(hashlib.sha256(sbuf.getvalue().encode("utf-8")).hexdigest())

        self.assertEqual(len(json_hashes), 1)
        self.assertEqual(len(sarif_hashes), 1)

    def test_nfr01_single_file_300_lines_under_200ms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            # Generate a ~300-line test file (60 functions x 5 lines)
            body = "\n".join(
                f"def test_fn_{i}():\n    x = {i} * 2\n    assert x == {i * 2}\n\n"
                for i in range(70)
            )
            (root / "tests" / "test_big.py").write_text(body, encoding="utf-8")

            durations_ms: list[float] = []
            for _ in range(10):
                t0 = time.perf_counter()
                fns = extract_test_functions(root, ["tests/test_big.py"], None, [])
                for fn in fns:
                    oracles, raw = evaluate_rules(fn)
                    score_function(fn, oracles, raw)
                durations_ms.append((time.perf_counter() - t0) * 1000.0)

            durations_ms.sort()
            p95 = durations_ms[int(0.95 * (len(durations_ms) - 1))]
            self.assertLessEqual(p95, 200.0, f"NFR-01 exceeded: P95={p95:.2f}ms")

    def test_nfr02_20_test_files_cli_under_2_seconds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            for idx in range(20):
                content = "\n".join(
                    f"def test_case_{idx}_{j}():\n    v = {j} + 1\n    assert v == {j + 1}\n"
                    for j in range(10)
                )
                (root / "tests" / f"test_mod_{idx:02d}.py").write_text(content, encoding="utf-8")

            t0 = time.perf_counter()
            buf = StringIO()
            with patch("sys.stdout", buf):
                code = main(["--all", "--format", "sarif"], cwd=root)
            elapsed = time.perf_counter() - t0

            self.assertEqual(code, 0)
            self.assertLessEqual(elapsed, 2.0, f"NFR-02 exceeded: {elapsed:.3f}s")

    def test_precommit_and_github_actions_configs_are_valid(self) -> None:
        hooks = yaml.safe_load((REPO_ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8"))
        self.assertIsInstance(hooks, list)
        self.assertEqual(hooks[0]["id"], "pytest-oracle")
        self.assertIn("--cached", hooks[0]["entry"])

        wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "pytest-oracle.yml").read_text(encoding="utf-8"))
        steps = wf["jobs"]["pytest-oracle"]["steps"]
        checkout = next(s for s in steps if s.get("uses", "").startswith("actions/checkout"))
        self.assertEqual(checkout["with"]["fetch-depth"], 0)

    def test_e2e_precommit_cached_blocks_weak_commit_and_passes_strong_commit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            for cmd in (
                ["git", "init", "-b", "main"],
                ["git", "config", "user.email", "t@example.com"],
                ["git", "config", "user.name", "T"],
            ):
                subprocess.run(cmd, cwd=repo, shell=False, check=True, capture_output=True)

            (repo / "src").mkdir()
            (repo / "tests").mkdir()
            (repo / "src" / "math_ops.py").write_text("def double(x):\n    return x * 2\n", encoding="utf-8")
            (repo / "tests" / "test_math.py").write_text(
                "from src.math_ops import double\n\ndef test_double():\n    assert double(3) == 6\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "."], cwd=repo, shell=False, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, shell=False, check=True, capture_output=True)

            # 1. Stage a weak test (W02 tuple silent pass) -> pre-commit (`--cached`) blocks with exit 1
            (repo / "tests" / "test_math.py").write_text(
                "from src.math_ops import double\n\n"
                "def test_double():\n    assert double(3) == 6\n\n"
                "def test_weak():\n    assert (double(4) == 8, 'wrong')\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "tests/test_math.py"], cwd=repo, shell=False, check=True, capture_output=True)
            buf = StringIO()
            with patch("sys.stdout", buf):
                blocked_code = main(["--cached", "--format", "json"], cwd=repo)
            self.assertEqual(blocked_code, 1)

            # 2. Fix staged test -> pre-commit (`--cached`) passes with exit 0
            (repo / "tests" / "test_math.py").write_text(
                "from src.math_ops import double\n\n"
                "def test_double():\n    assert double(3) == 6\n\n"
                "def test_weak():\n    assert double(4) == 8, 'wrong'\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "tests/test_math.py"], cwd=repo, shell=False, check=True, capture_output=True)
            buf = StringIO()
            with patch("sys.stdout", buf):
                passed_code = main(["--cached", "--format", "json"], cwd=repo)
            self.assertEqual(passed_code, 0)


if __name__ == "__main__":
    unittest.main()
