"""CLI compatibility against the scholarship main revision."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLONE = ROOT / ".work" / "scholarship-writing-workflow"
SCRIPTS = Path("package/payload/.agents/skills/japanese-scholarship-writing/scripts")
GUIDANCE = "Agent Core 0.2 以上が必要です。python -m pip install -e <agent-core のパス> を実行してください。"


@pytest.fixture
def scripts(tmp_path):
    if not (CLONE / ".git").exists():
        pytest.skip("scholarship migration clone unavailable")
    for name in ("draft_audit.py", "resolve_material_db.py"):
        old = subprocess.check_output(
            ["git", "-C", str(CLONE), "show", f"main:{(SCRIPTS / name).as_posix()}"]
        )
        (tmp_path / name).write_bytes(old)
    return tmp_path / "draft_audit.py", CLONE / SCRIPTS / "draft_audit.py"


def run(script, *args, isolated=False, cwd=None):
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONUTF8="1",
               PYTHONDONTWRITEBYTECODE="1")
    flags = ["-I", "-S"] if isolated else []
    return subprocess.run(
        [sys.executable, "-B", *flags, str(script), *map(str, args)],
        capture_output=True, encoding="utf-8", env=env, cwd=cwd,
    )


def test_missing_core(scripts, tmp_path):
    draft = tmp_path / "draft.md"
    draft.write_text("架空の文章。", encoding="utf-8")
    result = run(scripts[1], "audit", draft, isolated=True)
    assert result.returncode == 2
    assert result.stderr.strip() == GUIDANCE


def test_audit_parity(scripts, tmp_path):
    draft = tmp_path / "draft.md"
    draft.write_text("# 架空例\n\nTODO が残っています。\n", encoding="utf-8")
    results = [run(script, "audit", draft, "--json") for script in scripts]
    assert [result.returncode for result in results] == [1, 1]
    old, new = [json.loads(result.stdout) for result in results]
    assert old.keys() == new.keys()
    assert old["summary"] == new["summary"]
    assert [(f["code"], f["severity"], f["line"]) for f in old["findings"]] == [
        (f["code"], f["severity"], f["line"]) for f in new["findings"]
    ]


@pytest.mark.parametrize(("before_text", "after_text", "code"), [
    ("劣化が疑われた。", "劣化が原因だった。", "causal_hedge"),
    ("設計値より大きかった。", "径が広がっていた。", "measurement_temporal"),
    ("変わり得る。", "対応が変わる。", "conditional_change"),
    ("実装しない方針が示された。", "廃止された。", "policy_tense"),
    ("立ち上げた。", "続けられている。", "project_tense"),
])
def test_compare_fail_parity(scripts, tmp_path, before_text, after_text, code):
    before = tmp_path / "before.md"
    after = tmp_path / "after.md"
    before.write_text(before_text, encoding="utf-8")
    after.write_text(after_text, encoding="utf-8")
    results = [run(script, "compare", before, after, "--json") for script in scripts]
    assert [result.returncode for result in results] == [1, 1]
    old, new = [json.loads(result.stdout) for result in results]
    assert old.keys() == new.keys()
    assert old["summary"] == new["summary"]
    for data in (old, new):
        assert [(f["code"], f["severity"]) for f in data["findings"]] == [
            (f"fidelity.escalation.{code}", "FAIL")
        ]


def test_old_core(scripts, tmp_path):
    package = tmp_path / "agent_core"
    package.mkdir()
    (package / "__init__.py").write_text('__version__ = "0.1.9"\n', encoding="utf-8")
    (package / "api.py").write_text("", encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(tmp_path), PYTHONUTF8="1")
    result = subprocess.run(
        [sys.executable, "-B", "-S", str(scripts[1]), "audit", "draft.md"],
        capture_output=True, encoding="utf-8", env=env, cwd=tmp_path,
    )
    assert result.returncode == 2
    assert result.stderr.strip() == GUIDANCE


def test_compare_intended_differences(scripts, tmp_path):
    before = tmp_path / "before.md"
    after = tmp_path / "after.md"
    before.write_text("架空装置に 10 N の荷重を加えた [1, 2]。図1。", encoding="utf-8")
    after.write_text("架空装置に 12 N の荷重を加えた [1]。", encoding="utf-8")
    old, new = [run(script, "compare", before, after, "--json") for script in scripts]
    assert [old.returncode, new.returncode] == [0, 1]
    assert json.loads(old.stdout)["findings"] == []
    data = json.loads(new.stdout)
    findings = {item["code"]: item for item in data["findings"]}
    assert set(findings) == {"number.changed", "compare.dropped_citations"}
    assert findings["number.changed"]["severity"] == "FAIL"
    assert findings["compare.dropped_citations"]["severity"] == "WARN"
    assert "[2]" in findings["compare.dropped_citations"]["message"]


def test_audit_fence_difference(scripts, tmp_path):
    draft = tmp_path / "draft.md"
    draft.write_text("~~~text\n結局のところ。\n~~~\n", encoding="utf-8")
    old, new = [run(script, "audit", draft, "--json") for script in scripts]
    assert [old.returncode, new.returncode] == [0, 0]
    assert [f["code"] for f in json.loads(old.stdout)["findings"]] == ["ai_slop.canned_kekkyoku"]
    assert json.loads(new.stdout)["findings"] == []


@pytest.mark.parametrize(("verdict", "check_status"), [("ERROR", "error"), ("PARTIAL", "skip")])
def test_core_failure_json(scripts, tmp_path, verdict, check_status):
    package = tmp_path / "agent_core"
    package.mkdir()
    (package / "__init__.py").write_text('__version__ = "0.2.0"\n', encoding="utf-8")
    (package / "api.py").write_text(
        "from types import SimpleNamespace as NS\n"
        "def run_profile(*args, **kwargs):\n"
        f"    result = NS(check_id='text.style', status={check_status!r}, "
        "findings=[], skip_reason='synthetic reason')\n"
        f"    return NS(verdict={verdict!r}, required=('text.style',), results=[result])\n",
        encoding="utf-8",
    )
    draft = tmp_path / "draft.md"
    draft.write_text("架空の文章。", encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(tmp_path), PYTHONUTF8="1")
    result = subprocess.run(
        [sys.executable, "-B", "-S", str(scripts[1]), "audit", str(draft), "--json"],
        capture_output=True, encoding="utf-8", env=env, cwd=tmp_path,
    )
    assert result.returncode == 2
    data = json.loads(result.stdout)
    assert data["status"] == verdict
    assert data["summary"]["reason"] == "synthetic reason"
    assert data["findings"] == []


@pytest.mark.parametrize(("version", "expected"), [
    ("0.2.0", "Agent Core: 0.2.0（利用可）"),
    (None, "Agent Core: 未導入（0.2 以上が必要）"),
    ("0.1.9", "Agent Core: 0.1.9（0.2 以上が必要）"),
])
def test_installer_core_status(scripts, version, expected):
    installer = CLONE / "package" / "install_all.py"
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-c",
         "import json, runpy, sys; print(runpy.run_path(sys.argv[1])"
         "['_format_agent_core_status'](json.loads(sys.argv[2])))",
         str(installer), json.dumps(version)],
        capture_output=True, encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == expected


def finding_keys(result):
    return {(f["code"], f["severity"], f["line"]) for f in result["findings"]}


@pytest.mark.parametrize(("fixture", "old_only"), [
    ("SCH_FIXTURE", set()),
    ("COMMON_FIXTURE", set()),
    ("EDGE_FIXTURE", {
        ("ai_slop.canned_kekkyoku", "WARN", 18),  # D1
        ("ai_perspective.unconfirmed_dump", "WARN", 5),  # D3
        ("rhythm.repeated_ending", "WARN", 13),  # D4
    }),
])
def test_audit_style_fixtures(scripts, tmp_path, fixture, old_only):
    from runpy import run_path

    drafts = run_path(str(ROOT / "tests" / "parity" / "test_style_parity.py"))
    draft = tmp_path / "draft.md"
    draft.write_text(drafts[fixture], encoding="utf-8")
    results = [run(script, "audit", draft, "--json") for script in scripts]
    old, new = [json.loads(result.stdout) for result in results]
    assert results[0].returncode == results[1].returncode
    assert old["counts"] == new["counts"]
    old_keys, new_keys = finding_keys(old), finding_keys(new)
    assert old_keys - new_keys == old_only
    assert not new_keys - old_keys


def test_compare_scholarship_fixtures(scripts):
    fixtures = CLONE / "tests" / "fixtures"
    results = [
        run(script, "compare", fixtures / "sample_before_naturalize.md",
            fixtures / "sample_after_escalated.md", "--json")
        for script in scripts
    ]
    assert [result.returncode for result in results] == [1, 1]
    old, new = [json.loads(result.stdout) for result in results]
    old_codes, new_codes = [
        {(f["code"], f["severity"]) for f in result["findings"]}
        for result in (old, new)
    ]
    assert old_codes == new_codes
    assert old["summary"] == new["summary"]
