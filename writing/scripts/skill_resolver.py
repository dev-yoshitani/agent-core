"""Unified skill resolver with LF-normalized SHA-256 version checks and anti-shadowing."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

CORE_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = CORE_ROOT / "manifest" / "versions.json"

ENV_VAR_MAP = {
    "tsuzuri": "TSUZURI_DIR",
    "yomiyasu": "YOMIYASU_DIR",
    "review-core": "REVIEW_CORE_DIR",
}


def lf_sha256(path: Path) -> str:
    raw = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(raw).hexdigest()


def parse_semver(value: str | None) -> tuple[int, ...] | None:
    if not value:
        return None
    m = re.match(r"^\s*v?(\d+)\.(\d+)(?:\.(\d+))?", value.strip())
    if not m:
        return None
    parts = [int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)]
    return tuple(parts)


def parse_frontmatter_version(skill_md: Path) -> str | None:
    if not skill_md.is_file():
        return None
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    # Avoid backtracking across blank lines in an unterminated header.
    if "\n---" not in text:
        return None
    m = re.match(r"\A---\s*\r?\n(.*?)\r?\n---", text, re.DOTALL)
    if not m:
        return None
    fm = m.group(1)
    vm = re.search(r"^\s*version:\s*[\"']?([0-9]+\.[0-9]+(?:\.[0-9]+)?)[\"']?\s*$", fm, re.MULTILINE)
    return vm.group(1) if vm else None


def load_manifest(manifest_path: Path | None = None) -> dict[str, Any]:
    path = manifest_path or DEFAULT_MANIFEST
    return json.loads(path.read_text(encoding="utf-8"))


def classify_skill(
    skill_name: str,
    skill_dir: Path,
    manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    mf = manifest or load_manifest()
    spec = mf.get("skills", {}).get(skill_name)
    result: dict[str, Any] = {
        "skill": skill_name,
        "path": str(skill_dir),
        "status": "missing",
        "detected_version": None,
        "semver_newer": False,
        "hashes": {},
        "reason": "",
    }
    if not skill_dir.is_dir():
        result["reason"] = "directory not found"
        return result

    if not spec:
        if (skill_dir / "SKILL.md").is_file():
            result["status"] = "custom_or_unknown"
            result["reason"] = "unmanaged skill in manifest"
        else:
            result["reason"] = "SKILL.md not found"
        return result

    entry = skill_dir / spec.get("entry_file", "SKILL.md")
    if not entry.is_file():
        result["reason"] = f"entry file missing: {spec.get('entry_file')}"
        return result

    canonical_files: dict[str, str] = spec.get("canonical_files", {})
    obsolete_hashes: dict[str, list[str]] = spec.get("known_obsolete_hashes", {})

    actual_hashes: dict[str, str | None] = {}
    all_canonical_match = bool(canonical_files)
    hit_obsolete_hash = False

    for rel, expected in canonical_files.items():
        fp = skill_dir / rel
        if not fp.is_file():
            actual_hashes[rel] = None
            all_canonical_match = False
            continue
        h = lf_sha256(fp)
        actual_hashes[rel] = h
        if h != expected:
            all_canonical_match = False
        if h in obsolete_hashes.get(rel, []):
            hit_obsolete_hash = True

    result["hashes"] = actual_hashes
    mode = spec.get("version_detection", "sha256")

    if mode == "frontmatter_semver_and_sha256":
        detected = parse_frontmatter_version(skill_dir / "SKILL.md")
        result["detected_version"] = detected
        min_ver = parse_semver(spec.get("min_semver"))
        det_ver = parse_semver(detected)
        if detected in spec.get("known_obsolete_semvers", []):
            result["status"] = "obsolete"
            result["reason"] = f"known obsolete version: {detected}"
            return result
        if det_ver and min_ver and det_ver < min_ver:
            result["status"] = "obsolete"
            result["reason"] = f"version {detected} < min_semver {spec.get('min_semver')}"
            return result
        if hit_obsolete_hash:
            result["status"] = "obsolete"
            result["reason"] = "matched known obsolete file hash"
            return result
        if all_canonical_match:
            result["status"] = "canonical"
            result["reason"] = f"matched canonical {spec.get('display_version')}"
            return result
        if det_ver and min_ver and det_ver > min_ver:
            result["semver_newer"] = True
            result["status"] = "custom_or_unknown"
            result["reason"] = f"newer version {detected} than manifest {spec.get('display_version')}"
            return result
        result["status"] = "custom_or_unknown"
        result["reason"] = "file hashes differ from canonical manifest"
        return result

    # Default: pure LF-normalized SHA-256 detection (e.g. tsuzuri)
    if all_canonical_match:
        result["status"] = "canonical"
        result["detected_version"] = spec.get("display_version")
        result["reason"] = f"matched canonical SHA-256 ({spec.get('display_version')})"
        return result
    if hit_obsolete_hash:
        result["status"] = "obsolete"
        result["reason"] = "matched known obsolete SHA-256"
        return result
    result["status"] = "custom_or_unknown"
    result["reason"] = "unknown or customized SHA-256"
    return result


def default_global_roots() -> list[Path]:
    home = Path.home()
    return [
        home / ".gemini" / "config" / "skills",
        home / ".codex" / "skills",
    ]


def resolve_skill(
    skill_name: str,
    *,
    project_root: Path | None = None,
    manifest: dict[str, Any] | None = None,
    global_roots: list[Path] | None = None,
    include_core_vendor: bool = True,
) -> dict[str, Any]:
    mf = manifest or load_manifest()
    warnings: list[str] = []
    checked: list[dict[str, Any]] = []

    # 1. Explicit environment variable takes top priority (warn if obsolete)
    env_key = ENV_VAR_MAP.get(skill_name)
    if env_key:
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            cand = Path(env_val).expanduser()
            info = classify_skill(skill_name, cand, mf)
            info["source"] = f"env:{env_key}"
            checked.append(info)
            if info["status"] != "missing":
                if info["status"] == "obsolete":
                    warnings.append(
                        f"{env_key}={cand} は旧版です ({info['reason']})。最新版への更新を推奨します。"
                    )
                return {
                    "skill": skill_name,
                    "path": str(cand),
                    "source": info["source"],
                    "status": info["status"],
                    "detected_version": info["detected_version"],
                    "warnings": warnings,
                    "checked": checked,
                }
            warnings.append(f"{env_key}={cand} に有効な {skill_name} が見つかりませんでした。")

    # 2. Workspace .agents/skills/<name>: reject obsolete to prevent shadowing global newer version
    obsolete_fallback: dict[str, Any] | None = None
    if project_root is not None:
        ws_cand = Path(project_root) / ".agents" / "skills" / skill_name
        ws_info = classify_skill(skill_name, ws_cand, mf)
        ws_info["source"] = "workspace"
        checked.append(ws_info)
        if ws_info["status"] in ("canonical", "custom_or_unknown"):
            return {
                "skill": skill_name,
                "path": str(ws_cand),
                "source": "workspace",
                "status": ws_info["status"],
                "detected_version": ws_info["detected_version"],
                "warnings": warnings,
                "checked": checked,
            }
        if ws_info["status"] == "obsolete":
            warnings.append(
                f"ワークスペース版 {ws_cand} は旧版のためスキップしました ({ws_info['reason']})。"
                "グローバル新版へフォールバックします（install_core.py --clean-workspace で撤去可能）。"
            )
            obsolete_fallback = ws_info

    # 3. Global skill directories + optional core vendor fallback
    candidates: list[tuple[str, Path]] = []
    for root in (global_roots if global_roots is not None else default_global_roots()):
        candidates.append((f"global:{root}", root / skill_name))
    if include_core_vendor:
        spec = mf.get("skills", {}).get(skill_name, {})
        src_rel = spec.get("source_dir")
        if src_rel:
            candidates.append(("core_vendor", CORE_ROOT / src_rel))
        elif (CORE_ROOT / "skills" / skill_name).is_dir():
            candidates.append(("core_skills", CORE_ROOT / "skills" / skill_name))

    global_infos: list[dict[str, Any]] = []
    for label, cand in candidates:
        info = classify_skill(skill_name, cand, mf)
        info["source"] = label
        checked.append(info)
        if info["status"] != "missing":
            global_infos.append(info)

    # Prefer canonical -> newer semver custom -> other custom -> obsolete fallback
    for predicate in (
        lambda x: x["status"] == "canonical",
        lambda x: x["status"] == "custom_or_unknown" and x.get("semver_newer"),
        lambda x: x["status"] == "custom_or_unknown",
    ):
        for info in global_infos:
            if predicate(info):
                return {
                    "skill": skill_name,
                    "path": info["path"],
                    "source": info["source"],
                    "status": info["status"],
                    "detected_version": info["detected_version"],
                    "warnings": warnings,
                    "checked": checked,
                }

    # Last resort: only obsolete copy exists anywhere
    for info in global_infos:
        if info["status"] == "obsolete":
            warnings.append(f"最新版が見つからず旧版 {info['path']} へフォールバックしました。")
            return {
                "skill": skill_name,
                "path": info["path"],
                "source": info["source"],
                "status": info["status"],
                "detected_version": info["detected_version"],
                "warnings": warnings,
                "checked": checked,
            }

    if obsolete_fallback is not None:
        warnings.append(
            f"グローバルにも最新版が見つからないため、ワークスペース旧版 {obsolete_fallback['path']} を返します。"
        )
        return {
            "skill": skill_name,
            "path": obsolete_fallback["path"],
            "source": "workspace_obsolete_fallback",
            "status": "obsolete",
            "detected_version": obsolete_fallback["detected_version"],
            "warnings": warnings,
            "checked": checked,
        }

    return {
        "skill": skill_name,
        "path": None,
        "source": None,
        "status": "missing",
        "detected_version": None,
        "warnings": warnings,
        "checked": checked,
    }


def find_yomiyasu_words_dir(
    target: Path | None = None,
    *,
    project_root: Path | None = None,
    explicit: str | Path | None = None,
) -> Path | None:
    """Locate .yomiyasu-words without hardcoded machine-specific paths."""
    if explicit:
        p = Path(explicit).expanduser()
        return p if p.is_dir() else None

    env_words = os.environ.get("YOMIYASU_WORDS_DIR", "").strip()
    if env_words:
        p = Path(env_words).expanduser()
        if p.is_dir():
            return p

    roots: list[Path] = []
    if target is not None:
        resolved = Path(target).resolve()
        start = resolved if resolved.is_dir() else resolved.parent
        roots.extend([start, *start.parents])
    if project_root is not None:
        pr = Path(project_root).resolve()
        if pr not in roots:
            roots.append(pr)
    cwd = Path.cwd().resolve()
    if cwd not in roots:
        roots.append(cwd)

    seen: set[Path] = set()
    for root in roots:
        if root in seen:
            continue
        seen.add(root)
        wd = root / ".yomiyasu-words"
        if wd.is_dir():
            return wd
    return None


def audit_workspace(workspace: Path, manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    mf = manifest or load_manifest()
    report: dict[str, Any] = {
        "workspace": str(workspace),
        "skills": {},
        "shadowing_detected": False,
    }
    for skill_name in mf.get("skills", {}):
        ws_dir = Path(workspace) / ".agents" / "skills" / skill_name
        ws_info = classify_skill(skill_name, ws_dir, mf)
        resolved = resolve_skill(skill_name, project_root=workspace, manifest=mf)
        shadowing = ws_info["status"] == "obsolete"
        if shadowing:
            report["shadowing_detected"] = True
        report["skills"][skill_name] = {
            "workspace_status": ws_info["status"],
            "workspace_reason": ws_info["reason"],
            "resolved_path": resolved["path"],
            "resolved_source": resolved["source"],
            "resolved_status": resolved["status"],
            "warnings": resolved["warnings"],
        }
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Resolve shared writing skills with version/hash validation.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_res = sub.add_parser("resolve", help="Resolve a skill directory.")
    p_res.add_argument("skill", choices=("tsuzuri", "yomiyasu", "review-core"))
    p_res.add_argument("--project-root", type=Path, default=None)
    p_res.add_argument("--no-core-vendor", action="store_true")
    p_res.add_argument("--json", action="store_true")

    p_aud = sub.add_parser("audit-workspace", help="Check workspace for obsolete shadowing copies.")
    p_aud.add_argument("workspace", type=Path)
    p_aud.add_argument("--json", action="store_true")

    args = ap.parse_args(argv)
    if args.cmd == "resolve":
        res = resolve_skill(
            args.skill,
            project_root=args.project_root,
            include_core_vendor=not args.no_core_vendor,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"{args.skill}: {res['path']} ({res['source']}, {res['status']})")
            for w in res["warnings"]:
                print(f"[WARN] {w}", file=sys.stderr)
        return 0 if res["path"] else 1

    rep = audit_workspace(args.workspace)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        for name, item in rep["skills"].items():
            print(f"{name}: ws={item['workspace_status']} -> resolved={item['resolved_source']} ({item['resolved_status']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
