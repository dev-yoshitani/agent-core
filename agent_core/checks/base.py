"""Quality Gate check contract (§4.4). Frozen after R0."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, TypeVar

Severity = Literal["error", "warning", "info"]
Status = Literal["pass", "fail", "warn", "skip", "error"]

VALID_SEVERITIES: frozenset[str] = frozenset({"error", "warning", "info"})
VALID_STATUSES: frozenset[str] = frozenset({"pass", "fail", "warn", "skip", "error"})


@dataclass(frozen=True)
class Finding:
    check_id: str
    severity: Severity
    message: str
    file: str | None = None
    line: int | None = None
    excerpt: str | None = None
    location: str | None = None

    def __post_init__(self) -> None:
        if self.severity not in VALID_SEVERITIES:
            raise ValueError(f"Invalid severity: {self.severity!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "check_id": self.check_id,
            "severity": self.severity,
            "message": self.message,
            "file": self.file,
            "line": self.line,
            "excerpt": self.excerpt,
            "location": self.location,
        }


@dataclass
class CheckResult:
    check_id: str
    status: Status
    findings: list[Finding]
    duration_ms: int
    skip_reason: str | None = None

    def __post_init__(self) -> None:
        if self.status not in VALID_STATUSES:
            raise ValueError(f"Invalid status: {self.status!r}")
        if self.status == "skip" and (
            self.skip_reason is None or not self.skip_reason.strip()
        ):
            raise ValueError("skip_reason is required when status == 'skip'")

    def to_dict(self) -> dict[str, Any]:
        return {
            "check_id": self.check_id,
            "status": self.status,
            "findings": [f.to_dict() for f in self.findings],
            "duration_ms": self.duration_ms,
            "skip_reason": self.skip_reason,
        }


@dataclass
class CheckContext:
    paths: list[Path]
    options: dict[str, Any] = field(default_factory=dict)
    before: Path | None = None
    after: Path | None = None


class Check(Protocol):
    id: str

    def run(self, ctx: CheckContext) -> CheckResult: ...


_CHECK_REGISTRY: dict[str, type[Check]] = {}
_T = TypeVar("_T", bound=type)


def register_check(cls: _T) -> _T:
    """Register a Check class by its `id` attribute."""
    check_id = getattr(cls, "id", None)
    if not isinstance(check_id, str) or not check_id.strip():
        raise ValueError(
            f"Check class {cls!r} must define a non-empty string attribute 'id'"
        )
    _CHECK_REGISTRY[check_id] = cls
    return cls


def get_check(check_id: str) -> type[Check] | None:
    """Look up a registered Check class by ID."""
    return _CHECK_REGISTRY.get(check_id)


def list_checks() -> dict[str, type[Check]]:
    """Return a shallow copy of the check registry."""
    return dict(_CHECK_REGISTRY)


def unregister_check(check_id: str) -> None:
    """Remove a check ID from the registry (primarily for tests)."""
    _CHECK_REGISTRY.pop(check_id, None)
