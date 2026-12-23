"""Profile lookup: standard names come from the shipped profiles, explicit paths are taken literally."""
from __future__ import annotations

import warnings
from pathlib import Path

import pytest

from agent_core import api
from agent_core.checks.runner import ProfileError, resolve_profile_path
from agent_core.resources import resolve_profiles_dir

PROFILE_TOML = '[[check]]\nid = "text.style"\nrequired = true\n'


@pytest.fixture
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_standard_name_is_not_shadowed_by_a_file_in_the_working_directory(workdir: Path) -> None:
    (workdir / "scholarship").write_text(PROFILE_TOML, encoding="utf-8")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert resolve_profile_path("scholarship") == (resolve_profiles_dir() / "scholarship.toml").resolve()


@pytest.mark.parametrize("spec", ["./mine.toml", "sub/mine.toml", Path("mine.toml"), Path("scholarship")])
def test_missing_explicit_path_is_an_error_and_never_falls_back(workdir: Path, spec: str | Path) -> None:
    with pytest.raises(ProfileError, match="does not exist"):
        resolve_profile_path(spec)


def test_existing_explicit_paths_are_used_as_given(workdir: Path) -> None:
    (workdir / "sub").mkdir()
    for rel in ("mine.toml", "sub/mine.toml", "scholarship"):
        (workdir / rel).write_text(PROFILE_TOML, encoding="utf-8")
    assert resolve_profile_path("./mine.toml") == (workdir / "mine.toml").resolve()
    assert resolve_profile_path("sub/mine.toml") == (workdir / "sub" / "mine.toml").resolve()
    assert resolve_profile_path("./scholarship") == (workdir / "scholarship").resolve()
    assert resolve_profile_path(Path("scholarship")) == (workdir / "scholarship").resolve()


def test_bare_toml_name_prefers_the_working_directory_then_the_shipped_profiles(workdir: Path) -> None:
    shipped = (resolve_profiles_dir() / "scholarship.toml").resolve()
    assert resolve_profile_path("scholarship.toml") == shipped
    (workdir / "scholarship.toml").write_text(PROFILE_TOML, encoding="utf-8")
    assert resolve_profile_path("scholarship.toml") == (workdir / "scholarship.toml").resolve()


def test_bare_file_name_still_works_with_a_deprecation_warning(workdir: Path) -> None:
    (workdir / "my-profile").write_text(PROFILE_TOML, encoding="utf-8")
    with pytest.warns(DeprecationWarning, match="my-profile"):
        assert resolve_profile_path("my-profile") == (workdir / "my-profile").resolve()


def test_unknown_name_is_an_error(workdir: Path) -> None:
    with pytest.raises(ProfileError, match="Profile not found"):
        resolve_profile_path("no-such-profile")


def test_report_names_the_profile_the_caller_asked_for(workdir: Path) -> None:
    draft = workdir / "draft.md"
    draft.write_text("# 題目\n\n本文です。\n", encoding="utf-8")
    own = workdir / "mine.toml"
    own.write_text(PROFILE_TOML, encoding="utf-8")
    assert api.run_profile("structural-review", [draft]).profile == "structural-review"
    assert api.run_profile(own, [draft]).profile == str(own)
