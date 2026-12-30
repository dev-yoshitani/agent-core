"""Read locked source trees and atomically persist registry metadata."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import tomllib


class Refused(Exception):
    """An operation could not safely proceed."""


def linked(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _skill_files(root):
    pending = [root]
    while pending:
        directory = pending.pop()
        if linked(directory):
            raise Refused(f"Linked entry in skill: {directory.relative_to(root)}")
        for path in directory.iterdir():
            if path.name == ".git":
                continue
            if path.is_dir():
                pending.append(path)
            else:
                yield path


def tree_hash(root):
    digest = hashlib.sha256()
    if not root.is_dir() or linked(root):
        raise Refused(f"Invalid skill directory: {root}")
    # The digest uses global POSIX path order, independent of traversal order.
    for path in sorted(_skill_files(root), key=lambda p: p.relative_to(root).as_posix()):
        relative = path.relative_to(root)
        if linked(path):
            raise Refused(f"Linked entry in skill: {relative}")
        if not path.is_file():
            raise Refused(f"Unsupported file: {relative}")
        data = path.read_bytes()
        digest.update(relative.as_posix().encode("utf-8") + b"\0")
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return "sha256:" + digest.hexdigest()


def git(path, *args):
    return subprocess.run(
        ["git", "--no-optional-locks", "-C", str(path), *args],
        capture_output=True, encoding="utf-8", errors="replace",
    )


@contextmanager
def source_tree(source, skill_dir, commit):
    if not commit:
        yield source / skill_dir
        return
    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", commit):
        raise ValueError(f"Invalid commit: {commit}")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        archive = root / "tree.tar"
        args = ["git", "--no-optional-locks", "-C", str(source), "archive",
                "--format=tar", f"--output={archive}", commit]
        if skill_dir != Path("."):
            args.extend(["--", skill_dir.as_posix()])
        result = subprocess.run(args, capture_output=True)
        if result.returncode:
            raise FileNotFoundError(f"Cannot archive {commit} from {source}")
        extracted = root / "tree"
        with tarfile.open(archive) as tar:
            for member in tar:
                relative = PurePosixPath(member.name)
                if (relative.is_absolute() or ".." in relative.parts
                        or "\\" in member.name or ":" in member.name):
                    raise ValueError(f"Invalid archive path: {member.name}")
                dest = extracted.joinpath(*relative.parts)
                if member.isdir():
                    dest.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(member) as stream, dest.open("xb") as out:
                        shutil.copyfileobj(stream, out)
                else:
                    raise Refused(f"Unsupported archive entry: {member.name}")
        yield extracted / skill_dir


def version(root):
    md = root / "SKILL.md"
    if md.is_file():
        front = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)",
                         md.read_text(encoding="utf-8-sig"), re.DOTALL)
        if front:
            value = re.search(r"^[ \t]*version:[ \t]*(.+)$", front[1], re.MULTILINE)
            if value:
                return value[1].strip().strip("'\"")
    marker = root / "VERSION"
    return marker.read_text(encoding="utf-8").strip() if marker.is_file() else ""


def read_toml(path):
    return tomllib.loads(path.read_text(encoding="utf-8"))


def atomic_text(path, value):
    with TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / "payload"
        staged.write_text(value, encoding="utf-8", newline="\n")
        staged.replace(path)


def write_lock(path, entries):
    lines = []
    for name, entry in sorted(entries.items()):
        lines.append(f"[skills.{json.dumps(name, ensure_ascii=False)}]")
        for key in ("version", "commit", "content_hash", "locked_at"):
            lines.append(f"{key} = {json.dumps(entry[key], ensure_ascii=False)}")
        lines.append("")
    atomic_text(path, "\n".join(lines))
