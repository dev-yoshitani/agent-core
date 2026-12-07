from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def test_python_m_agent_core_help() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "agent_core", "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0
    for cmd in ("doctor", "skills", "check"):
        assert cmd in proc.stdout


def test_skills_and_check_help() -> None:
    for args in (
        ["-m", "agent_core", "skills", "--help"],
        ["-m", "agent_core", "check", "--help"],
        ["-m", "agent_core", "doctor", "--help"],
    ):
        proc = subprocess.run(
            [sys.executable, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert proc.returncode == 0


def test_check_missing_profile_returns_error_exit_code(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "agent_core", "check", "--profile", "does-not-exist"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 2
