import hashlib
import json
import subprocess

import pytest

from agent_core.cli import main
from agent_core.registry import read_state, tree_hash, write_state


def git(path, *args):
    return subprocess.check_output(["git", "-C", str(path), *args], text=True, encoding="utf-8").strip()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init")
    git(source, "config", "core.autocrlf", "false")
    git(source, "config", "user.name", "Fixture")
    git(source, "config", "user.email", "fixture@example.invalid")
    skill = source / "SKILL.md"
    skill.write_text("---\nname: sample\nversion: '1.0'\n---\n", encoding="utf-8")
    git(source, "add", "SKILL.md")
    git(source, "commit", "-m", "Fixture")
    home = tmp_path / "home"
    target = tmp_path / "target"
    config = tmp_path / "config.toml"
    config.write_text(f'[vars]\nSRC = "{source.as_posix()}"\n[targets]\ncodex = "{target.as_posix()}"\n', encoding="utf-8")
    monkeypatch.setenv("AGENT_CORE_HOME", str(home))
    monkeypatch.setattr("agent_core.registry.find_repo_root", lambda: tmp_path)
    registry = tmp_path / "registry.toml"
    registry.write_text('[[skill]]\nname = "sample"\nsource = "${SRC}"\ninstall = "copy"\ntargets = ["codex"]\n', encoding="utf-8")
    return source, target, home, config, registry


def run(setup, *args):
    return main(["skills", *args, "--config", str(setup[3])])


def snapshot(path):
    return {p.relative_to(path).as_posix(): p.read_bytes() if p.is_file() else None
            for p in path.rglob("*")}


def state(setup, capsys):
    capsys.readouterr()
    run(setup, "status", "--json")
    return json.loads(capsys.readouterr().out)[0]["status"]


def test_sync_lifecycle(setup, capsys):
    source, target, home, config, registry = setup
    assert state(setup, capsys) == "unlocked"
    assert run(setup, "lock") == 0
    assert state(setup, capsys) == "missing"
    installed = target / "sample"
    installed.mkdir(parents=True)
    (installed / "previous.txt").write_bytes(b"old")
    assert state(setup, capsys) == "outdated"
    initial = snapshot(target)
    (source / "SKILL.md").write_bytes(b"dirty")
    assert run(setup, "sync") == 0
    assert snapshot(target) == initial
    assert not home.exists()
    assert run(setup, "sync", "--apply") == 0
    assert state(setup, capsys) == "up_to_date"
    assert (installed / "SKILL.md").read_bytes() != b"dirty"
    assert tree_hash(installed) in (home / "state.json").read_text(encoding="utf-8")
    (installed / "note").write_bytes(b"local")
    assert state(setup, capsys) == "modified_locally"
    assert run(setup, "sync", "--apply") == 1
    assert (installed / "note").read_bytes() == b"local"
    assert run(setup, "rollback", "sample", "--target", "codex") == 0
    assert snapshot(target) == initial
    source.rename(source.with_name("moved"))
    assert state(setup, capsys) == "source_missing"


@pytest.fixture
def two_targets(setup):
    _, target, home, config, registry = setup
    other = target.with_name("other")
    with config.open("a", encoding="utf-8") as stream:
        stream.write(f'other = "{other.as_posix()}"\n')
    registry.write_text(registry.read_text(encoding="utf-8").replace(
        '["codex"]', '["codex", "other"]'), encoding="utf-8")
    for base in (target, other):
        (base / "sample").mkdir(parents=True)
    return setup


def test_status_reads_state_once_per_command(two_targets, monkeypatch, capsys):
    setup = two_targets
    home = setup[2]
    calls = []
    records = {"other/sample": "previous"}

    def read_state(path):
        calls.append(path)
        return records.copy()

    monkeypatch.setattr("agent_core.registry.read_state", read_state)
    assert state(setup, capsys) == "unlocked"
    assert calls == []
    assert run(setup, "lock") == 0
    capsys.readouterr()
    assert run(setup, "status", "--json") == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["status"] for row in rows] == ["outdated", "modified_locally"]
    assert calls == [home]
    records.clear()
    assert run(setup, "list", "--json") == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["status"] for row in rows] == ["outdated", "outdated"]
    assert calls == [home, home]


@pytest.mark.parametrize("command,existing", [("status", True), ("list", False)])
def test_refresh_state_after_concurrent_write(two_targets, monkeypatch, capsys, command, existing):
    setup = two_targets
    home = setup[2]
    home.mkdir()
    assert run(setup, "lock") == 0
    if existing:
        write_state(home, {"codex/sample": "previous"})

    def concurrent_read(path):
        records = read_state(path)
        if "other/sample" not in records:
            write_state(path, {"other/sample": "previous"})
        return records

    monkeypatch.setattr("agent_core.registry.read_state", concurrent_read)
    capsys.readouterr()
    assert run(setup, command, "--json") == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[1]["status"] == "modified_locally"


def test_dirty_lock(setup):
    source = setup[0]
    (source / "untracked").write_bytes(b"fixture")
    assert run(setup, "lock") == 1
    assert run(setup, "lock", "--allow-dirty") == 0
    lock = setup[3].with_name("registry.lock.toml").read_text(encoding="utf-8")
    assert 'commit = ""' in lock
    assert tree_hash(source) in lock


@pytest.mark.parametrize("mode", ["installer", "manual"])
def test_guidance(setup, capsys, mode):
    source, target, home, config, registry = setup
    registry.write_text(registry.read_text(encoding="utf-8").replace('"copy"', f'"{mode}"')
                        + 'installer = "fixture-installer"\n', encoding="utf-8")
    assert run(setup, "lock") == 0
    (target / "sample").mkdir(parents=True)
    assert state(setup, capsys) == "unknown"
    before = snapshot(target)
    assert run(setup, "sync", "--apply") == 0
    assert git(source, "rev-parse", "HEAD") in capsys.readouterr().out
    assert snapshot(target) == before
    assert not home.exists()
    (target / "sample" / "SKILL.md").write_bytes((source / "SKILL.md").read_bytes())
    assert state(setup, capsys) == "up_to_date"


def test_tree_hash_prunes_git_and_sorts_by_relative_path(tmp_path, monkeypatch):
    import os
    from pathlib import Path

    expected = hashlib.sha256()
    for name in ("a.txt", "a/z", "b/.gitkeep"):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x")
        expected.update(name.encode("utf-8") + b"\0" + (1).to_bytes(8, "big") + b"x")
    for folder in (tmp_path, tmp_path / "b"):
        (folder / ".git").mkdir()
        (folder / ".git" / "ignored").write_bytes(b"ignored")
    scandir = os.scandir

    def checked(path):
        assert Path(path).name != ".git"
        return scandir(path)

    monkeypatch.setattr(os, "scandir", checked)
    assert tree_hash(tmp_path) == "sha256:" + expected.hexdigest()


def test_tree_hash_refuses_linked_directories(tmp_path, monkeypatch):
    from agent_core.registry import storage

    linked = tmp_path / "linked"
    linked.mkdir()
    monkeypatch.setattr(storage, "linked", lambda path: path == linked)
    with pytest.raises(storage.Refused, match="Linked entry"):
        tree_hash(tmp_path)


def test_raw_hash(tmp_path):
    nested = tmp_path / "sub"
    nested.mkdir()
    (nested / "file").write_bytes(b"a\r\n")
    expected = hashlib.sha256(b"sub/file\0" + (3).to_bytes(8, "big") + b"a\r\n").hexdigest()
    assert tree_hash(tmp_path) == "sha256:" + expected
    (nested / "file").write_bytes(b"a\n")
    assert tree_hash(tmp_path) != "sha256:" + expected


def test_failed_state_write_restores_original(setup, monkeypatch):
    assert run(setup, "lock") == 0
    installed = setup[1] / "sample"
    installed.mkdir(parents=True)
    (installed / "old").write_bytes(b"original")
    before = snapshot(setup[1])

    def fail(*args):
        raise OSError("fixture")

    monkeypatch.setattr("agent_core.registry.write_state", fail)
    assert run(setup, "sync", "--apply") == 2
    assert snapshot(setup[1]) == before
    assert not list((setup[2] / "backups").glob("*/codex/sample"))


def test_head_is_shared_only_for_same_source_in_one_listing(setup, monkeypatch, capsys):
    source, target, _, _, registry = setup
    target.mkdir()
    skills = [(source, "first"), (source, "second"), (target, "third")]
    registry.write_text("".join(
        f'[[skill]]\nname="{name}"\nsource="{path.as_posix()}"\nskill_dir="{name}"\n'
        'install="copy"\ntargets=["codex"]\n'
        for path, name in skills
    ), encoding="utf-8")
    calls = []

    def read_head(path):
        calls.append(path)
        return ("a" if path == source else "b") * 40

    monkeypatch.setattr("agent_core.registry.head", read_head)
    for command in ("list", "status"):
        calls.clear()
        assert run(setup, command, "--json") == 0
        rows = json.loads(capsys.readouterr().out)
        assert [row["source_commit"] for row in rows] == ["a" * 40, "a" * 40, "b" * 40]
        assert calls == [source, target]
