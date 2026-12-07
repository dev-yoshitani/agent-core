"""Public Python API for Agent Core (§4.3).

Domain skills import this module as the single supported entrypoint.
Backward compatibility is preserved across 0.x releases.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from agent_core.checks.base import CheckResult, Finding
from agent_core.checks.runner import (
    VALID_FAIL_ON,
    ProfileCheckSpec,
    ProfileError,
    ProfileSpec,
    load_profile,
    resolve_profile_path,
    run_profile as _runner_run_profile,
    run_single_check as _runner_run_single_check,
)
from agent_core.verdict import Verdict, exit_code_for

SCHEMA_VERSION = 1


@dataclass(frozen=True)
class Report:
    """Structured report returned by `agent_core.api` functions."""

    schema_version: int
    verdict: Verdict
    exit_code: int
    results: list[CheckResult]
    profile: str = ""
    required: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "profile": self.profile,
            "verdict": self.verdict,
            "exit_code": self.exit_code,
            "required": list(self.required),
            "results": [r.to_dict() for r in self.results],
        }


def _apply_option_overrides(
    spec: ProfileSpec,
    options: Mapping[str, Any] | None,
) -> ProfileSpec:
    if not options:
        return spec

    updated: list[ProfileCheckSpec] = []
    for chk in spec.checks:
        override = options.get(chk.id)
        if not isinstance(override, Mapping):
            updated.append(chk)
            continue

        merged_opts = dict(chk.options)
        req = chk.required
        fail_on = chk.fail_on
        for key, value in override.items():
            if key == "required" and isinstance(value, bool):
                req = value
            elif key == "fail_on" and isinstance(value, str) and value in VALID_FAIL_ON:
                fail_on = value  # type: ignore[assignment]
            else:
                merged_opts[key] = value
        updated.append(
            ProfileCheckSpec(
                id=chk.id,
                required=req,
                fail_on=fail_on,
                options=merged_opts,
            )
        )
    return ProfileSpec(name=spec.name, path=spec.path, checks=updated)


def run_profile(
    profile: str | Path,
    paths: Sequence[Path | str] = (),
    *,
    before: Path | str | None = None,
    after: Path | str | None = None,
    options: Mapping[str, Any] | None = None,
) -> Report:
    """Run all checks defined in `profile` and return a structured `Report`."""
    try:
        profile_path = resolve_profile_path(str(profile))
        profile_spec = load_profile(profile_path)
    except ProfileError as exc:
        err_result = CheckResult(
            check_id="profile",
            status="error",
            findings=[
                Finding(
                    check_id="profile",
                    severity="error",
                    message=str(exc),
                )
            ],
            duration_ms=0,
        )
        return Report(
            schema_version=SCHEMA_VERSION,
            verdict="ERROR",
            exit_code=exit_code_for("ERROR"),
            results=[err_result],
            profile=str(profile),
            required=(),
        )

    effective_spec = _apply_option_overrides(profile_spec, options)
    norm_paths = [Path(p) for p in paths]
    norm_before = Path(before) if before is not None else None
    norm_after = Path(after) if after is not None else None

    run_rep = _runner_run_profile(
        effective_spec,
        paths=norm_paths,
        before=norm_before,
        after=norm_after,
    )
    return Report(
        schema_version=SCHEMA_VERSION,
        verdict=run_rep.verdict,
        exit_code=run_rep.exit_code,
        results=run_rep.results,
        profile=run_rep.profile,
        required=tuple(run_rep.required),
    )


def run_fact(
    before: Path | str,
    after: Path | str,
    *,
    options: Mapping[str, Any] | None = None,
) -> Report:
    """Run `text.fact_preservation` directly between `before` and `after`."""
    check_opts: dict[str, Any] = {}
    fail_on: Any = "error"
    if options:
        nested = options.get("text.fact_preservation")
        source_opts = nested if isinstance(nested, Mapping) else options
        for key, value in source_opts.items():
            if key == "fail_on" and isinstance(value, str) and value in VALID_FAIL_ON:
                fail_on = value
            elif key != "required":
                check_opts[key] = value

    run_rep = _runner_run_single_check(
        "text.fact_preservation",
        paths=[],
        before=Path(before),
        after=Path(after),
        options=check_opts,
        fail_on=fail_on,
    )
    return Report(
        schema_version=SCHEMA_VERSION,
        verdict=run_rep.verdict,
        exit_code=run_rep.exit_code,
        results=run_rep.results,
        profile=run_rep.profile,
        required=tuple(run_rep.required),
    )
