"""Find the legacy auditors used for local style, fact and DOCX comparisons."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from agent_core.config import ConfigError, load_local_config

PARITY_ROOT = Path(__file__).resolve().parents[1] / ".work" / "parity"


def _candidate_roots() -> list[Path]:
    # A migrated skill may itself call Agent Core. Do not compare it with itself
    # when a maintainer has prepared an isolated pre-migration baseline.
    if PARITY_ROOT.exists():
        return [PARITY_ROOT]
    try:
        configured = load_local_config().vars.get("SKILL_SRC_ROOT", "").strip()
    except ConfigError:
        configured = ""
    env = os.environ.get("SKILL_SRC_ROOT", "").strip()
    return [Path(value).expanduser() for value in (configured, env) if value]


def find_script(rel: tuple[str, ...]) -> Path:
    candidates = [root.joinpath(*rel) for root in _candidate_roots()]
    for script in candidates:
        if script.is_file():
            return script
    tried = " / ".join(map(str, candidates)) or f"SKILL_SRC_ROOT 未設定 ({Path(*rel)})"
    pytest.skip(f"比較用の旧スクリプトが見つかりません: {tried}")
