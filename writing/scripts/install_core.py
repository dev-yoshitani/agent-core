"""Install/sync agent-core/writing skills and clean obsolete workspace copies."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from skill_resolver import CORE_ROOT, classify_skill, default_global_roots, load_manifest  # noqa: E402

HASH_LEDGER_NAME = ".workflow-installed-hashes.json"


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_hash_ledger(root: Path) -> dict[str, str]:
    ledger = root / HASH_LEDGER_NAME
    if not ledger.is_file():
        return {}
    try:
        data = json.loads(ledger.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_hash_ledger(root: Path, data: dict[str, str]) -> None:
    ledger = root / HASH_LEDGER_NAME
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def mirror_directory(
    src: Path,
    dst: Path,
    *,
    backup_dir: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    copied = 0
    removed = 0
    if not dry_run:
        if dst.exists() and backup_dir is not None:
            b_dst = backup_dir / dst.name
            if b_dst.exists():
                shutil.rmtree(b_dst)
            shutil.copytree(dst, b_dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        dst.mkdir(parents=True, exist_ok=True)

    src_rel: set[str] = set()
    for path in sorted(src.rglob("*")):
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        if path.is_file():
            rel = path.relative_to(src).as_posix()
            src_rel.add(rel)
            target = dst / rel
            if not dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
            copied += 1

    if dst.exists():
        for existing in sorted(dst.rglob("*"), reverse=True):
            if existing.is_file():
                rel = existing.relative_to(dst).as_posix()
                if rel not in src_rel:
                    if not dry_run:
                        existing.unlink()
                    removed += 1
            elif existing.is_dir():
                if not dry_run and not any(existing.iterdir()):
                    existing.rmdir()

    return {"src": str(src), "dst": str(dst), "copied": copied, "removed": removed}


def sync_global_skills(
    *,
    global_roots: list[Path] | None = None,
    force: bool = False,
    dry_run: bool = False,
    include_review_core: bool = True,
) -> dict[str, Any]:
    mf = load_manifest()
    roots = global_roots if global_roots is not None else default_global_roots()
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    actions: list[dict[str, Any]] = []

    bundles: list[tuple[str, Path, bool]] = []
    for name, spec in mf.get("skills", {}).items():
        bundles.append((name, CORE_ROOT / spec["source_dir"], True))
    if include_review_core and (CORE_ROOT / "skills" / "review-core").is_dir():
        bundles.append(("review-core", CORE_ROOT / "skills" / "review-core", False))

    for root in roots:
        for skill_name, src_dir, managed in bundles:
            dst_dir = root / skill_name
            if managed and dst_dir.exists():
                info = classify_skill(skill_name, dst_dir, mf)
                if info["status"] == "canonical" and not force:
                    actions.append({
                        "skill": skill_name,
                        "dst": str(dst_dir),
                        "action": "up_to_date",
                        "reason": info["reason"],
                    })
                    continue
                if info["status"] == "custom_or_unknown" and not force:
                    actions.append({
                        "skill": skill_name,
                        "dst": str(dst_dir),
                        "action": "skipped_custom",
                        "reason": info["reason"],
                    })
                    continue

            backup_dir = root / "_backups" / f"core_sync_{stamp}" if dst_dir.exists() else None
            res = mirror_directory(src_dir, dst_dir, backup_dir=backup_dir, dry_run=dry_run)
            actions.append({
                "skill": skill_name,
                "dst": str(dst_dir),
                "action": "synced" if not dry_run else "would_sync",
                "copied": res["copied"],
                "removed": res["removed"],
            })

    return {"core_version": mf.get("core_version"), "actions": actions}


def clean_legacy_workspace_skills(
    workspace: Path,
    *,
    backup_root: Path | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Back up and remove obsolete .agents/skills/{tsuzuri,yomiyasu} copies from a workspace."""
    mf = load_manifest()
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    b_root = backup_root or (Path(workspace) / "_backups" / f"legacy_skills_{stamp}")
    results: list[dict[str, Any]] = []

    for skill_name in mf.get("skills", {}):
        ws_dir = Path(workspace) / ".agents" / "skills" / skill_name
        info = classify_skill(skill_name, ws_dir, mf)
        if info["status"] == "missing":
            results.append({"skill": skill_name, "path": str(ws_dir), "action": "not_present"})
            continue

        if info["status"] == "obsolete" or (force and info["status"] in ("canonical", "custom_or_unknown")):
            b_dst = b_root / skill_name
            if not dry_run:
                b_dst.parent.mkdir(parents=True, exist_ok=True)
                if b_dst.exists():
                    shutil.rmtree(b_dst)
                shutil.copytree(ws_dir, b_dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
                shutil.rmtree(ws_dir)
            results.append({
                "skill": skill_name,
                "path": str(ws_dir),
                "status_before": info["status"],
                "reason": info["reason"],
                "action": "removed_with_backup" if not dry_run else "would_remove",
                "backup": str(b_dst),
            })
        elif info["status"] == "canonical":
            results.append({
                "skill": skill_name,
                "path": str(ws_dir),
                "status_before": "canonical",
                "action": "kept_canonical",
            })
        else:
            results.append({
                "skill": skill_name,
                "path": str(ws_dir),
                "status_before": "custom_or_unknown",
                "reason": info["reason"],
                "action": "skipped_custom",
            })

    return {"workspace": str(workspace), "results": results}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Synchronize agent-core/writing skills and clean legacy workspace copies.")
    ap.add_argument("--sync-global", action="store_true", help="Sync vendor skills + review-core to global skill dirs.")
    ap.add_argument("--clean-workspace", type=Path, default=None, help="Remove obsolete .agents/skills copies in workspace.")
    ap.add_argument("--force", action="store_true", help="Overwrite custom/unknown copies or force cleanup.")
    ap.add_argument("--dry-run", action="store_true", help="Show planned actions without modifying files.")
    ap.add_argument("--json", action="store_true", help="Print JSON output.")
    args = ap.parse_args(argv)

    if not args.sync_global and args.clean_workspace is None:
        ap.error("Specify --sync-global and/or --clean-workspace <path>.")

    out: dict[str, Any] = {}
    if args.sync_global:
        out["sync_global"] = sync_global_skills(force=args.force, dry_run=args.dry_run)
    if args.clean_workspace is not None:
        out["clean_workspace"] = clean_legacy_workspace_skills(
            args.clean_workspace,
            force=args.force,
            dry_run=args.dry_run,
        )

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
