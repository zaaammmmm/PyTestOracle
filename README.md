# PyTestOracle (`pytest-oracle`)

Zero-execution static analyzer for test oracle weakness (**W01–W08**) in Python `pytest` unit tests.

Built with Python 3.11+ standard `ast` and `git diff` — never imports or executes target repository code and never calls an LLM.

## Installation

From GitHub:

```bash
pip install git+https://github.com/zaaammmmm/PyTestOracle.git
# or isolated global CLI:
pipx install git+https://github.com/zaaammmmm/PyTestOracle.git
```

Local development:

```bash
pip install -e ".[dev]"
```

## Quick Start (Zero-Argument Smart CLI)

Run inside any Git repository:

```bash
pytest-oracle
```

`pytest-oracle` automatically finds the Git root, resolves `merge-base` against `main`/`master`, inspects changed and untracked `test_*.py` files, pairs them with changed production symbols, and computes `[OWI_min, OWI_max]` per test function.

### Common Options

```bash
pytest-oracle --format json --output report.json
pytest-oracle --format sarif --output results.sarif
pytest-oracle --format md --output report.md
pytest-oracle --cached                     # staged changes only (pre-commit)
pytest-oracle --all                        # scan all tests without git diff
pytest-oracle --base origin/main           # override git base ref
pytest-oracle --criteria criteria.yaml     # enable spec-driven mode (W08)
pytest-oracle --threshold 50               # fail gate when OWI_min >= threshold
pytest-oracle --version                    # print installed version
```

## Rules (W01–W08)

| Rule | Type | Weight `[W, C]` | Summary |
| --- | --- | --- | --- |
| `W01` | Binary | `[70, 70]` | No oracle (`assert`, `pytest.raises/warns`, `*.assert_*()`, conditional `pytest.fail`) |
| `W02` | Proportional | `[65, 65]` | Truthy constant, non-empty tuple `assert (cond, msg)`, or identical literal compare |
| `W03` | Proportional | `[25, 30]` | Shallow check (`is not None`, `isinstance`, `len(x) > 0`, bare var, broad `raises(Exception)`) |
| `W04` | Binary | `[40, 40]` | Changed production target called without checking its return value or state |
| `W05` | Proportional | `[35, 35]` | Tautological comparison (`ast.dump(left) == ast.dump(right)`) |
| `W06a/b/c` | Binary subrules | `[50/50/30, 50]` | Uncalled `mock.assert_called*`, patching the changed target itself, or mock-only on non-void target |
| `W07` | Proportional | `[65, 65]` | Oracle swallowed inside `try/except` without re-raise or `contextlib.suppress` |
| `W08` | Suite-level | Non-OWI | Uncovered `boundary`/`negative` acceptance criteria in Spec-Driven mode (`skipped` in Zero-Config) |

## Configuration

Optional `[tool.pytest_oracle]` table in `pyproject.toml`:

```toml
[tool.pytest_oracle]
base_branch = "main"
threshold = 50
test_patterns = ["tests/**/test_*.py", "tests/**/*_test.py"]
criteria_file = "criteria.yaml"
format = "rich"
```

Optional `criteria.yaml` (activates Spec-Driven mode):

```yaml
version: 1
criteria:
  - id: AC-01
    kind: normal
    description: "10% discount on valid price"
    oracle_kind: value
    tests: ["test_discount_valid"]
  - id: AC-02
    kind: negative
    description: "Negative price raises ValueError"
    oracle_kind: exception
```

Tests can also link criteria via `@pytest.mark.criteria("AC-02")`.

## Pre-commit Hook

Add to `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/zaaammmmm/PyTestOracle
    rev: main
    hooks:
      - id: pytest-oracle
```

## GitHub Actions (SARIF v2.1.0)

See [`.github/workflows/pytest-oracle.yml`](.github/workflows/pytest-oracle.yml). For external repositories, replace `pip install .` with `pip install git+https://github.com/zaaammmmm/PyTestOracle.git` and keep `fetch-depth: 0` on `actions/checkout` so `git merge-base` resolves cleanly.

## Exit Codes

- `0`: All analyzed functions have `OWI_min < threshold` and no `boundary`/`negative` W08 criteria are `uncovered` (`unknown` findings emit warnings only).
- `1`: Policy gate violated (`OWI_min >= threshold` or `boundary`/`negative` W08 `uncovered`).
- `2`: Usage, Git, `SyntaxError`, or config/YAML validation error.

## Scope & Limitations

- `--all` and `--paths` do not diff production code, so target-pairing rules (`W04`, `W06b`, `W06c`) only run in Git-diff mode.
- Helper resolution is 1-level within the same file/class; assertions inside `conftest.py` or external helper modules are not followed.
- `unittest.TestCase` classes are reported as `unknown` (`W01`) rather than failing the gate.
- Repositories using non-default test directories or base branches (other than `main`/`master`/`develop`) should set `test_patterns` and `base_branch` in `[tool.pytest_oracle]`.
