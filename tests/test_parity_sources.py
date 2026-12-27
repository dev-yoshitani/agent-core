"""Test source selection with synthetic directories, including on CI."""

from pathlib import Path

import pytest

from tests import parity_sources


@pytest.fixture
def roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    isolated = tmp_path / ".work" / "parity"
    configured = tmp_path / "current"
    fallback = tmp_path / "other"
    config = tmp_path / "config.toml"
    config.write_text(f'[vars]\nSKILL_SRC_ROOT = "{configured.as_posix()}"\n', encoding="utf-8")
    monkeypatch.setenv("AGENT_CORE_CONFIG", str(config))
    monkeypatch.setenv("SKILL_SRC_ROOT", str(fallback))
    monkeypatch.setattr(parity_sources, "PARITY_ROOT", isolated)
    for root in (configured, fallback):
        root.mkdir()
        (root / "audit.py").touch()
    return isolated, configured, fallback


def test_isolated_auditor_wins_over_live_skill(roots):
    isolated, _, _ = roots
    isolated.mkdir(parents=True)
    (isolated / "audit.py").touch()
    assert parity_sources.find_script(("audit.py",)) == isolated / "audit.py"


def test_incomplete_snapshot_does_not_mix_in_live_sources(roots):
    isolated, _, _ = roots
    isolated.mkdir(parents=True)
    with pytest.raises(pytest.skip.Exception, match="audit.py"):
        parity_sources.find_script(("audit.py",))


def test_without_snapshot_keep_config_then_environment(roots):
    _, configured, fallback = roots
    assert parity_sources.find_script(("audit.py",)) == configured / "audit.py"
    (fallback / "other.py").touch()
    assert parity_sources.find_script(("other.py",)) == fallback / "other.py"
