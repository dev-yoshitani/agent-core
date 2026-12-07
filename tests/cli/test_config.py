from __future__ import annotations

from pathlib import Path

import pytest

from agent_core.config import (
    ConfigError,
    LocalConfig,
    find_unresolved_vars,
    load_local_config,
    resolve_path_template,
)


def test_load_local_config_resolves_vars_and_targets(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        '[vars]\nSKILL_SRC_ROOT = "/tmp/skills-src"\n\n'
        '[targets]\nclaude = "~/.claude/skills"\nantigravity = ""\n',
        encoding="utf-8",
    )
    cfg = load_local_config(cfg_file)
    assert isinstance(cfg, LocalConfig)
    assert cfg.exists is True
    assert cfg.vars["SKILL_SRC_ROOT"] == "/tmp/skills-src"
    assert cfg.targets["claude"] == "~/.claude/skills"
    assert cfg.targets["antigravity"] == ""

    resolved = resolve_path_template("${SKILL_SRC_ROOT}/lab-report", cfg.vars)
    assert resolved == Path("/tmp/skills-src/lab-report")


def test_unresolved_var_raises_config_error() -> None:
    assert find_unresolved_vars("${MISSING}/foo/${ALSO_MISSING}", {}) == [
        "MISSING",
        "ALSO_MISSING",
    ]
    with pytest.raises(ConfigError, match="MISSING"):
        resolve_path_template("${MISSING}/foo", {})


def test_load_local_config_missing_file_returns_empty(tmp_path: Path) -> None:
    cfg = load_local_config(tmp_path / "nonexistent.toml")
    assert cfg.exists is False
    assert cfg.vars == {}
    assert cfg.targets == {}


def test_load_local_config_invalid_utf8_raises_config_error(tmp_path: Path) -> None:
    from agent_core.cli import main

    bad_cfg = tmp_path / "bad_config.toml"
    bad_cfg.write_bytes(b"\xff\xfe[vars]\nX = '1'\n")
    with pytest.raises(ConfigError):
        load_local_config(bad_cfg)
    assert main(["doctor", "--config", str(bad_cfg)]) == 2
