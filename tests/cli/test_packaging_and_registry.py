"""TDD tests for WP-H: packaging, resources, --registry/--lock, duplicate check ID."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import agent_core
from agent_core import api, doctor, registry as reg_mod
from agent_core.checks.runner import ProfileError, load_profile
from agent_core.cli import main


def test_version_is_0_3_0() -> None:
    assert agent_core.__version__ == "0.3.0"


def test_duplicate_check_id_raises_profile_error_and_api_returns_error(tmp_path: Path) -> None:
    dup = tmp_path / "dup.toml"
    dup.write_text(
        '[[check]]\nid = "text.style"\nrequired = true\n\n'
        '[[check]]\nid = "text.style"\nrequired = false\n',
        encoding="utf-8",
    )
    with pytest.raises(ProfileError, match="Duplicate"):
        load_profile(dup)

    draft = tmp_path / "draft.md"
    draft.write_text("# 題目\n\n本文です。\n", encoding="utf-8")
    rep = api.run_profile(dup, paths=[draft])
    assert rep.verdict == "ERROR"
    assert rep.exit_code == 2


def test_skills_and_doctor_external_registry_and_lock_cli_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "src" / "demo-skill"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text("# demo\n", encoding="utf-8")
    (src / "VERSION").write_text("1.0.0\n", encoding="utf-8")

    overlay = tmp_path / "overlay"
    overlay.mkdir()
    reg_file = overlay / "registry.toml"
    reg_file.write_text(
        '[[skill]]\n'
        'name = "demo-skill"\n'
        'source = "${SRC_ROOT}/demo-skill"\n'
        'install = "copy"\n'
        'targets = ["codex"]\n'
        'profile = "scholarship"\n',
        encoding="utf-8",
    )
    lock_file = overlay / "registry.lock.toml"
    lock_file.write_text("[skills]\n", encoding="utf-8")

    home = tmp_path / "home"
    home.mkdir()
    cfg = home / "config.toml"
    target_codex = tmp_path / "targets" / "codex"
    cfg.write_text(
        f'[vars]\nSRC_ROOT = "{(tmp_path / "src").as_posix()}"\n'
        f'[targets]\ncodex = "{target_codex.as_posix()}"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT_CORE_HOME", str(home))
    monkeypatch.setenv("AGENT_CORE_CONFIG", str(cfg))

    # 1) lock with --registry writes sibling registry.lock.toml
    rc = main(["skills", "lock", "--registry", str(reg_file), "--config", str(cfg)])
    assert rc == 0
    assert "demo-skill" in lock_file.read_text(encoding="utf-8")

    # 2) list with AGENT_CORE_REGISTRY env var
    monkeypatch.setenv("AGENT_CORE_REGISTRY", str(reg_file))
    capsys.readouterr()
    rc = main(["skills", "list", "--config", str(cfg), "--json"])
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 1
    assert rows[0]["name"] == "demo-skill"
    assert rows[0]["version"] == "1.0.0"

    # 3) sync --apply and rollback with --registry and explicit --lock
    custom_lock = tmp_path / "custom.lock.toml"
    custom_lock.write_text(lock_file.read_text(encoding="utf-8"), encoding="utf-8")
    rc = main([
        "skills", "sync", "demo-skill", "--target", "codex", "--apply",
        "--registry", str(reg_file), "--lock", str(custom_lock), "--config", str(cfg),
    ])
    assert rc == 0
    assert (target_codex / "demo-skill" / "SKILL.md").is_file()

    rc = main([
        "skills", "rollback", "demo-skill", "--target", "codex",
        "--registry", str(reg_file), "--lock", str(custom_lock), "--config", str(cfg),
    ])
    assert rc == 0
    assert not (target_codex / "demo-skill").exists()

    # 4) doctor --registry --config --json passes
    capsys.readouterr()
    rc = main(["doctor", "--registry", str(reg_file), "--config", str(cfg), "--json"])
    assert rc == 0
    doc_payload = json.loads(capsys.readouterr().out)
    assert doc_payload["verdict"] == "PASS"


def test_resources_and_doctor_do_not_scan_unrelated_cwd_when_bundled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from agent_core import resources

    # Create a dirty unrelated cwd with a PDF and a Windows path in .py
    dirty_cwd = tmp_path / "unrelated_cwd"
    dirty_cwd.mkdir()
    (dirty_cwd / "secret.pdf").write_bytes(b"%PDF-1.4\n")
    (dirty_cwd / "bad.py").write_text('p = "' + "Z" + ":/" + 'Temp/x"\n', encoding="utf-8")

    # Simulate bundled wheel layout
    bundled = tmp_path / "fake_bundled"
    (bundled / "profiles").mkdir(parents=True)
    (bundled / "profiles" / "scholarship.toml").write_text(
        '[[check]]\nid = "text.style"\nrequired = true\n', encoding="utf-8"
    )
    (bundled / "registry.toml").write_text(
        '[[skill]]\nname = "example"\nsource = "${S}"\ninstall = "copy"\ntargets = ["codex"]\nprofile = "scholarship"\n',
        encoding="utf-8",
    )
    (bundled / "registry.lock.toml").write_text("[skills]\n", encoding="utf-8")

    monkeypatch.chdir(dirty_cwd)
    monkeypatch.setattr(resources, "find_checkout_root", lambda start=None: None)
    monkeypatch.setattr(resources, "bundled_root", lambda: bundled)
    monkeypatch.setattr(doctor, "find_repo_root", lambda start=None: bundled)

    capsys.readouterr()
    rc = main(["doctor", "--repo-only", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == "PASS"
    check_ids = {c["check_id"] for c in payload["checks"]}
    assert "privacy" not in check_ids  # did not scan unrelated cwd
    assert "portability" not in check_ids

    # Bundled default lock write must go to AGENT_CORE_HOME, not read-only bundled dir
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("AGENT_CORE_HOME", str(home))
    reg_p, lock_r, lock_w, is_bundled = resources.resolve_registry_paths()
    assert is_bundled is True
    assert reg_p == bundled / "registry.toml"
    assert lock_w == home / "registry.lock.toml"


def test_unrelated_ancestor_pyproject_and_fake_rules_do_not_shadow_agent_core(tmp_path: Path) -> None:
    from agent_core import config, resources

    # Host project with its own pyproject.toml and a weakened fake rules/lab_report_style.toml
    host = tmp_path / "host_project"
    (host / "rules").mkdir(parents=True)
    (host / "pyproject.toml").write_text('[project]\nname = "some-other-app"\nversion = "0.1.0"\n', encoding="utf-8")
    (host / "rules" / "lab_report_style.toml").write_text("version = 1\n", encoding="utf-8")

    fake_venv_mod = host / ".venv" / "Lib" / "site-packages" / "agent_core" / "config.py"
    fake_venv_mod.parent.mkdir(parents=True)
    fake_venv_mod.write_text("# stub\n", encoding="utf-8")

    # Must NOT treat host_project as an agent-core checkout
    assert config.is_agent_core_checkout(host) is False
    assert resources.find_checkout_root(fake_venv_mod) is None

    # resolve_rules_path must not let host_project's fake rules shadow real lab_report_style.toml
    resolved = resources.resolve_rules_path("rules/lab_report_style.toml", repo_root=host)
    assert resolved.resolve() != (host / "rules" / "lab_report_style.toml").resolve()
    assert "yomiyasu_meta.changed_heading" in resolved.read_text(encoding="utf-8")


def test_manifest_excludes_personal_office_and_secret_files() -> None:
    from agent_core.config import find_repo_root

    root = find_repo_root()
    manifest = (root / "MANIFEST.in").read_text(encoding="utf-8")
    for token in ("*.pdf", "*.docx", "*.xlsx", ".env", "prune writing/vendor/yomiyasu/assets"):
        assert token in manifest




TSUZURI_WORDS_TSV = "writing/vendor/tsuzuri/references/words.tsv"


def _load_setup_helpers() -> dict:
    """Load setup.py's module-level constants and helper functions without calling setup()."""
    import ast

    from agent_core.config import find_repo_root

    setup_path = find_repo_root() / "setup.py"
    tree = ast.parse(setup_path.read_text(encoding="utf-8"), filename=str(setup_path))
    def _is_setuptools_import(node: ast.stmt) -> bool:
        if isinstance(node, ast.ImportFrom):
            return (node.module or "").split(".")[0] == "setuptools"
        if isinstance(node, ast.Import):
            return any(alias.name.split(".")[0] == "setuptools" for alias in node.names)
        return False

    # setuptools may be absent from the test environment; the helpers under test do not need it.
    keep = [
        node for node in tree.body
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign, ast.FunctionDef))
        and not _is_setuptools_import(node)
    ]
    ns: dict = {"__file__": str(setup_path), "__name__": "agent_core_setup_helpers"}
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(setup_path), "exec"), ns)
    return ns


def test_manifest_includes_tsuzuri_words_tsv_after_global_exclude() -> None:
    from agent_core.config import find_repo_root

    lines = [
        ln.strip() for ln in (find_repo_root() / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    exclude_idx = next(i for i, ln in enumerate(lines) if ln.startswith("global-exclude") and "*.tsv" in ln)
    include_line = f"include {TSUZURI_WORDS_TSV}"
    assert include_line in lines
    # MANIFEST.in is processed in order: the include must come after the global .tsv exclusion.
    assert lines.index(include_line) > exclude_idx
    assert (find_repo_root() / TSUZURI_WORDS_TSV).is_file()


def test_ignore_copy_allows_only_tsuzuri_words_tsv(tmp_path: Path) -> None:
    ignore_copy = _load_setup_helpers()["_ignore_copy"]

    tsuzuri_refs = tmp_path / "writing" / "vendor" / "tsuzuri" / "references"
    ignored = ignore_copy(str(tsuzuri_refs), ["words.tsv", "other.tsv", "revise.md", "secret.xlsx"])
    assert "words.tsv" not in ignored
    assert "other.tsv" in ignored
    assert "secret.xlsx" in ignored
    assert "revise.md" not in ignored

    # words.tsv elsewhere stays excluded
    elsewhere = tmp_path / "writing" / "vendor" / "yomiyasu" / "references"
    assert "words.tsv" in ignore_copy(str(elsewhere), ["words.tsv"])
    assert "words.tsv" in ignore_copy(str(tmp_path / "rules"), ["words.tsv"])

    # algo-artis.png in assets is still excluded
    assert "algo-artis.png" in ignore_copy(str(tmp_path / "writing" / "vendor" / "yomiyasu" / "assets"), ["algo-artis.png"])
