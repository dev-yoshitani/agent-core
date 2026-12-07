from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_core.checks.base import (
    CheckContext,
    CheckResult,
    Finding,
    get_check,
    register_check,
    unregister_check,
)
from agent_core.checks.runner import load_profile, run_profile


@pytest.fixture()
def cleanup_checks():
    registered: list[str] = []

    def _register(cls):
        register_check(cls)
        registered.append(cls.id)
        return cls

    yield _register
    for check_id in registered:
        unregister_check(check_id)


def test_check_result_requires_skip_reason() -> None:
    with pytest.raises(ValueError, match="skip_reason"):
        CheckResult(check_id="x", status="skip", findings=[], duration_ms=0)

    res = CheckResult(
        check_id="x",
        status="skip",
        findings=[],
        duration_ms=0,
        skip_reason="no input",
    )
    assert res.skip_reason == "no input"


def test_runner_executes_dummy_check_and_returns_pass(
    tmp_path: Path, cleanup_checks
) -> None:
    @cleanup_checks
    class DummyPassCheck:
        id = "dummy.pass"

        def run(self, ctx: CheckContext) -> CheckResult:
            assert ctx.options.get("custom_flag") is True
            return CheckResult(
                check_id=self.id,
                status="pass",
                findings=[],
                duration_ms=1,
            )

    profile_path = tmp_path / "demo.toml"
    profile_path.write_text(
        '[[check]]\nid = "dummy.pass"\nrequired = true\nfail_on = "error"\ncustom_flag = true\n',
        encoding="utf-8",
    )
    sample = tmp_path / "doc.txt"
    sample.write_text("sample", encoding="utf-8")

    assert get_check("dummy.pass") is DummyPassCheck
    spec = load_profile(profile_path)
    report = run_profile(spec, paths=[sample], repo_root=tmp_path)

    assert report.verdict == "PASS"
    assert report.exit_code == 0
    assert len(report.results) == 1
    assert report.results[0].status == "pass"

    parsed = json.loads(report.to_json())
    assert parsed["verdict"] == "PASS"
    assert parsed["exit_code"] == 0


def test_runner_continues_after_exception_and_marks_error(
    tmp_path: Path, cleanup_checks
) -> None:
    executed: list[str] = []

    @cleanup_checks
    class BoomCheck:
        id = "dummy.boom"

        def run(self, ctx: CheckContext) -> CheckResult:
            executed.append(self.id)
            raise RuntimeError("boom!")

    @cleanup_checks
    class AfterCheck:
        id = "dummy.after"

        def run(self, ctx: CheckContext) -> CheckResult:
            executed.append(self.id)
            return CheckResult(check_id=self.id, status="pass", findings=[], duration_ms=1)

    profile_path = tmp_path / "err.toml"
    profile_path.write_text(
        '[[check]]\nid = "dummy.boom"\nrequired = true\n\n'
        '[[check]]\nid = "dummy.after"\nrequired = true\n',
        encoding="utf-8",
    )

    report = run_profile(load_profile(profile_path), paths=[], repo_root=tmp_path)
    assert executed == ["dummy.boom", "dummy.after"]
    assert report.results[0].status == "error"
    assert "boom!" in report.results[0].findings[0].message
    assert report.results[1].status == "pass"
    assert report.verdict == "ERROR"
    assert report.exit_code == 2


def test_runner_fail_on_policy_and_required_skip(
    tmp_path: Path, cleanup_checks
) -> None:
    @cleanup_checks
    class WarnCheck:
        id = "dummy.warn"

        def run(self, ctx: CheckContext) -> CheckResult:
            return CheckResult(
                check_id=self.id,
                status="warn",
                findings=[Finding(check_id=self.id, severity="warning", message="mild")],
                duration_ms=1,
            )

    @cleanup_checks
    class SkipCheck:
        id = "dummy.skip"

        def run(self, ctx: CheckContext) -> CheckResult:
            return CheckResult(
                check_id=self.id,
                status="skip",
                findings=[],
                duration_ms=1,
                skip_reason="missing fixture",
            )

    # fail_on = "error": warning does not fail, required skip -> PARTIAL
    p1 = tmp_path / "p1.toml"
    p1.write_text(
        '[[check]]\nid = "dummy.warn"\nrequired = true\nfail_on = "error"\n\n'
        '[[check]]\nid = "dummy.skip"\nrequired = true\nfail_on = "error"\n',
        encoding="utf-8",
    )
    r1 = run_profile(load_profile(p1), paths=[], repo_root=tmp_path)
    assert r1.results[0].status == "warn"
    assert r1.results[1].status == "skip"
    assert r1.verdict == "PARTIAL"
    assert r1.exit_code == 3

    # fail_on = "warning": warning fails -> FAIL
    p2 = tmp_path / "p2.toml"
    p2.write_text(
        '[[check]]\nid = "dummy.warn"\nrequired = true\nfail_on = "warning"\n',
        encoding="utf-8",
    )
    r2 = run_profile(load_profile(p2), paths=[], repo_root=tmp_path)
    assert r2.results[0].status == "fail"
    assert r2.verdict == "FAIL"
    assert r2.exit_code == 1


def test_runner_unregistered_check_returns_error(tmp_path: Path) -> None:
    p = tmp_path / "missing.toml"
    p.write_text('[[check]]\nid = "no.such.check"\nrequired = true\n', encoding="utf-8")
    report = run_profile(load_profile(p), paths=[], repo_root=tmp_path)
    assert report.verdict == "ERROR"
    assert report.exit_code == 2


def test_load_profile_invalid_utf8_returns_error(tmp_path: Path) -> None:
    from agent_core.api import run_profile as api_run_profile
    from agent_core.checks.runner import ProfileError

    bad_profile = tmp_path / "invalid_utf8.toml"
    bad_profile.write_bytes(b"\xff\xfe[[check]]\nid = 'text.style'\n")
    with pytest.raises(ProfileError):
        load_profile(bad_profile)

    report = api_run_profile(bad_profile, paths=[])
    assert report.verdict == "ERROR"
    assert report.exit_code == 2
