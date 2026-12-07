"""Check contract, registry, and built-in check loader (§4.4)."""

from __future__ import annotations

import importlib
import importlib.util

from agent_core.checks.base import (
    Check,
    CheckContext,
    CheckResult,
    Finding,
    Severity,
    Status,
    get_check,
    list_checks,
    register_check,
    unregister_check,
)

_BUILTIN_CHECK_MODULES: tuple[str, ...] = (
    "agent_core.checks.text_style",
    "agent_core.checks.fact_preservation",
)


def load_builtin_checks() -> None:
    """Import available built-in check modules so they register via `@register_check`."""
    for mod_name in _BUILTIN_CHECK_MODULES:
        if importlib.util.find_spec(mod_name) is not None:
            importlib.import_module(mod_name)


__all__ = [
    "Check",
    "CheckContext",
    "CheckResult",
    "Finding",
    "Severity",
    "Status",
    "get_check",
    "list_checks",
    "load_builtin_checks",
    "register_check",
    "unregister_check",
]
