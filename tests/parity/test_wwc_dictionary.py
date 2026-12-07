"""ローカル専用テスト：既存スキルの非公開ソースが必要なため ``python tools/verify.py --scope ci``
（GitHub Actions）では除外され、ローカルの ``--scope full`` でのみ実行される。

Drift check: writing-workflow-core common dictionary vs. ``common_style.toml`` (WP-X, §4.6).

writing-workflow-core ``words/flag-patterns.common.txt`` (13 ``label<TAB>regex`` lines, used by
yomiyasu_lint) overlaps with the AI-perspective rules of Agent Core's common style rules
(design §1.2). v0.2 does not merge them; this test lists where they differ. Which side is the
source of truth is decided in v0.3.

For every dictionary label the table below gives the Agent Core rule ids that should cover it and
fictional example sentences (one or more per alternative of the dictionary regex). Each example
must match the dictionary regex (otherwise the table is stale) and is then run through
``text.style`` common rules both as a body line and as a heading.

Differences never fail the test. They are emitted as warnings and printed as a list. The test fails only when this file itself is broken (a mapped
rule id does not exist in ``common_style.toml``). writing-workflow-core is located via local config
``vars.WRITING_CORE_DIR`` / ``vars.WWC_ROOT`` -> env ``WRITING_CORE_DIR`` -> ``SKILL_SRC_ROOT``
(local config, then env) ``/writing-workflow-core``; if it cannot be found the test is skipped
with a reason.
"""

from __future__ import annotations

import os
import re
import warnings
from pathlib import Path

import pytest

from agent_core.checks.text_style import audit_text, load_ruleset
from agent_core.config import ConfigError, load_local_config

DICT_REL = ("words", "flag-patterns.common.txt")

# label -> (Agent Core rule ids, dictionary regex as last reviewed, example sentences)
MAPPING: dict[str, tuple[tuple[str, ...], str, tuple[str, ...]]] = {
    "AI目線_抜粋限定": (
        ("ai_perspective.excerpt_only",),
        r"抜粋しか(?:見て|確認して|読んで)おらず",
        ("抜粋しか見ておらず型番は書かない。", "抜粋しか確認しておらず詳細は省く。",
         "抜粋しか読んでおらず結論は控える。"),
    ),
    "AI目線_抜粋のみ": (
        ("ai_perspective.excerpt_only",),
        r"抜粋(?:のみ|だけ)を確認",
        ("抜粋のみを確認した。", "抜粋だけを確認した。"),
    ),
    "AI目線_抜粋確認": (
        ("auditor.excerpt_disclaimer",),
        r"確認した抜粋では",
        ("確認した抜粋では色は書かれていない。",),
    ),
    "AI目線_手元不明": (
        ("ai_perspective.hand_not_known",),
        r"手元では分かっておらず|まだ追えていない|確認しきれていない",
        ("手元では分かっておらず由来は書かない。", "その後はまだ追えていない。",
         "全件は確認しきれていない。"),
    ),
    "AI目線_未確認表現": (
        ("auditor.unconfirmed_meta", "auditor.rule_echo", "auditor.limitation_template"),
        r"現時点で未確認|推測で補(?:わ|うことは避け)|確認できていないため制約がある",
        ("現時点で未確認である。", "現時点で未確認の点が多い。", "推測で補わない。",
         "推測で補うことは避けた。", "確認できていないため制約がある。"),
    ),
    "AI目線_時系列傍観": (
        ("ai_perspective.observer_timeline",),
        r"確認できている時系列をたどると|確認できた事実を分け",
        ("確認できている時系列をたどると準備は三日で終わった。", "確認できた事実を分けて書く。"),
    ),
    "AI目線_立場宣言": (
        ("ai_perspective.meta_stance_heading",),
        r"事実確認の立場|本(?:稿|レポート)の対象と事実確認",
        ("事実確認の立場", "本稿の対象と事実確認", "本レポートの対象と事実確認"),
    ),
    "AI目線_自己未確認_見聞き": (
        ("ai_perspective.self_ignorance",),
        r"見聞きした.{0,10}(?:未確認|確認できていない|分かっていない)",
        ("私が見聞きした内容は未確認である。", "見聞きしたことは未確認である。",
         "見聞きした話は確認できていない。", "見聞きした経緯は分かっていない。"),
    ),
    "AI目線_自己未確認_体験": (
        ("ai_perspective.self_ignorance",),
        r"(?:体験|経験|実施)した.{0,10}(?:未確認|確認できていない)",
        ("私が体験した内容は未確認である。", "体験した内容は未確認である。",
         "経験した手順は確認できていない。", "実施した測定は未確認である。"),
    ),
    "AI防衛語_記録確認": (
        ("ai_perspective.defensive_auditor_ese",),
        r"記録から(?:は)?確認でき(?:ておらず|ていない|なかった)",
        ("記録から確認できなかった。", "記録からは確認できていない。", "記録から確認できておらず省いた。"),
    ),
    "AI防衛語_資料読取": (
        ("ai_perspective.defensive_auditor_ese",),
        r"(?:提供)?資料から(?:は)?読み取れ(?:ず|ない)",
        ("資料から読み取れない。", "提供資料からは読み取れず省いた。"),
    ),
    "AI防衛語_履歴追跡": (
        ("ai_perspective.defensive_auditor_ese",),
        r"履歴から(?:は)?たどれ(?:ず|ない)",
        ("履歴からたどれない。", "履歴からはたどれず省いた。"),
    ),
    "AI防衛語_確認範囲": (
        ("ai_perspective.defensive_auditor_ese",),
        r"確認した範囲(?:では|には)見当たら(?:ず|なかった)",
        ("確認した範囲では見当たらなかった。", "確認した範囲には見当たらず省いた。"),
    ),
}


def _candidate_roots() -> list[tuple[str, Path]]:
    roots: list[tuple[str, Path]] = []
    try:
        vars_ = load_local_config().vars
    except ConfigError:
        vars_ = {}
    for key in ("WRITING_CORE_DIR", "WWC_ROOT"):
        val = str(vars_.get(key, "")).strip()
        if val:
            roots.append((f"local config vars.{key}", Path(val).expanduser()))
    env = os.environ.get("WRITING_CORE_DIR", "").strip()
    if env:
        roots.append(("env WRITING_CORE_DIR", Path(env).expanduser()))
    src = str(vars_.get("SKILL_SRC_ROOT", "")).strip() or os.environ.get("SKILL_SRC_ROOT", "").strip()
    if src:
        roots.append(("SKILL_SRC_ROOT/writing-workflow-core", Path(src).expanduser() / "writing-workflow-core"))
    return roots


def _find_dictionary() -> Path:
    tried = []
    for label, root in _candidate_roots():
        cand = root.joinpath(*DICT_REL)
        if cand.is_file():
            return cand
        tried.append(f"{label}: {cand}")
    pytest.skip("writing-workflow-core の共通辞書が見つからないため、ずれ検出を実行できません: " + (" / ".join(tried) or "WRITING_CORE_DIR / WWC_ROOT / SKILL_SRC_ROOT が未設定"))


def parse_flag_patterns(path: Path) -> list[tuple[str, str]]:
    """Same reading as writing-workflow-core scripts/merge_yomiyasu_words.py."""
    entries: list[tuple[str, str]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "\t" not in line:
            entries.append((line, ""))  # reported as a drift item below
            continue
        label, pattern = line.split("\t", 1)
        entries.append((label.strip(), pattern.strip()))
    return entries


def _hits(sentence: str, ruleset) -> tuple[set[str], set[str]]:
    body = {h.rule_id for h in audit_text(sentence + "\n", ruleset)}
    heading = {h.rule_id for h in audit_text("## " + sentence + "\n", ruleset)}
    return body, heading


def compute_drift(entries: list[tuple[str, str]]) -> list[str]:
    ruleset = load_ruleset()
    known_ids = {r.id for r in ruleset.rules}
    for ids, _, _ in MAPPING.values():
        for rid in ids:
            assert rid in known_ids, f"mapping refers to an unknown Agent Core rule: {rid}"

    drift: list[str] = []
    seen: set[str] = set()
    for label, pattern in entries:
        seen.add(label)
        if not pattern:
            drift.append(f"{label}: TAB 区切りでない行（辞書の形式違反）")
            continue
        try:
            rx = re.compile(pattern)
        except re.error as exc:
            drift.append(f"{label}: 辞書の正規表現がコンパイルできない（{exc}）")
            continue
        if label not in MAPPING:
            drift.append(f"{label}: 対応表にない新しいラベル（式 {pattern}）")
            continue
        ids, reviewed, examples = MAPPING[label]
        if pattern != reviewed:
            drift.append(f"{label}: 辞書の式が対応表の確認時から変わった（{reviewed} → {pattern}）")
        for ex in examples:
            if not rx.search(ex):
                drift.append(f"{label}: 例文「{ex}」が辞書の式に当たらない（対応表が古い）")
                continue
            body, heading = _hits(ex, ruleset)
            if body & set(ids):
                continue
            if heading & set(ids):
                drift.append(f"{label}: 「{ex}」は Agent Core では見出しのときだけ検出（{', '.join(sorted(heading & set(ids)))}）")
            else:
                drift.append(f"{label}: 「{ex}」は辞書では当たるが Agent Core の {', '.join(ids)} では当たらない")
    for label in MAPPING:
        if label not in seen:
            drift.append(f"{label}: 対応表にあるが辞書から消えた")
    return drift


def test_wwc_dictionary_drift(capsys) -> None:
    path = _find_dictionary()
    entries = parse_flag_patterns(path)
    drift = compute_drift(entries)
    with capsys.disabled():
        print(f"\n[wwc-dictionary] {path.name}: {len(entries)} パターン、ずれ {len(drift)} 件")
        for item in drift:
            print(f"  - {item}")
    for item in drift:
        warnings.warn(f"共通辞書とのずれ: {item}", stacklevel=1)


def test_mapping_is_self_consistent() -> None:
    """Runs without writing-workflow-core: every example matches its own recorded regex."""
    ruleset_ids = {r.id for r in load_ruleset().rules}
    for label, (ids, reviewed, examples) in MAPPING.items():
        rx = re.compile(reviewed)
        assert all(rid in ruleset_ids for rid in ids), label
        for ex in examples:
            assert rx.search(ex), (label, ex)
