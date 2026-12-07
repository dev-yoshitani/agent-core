"""Local configuration loading and portable path/variable resolution (§4.3, §4.8)."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

_VAR_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class ConfigError(Exception):
    """Raised when local configuration or path template resolution fails."""


@dataclass(frozen=True)
class LocalConfig:
    """Parsed contents of `~/.agent-core/config.toml`."""

    path: Path
    exists: bool
    vars: dict[str, str] = field(default_factory=dict)
    targets: dict[str, str] = field(default_factory=dict)


def default_agent_core_home() -> Path:
    """Return the Agent Core home directory (`AGENT_CORE_HOME` or `~/.agent-core`)."""
    env_home = os.environ.get("AGENT_CORE_HOME")
    if env_home:
        return Path(env_home).expanduser()
    return Path("~/.agent-core").expanduser()


def default_config_path() -> Path:
    """Return the local config path (`AGENT_CORE_CONFIG` or `<home>/config.toml`)."""
    env_cfg = os.environ.get("AGENT_CORE_CONFIG")
    if env_cfg:
        return Path(env_cfg).expanduser()
    return default_agent_core_home() / "config.toml"


def is_agent_core_checkout(candidate: Path) -> bool:
    """Return True only when `candidate` is an actual `agent-core` repository checkout."""
    pyproject = candidate / "pyproject.toml"
    if not pyproject.is_file() or not (candidate / "agent_core").is_dir():
        return False
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        return False
    project = data.get("project")
    return isinstance(project, dict) and project.get("name") == "agent-core"


def find_repo_root(start: Path | None = None) -> Path:
    """Locate the `agent-core` repository checkout, or bundled wheel assets.

    When installed from a wheel (`agent_core/_bundled` exists), bundled assets take
    priority so an unrelated ancestor project's `pyproject.toml` is never picked up.
    """
    bundled = Path(__file__).resolve().parent / "_bundled"
    if start is None and bundled.is_dir():
        return bundled

    cur = (start or Path(__file__).resolve()).resolve()
    if cur.is_file():
        cur = cur.parent
    for candidate in (cur, *cur.parents):
        if is_agent_core_checkout(candidate):
            return candidate
    if bundled.is_dir():
        return bundled
    return cur


def load_local_config(config_path: Path | None = None) -> LocalConfig:
    """Load local configuration TOML. Returns an empty LocalConfig if missing."""
    path = (config_path or default_config_path()).expanduser()
    if not path.is_file():
        return LocalConfig(path=path, exists=False)

    try:
        raw_text = path.read_text(encoding="utf-8")
        data = tomllib.loads(raw_text)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Failed to read local config {path}: {exc}") from exc

    raw_vars = data.get("vars", {})
    raw_targets = data.get("targets", {})
    if not isinstance(raw_vars, dict) or not isinstance(raw_targets, dict):
        raise ConfigError(f"Invalid [vars] or [targets] table in {path}")

    parsed_vars = {str(k): str(v) for k, v in raw_vars.items()}
    parsed_targets = {str(k): str(v) for k, v in raw_targets.items()}
    return LocalConfig(path=path, exists=True, vars=parsed_vars, targets=parsed_targets)


def find_unresolved_vars(template: str, variables: Mapping[str, str]) -> list[str]:
    """Return a deduplicated list of `${VAR}` names not present (or empty) in `variables`."""
    missing: list[str] = []
    for match in _VAR_PATTERN.finditer(template):
        name = match.group(1)
        val = variables.get(name, "")
        if not val and name not in missing:
            missing.append(name)
    return missing


def resolve_path_template(template: str, variables: Mapping[str, str]) -> Path:
    """Expand `${VAR}` placeholders and `~`, returning a portable `pathlib.Path`."""
    missing = find_unresolved_vars(template, variables)
    if missing:
        joined = ", ".join(missing)
        raise ConfigError(f"Unresolved config variable(s) in {template!r}: {joined}")

    expanded = _VAR_PATTERN.sub(lambda m: variables[m.group(1)], template)
    return Path(expanded).expanduser()


def resolve_target_path(target_value: str) -> Path | None:
    """Resolve a target directory string; empty string returns None."""
    cleaned = target_value.strip()
    if not cleaned:
        return None
    return Path(cleaned).expanduser()
