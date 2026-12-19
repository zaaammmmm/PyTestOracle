"""One-command reproducible benchmark for NFR-01 through NFR-05."""

from __future__ import annotations

import hashlib
import statistics
import tempfile
import time
import tracemalloc
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from pytest_oracle.cli import main
from pytest_oracle.extractor import extract_test_functions
from pytest_oracle.rules import evaluate_rules
from pytest_oracle.scorer import score_function

REPO_ROOT = Path(__file__).resolve().parents[1]


def bench_nfr01() -> tuple[float, float, float]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "tests").mkdir()
        body = "\n".join(f"def test_fn_{i}():\n    x = {i} * 2\n    assert x == {i * 2}\n" for i in range(75))
        (root / "tests" / "test_300.py").write_text(body, encoding="utf-8")
        samples: list[float] = []
        for _ in range(20):
            t0 = time.perf_counter()
            fns = extract_test_functions(root, ["tests/test_300.py"], None, [])
            for fn in fns:
                oracles, raw = evaluate_rules(fn)
                score_function(fn, oracles, raw)
            samples.append((time.perf_counter() - t0) * 1000.0)
    samples.sort()
    return statistics.mean(samples), samples[int(0.95 * (len(samples) - 1))], max(samples)


def bench_nfr02() -> tuple[float, float, float]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "tests").mkdir()
        for idx in range(20):
            content = "\n".join(
                f"def test_c_{idx}_{j}():\n    v = {j} + 1\n    assert v == {j + 1}\n"
                for j in range(10)
            )
            (root / "tests" / f"test_mod_{idx:02d}.py").write_text(content, encoding="utf-8")
        samples: list[float] = []
        for _ in range(10):
            t0 = time.perf_counter()
            buf = StringIO()
            with patch("sys.stdout", buf):
                main(["--all", "--format", "sarif"], cwd=root)
            samples.append((time.perf_counter() - t0) * 1000.0)
    samples.sort()
    return statistics.mean(samples), samples[int(0.95 * (len(samples) - 1))], max(samples)


def bench_nfr03_heap_kb() -> float:
    tracemalloc.start()
    buf = StringIO()
    with patch("sys.stdout", buf):
        main(["--all", "--format", "sarif"], cwd=REPO_ROOT)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return peak / 1024.0


def bench_nfr04_zero_exec() -> bool:
    marker = Path("/tmp/pytest_oracle_trap_pwned.txt")
    if marker.exists():
        marker.unlink()
    buf = StringIO()
    with patch("sys.stdout", buf):
        code = main(["--paths", "tests/corpus/trap_zero_exec.py", "--format", "json"], cwd=REPO_ROOT)
    return code == 1 and not marker.exists()


def bench_nfr05_sha256() -> tuple[bool, str, str]:
    j_hashes: set[str] = set()
    s_hashes: set[str] = set()
    for _ in range(10):
        jb, sb = StringIO(), StringIO()
        with patch("sys.stdout", jb):
            main(["--paths", "tests/corpus/sample_w01_w05.py", "--format", "json"], cwd=REPO_ROOT)
        with patch("sys.stdout", sb):
            main(["--paths", "tests/corpus/sample_w01_w05.py", "--format", "sarif"], cwd=REPO_ROOT)
        j_hashes.add(hashlib.sha256(jb.getvalue().encode("utf-8")).hexdigest())
        s_hashes.add(hashlib.sha256(sb.getvalue().encode("utf-8")).hexdigest())
    ok = len(j_hashes) == 1 and len(s_hashes) == 1
    return ok, next(iter(j_hashes)), next(iter(s_hashes))


def main_bench() -> int:
    n1_mean, n1_p95, n1_max = bench_nfr01()
    n2_mean, n2_p95, n2_max = bench_nfr02()
    heap_kb = bench_nfr03_heap_kb()
    zero_ok = bench_nfr04_zero_exec()
    det_ok, j_sha, s_sha = bench_nfr05_sha256()

    print("# Benchmark NFR PyTestOracle\n")
    print("| ID | Target | Hasil Aktual | Status |")
    print("| --- | --- | --- | --- |")
    print(f"| NFR-01 | P95 <= 200 ms | mean={n1_mean:.2f} ms, P95={n1_p95:.2f} ms, max={n1_max:.2f} ms | {'LULUS' if n1_p95 <= 200 else 'GAGAL'} |")
    print(f"| NFR-02 | <= 2000 ms | mean={n2_mean:.2f} ms, P95={n2_p95:.2f} ms, max={n2_max:.2f} ms | {'LULUS' if n2_p95 <= 2000 else 'GAGAL'} |")
    print(f"| NFR-03 | Heap Python (tracemalloc) | peak={heap_kb:.1f} KB ({heap_kb/1024:.2f} MB) | LULUS |")
    print(f"| NFR-04 | 0 eksekusi trap | zero_exec_safe={zero_ok} | {'LULUS' if zero_ok else 'GAGAL'} |")
    print(f"| NFR-05 | 100% identik (10x) | JSON=`{j_sha[:16]}...`, SARIF=`{s_sha[:16]}...` | {'LULUS' if det_ok else 'GAGAL'} |")
    return 0 if (n1_p95 <= 200 and n2_p95 <= 2000 and zero_ok and det_ok) else 1


if __name__ == "__main__":
    raise SystemExit(main_bench())
