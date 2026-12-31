"""End-to-end integration tests for WP-I (profiles, CLI commands, doctor, README)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from agent_core.checks.runner import load_profile
from agent_core.config import find_repo_root

REPO_ROOT = find_repo_root()


def _run_cli(*args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "agent_core", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


def test_three_skill_profiles_exist_and_match_registry_and_lock() -> None:
    reg_data = tomllib.loads((REPO_ROOT / "registry.toml").read_text(encoding="utf-8"))
    lock_data = tomllib.loads((REPO_ROOT / "registry.lock.toml").read_text(encoding="utf-8"))
    skills = reg_data["skill"]
    locks = lock_data["skills"]

    assert isinstance(skills, list) and len(skills) >= 1
    assert isinstance(locks, dict)

    for profile_name in ("lab-report", "scholarship", "structural-review"):
        profile_path = REPO_ROOT / "profiles" / f"{profile_name}.toml"
        assert profile_path.is_file(), f"Missing profile: {profile_path}"
        spec = load_profile(profile_path)
        by_id = {c.id: c for c in spec.checks}
        assert "text.style" in by_id and by_id["text.style"].required is True
        assert (
            "text.fact_preservation" in by_id
            and by_id["text.fact_preservation"].required is True
        )

    for entry in skills:
        if entry["name"] == "example-writing-skill":
            assert not entry.get("repo"), "The local example must not advertise a remote"
        profile_name = entry["profile"]
        profile_path = REPO_ROOT / "profiles" / f"{profile_name}.toml"
        assert profile_path.is_file(), f"Missing profile: {profile_path}"


def test_profile_lab_report_end_to_end(tmp_path: Path) -> None:
    before = tmp_path / "lab_before.md"
    after = tmp_path / "lab_after.md"
    clean_text = (
        "# 架空の振り子実験レポート\n\n"
        "図1 に示す装置の振り子長は 1.25 m とし、周期は 2.24 s であった [1]。\n"
        "測定結果は先行報告 (架空 2024) の範囲と一致した。\n"
    )
    before.write_text(clean_text, encoding="utf-8")
    after.write_text(clean_text, encoding="utf-8")

    # Clean pass
    proc = _run_cli(
        "check", "--profile", "lab-report", str(after),
        "--before", str(before), "--after", str(after), "--json",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["verdict"] == "PASS"

    # Omitting --before/--after leaves required fact_preservation skipped -> PARTIAL (3)
    partial_proc = _run_cli("check", "--profile", "lab-report", str(after), "--json")
    assert partial_proc.returncode == 3
    assert json.loads(partial_proc.stdout)["verdict"] == "PARTIAL"

    # Lab-specific strict_refs=true fails when 図1 is dropped
    dropped_ref = tmp_path / "lab_dropped_ref.md"
    dropped_ref.write_text(
        "# 架空の振り子実験レポート\n\n"
        "装置の振り子長は 1.25 m とし、周期は 2.24 s であった [1]。\n"
        "測定結果は先行報告 (架空 2024) の範囲と一致した。\n",
        encoding="utf-8",
    )
    fail_ref = _run_cli(
        "check", "--profile", "lab-report", str(dropped_ref),
        "--before", str(before), "--after", str(dropped_ref), "--json",
    )
    assert fail_ref.returncode == 1
    assert json.loads(fail_ref.stdout)["verdict"] == "FAIL"

    # Lab-specific extra_rules catches yomiyasu meta heading as error
    meta_doc = tmp_path / "lab_meta.md"
    meta_doc.write_text(clean_text + "\n## 変えたところ\n\nメモ。\n", encoding="utf-8")
    fail_meta = _run_cli(
        "check", "--profile", "lab-report", str(meta_doc),
        "--before", str(meta_doc), "--after", str(meta_doc), "--json",
    )
    assert fail_meta.returncode == 1
    assert json.loads(fail_meta.stdout)["verdict"] == "FAIL"


def test_profile_scholarship_end_to_end(tmp_path: Path) -> None:
    before = tmp_path / "sch_before.md"
    after = tmp_path / "sch_after.md"
    base_text = (
        "# 架空の奨学金志望理由書\n\n"
        "架空工科大学で構造材料の計測を学び、試験片 12 本のデータを整理した [1]。\n"
        "試験片の劣化が疑われたため、条件を変えて再計測を行った。\n\n"
        "## 生成AIの利用に関する注記\n\n"
        "誤字の確認にのみ利用した。\n"
    )
    before.write_text(base_text, encoding="utf-8")
    after.write_text(base_text, encoding="utf-8")

    # Clean pass
    proc = _run_cli(
        "check", "--profile", "scholarship", str(after),
        "--before", str(before), "--after", str(after), "--json",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["verdict"] == "PASS"

    # Scholarship-specific ai_note_check=true fails when 生成AI section is dropped
    no_ai_note = tmp_path / "sch_no_ai.md"
    no_ai_note.write_text(
        "# 架空の奨学金志望理由書\n\n"
        "架空工科大学で構造材料の計測を学び、試験片 12 本のデータを整理した [1]。\n"
        "試験片の劣化が疑われたため、条件を変えて再計測を行った。\n",
        encoding="utf-8",
    )
    fail_ai = _run_cli(
        "check", "--profile", "scholarship", str(no_ai_note),
        "--before", str(before), "--after", str(no_ai_note), "--json",
    )
    assert fail_ai.returncode == 1
    assert json.loads(fail_ai.stdout)["verdict"] == "FAIL"

    # Scholarship-specific extra_rules catches placeholder leak as error
    todo_doc = tmp_path / "sch_todo.md"
    todo_doc.write_text(base_text.replace("再計測を行った。", "TODO 再計測を書く。"), encoding="utf-8")
    fail_todo = _run_cli(
        "check", "--profile", "scholarship", str(todo_doc),
        "--before", str(todo_doc), "--after", str(todo_doc), "--json",
    )
    assert fail_todo.returncode == 1
    assert json.loads(fail_todo.stdout)["verdict"] == "FAIL"

    # Scholarship-specific escalation_error_codes promotes the 5 legacy FAIL codes to error
    spec = load_profile(REPO_ROOT / "profiles" / "scholarship.toml")
    fact_spec = next(c for c in spec.checks if c.id == "text.fact_preservation")
    assert fact_spec.options.get("escalation_error_codes") == [
        "causal_hedge",
        "measurement_temporal",
        "conditional_change",
        "policy_tense",
        "project_tense",
    ]

    escalated = tmp_path / "sch_escalated.md"
    escalated.write_text(
        base_text.replace("劣化が疑われたため", "劣化が原因だったため"),
        encoding="utf-8",
    )
    fail_esc = _run_cli(
        "check", "--profile", "scholarship", str(escalated),
        "--before", str(before), "--after", str(escalated), "--json",
    )
    assert fail_esc.returncode == 1
    fail_payload = json.loads(fail_esc.stdout)
    assert fail_payload["verdict"] == "FAIL"
    fact_res = next(r for r in fail_payload["results"] if r["check_id"] == "text.fact_preservation")
    assert fact_res["status"] == "fail"
    assert any(
        "escalation.causal_hedge" in f["message"] and f["severity"] == "error"
        for f in fact_res["findings"]
    )

    # Non-promoted escalation pair (evidence_absence) remains warning (overall PASS)
    warn_before = tmp_path / "sch_warn_before.md"
    warn_after = tmp_path / "sch_warn_after.md"
    warn_before.write_text(
        base_text.replace(
            "## 生成AIの利用に関する注記",
            "活動の記録は確認できなかった。\n\n## 生成AIの利用に関する注記",
        ),
        encoding="utf-8",
    )
    warn_after.write_text(
        base_text.replace(
            "## 生成AIの利用に関する注記",
            "活動の記録は残っていない。\n\n## 生成AIの利用に関する注記",
        ),
        encoding="utf-8",
    )
    warn_proc = _run_cli(
        "check", "--profile", "scholarship", str(warn_after),
        "--before", str(warn_before), "--after", str(warn_after), "--json",
    )
    assert warn_proc.returncode == 0
    warn_payload = json.loads(warn_proc.stdout)
    assert warn_payload["verdict"] == "PASS"
    warn_fact = next(r for r in warn_payload["results"] if r["check_id"] == "text.fact_preservation")
    assert warn_fact["status"] == "warn"
    assert any(
        "escalation.evidence_absence" in f["message"] and f["severity"] == "warning"
        for f in warn_fact["findings"]
    )


def test_profile_structural_review_end_to_end(tmp_path: Path) -> None:
    before = tmp_path / "str_before.md"
    after = tmp_path / "str_after.md"
    clean_text = (
        "# 架空の構造審査メモ\n\n"
        "架空設計事務所の計算書に基づき、梁の許容応力度 235 N/mm2 を確認した。\n"
    )
    before.write_text(clean_text, encoding="utf-8")
    after.write_text(clean_text, encoding="utf-8")

    proc = _run_cli(
        "check", "--profile", "structural-review", str(after),
        "--before", str(before), "--after", str(after), "--json",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["verdict"] == "PASS"

    # Common style error triggers FAIL
    bad = tmp_path / "str_bad.md"
    bad.write_text(clean_text + "\nなお、提供された抜粋のみを確認した。\n", encoding="utf-8")
    fail_proc = _run_cli(
        "check", "--profile", "structural-review", str(bad),
        "--before", str(bad), "--after", str(bad), "--json",
    )
    assert fail_proc.returncode == 1
    assert json.loads(fail_proc.stdout)["verdict"] == "FAIL"


def test_check_fact_human_output_uses_not_detected_wording(tmp_path: Path) -> None:
    before = tmp_path / "before.md"
    after = tmp_path / "after.md"
    text = "架空研究所の試験では温度 25.0 ℃ で 100 N の荷重を加えた [1]。\n"
    before.write_text(text, encoding="utf-8")
    after.write_text(text, encoding="utf-8")

    proc = _run_cli("check", "fact", "--before", str(before), "--after", str(after))
    assert proc.returncode == 0
    assert "機械検査で欠落・変更は検出されなかった" in proc.stdout
    assert "保証ではない" in proc.stdout
    assert "事実が保持された" not in proc.stdout
    assert "保持されたことを確認" not in proc.stdout


def test_doctor_repo_only_passes_in_repository() -> None:
    proc = _run_cli("doctor", "--repo-only", "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["verdict"] == "PASS"
    assert payload["exit_code"] == 0
    statuses = {c["check_id"]: c["status"] for c in payload["checks"]}
    assert statuses["profiles"] == "pass"
    assert all(st != "skip" for st in statuses.values())


def test_skills_cli_list_status_and_dry_run_sync_with_temp_config(tmp_path: Path) -> None:
    home_dir = tmp_path / "agent-core-home"
    cfg_path = home_dir / "config.toml"
    home_dir.mkdir(parents=True)
    src_root = tmp_path / "sources"
    claude_dir = tmp_path / "targets" / "claude"
    codex_dir = tmp_path / "targets" / "codex"
    cfg_path.write_text(
        "[vars]\n"
        f'SKILL_SRC_ROOT = "{src_root.as_posix()}"\n'
        f'STRUCTURAL_REVIEW_SRC = "{(src_root / "structural-review-workflow").as_posix()}"\n\n'
        "[targets]\n"
        f'claude = "{claude_dir.as_posix()}"\n'
        f'codex = "{codex_dir.as_posix()}"\n'
        'antigravity = ""\n',
        encoding="utf-8",
    )
    env_extra = {"AGENT_CORE_HOME": str(home_dir), "AGENT_CORE_CONFIG": str(cfg_path)}

    # Test public sample registry.toml
    list_proc = _run_cli("skills", "list", "--config", str(cfg_path), "--json", env_extra=env_extra)
    assert list_proc.returncode in (0, 3), list_proc.stdout + list_proc.stderr
    listed = json.loads(list_proc.stdout)
    assert {item["name"] for item in listed} == {"example-writing-skill"}

    # Test external --registry overlay with 3 skills x 3 targets = 9 rows
    overlay_reg = tmp_path / "overlay.registry.toml"
    overlay_reg.write_text(
        '[[skill]]\nname = "skill-a"\nsource = "${SKILL_SRC_ROOT}/a"\ninstall = "installer"\n'
        'installer = "python install.py"\ntargets = ["claude", "codex", "antigravity"]\nprofile = "scholarship"\n\n'
        '[[skill]]\nname = "skill-b"\nsource = "${SKILL_SRC_ROOT}/b"\ninstall = "installer"\n'
        'installer = "python install.py"\ntargets = ["claude", "codex", "antigravity"]\nprofile = "lab-report"\n\n'
        '[[skill]]\nname = "skill-c"\nsource = "${STRUCTURAL_REVIEW_SRC}"\ninstall = "manual"\n'
        'targets = ["claude", "codex", "antigravity"]\nprofile = "structural-review"\n',
        encoding="utf-8",
    )
    status_proc = _run_cli(
        "skills", "status", "--registry", str(overlay_reg), "--config", str(cfg_path), "--json", env_extra=env_extra
    )
    assert status_proc.returncode in (0, 3), status_proc.stdout + status_proc.stderr
    status_data = json.loads(status_proc.stdout)
    assert len(status_data) == 9
    assert {item["name"] for item in status_data} == {"skill-a", "skill-b", "skill-c"}

    # skills sync (dry-run) must not create target directories
    sync_proc = _run_cli("skills", "sync", "--registry", str(overlay_reg), "--config", str(cfg_path), env_extra=env_extra)
    assert sync_proc.returncode in (0, 3), sync_proc.stdout + sync_proc.stderr
    assert not claude_dir.exists()
    assert not codex_dir.exists()


@pytest.mark.parametrize(
    "needle",
    [
        "doctor --repo-only",
        "skills list",
        "skills status",
        "skills lock",
        "skills sync",
        "skills rollback",
        "check --profile",
        "check fact --before",
        "tools/verify.py",
        "SKILL_SRC_ROOT",
        "AGENT_CORE_REGISTRY",
        "--registry",
        "検出されなかった",
        "agent_core.api",
        "run_profile",
        "run_fact",
        ".docx",
        "location",
        "〔数式〕",
        "escalation_error_codes",
        "--scope ci",
        "pip install -e",
    ],
)
def test_readme_documents_cli_and_config(needle: str) -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert needle in readme
