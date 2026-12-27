"""All-in-one verification entrypoint for Agent Core (§4.2, §5, §7.3).

Runs:
1. compileall
2. pytest (parses JUnit XML; any skipped test causes PARTIAL)
3. doctor --repo-only
4. registry / lock / profile format validation

Exit codes: PASS=0, FAIL=1, ERROR=2, PARTIAL=3.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import tomllib
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent_core.checks import load_builtin_checks  # noqa: E402
from agent_core.checks.base import CheckResult, Finding, Status, get_check  # noqa: E402
from agent_core.checks.runner import ProfileError, load_profile  # noqa: E402
from agent_core.verdict import Verdict, exit_code_for, overall  # noqa: E402

REQUIRED_STEPS: frozenset[str] = frozenset(
    {"compileall", "pytest", "doctor_repo", "config_validation"}
)
REQUIRED_PROFILE_CHECKS: tuple[str, ...] = ("text.style", "text.fact_preservation")
VALID_INSTALL_MODES: frozenset[str] = frozenset({"copy", "installer", "manual"})
VALID_SCOPES: frozenset[str] = frozenset({"full", "ci"})
CI_PARITY_NOTICE = "パリティ：CI では未実施（ローカル専用）"


@dataclass(frozen=True)
class JUnitSummary:
    total: int
    failures: int
    errors: int
    skipped: int
    skip_reasons: list[str]
    status: Status


def evaluate_junit_xml(xml_path: Path) -> JUnitSummary:
    """Parse pytest JUnit XML and convert counts to CheckResult status.

    Any skipped test produces status="skip" so required pytest becomes PARTIAL.
    """
    tree = ET.parse(xml_path)
    root = tree.getroot()

    suites = list(root.findall("testsuite")) if root.tag == "testsuites" else [root]
    total = 0
    failures = 0
    errors = 0
    skipped = 0
    skip_reasons: list[str] = []

    for suite in suites:
        total += int(suite.attrib.get("tests", 0))
        failures += int(suite.attrib.get("failures", 0))
        errors += int(suite.attrib.get("errors", 0))
        skipped += int(suite.attrib.get("skipped", 0))
        for case in suite.findall("testcase"):
            skip_el = case.find("skipped")
            if skip_el is not None:
                cname = case.attrib.get("classname", "")
                tname = case.attrib.get("name", "")
                msg = skip_el.attrib.get("message") or (skip_el.text or "").strip() or "no reason"
                skip_reasons.append(f"{cname}.{tname}: {msg}")

    status: Status
    if errors > 0:
        status = "error"
    elif failures > 0:
        status = "fail"
    elif total == 0:
        status = "skip"
        skip_reasons.append("pytest collected 0 tests")
    elif skipped > 0:
        status = "skip"
    else:
        status = "pass"

    return JUnitSummary(
        total=total,
        failures=failures,
        errors=errors,
        skipped=skipped,
        skip_reasons=skip_reasons,
        status=status,
    )


def evaluate_steps(
    steps: Sequence[CheckResult],
    required: set[str] | frozenset[str] = REQUIRED_STEPS,
) -> tuple[Verdict, int]:
    """Return (overall_verdict, exit_code) for verify steps."""
    verdict = overall(steps, set(required))
    return verdict, exit_code_for(verdict)


def _step_compileall(repo_root: Path) -> CheckResult:
    start = time.perf_counter()
    targets = [
        str(p)
        for p in (
            repo_root / "agent_core",
            repo_root / "writing" / "scripts",
            repo_root / "tools",
            repo_root / "tests",
        )
        if p.exists()
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", *targets],
        cwd=repo_root,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    elapsed_ms = int((time.perf_counter() - start) * 1000)
    if proc.returncode == 0:
        return CheckResult(check_id="compileall", status="pass", findings=[], duration_ms=elapsed_ms)
    msg = (proc.stdout + "\n" + proc.stderr).strip() or "compileall failed"
    return CheckResult(
        check_id="compileall",
        status="fail",
        findings=[Finding(check_id="compileall", severity="error", message=msg)],
        duration_ms=elapsed_ms,
    )


def _step_pytest(
    repo_root: Path,
    *,
    scope: str = "full",
) -> tuple[CheckResult, JUnitSummary | None]:
    start = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="agent-core-verify-") as tmpdir:
        junit_path = Path(tmpdir) / "junit.xml"
        basetemp_path = Path(tmpdir) / "pytest-tmp"
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            f"--basetemp={basetemp_path}",
            f"--junitxml={junit_path}",
            "-q",
        ]
        if scope == "ci":
            for local_only_dir in (
                repo_root / "tests" / "parity",
                repo_root / "tests" / "migration",
            ):
                if local_only_dir.exists():
                    cmd.append(f"--ignore={local_only_dir}")
        proc = subprocess.run(
            cmd,
            cwd=repo_root,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        elapsed_ms = int((time.perf_counter() - start) * 1000)

        if not junit_path.is_file():
            detail = (proc.stdout + "\n" + proc.stderr).strip() or f"pytest exit code {proc.returncode}"
            return (
                CheckResult(
                    check_id="pytest",
                    status="error",
                    findings=[Finding(check_id="pytest", severity="error", message=detail)],
                    duration_ms=elapsed_ms,
                ),
                None,
            )

        summary = evaluate_junit_xml(junit_path)
        findings: list[Finding] = []
        if summary.status in ("fail", "error"):
            detail = (proc.stdout + "\n" + proc.stderr).strip()
            findings.append(
                Finding(
                    check_id="pytest",
                    severity="error",
                    message=(
                        f"pytest failed: total={summary.total}, failures={summary.failures}, "
                        f"errors={summary.errors}, skipped={summary.skipped}"
                    ),
                    excerpt=detail[-800:] if detail else None,
                )
            )
        elif summary.status == "skip":
            for reason in summary.skip_reasons:
                findings.append(
                    Finding(
                        check_id="pytest",
                        severity="warning",
                        message=f"skipped test: {reason}",
                    )
                )

        # Also catch unexpected pytest internal error exit codes (>1 and !=5)
        if proc.returncode not in (0, 1, 5) and summary.status == "pass":
            return (
                CheckResult(
                    check_id="pytest",
                    status="error",
                    findings=[
                        Finding(
                            check_id="pytest",
                            severity="error",
                            message=f"pytest exited unexpectedly with code {proc.returncode}",
                        )
                    ],
                    duration_ms=elapsed_ms,
                ),
                summary,
            )

        skip_reason = "; ".join(summary.skip_reasons) if summary.status == "skip" else None
        return (
            CheckResult(
                check_id="pytest",
                status=summary.status,
                findings=findings,
                duration_ms=elapsed_ms,
                skip_reason=skip_reason,
            ),
            summary,
        )


def _step_doctor_repo(repo_root: Path) -> CheckResult:
    start = time.perf_counter()
    if importlib.util.find_spec("agent_core.doctor") is None:
        return CheckResult(
            check_id="doctor_repo",
            status="skip",
            findings=[],
            duration_ms=0,
            skip_reason="doctor module not yet implemented (WP-D)",
        )

    proc = subprocess.run(
        [sys.executable, "-m", "agent_core", "doctor", "--repo-only"],
        cwd=repo_root,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    elapsed_ms = int((time.perf_counter() - start) * 1000)
    output = (proc.stdout + "\n" + proc.stderr).strip()
    if proc.returncode == 0:
        return CheckResult(
            check_id="doctor_repo",
            status="pass",
            findings=[],
            duration_ms=elapsed_ms,
        )
    if proc.returncode == 3:
        return CheckResult(
            check_id="doctor_repo",
            status="skip",
            findings=[],
            duration_ms=elapsed_ms,
            skip_reason=output or "doctor --repo-only returned PARTIAL",
        )
    status: Status = "fail" if proc.returncode == 1 else "error"
    return CheckResult(
        check_id="doctor_repo",
        status=status,
        findings=[
            Finding(
                check_id="doctor_repo",
                severity="error",
                message=f"doctor --repo-only exited with {proc.returncode}",
                excerpt=output[-800:] if output else None,
            )
        ],
        duration_ms=elapsed_ms,
    )


def _step_config_validation(repo_root: Path) -> CheckResult:
    start = time.perf_counter()
    reg_path = repo_root / "registry.toml"
    lock_path = repo_root / "registry.lock.toml"
    profiles_dir = repo_root / "profiles"

    missing_parts: list[str] = []
    if not reg_path.is_file():
        missing_parts.append("registry.toml")
    if not lock_path.is_file():
        missing_parts.append("registry.lock.toml")
    profile_files = sorted(profiles_dir.glob("*.toml")) if profiles_dir.is_dir() else []
    if not profile_files:
        missing_parts.append("profiles/*.toml")

    if missing_parts:
        return CheckResult(
            check_id="config_validation",
            status="skip",
            findings=[],
            duration_ms=int((time.perf_counter() - start) * 1000),
            skip_reason=f"not yet created (WP-A/WP-I): {', '.join(missing_parts)}",
        )

    findings: list[Finding] = []
    load_builtin_checks()

    # Validate registry.toml
    try:
        reg_data = tomllib.loads(reg_path.read_text(encoding="utf-8"))
        skills = reg_data.get("skill")
        if not isinstance(skills, list) or not skills:
            findings.append(
                Finding(
                    check_id="config_validation",
                    severity="error",
                    message="registry.toml must define at least one [[skill]] entry",
                    file=str(reg_path.relative_to(repo_root)),
                )
            )
        else:
            for idx, entry in enumerate(skills):
                for req_key in ("name", "source", "install", "targets"):
                    if req_key not in entry:
                        findings.append(
                            Finding(
                                check_id="config_validation",
                                severity="error",
                                message=f"registry.toml [[skill]] #{idx} missing required key {req_key!r}",
                                file=str(reg_path.relative_to(repo_root)),
                            )
                        )
                install_mode = entry.get("install")
                if install_mode not in VALID_INSTALL_MODES:
                    findings.append(
                        Finding(
                            check_id="config_validation",
                            severity="error",
                            message=f"Invalid install mode {install_mode!r} in registry.toml",
                            file=str(reg_path.relative_to(repo_root)),
                        )
                    )
                profile_name = entry.get("profile")
                if isinstance(profile_name, str) and profile_name.strip():
                    expected_profile = profiles_dir / f"{profile_name.strip()}.toml"
                    if not expected_profile.is_file():
                        findings.append(
                            Finding(
                                check_id="config_validation",
                                severity="error",
                                message=(
                                    f"Skill {entry.get('name')!r} references missing profile "
                                    f"{expected_profile.relative_to(repo_root).as_posix()}"
                                ),
                                file=str(reg_path.relative_to(repo_root)),
                            )
                        )
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        findings.append(
            Finding(
                check_id="config_validation",
                severity="error",
                message=f"Failed to parse registry.toml: {exc}",
                file="registry.toml",
            )
        )

    # Validate registry.lock.toml
    try:
        lock_data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
        if not isinstance(lock_data.get("skills"), dict):
            findings.append(
                Finding(
                    check_id="config_validation",
                    severity="error",
                    message="registry.lock.toml must contain [skills.<name>] tables",
                    file="registry.lock.toml",
                )
            )
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        findings.append(
            Finding(
                check_id="config_validation",
                severity="error",
                message=f"Failed to parse registry.lock.toml: {exc}",
                file="registry.lock.toml",
            )
        )

    # Validate profiles/*.toml
    for pf in profile_files:
        rel = pf.relative_to(repo_root).as_posix()
        try:
            spec = load_profile(pf)
            checks_by_id = {chk.id: chk for chk in spec.checks}
            for chk in spec.checks:
                if get_check(chk.id) is None:
                    findings.append(
                        Finding(
                            check_id="config_validation",
                            severity="error",
                            message=f"Unregistered check ID {chk.id!r} in {rel}",
                            file=rel,
                        )
                    )
            for req_id in REQUIRED_PROFILE_CHECKS:
                req_spec = checks_by_id.get(req_id)
                if req_spec is None:
                    findings.append(
                        Finding(
                            check_id="config_validation",
                            severity="error",
                            message=f"Profile {rel} is missing required check {req_id!r}",
                            file=rel,
                        )
                    )
                elif not req_spec.required:
                    findings.append(
                        Finding(
                            check_id="config_validation",
                            severity="error",
                            message=f"Profile {rel} must set required = true for {req_id!r}",
                            file=rel,
                        )
                    )
        except ProfileError as exc:
            findings.append(
                Finding(
                    check_id="config_validation",
                    severity="error",
                    message=str(exc),
                    file=rel,
                )
            )

    elapsed_ms = int((time.perf_counter() - start) * 1000)
    status: Status = "error" if findings else "pass"
    return CheckResult(
        check_id="config_validation",
        status=status,
        findings=findings,
        duration_ms=elapsed_ms,
    )


def run_verify(
    repo_root: Path = REPO_ROOT,
    *,
    scope: str = "full",
) -> tuple[Verdict, int, list[CheckResult], JUnitSummary | None]:
    if scope not in VALID_SCOPES:
        raise ValueError(f"Invalid verify scope: {scope!r}")
    steps: list[CheckResult] = []
    steps.append(_step_compileall(repo_root))
    pytest_res, junit_summary = _step_pytest(repo_root, scope=scope)
    steps.append(pytest_res)
    steps.append(_step_doctor_repo(repo_root))
    steps.append(_step_config_validation(repo_root))

    verdict, code = evaluate_steps(steps, REQUIRED_STEPS)
    return verdict, code, steps, junit_summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run all Agent Core verification steps.")
    parser.add_argument(
        "--scope",
        choices=sorted(VALID_SCOPES),
        default="full",
        help="Verification scope: 'full' (default, includes parity) or 'ci' (skips local-only parity)",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")
    args = parser.parse_args(list(argv) if argv is not None else None)

    verdict, code, steps, junit_summary = run_verify(REPO_ROOT, scope=args.scope)
    parity_notice = CI_PARITY_NOTICE if args.scope == "ci" else None

    if args.as_json:
        payload = {
            "scope": args.scope,
            "parity_notice": parity_notice,
            "verdict": verdict,
            "exit_code": code,
            "pytest": (
                {
                    "total": junit_summary.total,
                    "failures": junit_summary.failures,
                    "errors": junit_summary.errors,
                    "skipped": junit_summary.skipped,
                    "skip_reasons": junit_summary.skip_reasons,
                }
                if junit_summary is not None
                else None
            ),
            "steps": [s.to_dict() for s in steps],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"=== Agent Core Verify ({args.scope}): {verdict} (exit {code}) ===")
        if parity_notice:
            print(parity_notice)
        for step in steps:
            line = f"- [{step.status.upper()}] {step.check_id} ({step.duration_ms}ms)"
            if step.skip_reason:
                line += f" - {step.skip_reason}"
            print(line)
            for f in step.findings:
                print(f"    [{f.severity}] {f.message}")
                if f.excerpt:
                    for ex_line in f.excerpt.splitlines()[-10:]:
                        print(f"      {ex_line}")
        if junit_summary is not None:
            passed = junit_summary.total - junit_summary.failures - junit_summary.errors - junit_summary.skipped
            print(
                f"Pytest summary: total={junit_summary.total}, passed={passed}, "
                f"failures={junit_summary.failures}, errors={junit_summary.errors}, "
                f"skipped={junit_summary.skipped}"
            )

    return code


if __name__ == "__main__":
    raise SystemExit(main())
