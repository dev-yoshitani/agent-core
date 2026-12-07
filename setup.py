"""Setuptools build hook to bundle profiles/, rules/, writing/, and sample registry into wheel."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py as _build_py
from setuptools.command.sdist import sdist as _sdist

REPO_ROOT = Path(__file__).resolve().parent
BUNDLED_DIRS = ("profiles", "rules", "writing")
BUNDLED_FILES = ("registry.toml", "registry.lock.toml", "docs/THIRD_PARTY_NOTICES.md")
FORBIDDEN_SUFFIXES = frozenset({".pyc", ".pyo", ".pdf", ".docx", ".doc", ".xlsx", ".xls", ".csv", ".tsv", ".zip"})
# Vendored files that are allowed despite a forbidden suffix (tsuzuri's bundled proofreading dictionary).
ALLOWED_VENDOR_FILES = frozenset({"writing/vendor/tsuzuri/references/words.tsv"})


def _is_allowed_vendor_file(dirpath: str, name: str) -> bool:
    candidate = Path(dirpath, name).as_posix()
    return any(candidate == rel or candidate.endswith("/" + rel) for rel in ALLOWED_VENDOR_FILES)


def _ignore_copy(dirpath: str, names: list[str]) -> list[str]:
    ignored: list[str] = []
    for n in names:
        low = n.lower()
        if n == "__pycache__" or n == ".env" or n.startswith(".env."):
            ignored.append(n)
        elif Path(low).suffix in FORBIDDEN_SUFFIXES and not _is_allowed_vendor_file(dirpath, n):
            ignored.append(n)
    if Path(dirpath).name == "assets" and "algo-artis.png" in names:
        ignored.append("algo-artis.png")
    return ignored


def _git_tracked_files(rel_dir: str) -> list[str] | None:
    """Return Git-tracked POSIX paths under `rel_dir` when building from a git checkout."""
    if not (REPO_ROOT / ".git").exists():
        return None
    proc = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "-z", "--", rel_dir],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    raw = proc.stdout.decode("utf-8", errors="strict")
    return [item for item in raw.split("\0") if item]


def _check_clean_bundled_tree_for_sdist() -> None:
    """Refuse to build an sdist from a git checkout that has untracked or ignored files in bundled dirs."""
    if not (REPO_ROOT / ".git").exists():
        return
    proc = subprocess.run(
        [
            "git", "-C", str(REPO_ROOT), "status", "--porcelain",
            "--untracked-files=all", "--ignored=matching", "--", *BUNDLED_DIRS,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        return
    dirty = [
        ln for ln in proc.stdout.splitlines()
        if ln.strip() and "__pycache__" not in ln and not ln.rstrip().endswith(".pyc")
    ]
    if dirty:
        raise RuntimeError(
            "Refusing to build sdist with untracked or ignored files under bundled directories:\n"
            + "\n".join(dirty)
        )


class SdistWithCleanCheck(_sdist):
    def run(self) -> None:
        _check_clean_bundled_tree_for_sdist()
        super().run()


class BuildPyWithBundled(_build_py):
    def run(self) -> None:
        super().run()
        if self.editable_mode:
            return
        bundled_dst = Path(self.build_lib) / "agent_core" / "_bundled"
        if bundled_dst.exists():
            shutil.rmtree(bundled_dst)
        bundled_dst.mkdir(parents=True, exist_ok=True)
        for rel_dir in BUNDLED_DIRS:
            src = REPO_ROOT / rel_dir
            if not src.is_dir():
                raise FileNotFoundError(f"Required bundled directory is missing: {src}")
            tracked = _git_tracked_files(rel_dir)
            if tracked is not None:
                if not tracked:
                    raise FileNotFoundError(f"No git-tracked files found under required directory: {rel_dir}")
                for rel_posix in tracked:
                    if Path(rel_posix).name == "algo-artis.png":
                        continue
                    src_file = REPO_ROOT / rel_posix
                    if not src_file.is_file():
                        raise FileNotFoundError(f"Tracked bundled file missing on disk: {src_file}")
                    dst_file = bundled_dst / rel_posix
                    dst_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_file, dst_file)
            else:
                shutil.copytree(src, bundled_dst / rel_dir, ignore=_ignore_copy)
        for rel_file in BUNDLED_FILES:
            src = REPO_ROOT / rel_file
            if not src.is_file():
                raise FileNotFoundError(f"Required bundled file is missing: {src}")
            dst = bundled_dst / rel_file
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)


setup(cmdclass={"build_py": BuildPyWithBundled, "sdist": SdistWithCleanCheck})
