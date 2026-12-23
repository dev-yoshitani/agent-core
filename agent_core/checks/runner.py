"""Profile loader and check execution runner (§4.4)."""

from __future__ import annotations

import json
import time
import tomllib
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from agent_core.checks import load_builtin_checks
from agent_core.checks.base import (
    CheckContext,
    CheckResult,
    Finding,
    Status,
    get_check,
)
from agent_core.config import find_repo_root
from agent_core.resources import resolve_profiles_dir
from agent_core.verdict import Verdict, exit_code_for, overall

FailOn = Literal["error", "warning", "info", "none"]
VALID_FAIL_ON: frozenset[str] = frozenset({"error", "warning", "info", "none"})


class ProfileError(Exception):
    """Raised when a profile TOML file is missing or malformed."""


@dataclass(frozen=True)
class ProfileCheckSpec:
    id: str
    required: bool = True
    fail_on: FailOn = "error"
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProfileSpec:
    name: str
    path: Path
    checks: list[ProfileCheckSpec]


@dataclass
class RunReport:
    profile: str
    verdict: Verdict
    exit_code: int
    results: list[CheckResult]
    required: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile,
            "verdict": self.verdict,
            "exit_code": self.exit_code,
            "required": list(self.required),
            "results": [r.to_dict() for r in self.results],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)


def resolve_profile_path(profile: str | Path, repo_root: Path | None = None) -> Path:
    """Resolve explicit paths literally and standard names from the profile assets."""
    name = str(profile)
    candidate = Path(profile)
    has_separator = "/" in name or "\\" in name
    explicit = isinstance(profile, Path) or has_separator or candidate.is_absolute() or name.startswith(".")
    if explicit or name.endswith(".toml"):
        if candidate.is_file():
            return candidate.resolve()
        if isinstance(profile, Path) or has_separator or candidate.drive or not name.endswith(".toml"):
            raise ProfileError(f"Profile file does not exist: {name}")
        names = (name,)
    else:
        names = (f"{name}.toml", name)

    directory = repo_root / "profiles" if repo_root is not None else resolve_profiles_dir()
    for filename in names:
        bundled = directory / filename
        if bundled.is_file():
            return bundled.resolve()

    if not explicit and not name.endswith(".toml") and candidate.is_file():
        warnings.warn(
            f"プロファイル '{name}' を作業ディレクトリから読み込みました。明示するには './{name}' と書いてください。"
            "この互換動作は 1.0 で削除します。",
            DeprecationWarning,
            stacklevel=2,
        )
        return candidate.resolve()
    raise ProfileError(f"Profile not found: {name!r} (looked in {directory})")


def load_profile(profile_path: Path) -> ProfileSpec:
    """Load and validate a profile TOML file."""
    if not profile_path.is_file():
        raise ProfileError(f"Profile file does not exist: {profile_path}")

    try:
        data = tomllib.loads(profile_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise ProfileError(f"Failed to parse profile {profile_path}: {exc}") from exc

    raw_checks = data.get("check")
    if not isinstance(raw_checks, list) or not raw_checks:
        raise ProfileError(
            f"Profile {profile_path} must define at least one [[check]] entry"
        )

    specs: list[ProfileCheckSpec] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw_checks):
        if not isinstance(entry, dict):
            raise ProfileError(f"Invalid [[check]] entry #{idx} in {profile_path}")
        check_id = entry.get("id")
        if not isinstance(check_id, str) or not check_id.strip():
            raise ProfileError(
                f"Missing or invalid 'id' in [[check]] entry #{idx} of {profile_path}"
            )
        if check_id in seen_ids:
            raise ProfileError(
                f"Duplicate [[check]] id {check_id!r} in {profile_path}"
            )
        seen_ids.add(check_id)
        required = entry.get("required", True)
        if not isinstance(required, bool):
            raise ProfileError(
                f"'required' must be boolean in [[check]] {check_id!r} of {profile_path}"
            )
        fail_on = entry.get("fail_on", "error")
        if not isinstance(fail_on, str) or fail_on not in VALID_FAIL_ON:
            raise ProfileError(
                f"Invalid 'fail_on' {fail_on!r} in [[check]] {check_id!r} of {profile_path}"
            )
        extra_opts = {
            k: v for k, v in entry.items() if k not in ("id", "required", "fail_on")
        }
        specs.append(
            ProfileCheckSpec(
                id=check_id,
                required=required,
                fail_on=fail_on,  # type: ignore[arg-type]
                options=extra_opts,
            )
        )

    return ProfileSpec(name=profile_path.stem, path=profile_path, checks=specs)


def _apply_fail_on(result: CheckResult, fail_on: FailOn) -> CheckResult:
    """Adjust normal check status according to the profile's `fail_on` threshold."""
    if result.status in ("error", "skip"):
        return result

    severities = {f.severity for f in result.findings}
    status: Status = result.status

    if fail_on == "none":
        if status == "fail":
            status = "warn" if ("error" in severities or "warning" in severities) else "pass"
    elif fail_on == "error":
        if "error" in severities:
            status = "fail"
        elif status != "fail" and "warning" in severities:
            status = "warn"
    elif fail_on == "warning":
        if "error" in severities or "warning" in severities:
            status = "fail"
    elif fail_on == "info":
        if result.findings:
            status = "fail"

    if status == result.status:
        return result

    return CheckResult(
        check_id=result.check_id,
        status=status,
        findings=result.findings,
        duration_ms=result.duration_ms,
        skip_reason=result.skip_reason,
    )


def _execute_one(
    spec: ProfileCheckSpec,
    *,
    paths: list[Path],
    before: Path | None,
    after: Path | None,
    repo_root: Path,
) -> CheckResult:
    check_cls = get_check(spec.id)
    if check_cls is None:
        return CheckResult(
            check_id=spec.id,
            status="error",
            findings=[
                Finding(
                    check_id=spec.id,
                    severity="error",
                    message=f"Unregistered check ID: {spec.id}",
                )
            ],
            duration_ms=0,
        )

    opts = dict(spec.options)
    opts.setdefault("repo_root", str(repo_root))
    opts.setdefault("fail_on", spec.fail_on)
    ctx = CheckContext(paths=list(paths), options=opts, before=before, after=after)

    start = time.perf_counter()
    try:
        instance = check_cls()
        raw_result = instance.run(ctx)
    except Exception as exc:  # noqa: BLE001
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        return CheckResult(
            check_id=spec.id,
            status="error",
            findings=[
                Finding(
                    check_id=spec.id,
                    severity="error",
                    message=f"Unhandled exception in check {spec.id}: {type(exc).__name__}: {exc}",
                )
            ],
            duration_ms=elapsed_ms,
        )

    return _apply_fail_on(raw_result, spec.fail_on)


def run_profile(
    profile: ProfileSpec,
    *,
    paths: list[Path],
    before: Path | None = None,
    after: Path | None = None,
    repo_root: Path | None = None,
) -> RunReport:
    """Run all checks configured in `profile` sequentially and compute the overall verdict."""
    load_builtin_checks()
    root = repo_root or find_repo_root()
    results: list[CheckResult] = []
    required_ids = {c.id for c in profile.checks if c.required}

    for spec in profile.checks:
        res = _execute_one(
            spec,
            paths=paths,
            before=before,
            after=after,
            repo_root=root,
        )
        results.append(res)

    verdict = overall(results, required_ids)
    return RunReport(
        profile=profile.name,
        verdict=verdict,
        exit_code=exit_code_for(verdict),
        results=results,
        required=sorted(required_ids),
    )


def run_single_check(
    check_id: str,
    *,
    paths: list[Path],
    before: Path | None = None,
    after: Path | None = None,
    options: dict[str, Any] | None = None,
    fail_on: FailOn = "error",
    required: bool = True,
    repo_root: Path | None = None,
) -> RunReport:
    """Run a single check ID directly (e.g. `check fact --before ... --after ...`)."""
    load_builtin_checks()
    root = repo_root or find_repo_root()
    spec = ProfileCheckSpec(
        id=check_id,
        required=required,
        fail_on=fail_on,
        options=dict(options or {}),
    )
    res = _execute_one(
        spec,
        paths=paths,
        before=before,
        after=after,
        repo_root=root,
    )
    req_set = {check_id} if required else set()
    verdict = overall([res], req_set)
    return RunReport(
        profile=check_id,
        verdict=verdict,
        exit_code=exit_code_for(verdict),
        results=[res],
        required=sorted(req_set),
    )
