"""PyTestOracle: static analyzer for test oracle weakness in Python pytest suites."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("pytest-oracle")
except PackageNotFoundError:  # pragma: no cover - fallback for uninstalled source trees
    __version__ = "0.1.0"
