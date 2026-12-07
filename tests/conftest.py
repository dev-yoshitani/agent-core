"""Pytest configuration ensuring isolated, portable temp directories per run."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest

_OWNED_BASETEMP: Path | None = None


def pytest_configure(config: pytest.Config) -> None:
    """Allocate a unique basetemp per pytest session when --basetemp is not given.

    Prevents collisions across parallel Swarm workers and avoids OS temp ACL issues
    on shared `pytest-of-<user>` directories.
    """
    global _OWNED_BASETEMP
    if config.option.basetemp is None:
        _OWNED_BASETEMP = Path(tempfile.mkdtemp(prefix="agent-core-pytest-"))
        config.option.basetemp = str(_OWNED_BASETEMP)


def pytest_unconfigure(config: pytest.Config) -> None:
    global _OWNED_BASETEMP
    if _OWNED_BASETEMP is not None:
        shutil.rmtree(_OWNED_BASETEMP, ignore_errors=True)
        _OWNED_BASETEMP = None
