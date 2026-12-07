"""Environment-neutral review packet builder and adapter prompt renderer."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

SUPPORTED_ADAPTERS = ("generic", "antigravity", "codex", "t3-cross-swarm", "standalone")

DEFAULT_ROLES = {
    "author": "Author",
    "reviewer": "Independent Reviewer",
    "verifier": "Independent Verifier",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_review_context(
    *,
    domain: str,
    case_name: str,
    round_num: int,
    stage: int,
    adapter: str = "generic",
    history_policy: str = "evidence-first",
    files: dict[str, str] | None = None,
    missing: list[str] | None = None,
    changes_since_previous: dict[str, list[str]] | None = None,
    roles: dict[str, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if adapter not in SUPPORTED_ADAPTERS:
        raise ValueError(f"Unsupported adapter: {adapter!r}. Expected one of {SUPPORTED_ADAPTERS}")

    ctx: dict[str, Any] = {
        "schema_version": 2,
        "domain": domain,
        "case_name": case_name,
        "round": round_num,
        "stage": stage,
        "adapter": adapter,
        "roles": dict(roles or DEFAULT_ROLES),
        "history_policy": history_policy,
        "status": "prepared-not-reviewed",
        "files": dict(files or {}),
        "missing": list(missing or []),
    }
    if changes_since_previous is not None:
        ctx["changes_since_previous"] = changes_since_previous
    if extra:
        ctx.update(extra)
    return ctx


def render_adapter_prompt(
    *,
    adapter: str,
    body: str,
    handoff_rel: str,
    context_rel: str,
) -> dict[str, Any]:
    """Render environment-specific prompt text from an environment-neutral body."""
    if adapter not in SUPPORTED_ADAPTERS:
        raise ValueError(f"Unsupported adapter: {adapter!r}")

    clean_body = body.strip()
    footer = (
        f"\n\n対象パケット: `{handoff_rel}`\n"
        f"ハッシュ台帳: `{context_rel}`\n"
        "出力は review-core の標準指摘フォーマット（指摘ID / 対象 / 重要度 / 分類 / 問題と根拠 / 確認範囲 / 修正案 / 反映後に必要な検証）に従い、本文・元資料は読み取り専用とする。"
    )

    if adapter == "antigravity":
        prompt = f"/swarm {clean_body}{footer}\n"
        filename = "ANTIGRAVITY_SWARM_PROMPT.txt"
    elif adapter == "t3-cross-swarm":
        prompt = f"/cross-swarm {clean_body}{footer}\n"
        filename = "T3_CROSS_SWARM_PROMPT.txt"
    elif adapter == "codex":
        prompt = (
            f"{clean_body}\n\n"
            "読み取り専用の独立 Verifier として評価し、再委譲・ファイル編集を行わず構造化指摘のみを返してください。"
            f"{footer}\n"
        )
        filename = "CODEX_VERIFIER_PROMPT.txt"
    elif adapter == "standalone":
        prompt = (
            f"{clean_body}\n\n"
            "単一エージェントで独立観点ごとに確認し、並列検証未実施の事実を正直に記録してください。"
            f"{footer}\n"
        )
        filename = "STANDALONE_REVIEW_PROMPT.txt"
    else:
        prompt = f"{clean_body}{footer}\n"
        filename = "REVIEW_PROMPT.txt"

    return {
        "adapter": adapter,
        "filename": filename,
        "prompt": prompt,
    }


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
