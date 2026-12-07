"""Asset and registry path resolution for editable checkouts and wheel installs (WP-H)."""

from __future__ import annotations

import os
from pathlib import Path

from agent_core.config import default_agent_core_home, is_agent_core_checkout


def bundled_root() -> Path | None:
    """Return the `_bundled` asset directory inside an installed package, if present."""
    candidate = Path(__file__).resolve().parent / "_bundled"
    if candidate.is_dir():
        return candidate
    return None


def find_checkout_root(start: Path | None = None) -> Path | None:
    """Walk upward from `start` (default: this module) to find a real `agent-core` checkout."""
    cur = (start or Path(__file__).resolve()).resolve()
    if cur.is_file():
        cur = cur.parent
    for candidate in (cur, *cur.parents):
        if is_agent_core_checkout(candidate) and (candidate / "profiles").is_dir():
            return candidate
    return None


def is_bundled_root(path: Path | None) -> bool:
    """Return True if `path` points to the read-only bundled package asset directory."""
    if path is None:
        return False
    b = bundled_root()
    if b is None:
        return False
    try:
        return path.resolve() == b.resolve()
    except OSError:
        return False


def asset_root(explicit: Path | str | None = None) -> Path:
    """Resolve Agent Core's asset root: (1) explicit -> (2) bundled wheel data -> (3) checkout."""
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser().resolve()
    bundled = bundled_root()
    if bundled is not None:
        return bundled
    checkout = find_checkout_root()
    if checkout is not None:
        return checkout
    raise FileNotFoundError("Agent Core asset root could not be resolved (no checkout or _bundled directory).")


def resolve_writing_dir(explicit: Path | str | None = None) -> Path:
    """Resolve the consolidated `writing/` directory."""
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser().resolve()
    env_dir = os.environ.get("AGENT_CORE_WRITING_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return asset_root() / "writing"


def resolve_profiles_dir(repo_root: Path | None = None) -> Path:
    """Resolve the `profiles/` directory from an explicit root, checkout, or bundled wheel data."""
    if repo_root is not None and (repo_root / "profiles").is_dir():
        return (repo_root / "profiles").resolve()
    return asset_root() / "profiles"


def resolve_rules_path(rel_or_abs: str | Path, repo_root: Path | None = None) -> Path:
    """Resolve a rule TOML path while never letting an unrelated project shadow bundled rules."""
    p = Path(rel_or_abs).expanduser()
    if p.is_absolute():
        return p
    if repo_root is not None:
        rr = Path(repo_root).expanduser()
        if is_agent_core_checkout(rr) or is_bundled_root(rr):
            cand = rr / p
            if cand.is_file():
                return cand
    try:
        bundled_or_checkout = asset_root() / p
        if bundled_or_checkout.is_file():
            return bundled_or_checkout
    except FileNotFoundError:
        pass
    if repo_root is not None:
        cand = Path(repo_root).expanduser() / p
        if cand.is_file():
            return cand
        return cand
    return Path.cwd() / p


def resolve_registry_paths(
    *,
    registry_arg: Path | str | None = None,
    lock_arg: Path | str | None = None,
    repo_root: Path | None = None,
) -> tuple[Path, Path, Path, bool]:
    """Return `(registry_path, lock_read_path, lock_write_path, is_bundled_default)`.

    Priority for registry:
      1. explicit `--registry` (`registry_arg`)
      2. env `AGENT_CORE_REGISTRY`
      3. explicit `repo_root / "registry.toml"` (when not bundled default)
      4. bundled read-only sample `registry.toml` when installed as wheel (`is_bundled_default = True`)
      5. editable checkout root `registry.toml`

    Lock path:
      - If `--lock` (`lock_arg`) is given, both read and write use it.
      - Else if `is_bundled_default` is True, writes go to `AGENT_CORE_HOME / "registry.lock.toml"`
        and reads prefer `AGENT_CORE_HOME / "registry.lock.toml"` if present, falling back to bundled sample.
      - Else both read and write use sibling `registry_path.parent / "registry.lock.toml"`.
    """
    is_bundled = False
    if registry_arg is not None and str(registry_arg).strip():
        reg_path = Path(registry_arg).expanduser().resolve()
    else:
        env_reg = os.environ.get("AGENT_CORE_REGISTRY", "").strip()
        if env_reg:
            reg_path = Path(env_reg).expanduser().resolve()
        elif repo_root is not None:
            reg_path = Path(repo_root).expanduser().resolve() / "registry.toml"
            is_bundled = is_bundled_root(repo_root)
        else:
            b = bundled_root()
            if b is not None:
                reg_path = b / "registry.toml"
                is_bundled = True
            else:
                checkout = find_checkout_root()
                if checkout is not None:
                    reg_path = checkout / "registry.toml"
                else:
                    raise FileNotFoundError("registry.toml could not be resolved; pass --registry or set AGENT_CORE_REGISTRY.")

    if lock_arg is not None and str(lock_arg).strip():
        lock_p = Path(lock_arg).expanduser().resolve()
        return reg_path, lock_p, lock_p, is_bundled

    if is_bundled:
        home_lock = default_agent_core_home() / "registry.lock.toml"
        bundled_lock = reg_path.parent / "registry.lock.toml"
        lock_read = home_lock if home_lock.is_file() else bundled_lock
        return reg_path, lock_read, home_lock, True

    sibling_lock = reg_path.parent / "registry.lock.toml"
    return reg_path, sibling_lock, sibling_lock, False
