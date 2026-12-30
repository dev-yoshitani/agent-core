"""Read-only diagnostics for Agent Core and its local skill sources."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib

from agent_core.checks import load_builtin_checks
from agent_core.checks.base import CheckResult, Finding, get_check
from agent_core.checks.runner import ProfileError, load_profile
from agent_core.config import (
    ConfigError, find_repo_root, load_local_config, resolve_path_template, resolve_target_path,
)
from agent_core.resources import is_bundled_root, resolve_registry_paths
from agent_core.verdict import exit_code_for, overall


EXCLUDED = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".agent-core",
            ".mypy_cache", ".ruff_cache", ".tox", "node_modules", ".work", "build", "dist"}
CODE_TYPES = {".py", ".toml", ".json", ".yaml", ".yml", ".ini", ".cfg", ".ps1", ".bat", ".sh"}
TEXT_TYPES = CODE_TYPES | {".md", ".txt", ".csv", ".tsv", ".xml", ".rst", ".jsonl"}
WINDOWS_PATH = re.compile(r"(?<![\w:/\\])[A-Za-z]:[\\/]")
STUDENT = re.compile(r"(?im)^[ \t]*(?:学籍番号|student[_ ]id)[：:,\t ]+([A-Z0-9]{6,14})[ \t]*$")
NAME = re.compile(r"(?m)^[ \t]*(?:氏名|本名)[：:][ \t]*([一-龯々ぁ-ヶ]{2,}(?:[ \t　]+[一-龯々ぁ-ヶ]{2,})?)[ \t]*$")
FICTIONAL = ("架空", "仮名", "サンプル", "ダミー", "テスト", "例示")


def result(check_id, status="pass", messages=(), skip_reason=None):
    severity = "warning" if status == "warn" else "error"
    return CheckResult(check_id, status, [
        Finding(check_id, severity, message, file, line) for message, file, line in messages
    ], 0, skip_reason)


def note(message, file=None, line=None):
    return message, file, line


def read_toml(file):
    return tomllib.loads(file.read_text(encoding="utf-8"))


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def registry(root, *, registry_path=None, lock_path=None):
    reg_file = registry_path or (root / "registry.toml")
    lock_file = lock_path or (root / "registry.lock.toml")
    skills = read_toml(reg_file).get("skill")
    if not isinstance(skills, list) or not skills:
        raise ValueError("registry.toml requires at least one [[skill]]")
    names = set()
    for skill in skills:
        if not isinstance(skill, dict) or not all(nonempty(skill.get(k)) for k in ("name", "source", "install")):
            raise ValueError("Each registry skill requires name, source and install")
        name = skill["name"]
        if name in names:
            raise ValueError(f"Duplicate skill: {name}")
        names.add(name)
        if skill["install"] not in {"copy", "installer", "manual"}:
            raise ValueError(f"Invalid install mode for {name}")
        targets = skill.get("targets")
        if not isinstance(targets, list) or not targets or not all(map(nonempty, targets)):
            raise ValueError(f"Missing or invalid targets for {name}")
    locks = read_toml(lock_file).get("skills")
    if not isinstance(locks, dict):
        raise ValueError("registry.lock.toml requires a [skills] table")
    for name, entry in locks.items():
        keys = ("version", "commit", "content_hash", "locked_at")
        if not isinstance(entry, dict) or any(not isinstance(entry.get(key), str) for key in keys):
            raise ValueError(f"Invalid lock entry for {name}")
        commit = entry["commit"]
        if commit and not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
            raise ValueError(f"Invalid lock commit for {name}")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", entry["content_hash"]) or not entry["locked_at"]:
            raise ValueError(f"Invalid hash or lock date for {name}")
    warnings = [note(f"No lock entry for {name}") for name in sorted(names - locks.keys())]
    return skills, locks, result("registry", "warn" if warnings else "pass", warnings)


def profiles(root):
    paths = sorted((root / "profiles").glob("*.toml"))
    if not paths:
        return result("profiles", "skip", skip_reason="No profiles/*.toml found")
    load_builtin_checks()
    errors = []
    for path in paths:
        file = path.relative_to(root).as_posix()
        try:
            profile = load_profile(path)
            for check in profile.checks:
                if get_check(check.id) is None:
                    errors.append(note(f"Unregistered check ID: {check.id}", file))
        except (ProfileError, UnicodeError) as exc:
            errors.append(note(str(exc), file))
    return result("profiles", "error" if errors else "pass", errors)


def python_version():
    return sys.version_info


def has_commit(executable, source, commit):
    proc = subprocess.run(
        [executable, "--no-optional-locks", "-C", str(source), "cat-file", "-e", f"{commit}^{{commit}}"],
        capture_output=True, check=False,
    )
    return proc.returncode == 0


def local_checks(skills, locks, config_path, git_path):
    try:
        config = load_local_config(config_path)
    except (ConfigError, UnicodeError) as exc:
        return [result("config", "error", [note(str(exc))])]
    targets = sorted({target for skill in skills for target in skill["targets"]})
    warnings = []
    errors = []
    missing = []
    commit_checks = {}
    for target in targets:
        try:
            if resolve_target_path(config.targets.get(target, "")) is None:
                warnings.append(note(f"Target path is unset: {target}"))
        except RuntimeError as exc:
            errors.append(note(f"Cannot resolve target {target}: {exc}"))
    for skill in skills:
        name = skill["name"]
        try:
            source = resolve_path_template(skill["source"], config.vars)
        except (ConfigError, RuntimeError) as exc:
            errors.append(note(f"{name}: {exc}"))
            continue
        commit = locks.get(name, {}).get("commit", "")
        if not source.is_dir():
            missing.append(note(f"Missing source for {name}: {source}"))
        elif commit and git_path:
            # Keep source spelling distinct even on case-sensitive Windows directories.
            key = (str(source), commit)
            if key not in commit_checks:
                commit_checks[key] = has_commit(git_path, source, commit)
            if not commit_checks[key]:
                missing.append(note(f"Missing locked commit for {name}: {commit}"))
    status = "error" if errors else "warn" if warnings else "pass"
    findings = result("config", status, errors)
    findings.findings.extend(result("config", "warn", warnings).findings)
    return [findings, result("sources", "fail" if missing else "pass", missing)]


def repo_files(root):
    def walk_error(exc):
        raise exc

    for folder, dirs, files in os.walk(root, onerror=walk_error):
        parent = Path(folder)
        dirs[:] = sorted(name for name in dirs if name not in EXCLUDED
                         and not (parent / name).is_symlink()
                         and not getattr(parent / name, "is_junction", lambda: False)())
        for name in sorted(files):
            path = parent / name
            if not path.is_symlink():
                yield path


def fixture_risk(line):
    if any(marker in line for marker in FICTIONAL):
        return False
    student = STUDENT.search(line)
    return bool(NAME.search(line) or (student and set(student[1]) != {"0"}))


def scan(root):
    privacy = []
    portability = []
    for path in repo_files(root):
        relative = path.relative_to(root)
        suffix = path.suffix.lower()
        fixture = relative.parts[:2] == ("tests", "fixtures")
        third_party_vendor = relative.parts[:2] == ("writing", "vendor")
        code = not fixture and relative.parts[0] != "docs" and suffix in CODE_TYPES
        file = relative.as_posix()
        if not fixture and suffix in {".docx", ".pdf", ".xlsx"}:
            privacy.append(note("Document outside tests/fixtures", file))
        if code or (fixture and suffix in TEXT_TYPES):
            for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
                if fixture and fixture_risk(line):
                    privacy.append(note("Possible personal data in fixture", file, number))
                if code and not third_party_vendor and WINDOWS_PATH.search(line):
                    portability.append(note("Hard-coded Windows absolute path", file, number))
    return [result("privacy", "fail" if privacy else "pass", privacy),
            result("portability", "fail" if portability else "pass", portability)]


def cli_doctor(args) -> int:
    root = find_repo_root()
    git_path = shutil.which("git")
    checks = [result("python") if python_version() >= (3, 11) else
              result("python", "error", [note("Python 3.11 or later is required")])]
    checks.append(result("git") if git_path else result(
        "git", "warn", [note("Git unavailable; lock commits cannot be verified or retrieved")],
    ))
    try:
        reg_path, lock_read_path, _, _ = resolve_registry_paths(
            registry_arg=getattr(args, "registry", None),
            lock_arg=getattr(args, "lock", None),
            repo_root=root,
        )
        skills, locks, registry_result = registry(
            root, registry_path=reg_path, lock_path=lock_read_path
        )
        checks.append(registry_result)
    except (OSError, ValueError) as exc:
        skills, locks = [], {}
        checks.append(result("registry", "error", [note(str(exc))]))
    checks.append(profiles(root))
    if not args.repo_only:
        try:
            checks.extend(local_checks(skills, locks, args.config, git_path))
        except OSError as exc:
            checks.append(result("sources", "error", [note(str(exc))]))
    if not is_bundled_root(root):
        try:
            checks.extend(scan(root))
        except (OSError, UnicodeError) as exc:
            checks.append(result("repo_scan", "error", [note(str(exc))]))
    verdict = overall(checks, {check.check_id for check in checks})
    code = exit_code_for(verdict)
    if args.as_json:
        print(json.dumps({
            "verdict": verdict, "exit_code": code, "repo_only": args.repo_only,
            "checks": [check.to_dict() for check in checks],
        }, ensure_ascii=True, indent=2))
    else:
        print(f"Doctor: {verdict}")
        for check in checks:
            print(f"- [{check.status}] {check.check_id}")
            if check.skip_reason:
                print(f"  {check.skip_reason}")
            for finding in check.findings:
                location = finding.file or ""
                if finding.line is not None:
                    location += f":{finding.line}"
                print(f"  {location} {finding.message}".rstrip())
    return code
