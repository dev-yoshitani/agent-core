"""`escalation_error_codes` option of `text.fact_preservation` (WP-X, for WP-M parity).

The scholarship script treats some hedge -> assertion escalations as FAIL. Agent Core
reports them as warning by default (v0.1 intended difference P2); this option lets a
profile keep the existing strength per escalation code (design §1.4 #2).
All texts are fictional.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from agent_core.checks import load_builtin_checks
from agent_core.checks.base import CheckContext, CheckResult, get_check
from agent_core.checks.fact_preservation import ESCALATION_PAIRS

CHECK_ID = "text.fact_preservation"
RULE_ID_RE = re.compile(r"^\[([^\]]+)\]")

ESC_BEFORE = "## 活動\n\n架空の装置は劣化が疑われた。\n掲示板の記録は確認できなかった。\n"
ESC_AFTER = "## 活動\n\n架空の装置は劣化が原因だった。\n掲示板の記録は残っていない。\n"


def _run(tmp_path: Path, **options) -> CheckResult:
    b = tmp_path / "before.md"
    a = tmp_path / "after.md"
    b.write_text(ESC_BEFORE, encoding="utf-8")
    a.write_text(ESC_AFTER, encoding="utf-8")
    load_builtin_checks()
    cls = get_check(CHECK_ID)
    assert cls is not None
    return cls().run(CheckContext(paths=[], options=dict(options), before=b, after=a))


def _sev(res: CheckResult) -> dict[str, str]:
    out: dict[str, str] = {}
    for f in res.findings:
        m = RULE_ID_RE.match(f.message)
        if m and m.group(1).startswith("escalation."):
            out[m.group(1)] = f.severity
    return out


def test_all_seven_codes_are_known() -> None:
    assert [p[0] for p in ESCALATION_PAIRS] == [
        "evidence_absence", "excerpt_absence", "causal_hedge", "measurement_temporal",
        "conditional_change", "policy_tense", "project_tense",
    ]


def test_default_is_warning(tmp_path: Path) -> None:
    res = _run(tmp_path, escalation_checks=True)
    assert _sev(res) == {
        "escalation.causal_hedge": "warning",
        "escalation.evidence_absence": "warning",
    }
    assert res.status == "warn"


def test_listed_codes_become_error(tmp_path: Path) -> None:
    res = _run(tmp_path, escalation_checks=True, escalation_error_codes=["causal_hedge"])
    assert _sev(res) == {
        "escalation.causal_hedge": "error",
        "escalation.evidence_absence": "warning",
    }
    assert res.status == "fail"


def test_all_codes_error(tmp_path: Path) -> None:
    codes = [p[0] for p in ESCALATION_PAIRS]
    res = _run(tmp_path, escalation_checks=True, escalation_error_codes=codes)
    assert set(_sev(res).values()) == {"error"}


def test_empty_list_keeps_warning(tmp_path: Path) -> None:
    res = _run(tmp_path, escalation_checks=True, escalation_error_codes=[])
    assert set(_sev(res).values()) == {"warning"}


def test_codes_without_escalation_checks_have_no_effect(tmp_path: Path) -> None:
    res = _run(tmp_path, escalation_error_codes=["causal_hedge"])
    assert _sev(res) == {}
    assert res.status != "error"


@pytest.mark.parametrize(
    "value",
    [
        "causal_hedge",              # not a list
        ["causal_hedge", 1],         # non-string item
        ["unknown_code"],            # undefined id
        ["escalation.causal_hedge"],  # prefixed form is not accepted
        [""],
    ],
)
def test_invalid_values_are_config_error(tmp_path: Path, value: object) -> None:
    res = _run(tmp_path, escalation_checks=True, escalation_error_codes=value)
    assert res.status == "error"
    assert res.findings and res.findings[0].severity == "error"
    assert "escalation_error_codes" in res.findings[0].message
