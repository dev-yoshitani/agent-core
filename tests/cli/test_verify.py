from __future__ import annotations

from pathlib import Path

from tools.verify import _step_config_validation, evaluate_junit_xml, evaluate_steps
from agent_core.checks.base import CheckResult


def test_evaluate_junit_xml_counts_skips_as_skip_status(tmp_path: Path) -> None:
    xml_path = tmp_path / "junit.xml"
    xml_path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>'
        '<testsuites>'
        '<testsuite name="pytest" tests="3" failures="0" errors="0" skipped="1">'
        '<testcase classname="tests.test_a" name="test_ok" time="0.01"/>'
        '<testcase classname="tests.test_a" name="test_ok2" time="0.01"/>'
        '<testcase classname="tests.parity.test_x" name="test_parity" time="0.00">'
        '<skipped type="pytest.skip" message="legacy script not found"/>'
        '</testcase>'
        '</testsuite>'
        '</testsuites>',
        encoding="utf-8",
    )
    summary = evaluate_junit_xml(xml_path)
    assert summary.total == 3
    assert summary.failures == 0
    assert summary.errors == 0
    assert summary.skipped == 1
    assert summary.status == "skip"
    assert any("legacy script not found" in r for r in summary.skip_reasons)


def test_evaluate_junit_xml_pass_when_zero_skips_and_failures(tmp_path: Path) -> None:
    xml_path = tmp_path / "junit.xml"
    xml_path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>'
        '<testsuite name="pytest" tests="2" failures="0" errors="0" skipped="0">'
        '<testcase classname="tests.test_a" name="test_one" time="0.01"/>'
        '<testcase classname="tests.test_a" name="test_two" time="0.01"/>'
        '</testsuite>',
        encoding="utf-8",
    )
    summary = evaluate_junit_xml(xml_path)
    assert summary.total == 2
    assert summary.skipped == 0
    assert summary.status == "pass"


def test_evaluate_steps_unimplemented_step_returns_partial() -> None:
    steps = [
        CheckResult(check_id="compileall", status="pass", findings=[], duration_ms=10),
        CheckResult(check_id="pytest", status="pass", findings=[], duration_ms=20),
        CheckResult(
            check_id="doctor_repo",
            status="skip",
            findings=[],
            duration_ms=0,
            skip_reason="doctor not yet implemented (WP-D)",
        ),
        CheckResult(
            check_id="config_validation",
            status="skip",
            findings=[],
            duration_ms=0,
            skip_reason="registry/lock/profiles not yet implemented",
        ),
    ]
    verdict, code = evaluate_steps(
        steps, {"compileall", "pytest", "doctor_repo", "config_validation"}
    )
    assert verdict == "PARTIAL"
    assert code == 3


def _write_minimal_repo(tmp_path: Path, profile_toml: str) -> Path:
    (tmp_path / "registry.toml").write_text(
        '[[skill]]\nname = "demo"\nsource = "${SKILL_SRC_ROOT}/demo"\n'
        'install = "manual"\ntargets = ["claude"]\nprofile = "demo"\n',
        encoding="utf-8",
    )
    (tmp_path / "registry.lock.toml").write_text("[skills]\n", encoding="utf-8")
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir(parents=True, exist_ok=True)
    (profiles_dir / "demo.toml").write_text(profile_toml, encoding="utf-8")
    return tmp_path


def test_config_validation_errors_when_required_check_missing(tmp_path: Path) -> None:
    repo = _write_minimal_repo(
        tmp_path,
        '[[check]]\nid = "text.style"\nrequired = true\nfail_on = "error"\n',
    )
    res = _step_config_validation(repo)
    verdict, code = evaluate_steps([res], {"config_validation"})
    assert res.status == "error"
    assert verdict == "ERROR"
    assert code == 2
    assert any("text.fact_preservation" in f.message for f in res.findings)


def test_config_validation_errors_when_required_check_is_false(tmp_path: Path) -> None:
    repo = _write_minimal_repo(
        tmp_path,
        '[[check]]\nid = "text.style"\nrequired = true\nfail_on = "error"\n\n'
        '[[check]]\nid = "text.fact_preservation"\nrequired = false\nfail_on = "error"\n',
    )
    res = _step_config_validation(repo)
    verdict, code = evaluate_steps([res], {"config_validation"})
    assert res.status == "error"
    assert verdict == "ERROR"
    assert code == 2
    assert any(
        "text.fact_preservation" in f.message and "required" in f.message
        for f in res.findings
    )


def test_config_validation_errors_on_invalid_utf8_toml(tmp_path: Path) -> None:
    repo = _write_minimal_repo(
        tmp_path,
        '[[check]]\nid = "text.style"\nrequired = true\n\n'
        '[[check]]\nid = "text.fact_preservation"\nrequired = true\n',
    )
    (repo / "registry.toml").write_bytes(b"\xff\xfe[[skill]]\n")
    (repo / "registry.lock.toml").write_bytes(b"\xff\xfe[skills]\n")
    (repo / "profiles" / "demo.toml").write_bytes(b"\xff\xfe[[check]]\n")

    res = _step_config_validation(repo)
    verdict, code = evaluate_steps([res], {"config_validation"})
    assert res.status == "error"
    assert verdict == "ERROR"
    assert code == 2
    files_with_errors = {f.file for f in res.findings}
    assert "registry.toml" in files_with_errors
    assert "registry.lock.toml" in files_with_errors
    assert "profiles/demo.toml" in files_with_errors


def test_verify_subprocess_uses_utf8_even_with_legacy_stdio(tmp_path, monkeypatch):
    from tools.verify import _step_pytest

    monkeypatch.setenv("PYTHONIOENCODING", "cp932")
    (tmp_path / "test_encoding.py").write_text(
        "import sys\n"
        "def test_output():\n"
        "    assert sys.__stdout__.encoding.lower() == 'utf-8'\n",
        encoding="utf-8",
    )
    result, summary = _step_pytest(tmp_path)
    assert result.status == "pass", result.findings
    assert summary is not None and summary.total == 1
