# Migration from `writing-workflow-core` to `agent-core` v0.3

`writing-workflow-core` (`v1.0.0`) has been consolidated into `agent-core` (`v0.3.0`) under the `writing/` directory so that skill management, quality checks, review standards, adapters, and vendored writing tools share a single foundation.

## Path Mapping

| Previous (`writing-workflow-core`) | Consolidated (`agent-core`) |
|---|---|
| `skills/review-core/` | `writing/skills/review-core/` |
| `adapters/` | `writing/adapters/` |
| `words/flag-patterns.common.txt` | `writing/words/flag-patterns.common.txt` (derived from `agent_core/checks/rules/common_style.toml`) |
| `manifest/versions.json` | `writing/manifest/versions.json` |
| `scripts/*.py` | `writing/scripts/*.py` |
| `vendor/{tsuzuri,yomiyasu}/` | `writing/vendor/{tsuzuri,yomiyasu}/` (excluding unverified `algo-artis.png`) |

## Environment Variables & `core-lock.json`
- Set `AGENT_CORE_WRITING_DIR` to override the `writing/` root explicitly if needed (installed `agent-core` resolves bundled `writing/` automatically via `agent_core.resources`).
- Domain skill `core-lock.json` files now specify `"core_subdir": "writing"` alongside `"core_repo"`, `"core_version"`, `"core_tag"`, `"core_commit"`, and `"skills"`.

## Rollback to `writing-workflow-core` v1.0.0

> **Maintainers only.** This procedure requires the preserved private repositories (the legacy `agent-core` v0.2.0 history and `writing-workflow-core` v1.0.0), which are not part of this public repository. The commit IDs below refer to that preserved history. `v0.3.0` is the first public release, so there is no earlier public version to roll back to.

1. Unset `AGENT_CORE_REGISTRY` / `AGENT_CORE_WRITING_DIR` and restore local config backups.
2. Reinstall `agent-core` v0.2.0 (`31836fa`) if needed (`pip install -e <v0.2.0-checkout>`).
3. Restore `WRITING_CORE_DIR` pointing to the preserved private `writing-workflow-core` (`d92902f`, `v1.0.0`) checkout and run `install_core.py --sync-global --dry-run` before restoring global skill copies from backups.
