"""Skill Registry CLI and copy synchronization."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

from agent_core.config import (
    ConfigError, default_agent_core_home, find_repo_root, load_local_config,
    resolve_path_template, resolve_target_path,
)
from agent_core.resources import resolve_registry_paths
from agent_core.verdict import exit_code_for

from .storage import (
    Refused, atomic_text, git, linked, read_toml, source_tree, tree_hash, version,
    write_lock,
)


def identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError(f"Invalid registry identifier: {value}")
    return value


def relative_dir(value):
    path = Path(value)
    if path.anchor or ".." in path.parts:
        raise ValueError(f"Invalid skill_dir: {value}")
    return path


def head(source):
    if not source.is_dir():
        raise FileNotFoundError(source)
    result = git(source, "rev-parse", "--show-toplevel")
    if result.returncode or Path(result.stdout.strip()).resolve() != source.resolve():
        if (source / ".git").exists():
            raise OSError(result.stderr.strip() or f"Cannot read repository at {source}")
        return ""
    result = git(source, "rev-parse", "HEAD")
    if result.returncode:
        raise OSError(result.stderr.strip())
    return result.stdout.strip()


def lock_entry(source, skill_dir, allow_dirty):
    commit = head(source)
    dirty = False
    if commit:
        result = git(source, "status", "--porcelain", "--untracked-files=all")
        if result.returncode:
            raise OSError(result.stderr.strip())
        dirty = bool(result.stdout)
        if dirty and not allow_dirty:
            raise Refused(f"Dirty source: {source}")
    with source_tree(source, skill_dir, "" if dirty else commit) as tree:
        content = tree_hash(tree)
        label = version(tree)
    if not label and skill_dir.parts:
        if commit and not dirty:
            marker = git(source, "show", f"{commit}:VERSION")
            if marker.returncode == 0:
                label = marker.stdout.strip()
        elif (source / "VERSION").is_file():
            label = (source / "VERSION").read_text(encoding="utf-8").strip()
    if not label and commit:
        label = git(source, "describe", "--tags", "--always", commit).stdout.strip()
    return {
        "commit": "" if dirty else commit,
        "version": label,
        "content_hash": content,
        "locked_at": datetime.now(timezone.utc).date().isoformat(),
    }


def write_state(home, records):
    atomic_text(home / "state.json", json.dumps(records, indent=2, ensure_ascii=False) + "\n")


def read_state(home):
    path = home / "state.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _state_signature(home):
    try:
        info = (home / "state.json").stat()
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


@contextmanager
def mutation(root):
    root.mkdir(parents=True, exist_ok=True)
    guard = root / ".registry-operation"
    try:
        guard.mkdir()
    except FileExistsError as exc:
        raise Refused(f"Registry operation already in progress: {guard}") from exc
    try:
        yield
    finally:
        guard.rmdir()


def target_state(dest, entry, install, previous):
    if not dest.exists() and not linked(dest):
        return "missing"
    if install != "copy":
        installed = version(dest)
        if not installed or not entry["version"]:
            return "unknown"
        if installed == entry["version"]:
            return "up_to_date"
        pattern = r"v?(\d+)\.(\d+)(?:\.(\d+))?"
        actual = re.fullmatch(pattern, installed)
        wanted = re.fullmatch(pattern, entry["version"])
        if actual and wanted:
            left = tuple(int(v or 0) for v in actual.groups())
            right = tuple(int(v or 0) for v in wanted.groups())
            return "outdated" if left < right else "unknown"
        return "unknown"
    if linked(dest) or not dest.is_dir():
        return "modified_locally"
    try:
        installed = tree_hash(dest)
    except Refused:
        return "modified_locally"
    if installed == entry["content_hash"]:
        return "up_to_date"
    if previous and installed != previous:
        return "modified_locally"
    return "outdated"


def replace_tree(dest, tree, persist):
    """Prepare contents on the destination volume and undo a failed publication."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        old = Path(tmp) / "previous"
        staged = Path(tmp) / "new"
        present = dest.exists()
        if tree is not None:
            shutil.copytree(tree, staged)
        if present:
            dest.rename(old)
        published = False
        try:
            if tree is not None:
                staged.rename(dest)
                published = True
            persist()
        except BaseException:
            if published:
                dest.rename(staged)
            if present:
                old.rename(dest)
            raise


def sync_copy(dest, tree, entry, home, key, apply, force):
    def current(records):
        return target_state(dest, entry, "copy", records.get(key))

    if not apply:
        print(f"{key}: {current(read_state(home))} (dry-run)")
        return
    with mutation(home):
        records = read_state(home)
        state = current(records)
        if state == "up_to_date":
            print(f"{key}: {state}")
            return
        if state == "modified_locally" and not force:
            raise Refused(f"{key}: modified_locally (use --force)")
        if dest.exists() or linked(dest):
            tree_hash(dest)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        backup = (home / "backups" / stamp).joinpath(*key.split("/"))
        backup.parent.mkdir(parents=True, exist_ok=True)
        try:
            if dest.exists():
                shutil.copytree(dest, backup)
            else:
                backup.with_suffix(".absent").touch(exist_ok=False)
            records[key] = entry["content_hash"]
            replace_tree(dest, tree, lambda: write_state(home, records))
        except BaseException:
            if backup.exists():
                shutil.rmtree(backup)
            backup.with_suffix(".absent").unlink(missing_ok=True)
            raise
        print(f"{key}: synced")


def rollback(dest, home, key):
    with mutation(home):
        if dest.exists() or linked(dest):
            tree_hash(dest)
        candidates = sorted((home / "backups").glob(f"*/{key}"), reverse=True)
        candidates += list((home / "backups").glob(f"*/{key}.absent"))
        if not candidates:
            raise Refused(f"No backup: {key}")
        backup = max(candidates)
        tree = backup if backup.is_dir() else None
        records = read_state(home)
        if tree is None:
            records.pop(key, None)
        else:
            records[key] = tree_hash(tree)
        replace_tree(dest, tree, lambda: write_state(home, records))
        print(f"{key}: restored {backup}")


def show(rows, as_json):
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    for row in rows:
        print("  ".join(str(value) for value in row.values()))


def source_location(config, skill):
    return resolve_path_template(skill["source"], config.vars), relative_dir(skill.get("skill_dir", "."))


def inspect_source(config, skill, entry, source_heads):
    try:
        source, skill_dir = source_location(config, skill)
        key = str(source)
        if key not in source_heads:
            source_heads[key] = head(source)
        current = source_heads[key]
        with source_tree(source, skill_dir, entry["commit"] if entry else "") as tree:
            if not tree.is_dir():
                return False, current
            if entry and tree_hash(tree) != entry["content_hash"]:
                return False, current
        return True, current
    except (ConfigError, FileNotFoundError, Refused):
        return False, ""


def run(args):
    root = find_repo_root()
    registry_path, lock_read_path, lock_write_path, _ = resolve_registry_paths(
        registry_arg=getattr(args, "registry", None),
        lock_arg=getattr(args, "lock", None),
        repo_root=root,
    )
    command = args.skills_command
    config = load_local_config(args.config)
    home = default_agent_core_home()
    # One HEAD per source in this listing. Each skill still checks its own tree.
    source_heads = {}
    skills = read_toml(registry_path)["skill"]
    name = getattr(args, "name", None)
    requested = getattr(args, "target", None)
    selected = [skill for skill in skills if name is None or skill["name"] == name]
    if not selected:
        raise ValueError(f"Unknown skill: {name}")
    for skill in selected:
        identifier(skill["name"])
        for target in skill["targets"]:
            identifier(target)
        if skill["install"] not in {"copy", "installer", "manual"}:
            raise ValueError(f"Invalid install mode: {skill['install']}")
    if requested and not any(requested in skill["targets"] for skill in selected):
        raise ValueError(f"Unknown target: {requested}")
    locks = read_toml(lock_read_path).get("skills", {}) if lock_read_path.is_file() else {}
    if command == "lock":
        lock_write_path.parent.mkdir(parents=True, exist_ok=True)
        with mutation(lock_write_path.parent):
            locks = read_toml(lock_read_path).get("skills", {}) if lock_read_path.is_file() else {}
            for skill in selected:
                source, skill_dir = source_location(config, skill)
                locks[skill["name"]] = lock_entry(source, skill_dir, args.allow_dirty)
            write_lock(lock_write_path, locks)
        return "PASS"

    rows = []
    state_snapshot = None
    state_signature = None
    partial = False
    for skill in selected:
        skill_name = skill["name"]
        install = skill["install"]
        entry = locks.get(skill_name)
        if command in {"list", "status"}:
            available, current = inspect_source(config, skill, entry, source_heads)
        for target in skill["targets"]:
            if requested and target != requested:
                continue
            base = resolve_target_path(config.targets.get(target, ""))
            dest = base / skill_name if base is not None else None
            key = f"{target}/{skill_name}"
            if command in {"list", "status"}:
                if not entry:
                    status = "unlocked"
                elif not available:
                    status = "source_missing"
                elif dest is None:
                    status = "unknown"
                else:
                    # Stat before reading so a concurrent replacement cannot give
                    # an old snapshot the signature of the new file.
                    signature = _state_signature(home)
                    if state_snapshot is None or signature != state_signature:
                        state_snapshot = read_state(home)
                        state_signature = signature
                    status = target_state(dest, entry, install, state_snapshot.get(key))
                fixed = entry or {}
                rows.append({
                    "name": skill_name, "install": install, "target": target,
                    "version": fixed.get("version", ""), "commit": fixed.get("commit", ""),
                    "source_commit": current, "newer_source": bool(current and fixed.get("commit") and
                                                                   current != fixed["commit"]),
                    "destination": str(dest) if dest else None, "status": status,
                })
                continue
            if command == "sync" and install != "copy":
                guidance = skill.get("installer", "") if install == "installer" else "Follow manual installation instructions"
                print(f"{key}: {install}, lock commit {(entry or {}).get('commit') or '(none)'}; {guidance}")
                continue
            if dest is None:
                print(f"WARNING: target path is unset: {target}", file=sys.stderr)
                partial = True
                continue
            if command == "rollback":
                if install != "copy":
                    raise Refused(f"Rollback requires copy mode: {skill_name}")
                rollback(dest, home, key)
                continue
            if not entry:
                raise Refused(f"Unlocked skill: {skill_name}")
            source, skill_dir = source_location(config, skill)
            if dest.resolve().is_relative_to(source.resolve()) or source.resolve().is_relative_to(dest.resolve()):
                raise Refused(f"Source and target overlap: {dest}")
            with source_tree(source, skill_dir, entry["commit"]) as tree:
                if not tree.is_dir() or tree_hash(tree) != entry["content_hash"]:
                    raise Refused(f"Locked content is unavailable: {skill_name}")
                # For byte-only locks, freeze a snapshot before publishing it.
                if args.apply and not entry["commit"]:
                    with TemporaryDirectory() as tmp:
                        staged = Path(tmp) / "skill"
                        shutil.copytree(tree, staged)
                        if tree_hash(staged) != entry["content_hash"]:
                            raise Refused(f"Source changed during staging: {skill_name}")
                        sync_copy(dest, staged, entry, home, key, True, args.force)
                else:
                    sync_copy(dest, tree, entry, home, key, args.apply, args.force)
    if command in {"list", "status"}:
        show(rows, args.as_json)
    return "PARTIAL" if partial else "PASS"


def cli_skills(args) -> int:
    try:
        verdict = run(args)
    except Refused as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        verdict = "FAIL"
    except (ConfigError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        verdict = "ERROR"
    return exit_code_for(verdict)
