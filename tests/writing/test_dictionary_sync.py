"""CI-included SSOT dictionary derivation & WP-C rule consistency tests."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from agent_core.checks.text_style import (
    COMMON_RULES_PATH,
    audit_text,
    export_yomiyasu_common_patterns,
    load_ruleset,
    load_yomiyasu_exports,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
WRITING_ROOT = REPO_ROOT / "writing"
COMMON_DICT_PATH = WRITING_ROOT / "words" / "flag-patterns.common.txt"

sys.path.insert(0, str(WRITING_ROOT / "scripts"))
import merge_yomiyasu_words  # noqa: E402

EXPECTED_LABELS = [
    "AI目線_抜粋限定",
    "AI目線_抜粋のみ",
    "AI目線_抜粋確認",
    "AI目線_手元不明",
    "AI目線_未確認表現",
    "AI目線_時系列傍観",
    "AI目線_立場宣言",
    "AI目線_自己未確認_見聞き",
    "AI目線_自己未確認_体験",
    "AI防衛語_記録確認",
    "AI防衛語_資料読取",
    "AI防衛語_履歴追跡",
    "AI防衛語_確認範囲",
]


def test_derived_common_dictionary_matches_file_and_contract() -> None:
    exports = load_yomiyasu_exports(COMMON_RULES_PATH)
    assert [e.label for e in exports] == EXPECTED_LABELS

    known_ids = {r.id for r in load_ruleset().rules}
    for exp in exports:
        assert exp.rule_ids, f"{exp.label} must reference at least one rule_id"
        for rid in exp.rule_ids:
            assert rid in known_ids, f"{exp.label} references unknown rule_id {rid!r}"
        comp = merge_yomiyasu_words.estimate_regex_complexity(exp.pattern)
        assert comp <= merge_yomiyasu_words.MAX_COMPLEXITY, (exp.label, comp)

    derived = export_yomiyasu_common_patterns(COMMON_RULES_PATH)
    actual = COMMON_DICT_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert actual == derived


def test_wp_c_four_label_decisions_and_no_false_errors() -> None:
    ruleset = load_ruleset()

    # 1) auditor.unconfirmed_meta catches '現時点で未確認の点が多い。' as warning
    hits_unconf = audit_text("現時点で未確認の点が多い。\n", ruleset)
    assert any(h.rule_id == "auditor.unconfirmed_meta" and h.severity == "warning" for h in hits_unconf)

    # 2) meta_stance_heading catches '本レポートの対象と事実確認' as heading warning
    hits_head = audit_text("## 本レポートの対象と事実確認\n", ruleset)
    assert any(h.rule_id == "ai_perspective.meta_stance_heading" and h.severity == "warning" for h in hits_head)

    # 3) defensive_auditor_ese covers '提供資料からは読み取れず' as warning
    hits_prov = audit_text("提供資料からは読み取れず省いた。\n", ruleset)
    assert any(h.rule_id == "ai_perspective.defensive_auditor_ese" and h.severity == "warning" for h in hits_prov)

    # 4) self_ignorance (error) keeps subject requirement: legitimate third-party sentences must NOT error
    for ok_sentence in (
        "他者が見聞きした内容は未確認である。\n",
        "他団体が実施した試験は未確認である。\n",
        "見聞きしたことは未確認である。\n",
        "実施した測定は未確認である。\n",
    ):
        hits = audit_text(ok_sentence, ruleset)
        assert not any(h.severity == "error" for h in hits), (ok_sentence, hits)

    # Self-attributed ignorance still triggers error
    hits_self = audit_text("私が見聞きした内容は未確認である。\n", ruleset)
    assert any(h.rule_id == "ai_perspective.self_ignorance" and h.severity == "error" for h in hits_self)


def test_merged_derived_dictionary_accepted_by_yomiyasu_lint() -> None:
    lint_py = WRITING_ROOT / "vendor" / "yomiyasu" / "scripts" / "yomiyasu_lint.py"
    with tempfile.TemporaryDirectory() as td:
        words_dir = Path(td) / ".yomiyasu-words"
        words_dir.mkdir()
        text, meta = merge_yomiyasu_words.merge_flag_patterns(common_path=COMMON_DICT_PATH)
        assert meta["count"] == 13
        assert meta["complexity_warnings"] == []
        (words_dir / "flag-patterns.txt").write_text(text, encoding="utf-8", newline="\n")

        sample = (
            "本レポートの対象と事実確認を述べる。\n"
            "見聞きしたことは未確認である。\n"
            "実施した測定は未確認である。\n"
            "現時点で未確認の点が多い。\n"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(lint_py), "--doc-type", "paper", "--words", str(words_dir)],
            input=sample,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert "AI目線_立場宣言" in proc.stdout
        assert "AI目線_自己未確認_見聞き" in proc.stdout
        assert "AI目線_自己未確認_体験" in proc.stdout
        assert "AI目線_未確認表現" in proc.stdout
