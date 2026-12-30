"""Tests for the `text.style` check (WP-B).

All documents here are fictional. They contain no real names, IDs, experiment data or
application contents.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest

from agent_core.checks import load_builtin_checks
from agent_core.checks.base import CheckContext, get_check
from agent_core.checks.runner import run_single_check
from agent_core.config import find_repo_root

REPO_ROOT = find_repo_root(Path(__file__))
COMMON_RULES = REPO_ROOT / "agent_core" / "checks" / "rules" / "common_style.toml"
LAB_RULES = "rules/lab_report_style.toml"
SCH_RULES = "rules/scholarship_style.toml"

RULE_ID_RE = re.compile(r"^\[([^\]]+)\]")

# Rules that exist only in one of the two existing scripts (§4.5: must not be common).
LAB_ONLY_RULE_IDS = {
    "yomiyasu_meta.changed_heading",
    "yomiyasu_meta.questions_heading",
    "yomiyasu_meta.record_heading",
    "yomiyasu_meta.check_status_line",
    "ai_slop.toiu_ten_ni_oite",
    "ai_slop.praise.hijou_ni_juyou",
    "ai_slop.praise.fukai_dousatsu",
    "ai_slop.praise.kiwamete_takai_seido",
    "ai_slop.praise.shisa_ni_tomu",
    "ai_slop.praise.yuigi_na_chiken",
    "ai_slop.one_line_preview",
    "format.mixed_comma",
    "format.mixed_period",
}
SCH_ONLY_RULE_IDS = {
    "ai_slop.ryoho_fusegi",
    "ai_slop.artificial.main_case",
    "ai_slop.artificial.comp_case",
    "rhythm.long_sentence",
    "placeholder.leak",
    "placeholder.fill_marker",
    "privacy.slack_url",
}
# FAIL in both existing scripts with identical patterns -> common + error.
COMMON_ERROR_RULE_IDS = {"ai_perspective.excerpt_only", "ai_perspective.self_ignorance"}


def test_strip_inline_md_skips_link_scans_without_delimiter() -> None:
    from agent_core.checks import text_style

    # Unclosed brackets can trigger a scan of the remaining line at each '['.
    prefix = "[abc" * 100
    with patch.object(text_style, "re", wraps=re) as regex:
        result = text_style.strip_inline_md(prefix + "**太字** __強調__ `語`")
        regex.sub.assert_not_called()
    assert result == prefix + "太字 強調 語"


def test_strip_inline_md_keeps_link_and_image_labels() -> None:
    from agent_core.checks.text_style import strip_inline_md

    assert strip_inline_md("[**資料**](page) ![図](img) ![](icon)") == "資料 図 "


def _write(tmp_path: Path, name: str, text: str, *, bom: bool = False) -> Path:
    p = tmp_path / name
    data = ("﻿" if bom else "") + text
    p.write_text(data, encoding="utf-8")
    return p


def _run(paths: list[Path], **options):
    load_builtin_checks()
    cls = get_check("text.style")
    assert cls is not None, "text.style must be registered"
    opts = {"repo_root": str(REPO_ROOT)}
    opts.update(options)
    return cls().run(CheckContext(paths=paths, options=opts))


def _rule_ids(result) -> set[str]:
    ids = set()
    for f in result.findings:
        m = RULE_ID_RE.match(f.message)
        assert m, f"finding message must start with [rule_id]: {f.message!r}"
        ids.add(m.group(1))
    return ids


# ---------------------------------------------------------------- registration / contract


def test_text_style_is_registered() -> None:
    load_builtin_checks()
    cls = get_check("text.style")
    assert cls is not None
    assert cls.id == "text.style"


def test_empty_paths_is_skip_with_reason() -> None:
    res = _run([])
    assert res.status == "skip"
    assert res.skip_reason and "paths" in res.skip_reason
    assert res.findings == []


def test_clean_document_passes(tmp_path: Path) -> None:
    doc = _write(
        tmp_path,
        "clean.md",
        "## 目的\n\n架空の振り子を使い、周期と糸の長さの関係を調べた。\n"
        "糸を長くすると周期も長くなった。\n",
    )
    res = _run([doc])
    assert res.status == "pass", res.findings
    assert res.findings == []
    assert res.check_id == "text.style"


def test_common_error_rule_fails_with_location(tmp_path: Path) -> None:
    doc = _write(
        tmp_path,
        "err.md",
        "## 考察\n\n抜粋しか見ておらず、全体の傾向は述べられない。\n",
    )
    res = _run([doc])
    assert res.status == "fail"
    errs = [f for f in res.findings if f.severity == "error"]
    assert len(errs) == 1
    f = errs[0]
    assert f.message.startswith("[ai_perspective.excerpt_only]")
    assert f.line == 3
    assert f.file == str(doc)
    assert f.excerpt and "抜粋しか見ておらず" in f.excerpt


def test_warning_rule_does_not_fail_with_fail_on_error(tmp_path: Path) -> None:
    doc = _write(
        tmp_path,
        "warn.md",
        "## 結果\n\n結局のところ、周期は糸の長さで決まった。\n",
    )
    res = _run([doc])
    assert res.status == "warn"
    assert {f.severity for f in res.findings} == {"warning"}
    assert "ai_slop.kekkyoku" in _rule_ids(res)

    report = run_single_check(
        "text.style",
        paths=[doc],
        options={"extra_rules": LAB_RULES},
        fail_on="error",
        repo_root=REPO_ROOT,
    )
    assert report.verdict == "PASS"
    assert report.results[0].status == "warn"


def test_bom_input_is_read(tmp_path: Path) -> None:
    doc = _write(tmp_path, "bom.md", "抜粋だけを確認したので断定しない。\n", bom=True)
    res = _run([doc])
    assert "ai_perspective.excerpt_only" in _rule_ids(res)
    assert res.findings[0].line == 1


# ---------------------------------------------------------------- inputs


def test_missing_file_is_error_finding(tmp_path: Path) -> None:
    res = _run([tmp_path / "nope.md"])
    assert res.status == "fail"
    assert any(f.severity == "error" and "見つかりません" in f.message for f in res.findings)


def test_unsupported_suffix_is_skip_not_pass(tmp_path: Path) -> None:
    p = tmp_path / "report.pdf"
    p.write_bytes(b"%PDF-1.4 dummy")
    res = _run([p])
    assert res.status == "skip"
    assert res.skip_reason and ".pdf" in res.skip_reason


def test_unsupported_with_error_in_other_file_is_fail(tmp_path: Path) -> None:
    p = tmp_path / "report.pdf"
    p.write_bytes(b"%PDF-1.4 dummy")
    doc = _write(tmp_path, "a.md", "抜粋のみを確認した。\n")
    res = _run([p, doc])
    assert res.status == "fail"


# ---------------------------------------------------------------- extra_rules handling


def test_extra_rules_relative_to_repo_root_and_list_form(tmp_path: Path) -> None:
    doc = _write(tmp_path, "x.md", "この方法は非常に重要である。\n")
    assert "ai_slop.praise.hijou_ni_juyou" not in _rule_ids(_run([doc]))
    assert "ai_slop.praise.hijou_ni_juyou" in _rule_ids(_run([doc], extra_rules=LAB_RULES))
    assert "ai_slop.praise.hijou_ni_juyou" in _rule_ids(_run([doc], extra_rules=[LAB_RULES]))


def test_extra_rules_absolute_path(tmp_path: Path) -> None:
    extra = tmp_path / "my_rules.toml"
    extra.write_text(
        "version = 1\n\n[[rule]]\nid = \"custom.kasoukotoba\"\nkind = \"pattern\"\n"
        "scope = \"body\"\nseverity = \"warning\"\npattern = 'かそうことば'\n"
        "message = \"架空の禁止語\"\n",
        encoding="utf-8",
    )
    doc = _write(tmp_path, "x.md", "これはかそうことばを含む。\n")
    res = _run([doc], extra_rules=str(extra))
    assert "custom.kasoukotoba" in _rule_ids(res)


def test_missing_extra_rules_file_is_error(tmp_path: Path) -> None:
    doc = _write(tmp_path, "x.md", "普通の文である。\n")
    res = _run([doc], extra_rules="rules/does_not_exist.toml")
    assert res.status == "error"
    assert any("does_not_exist.toml" in f.message for f in res.findings)


@pytest.mark.parametrize(
    "body",
    [
        "version = 1\n[[rule]]\nid = \"x.bad\"\nkind = \"pattern\"\nscope = \"body\"\n"
        "severity = \"warning\"\npattern = '([未閉じ'\nmessage = \"m\"\n",
        "version = 1\n[[rule]]\nid = \"x.bad\"\nkind = \"nosuchkind\"\nseverity = \"warning\"\n"
        "message = \"m\"\n",
        "version = 1\n[[rule]]\nid = \"x.bad\"\nkind = \"pattern\"\nscope = \"body\"\n"
        "severity = \"fatal\"\npattern = 'a'\nmessage = \"m\"\n",
        "this is not toml = = =\n",
    ],
)
def test_invalid_extra_rules_is_error(tmp_path: Path, body: str) -> None:
    extra = tmp_path / "bad.toml"
    extra.write_text(body, encoding="utf-8")
    doc = _write(tmp_path, "x.md", "普通の文である。\n")
    res = _run([doc], extra_rules=str(extra))
    assert res.status == "error"


def test_extra_rule_with_same_id_replaces_common(tmp_path: Path) -> None:
    # Common chapter_plan requires a following verb (both scripts agree on that form);
    # the scholarship script flags any "第N章では".
    doc = _write(tmp_path, "x.md", "第2章では装置の写真を載せる。\n")
    assert "ai_slop.meta.chapter_plan" not in _rule_ids(_run([doc]))
    sch = _run([doc], extra_rules=SCH_RULES)
    assert "ai_slop.meta.chapter_plan" in _rule_ids(sch)
    assert len([f for f in sch.findings if "chapter_plan" in f.message]) == 1


# ---------------------------------------------------------------- rule allocation (§4.5)


def _load_rule_ids(path: Path) -> dict[str, str]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return {r["id"]: r["severity"] for r in data.get("rule", [])}


def test_common_rules_contain_no_single_source_rules() -> None:
    common = _load_rule_ids(COMMON_RULES)
    assert common, "common rules must not be empty"
    assert not (set(common) & LAB_ONLY_RULE_IDS)
    assert not (set(common) & SCH_ONLY_RULE_IDS)


def test_common_error_rules_are_only_those_fail_in_both() -> None:
    common = _load_rule_ids(COMMON_RULES)
    errors = {rid for rid, sev in common.items() if sev == "error"}
    assert errors == COMMON_ERROR_RULE_IDS


def test_extra_rule_files_parse_and_carry_their_own_rules() -> None:
    lab = _load_rule_ids(REPO_ROOT / LAB_RULES)
    sch = _load_rule_ids(REPO_ROOT / SCH_RULES)
    assert LAB_ONLY_RULE_IDS <= set(lab)
    assert SCH_ONLY_RULE_IDS <= set(sch)
    assert not (set(lab) & SCH_ONLY_RULE_IDS)
    assert not (set(sch) & LAB_ONLY_RULE_IDS)


# ---------------------------------------------------------------- false-positive prevention

# Fictional lab report that contains phrases only the scholarship script flags.
LAB_DOC_WITH_SCH_TRIGGERS = """# 架空の振り子実験

## 方法

主事例として長さ0.50 mの糸を用いた。
この手順は測定誤差と記録漏れの両方を防ぎやすい。
1つ目の比較事例では糸を0.25 mにした。

## 結果

糸の長さを変えながら周期を十回ずつ測ったところ、長さが二倍になると周期はおよそ一・四倍になり、この関係は架空の理論式から予想される平方根の比例とよく合っていたが、空気抵抗の影響を考えると、振れ幅を小さく保つ工夫や、糸の固定点をしっかり締める工夫、さらに測定者の合図の遅れを減らす工夫が次回の架空実験では必要だと判断した。

測定値の表は付録にまとめた（TODO の書き方は本文で説明しない）。
"""

# Fictional scholarship essay that contains phrases only the lab-report script flags.
SCH_DOC_WITH_LAB_TRIGGERS = """## 志望動機

架空の町で図書館ボランティアを続けてきた。
その経験は非常に重要であると考えている。
地域と大学をつなぐという点において、私は役割を果たしたい。

## 将来の計画

以下では活動の広げ方を確認していく。
まず，週末の読み聞かせを増やしたい。
次に、学生の参加者を募りたい。
"""


def test_lab_document_has_no_scholarship_rule_false_positives(tmp_path: Path) -> None:
    doc = _write(tmp_path, "lab.md", LAB_DOC_WITH_SCH_TRIGGERS)
    lab = _rule_ids(_run([doc], extra_rules=LAB_RULES))
    assert not (lab & SCH_ONLY_RULE_IDS), lab & SCH_ONLY_RULE_IDS
    # Sanity: the same document really does trigger scholarship-only rules.
    sch = _rule_ids(_run([doc], extra_rules=SCH_RULES))
    assert {
        "ai_slop.artificial.main_case",
        "ai_slop.artificial.comp_case",
        "ai_slop.ryoho_fusegi",
        "rhythm.long_sentence",
        "placeholder.leak",
    } <= sch


def test_scholarship_document_has_no_lab_rule_false_positives(tmp_path: Path) -> None:
    doc = _write(tmp_path, "sch.md", SCH_DOC_WITH_LAB_TRIGGERS)
    sch = _rule_ids(_run([doc], extra_rules=SCH_RULES))
    assert not (sch & LAB_ONLY_RULE_IDS), sch & LAB_ONLY_RULE_IDS
    assert "ai_slop.meta.follow_below" not in sch  # "確認していく" is lab-only
    lab = _rule_ids(_run([doc], extra_rules=LAB_RULES))
    assert {
        "ai_slop.praise.hijou_ni_juyou",
        "ai_slop.toiu_ten_ni_oite",
        "format.mixed_comma",
        "ai_slop.meta.follow_below",
    } <= lab


def test_lab_document_with_only_warnings_passes_profile(tmp_path: Path) -> None:
    doc = _write(tmp_path, "lab.md", LAB_DOC_WITH_SCH_TRIGGERS)
    report = run_single_check(
        "text.style",
        paths=[doc],
        options={"extra_rules": LAB_RULES},
        fail_on="error",
        repo_root=REPO_ROOT,
    )
    assert report.verdict == "PASS"


# ---------------------------------------------------------------- sections and structure


def test_bibliography_and_notes_sections_are_not_checked(tmp_path: Path) -> None:
    doc = _write(
        tmp_path,
        "x.md",
        "## 本文\n\n周期を測った。\n\n## 参考文献\n\n1. 抜粋しか読んでおらず という架空の書名\n\n"
        "## 作業メモ\n\n結局のところ未整理。\n",
    )
    res = _run([doc])
    assert res.findings == []


def test_ai_note_section_excluded_only_for_scholarship(tmp_path: Path) -> None:
    doc = _write(
        tmp_path,
        "x.md",
        "## 本文\n\n図書館で活動した。\n\n## 生成AIの利用について\n\n結局のところ表現の確認にのみ使った。\n",
    )
    assert "ai_slop.kekkyoku" in _rule_ids(_run([doc], extra_rules=LAB_RULES))
    assert "ai_slop.kekkyoku" not in _rule_ids(_run([doc], extra_rules=SCH_RULES))


def test_fenced_code_is_not_checked(tmp_path: Path) -> None:
    doc = _write(tmp_path, "x.md", "本文である。\n\n```\n結局のところ\n```\n")
    assert "ai_slop.kekkyoku" not in _rule_ids(_run([doc]))


def test_heading_rules(tmp_path: Path) -> None:
    doc = _write(
        tmp_path,
        "x.md",
        "## 背景：架空の問い\n\n本文。\n\n## 目的：架空の答え\n\n## 測定――手順\n\n"
        "## 「速さ」から「正確さ」へ\n\n## 事実確認の立場\n",
    )
    ids = _rule_ids(_run([doc]))
    assert {
        "ai_slop.slide_heading_dash",
        "ai_slop.slide_heading_pattern",
        "ai_perspective.meta_stance_heading",
    } <= ids
    # colon headings separated by prose do not form a streak
    assert "ai_slop.colon_headings" not in ids
    doc2 = _write(tmp_path, "y.md", "## 背景：問い\n## 目的：答え\n")
    assert "ai_slop.colon_headings" in _rule_ids(_run([doc2]))


def test_unconfirmed_dump_per_section(tmp_path: Path) -> None:
    doc = _write(
        tmp_path,
        "x.md",
        "## 一\n\n温度は未確認である。\n\n## 二\n\n湿度は未検証である。気圧も未確認だ。\n",
    )
    res = _run([doc])
    dumps = [f for f in res.findings if "unconfirmed_dump" in f.message]
    assert len(dumps) == 1
    assert dumps[0].line == 7
    assert dumps[0].severity == "warning"


def test_rhythm_rules(tmp_path: Path) -> None:
    doc = _write(
        tmp_path,
        "x.md",
        "糸を測った。また、重りを量った。さらに、角度を決めた。そのため、準備が終わった。\n"
        "結果は良好である。誤差も小さいである。再現性も高いである。\n"
        "次回も測ります。\n",
    )
    ids = _rule_ids(_run([doc]))
    assert {"rhythm.connective_run", "rhythm.repeated_ending", "rhythm.mixed_register"} <= ids


def test_em_dash_overuse_and_mixed_punctuation_lab(tmp_path: Path) -> None:
    doc = _write(
        tmp_path,
        "x.md",
        "結果――周期は伸びた。\n考察――理由は長さ。\n周期は1．5秒、誤差は小さい，と判断した．\n",
    )
    common = _rule_ids(_run([doc]))
    assert "ai_slop.em_dash_overuse" in common
    assert "format.mixed_comma" not in common
    lab = _rule_ids(_run([doc], extra_rules=LAB_RULES))
    assert {"format.mixed_comma", "format.mixed_period"} <= lab


def test_lab_yomiyasu_meta_is_error_only_with_lab_rules(tmp_path: Path) -> None:
    doc = _write(
        tmp_path,
        "x.md",
        "## 結果\n\n周期を測った。\n\n## 変えたところ\n\nyomiyasu-check: partial\n",
    )
    assert _run([doc]).status != "fail"
    lab = _run([doc], extra_rules=LAB_RULES)
    assert lab.status == "fail"
    assert {"yomiyasu_meta.changed_heading", "yomiyasu_meta.check_status_line"} <= _rule_ids(lab)


def test_scholarship_placeholders_and_slack(tmp_path: Path) -> None:
    doc = _write(
        tmp_path,
        "x.md",
        "## 志望動機\n\n活動日数は［要記入］日である。\n表紙：［要記入］\n\n"
        "## 作業メモ\n\nhttps://example.slack.com/archives/C000/p000\n",
    )
    sch = _run([doc], extra_rules=SCH_RULES)
    ids = _rule_ids(sch)
    assert {"placeholder.fill_marker", "privacy.slack_url"} <= ids
    fills = [f for f in sch.findings if "fill_marker" in f.message]
    assert [f.line for f in fills] == [3]
    assert sch.status == "fail"


def test_one_line_preview_lab(tmp_path: Path) -> None:
    doc = _write(tmp_path, "x.md", "## 方法\n\n本節では測定の手順を説明する。\n")
    assert "ai_slop.one_line_preview" in _rule_ids(_run([doc], extra_rules=LAB_RULES))
    assert "ai_slop.one_line_preview" not in _rule_ids(_run([doc], extra_rules=SCH_RULES))


def test_table_cells_and_lists_are_pattern_checked_but_not_rhythm(tmp_path: Path) -> None:
    doc = _write(
        tmp_path,
        "x.md",
        "| 項目 | 備考 |\n|---|---|\n| 周期 | 結局のところ不明 |\n\n"
        "- 長さを測ります。\n- 重さは量ったである。\n",
    )
    res = _run([doc])
    ids = _rule_ids(res)
    assert "ai_slop.kekkyoku" in ids
    assert "rhythm.mixed_register" not in ids
    kek = [f for f in res.findings if "kekkyoku" in f.message]
    assert len(kek) == 1 and kek[0].line == 3
