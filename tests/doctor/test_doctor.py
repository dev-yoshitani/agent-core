import json

import pytest

from agent_core import doctor
from agent_core.checks.base import register_check, unregister_check
from agent_core.cli import main


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    monkeypatch.setattr(doctor, "find_repo_root", lambda: root)
    monkeypatch.setenv("AGENT_CORE_CONFIG", str(tmp_path / "absent.toml"))

    @register_check
    class FixtureCheck:
        id = "fixture.doctor"

    write(root, "registry.toml", '[[skill]]\nname="sample"\nsource="$' + '{SRC}"\ninstall="copy"\ntargets=["codex"]')
    write(root, "registry.lock.toml", "[skills]")
    write(root, "profiles/sample.toml", '[[check]]\nid="fixture.doctor"')
    yield root
    unregister_check(FixtureCheck.id)


def write(root, name, contents):
    file = root / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(contents, encoding="utf-8")


def run(capsys, *args):
    code = main(["doctor", "--json", *args])
    data = json.loads(capsys.readouterr().out)
    assert data["exit_code"] == code
    return code, {c["check_id"]: c["status"] for c in data["checks"]}


def test_repo_only(repo, capsys):
    code, checks = run(capsys, "--repo-only")
    assert code == 0
    assert checks["registry"] == "warn"
    assert "config" not in checks


@pytest.mark.parametrize(("file", "value", "check"), [
    ("registry.toml", "[[skill]]", "registry"),
    ("registry.toml", '[[skill]]\nname="x"\nsource="x"\ninstall="other"\ntargets=["x"]', "registry"),
    ("registry.lock.toml", "[", "registry"),
    ("registry.lock.toml", '[skills.sample]\nversion="1"', "registry"),
    ("profiles/sample.toml", '[[check]]\nid="unknown"', "profiles"),
    ("profiles/sample.toml", "[[check]]", "profiles"),
])
def test_invalid(repo, capsys, file, value, check):
    write(repo, file, value)
    code, checks = run(capsys, "--repo-only")
    assert code == 2 and checks[check] == "error"


def test_profiles_missing(repo, capsys):
    (repo / "profiles/sample.toml").unlink()
    assert run(capsys, "--repo-only")[0] == 3


def test_python_and_git(repo, capsys, monkeypatch):
    monkeypatch.setattr(doctor.shutil, "which", lambda _: None)
    assert run(capsys, "--repo-only")[1]["git"] == "warn"
    monkeypatch.setattr(doctor, "python_version", lambda: (3, 10))
    assert run(capsys, "--repo-only")[0] == 2


def test_config_and_source(repo, capsys, monkeypatch):
    assert run(capsys)[0] == 2
    config = repo.parent / "local.toml"
    write(config.parent, config.name, "[")
    assert run(capsys, "--config", str(config))[0] == 2
    source = repo / "source"
    write(config.parent, config.name, f'[vars]\nSRC="{source.as_posix()}"\n[targets]\ncodex=""')
    code, checks = run(capsys, "--config", str(config))
    assert code == 1 and checks["config"] == "warn" and checks["sources"] == "fail"
    source.mkdir()
    assert run(capsys, "--config", str(config))[0] == 0
    write(repo, "registry.lock.toml", f'[skills.sample]\ncommit="{"a"*40}"\nversion="1"\n'
          f'content_hash="sha256:{"b"*64}"\nlocked_at="2026-01-01"')
    monkeypatch.setattr(doctor.shutil, "which", lambda _: "git")
    assert run(capsys, "--config", str(config))[0] == 1
    monkeypatch.setattr(doctor, "has_commit", lambda *_: True)
    assert run(capsys, "--config", str(config))[0] == 0


def test_commit_checks_shared_only_within_one_diagnosis(tmp_path, monkeypatch):
    lower, upper = tmp_path / "source", tmp_path / "Source"
    lower.mkdir()
    upper.mkdir(exist_ok=True)
    a, b = "a" * 40, "b" * 40
    pairs = [(lower, a), (lower, a), (lower, b), (upper, a)]
    skills = [{"name": f"demo{i}", "source": str(path), "targets": ["codex"]}
              for i, (path, _) in enumerate(pairs)]
    locks = {f"demo{i}": {"commit": commit} for i, (_, commit) in enumerate(pairs)}
    calls = []
    available = False

    def probe(executable, source, commit):
        calls.append((str(source), commit))
        return available or (str(source), commit) != (str(lower), a)

    monkeypatch.setattr(doctor, "has_commit", probe)
    config = tmp_path / "absent.toml"
    _, sources = doctor.local_checks(skills, locks, config, "git")
    assert [f.message for f in sources.findings] == [
        f"Missing locked commit for demo0: {a}", f"Missing locked commit for demo1: {a}"]
    expected = [(str(lower), a), (str(lower), b), (str(upper), a)]
    assert calls == expected
    available = True
    _, sources = doctor.local_checks(skills, locks, config, "git")
    assert sources.status == "pass"
    assert calls == expected * 2


def test_scans(repo, capsys):
    path = "C" + ":\\fixture\\file"
    write(repo, "docs/design.md", path)
    write(repo, "tests/fixtures/sample.md", "氏名: 架空\n学籍番号: 00000000")
    (repo / "tests/fixtures/sample.xlsx").touch()
    assert run(capsys, "--repo-only")[0] == 0
    write(repo, "tests/fixtures/sample.md", "学籍番号: 12345678")
    (repo / "report.PDF").touch()
    write(repo, "sample.py", repr(path))
    code, checks = run(capsys, "--repo-only")
    assert code == 1 and checks["privacy"] == checks["portability"] == "fail"
