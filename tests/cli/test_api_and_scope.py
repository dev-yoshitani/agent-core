"""Tests for WP-0: Finding.location, agent_core.api, verify --scope ci, .work/ exclusion, AGENTS.md."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import agent_core
from agent_core.checks.base import CheckResult, Finding
from agent_core.config import find_repo_root

REPO_ROOT = find_repo_root()


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "agent_core", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


def test_version_is_0_3_0() -> None:
    assert agent_core.__version__ == "0.3.0"
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == "0.3.0"


def test_finding_location_field_and_cli_formatting() -> None:
    default_f = Finding(check_id="text.style", severity="warning", message="plain")
    assert default_f.location is None
    assert default_f.to_dict()["location"] is None

    located_f = Finding(
        check_id="text.style",
        severity="error",
        message="located issue",
        file="sample.docx",
        line=4,
        location="段落 12",
    )
    assert located_f.location == "段落 12"
    assert located_f.to_dict()["location"] == "段落 12"

    from agent_core.api import Report
    from agent_core.cli import _format_check_report

    rep = Report(
        schema_version=1,
        verdict="FAIL",
        exit_code=1,
        results=[
            CheckResult(
                check_id="text.style",
                status="fail",
                findings=[located_f],
                duration_ms=5,
            )
        ],
        profile="lab-report",
        required=("text.style",),
    )
    rendered = _format_check_report(rep)
    assert "段落 12" in rendered


def test_api_run_profile_and_run_fact_match_cli(tmp_path: Path) -> None:
    from agent_core.api import Report, run_fact, run_profile

    before = tmp_path / "before.md"
    after = tmp_path / "after.md"
    clean = (
        "# 架空の検証文書\n\n"
        "図1 に示す装置の試験では、温度 25.0 ℃ で 100 N の荷重を加えた [1]。\n"
    )
    before.write_text(clean, encoding="utf-8")
    after.write_text(clean, encoding="utf-8")

    # 1. run_profile matches CLI check --profile
    api_rep = run_profile("lab-report", [after], before=before, after=after)
    assert isinstance(api_rep, Report)
    assert api_rep.schema_version == 1
    assert api_rep.verdict == "PASS"
    assert api_rep.exit_code == 0
    api_json = api_rep.to_json()
    assert isinstance(api_json, dict)
    assert api_json["schema_version"] == 1

    cli_proc = _run_cli(
        "check", "--profile", "lab-report", str(after),
        "--before", str(before), "--after", str(after), "--json",
    )
    assert cli_proc.returncode == api_rep.exit_code
    cli_json = json.loads(cli_proc.stdout)
    assert cli_json["verdict"] == api_json["verdict"]
    assert cli_json["exit_code"] == api_json["exit_code"]
    assert cli_json["schema_version"] == api_json["schema_version"]
    assert [r["check_id"] for r in cli_json["results"]] == [
        r["check_id"] for r in api_json["results"]
    ]
    assert [r["status"] for r in cli_json["results"]] == [
        r["status"] for r in api_json["results"]
    ]

    # 2. run_fact matches CLI check fact
    fact_rep = run_fact(before, after)
    assert fact_rep.schema_version == 1
    assert fact_rep.verdict == "PASS"
    assert fact_rep.exit_code == 0

    cli_fact = _run_cli("check", "fact", "--before", str(before), "--after", str(after), "--json")
    assert cli_fact.returncode == fact_rep.exit_code
    cli_fact_json = json.loads(cli_fact.stdout)
    assert cli_fact_json["verdict"] == fact_rep.verdict
    assert cli_fact_json["exit_code"] == fact_rep.exit_code

    # 3. options override on run_profile (strict_refs=True forces FAIL on dropped ref)
    dropped = tmp_path / "dropped.md"
    dropped.write_text(
        "# 架空の検証文書\n\n"
        "装置の試験では、温度 25.0 ℃ で 100 N の荷重を加えた [1]。\n",
        encoding="utf-8",
    )
    rep_default = run_profile("structural-review", [dropped], before=before, after=dropped)
    assert rep_default.verdict == "PASS"  # structural-review has strict_refs=False (warn)

    rep_override = run_profile(
        "structural-review",
        [dropped],
        before=before,
        after=dropped,
        options={"text.fact_preservation": {"strict_refs": True}},
    )
    assert rep_override.verdict == "FAIL"
    assert rep_override.exit_code == 1

    # 4. Missing profile returns ERROR (exit 2) consistent with CLI
    missing_rep = run_profile("nonexistent-profile-xyz")
    assert missing_rep.verdict == "ERROR"
    assert missing_rep.exit_code == 2
    cli_missing = _run_cli("check", "--profile", "nonexistent-profile-xyz")
    assert cli_missing.returncode == missing_rep.exit_code


def test_verify_scope_ci_excludes_parity_and_emits_notice(tmp_path: Path) -> None:
    import tools.verify as verify_mod

    # Build minimal dummy repo to test --scope ci vs --scope full quickly
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "parity").mkdir(parents=True)
    (tmp_path / "tests" / "migration").mkdir(parents=True)
    (tmp_path / "tests" / "unit" / "test_ok.py").write_text(
        "def test_ok():\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "parity" / "test_skip.py").write_text(
        "import pytest\ndef test_skipped_parity():\n    pytest.skip('missing legacy')\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "migration" / "test_skip_mig.py").write_text(
        "import pytest\ndef test_skipped_migration():\n    pytest.skip('missing .work clone')\n",
        encoding="utf-8",
    )

    # Full scope: parity + migration skip -> status == skip
    full_res, full_summary = verify_mod._step_pytest(tmp_path, scope="full")
    assert full_res.status == "skip"
    assert full_summary is not None and full_summary.skipped == 2

    # CI scope: parity + migration excluded -> status == pass, non-parity ran
    ci_res, ci_summary = verify_mod._step_pytest(tmp_path, scope="ci")
    assert ci_res.status == "pass"
    assert ci_summary is not None and ci_summary.total == 1 and ci_summary.skipped == 0

    # Notice text must match §4.1 requirement
    assert "パリティ：CI では未実施（ローカル専用）" in verify_mod.CI_PARITY_NOTICE


def test_work_dir_excluded_from_gitignore_pytest_compileall_and_doctor(tmp_path: Path) -> None:
    from agent_core import doctor
    import tools.verify as verify_mod

    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".work/" in gitignore

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    norecursedirs = pyproject["tool"]["pytest"]["ini_options"].get("norecursedirs", [])
    assert ".work" in norecursedirs

    assert ".work" in doctor.EXCLUDED

    # doctor.scan ignores .docx and Windows paths inside .work/
    work_dir = tmp_path / ".work" / "cloned-repo"
    work_dir.mkdir(parents=True)
    (work_dir / "bad.docx").write_bytes(b"not a real docx")
    win_sample = "C" + ":\\\\Windows\\\\System32"
    (work_dir / "winpath.py").write_text(f'P = "{win_sample}"\n', encoding="utf-8")
    (work_dir / "broken.py").write_text("def broken(:\n", encoding="utf-8")

    privacy_res, port_res = doctor.scan(tmp_path)
    assert privacy_res.status == "pass"
    assert port_res.status == "pass"

    # compileall ignores .work/
    (tmp_path / "agent_core").mkdir()
    (tmp_path / "agent_core" / "__init__.py").write_text("x = 1\n", encoding="utf-8")
    comp_res = verify_mod._step_compileall(tmp_path)
    assert comp_res.status == "pass"


def test_agents_md_is_public_development_rules() -> None:
    content = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    for expected in (
        "python tools/verify.py",
        ".work/",
        "agent_core.api",
        "zipfile",
    ):
        assert expected in content, f"Missing {expected!r} in AGENTS.md"
    # The public tree excludes docs/plans/; AGENTS.md must not require or reference it.
    assert "docs/plans" not in content
    for internal in ("@coordinator", "Verifier", "Board"):
        assert internal not in content, f"Internal swarm rule {internal!r} must not remain in AGENTS.md"


def test_public_tree_has_no_private_planning_refs_or_personal_default_paths() -> None:
    plans_ref = "docs/" + "plans"
    personal_default = "Documents/" + "ChatGPT"
    assert not (REPO_ROOT / "docs" / "inventory.md").exists()
    claude_md = REPO_ROOT / "CLAUDE.md"
    if claude_md.exists():
        assert plans_ref not in claude_md.read_text(encoding="utf-8")
    for path in sorted((REPO_ROOT / "tests" / "parity").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert plans_ref not in text, f"{path.name} references {plans_ref}"
        assert personal_default not in text, f"{path.name} hard-codes a personal default path"
