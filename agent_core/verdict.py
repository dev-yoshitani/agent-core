"""Overall verdict logic and standard CLI exit codes (§4.2, §4.4)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable, Literal

if TYPE_CHECKING:
    from agent_core.checks.base import CheckResult

Verdict = Literal["PASS", "PARTIAL", "FAIL", "ERROR"]

EXIT_CODES: dict[Verdict, int] = {
    "PASS": 0,
    "FAIL": 1,
    "ERROR": 2,
    "PARTIAL": 3,
}

_VERDICT_PRIORITY: dict[Verdict, int] = {
    "PASS": 0,
    "PARTIAL": 1,
    "FAIL": 2,
    "ERROR": 3,
}


def exit_code_for(verdict: Verdict) -> int:
    """Return the CLI exit code corresponding to a Verdict."""
    return EXIT_CODES[verdict]


def combine_verdicts(verdicts: Iterable[Verdict]) -> Verdict:
    """Combine multiple verdicts using priority ERROR > FAIL > PARTIAL > PASS."""
    best: Verdict = "PASS"
    best_rank = _VERDICT_PRIORITY[best]
    for v in verdicts:
        rank = _VERDICT_PRIORITY[v]
        if rank > best_rank:
            best = v
            best_rank = rank
    return best


def overall(results: Iterable[CheckResult], required: set[str]) -> Verdict:
    """Compute overall verdict from check results and required check IDs.

    Priority: ERROR > FAIL > PARTIAL > PASS.
    - Any result with status == "error" -> ERROR
    - Any result with status == "fail" -> FAIL
    - Any required check missing or having status == "skip" -> PARTIAL
    - "warn" alone remains PASS
    """
    result_list = list(results)

    if any(r.status == "error" for r in result_list):
        return "ERROR"
    if any(r.status == "fail" for r in result_list):
        return "FAIL"

    by_id: dict[str, list[CheckResult]] = {}
    for res in result_list:
        by_id.setdefault(res.check_id, []).append(res)

    for req_id in required:
        req_results = by_id.get(req_id)
        if not req_results:
            return "PARTIAL"
        if any(r.status == "skip" for r in req_results):
            return "PARTIAL"

    return "PASS"
