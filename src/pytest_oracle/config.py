"""Configuration loaders for pyproject.toml and optional criteria.yaml."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

OutputFormat = Literal["rich", "json", "sarif", "md"]
CriteriaKind = Literal["normal", "boundary", "negative"]
OracleKind = Literal["value", "exception", "type_or_presence"]

VALID_FORMATS: frozenset[str] = frozenset({"rich", "json", "sarif", "md"})
DEFAULT_TEST_PATTERNS: tuple[str, ...] = ("tests/**/test_*.py", "tests/**/*_test.py")


class ConfigError(ValueError):
    """Raised when pyproject.toml or criteria.yaml cannot be parsed or validated."""


@dataclass(frozen=True, slots=True)
class OracleConfig:
    """Runtime configuration loaded from [tool.pytest_oracle] in pyproject.toml."""

    base_branch: str | None = None
    threshold: float = 50.0
    test_patterns: tuple[str, ...] = DEFAULT_TEST_PATTERNS
    criteria_file: str = "criteria.yaml"
    format: OutputFormat = "rich"


@dataclass(frozen=True, slots=True)
class CriterionSpec:
    """Single validated acceptance criterion from criteria.yaml."""

    id: str
    kind: CriteriaKind
    description: str
    oracle_kind: OracleKind
    tests: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CriteriaSpec:
    """Validated criteria.yaml document."""

    version: int
    criteria: tuple[CriterionSpec, ...]


def load_config(repo_root: Path) -> OracleConfig:
    """Load [tool.pytest_oracle] from pyproject.toml if present."""
    pyproject = repo_root / "pyproject.toml"
    if not pyproject.is_file():
        return OracleConfig()

    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Invalid pyproject.toml: {exc}") from exc

    tool_section = data.get("tool")
    if not isinstance(tool_section, dict):
        return OracleConfig()

    raw = tool_section.get("pytest_oracle")
    if raw is None:
        return OracleConfig()
    if not isinstance(raw, dict):
        raise ConfigError("[tool.pytest_oracle] must be a TOML table")

    base_branch = raw.get("base_branch")
    if base_branch is not None and (not isinstance(base_branch, str) or not base_branch.strip()):
        raise ConfigError("base_branch must be a non-empty string")

    threshold = raw.get("threshold", 50.0)
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
        raise ConfigError("threshold must be a number between 0 and 100")
    if not (0.0 <= float(threshold) <= 100.0):
        raise ConfigError("threshold must be between 0 and 100")

    raw_patterns = raw.get("test_patterns", list(DEFAULT_TEST_PATTERNS))
    if not isinstance(raw_patterns, list) or not all(isinstance(p, str) and p.strip() for p in raw_patterns):
        raise ConfigError("test_patterns must be a list of non-empty strings")

    criteria_file = raw.get("criteria_file", "criteria.yaml")
    if not isinstance(criteria_file, str) or not criteria_file.strip():
        raise ConfigError("criteria_file must be a non-empty string")

    fmt = raw.get("format", "rich")
    if not isinstance(fmt, str) or fmt not in VALID_FORMATS:
        raise ConfigError(f"format must be one of {sorted(VALID_FORMATS)}")

    return OracleConfig(
        base_branch=base_branch.strip() if isinstance(base_branch, str) else None,
        threshold=float(threshold),
        test_patterns=tuple(raw_patterns),
        criteria_file=criteria_file.strip(),
        format=fmt,  # type: ignore[arg-type]
    )


def load_criteria(path: Path) -> CriteriaSpec:
    """Load and validate criteria.yaml using lazy-imported PyYAML and Pydantic v2."""
    if not path.is_file():
        raise ConfigError(f"Criteria file not found: {path}")

    # Lazy import keeps zero-config mode fast and within NFR-03 RSS budget.
    try:
        import yaml
        from pydantic import BaseModel, ConfigDict, Field, ValidationError
    except ImportError as exc:
        raise ConfigError(f"Spec-driven mode requires PyYAML and Pydantic v2: {exc}") from exc

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"Invalid criteria.yaml: {exc}") from exc

    if not isinstance(raw, dict):
        raise ConfigError("criteria.yaml root must be a YAML mapping")

    class _CriterionModel(BaseModel):
        model_config = ConfigDict(extra="forbid")
        id: str = Field(min_length=1)
        kind: CriteriaKind
        description: str = Field(min_length=1)
        oracle_kind: OracleKind
        tests: list[str] = Field(default_factory=list)

    class _CriteriaFileModel(BaseModel):
        model_config = ConfigDict(extra="forbid")
        version: Literal[1]
        criteria: list[_CriterionModel] = Field(min_length=1)

    try:
        parsed = _CriteriaFileModel.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"Invalid criteria.yaml schema: {exc}") from exc

    seen_ids: set[str] = set()
    items: list[CriterionSpec] = []
    for item in parsed.criteria:
        if item.id in seen_ids:
            raise ConfigError(f"Duplicate criterion id in criteria.yaml: {item.id}")
        seen_ids.add(item.id)
        items.append(
            CriterionSpec(
                id=item.id,
                kind=item.kind,
                description=item.description,
                oracle_kind=item.oracle_kind,
                tests=tuple(item.tests),
            )
        )

    return CriteriaSpec(version=parsed.version, criteria=tuple(items))
