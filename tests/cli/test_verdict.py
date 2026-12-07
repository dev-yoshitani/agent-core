from __future__ import annotations

import pytest

from agent_core.checks.base import CheckResult, Finding
from agent_core.verdict import EXIT_CODES, combine_verdicts, exit_code_for, overall


def _res(check_id: str, status: str, skip_reason: str | None = None) -> CheckResult:
    return CheckResult(
        check_id=check_id,
        status=status,  # type: ignore[arg-type]
        findings=[],
        duration_ms=1,
        skip_reason=skip_reason,
    )


def test_exit_codes_match_specification() -> None:
    assert EXIT_CODES == {"PASS": 0, "FAIL": 1, "ERROR": 2, "PARTIAL": 3}
    assert exit_code_for("PASS") == 0
    assert exit_code_for("FAIL") == 1
    assert exit_code_for("ERROR") == 2
    assert exit_code_for("PARTIAL") == 3


def test_overall_pass_when_all_required_pass() -> None:
    results = [_res("a", "pass"), _res("b", "pass")]
    assert overall(results, {"a", "b"}) == "PASS"


def test_overall_warn_alone_is_pass() -> None:
    results = [
        CheckResult(
            check_id="a",
            status="warn",
            findings=[Finding(check_id="a", severity="warning", message="style warning")],
            duration_ms=2,
        )
    ]
    assert overall(results, {"a"}) == "PASS"


def test_overall_required_skip_returns_partial() -> None:
    results = [_res("a", "pass"), _res("b", "skip", skip_reason="script missing")]
    assert overall(results, {"a", "b"}) == "PARTIAL"


def test_overall_required_missing_returns_partial() -> None:
    results = [_res("a", "pass")]
    assert overall(results, {"a", "b"}) == "PARTIAL"


def test_overall_optional_skip_remains_pass() -> None:
    results = [_res("a", "pass"), _res("opt", "skip", skip_reason="optional")]
    assert overall(results, {"a"}) == "PASS"


def test_overall_priority_error_over_fail_over_partial_over_pass() -> None:
    # ERROR beats FAIL and PARTIAL
    results = [
        _res("a", "error"),
        _res("b", "fail"),
        _res("c", "skip", skip_reason="missing"),
    ]
    assert overall(results, {"a", "b", "c", "d"}) == "ERROR"

    # FAIL beats PARTIAL
    results_fail = [
        _res("a", "fail"),
        _res("b", "skip", skip_reason="missing"),
    ]
    assert overall(results_fail, {"a", "b", "c"}) == "FAIL"

    # PARTIAL beats PASS
    results_partial = [
        _res("a", "pass"),
        _res("b", "skip", skip_reason="missing"),
    ]
    assert overall(results_partial, {"a", "b"}) == "PARTIAL"


@pytest.mark.parametrize(
    ("verdicts", "expected"),
    [
        (["PASS", "PASS"], "PASS"),
        (["PASS", "PARTIAL"], "PARTIAL"),
        (["PASS", "PARTIAL", "FAIL"], "FAIL"),
        (["PASS", "PARTIAL", "FAIL", "ERROR"], "ERROR"),
        ([], "PASS"),
    ],
)
def test_combine_verdicts_priority(verdicts: list[str], expected: str) -> None:
    assert combine_verdicts(verdicts) == expected  # type: ignore[arg-type]
