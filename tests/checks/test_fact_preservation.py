"""Tests for the `text.fact_preservation` check (WP-C).

All documents are fictional (no real names, IDs, experiment data or application contents).
A machine check is an aid, not a guarantee: these tests also make sure the check never
claims that facts were kept.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from agent_core.checks import load_builtin_checks
from agent_core.checks.base import CheckContext, CheckResult, get_check
from agent_core.checks.runner import run_single_check
from agent_core.config import find_repo_root

REPO_ROOT = find_repo_root(Path(__file__))
CHECK_ID = "text.fact_preservation"
RULE_ID_RE = re.compile(r"^\[([^\]]+)\]")

# Assertive wording that must never appear (built by concatenation so this file itself
# does not contain the phrase as prose).
FORBIDDEN_WORDING = [
    "保持" + "された",
    "保持" + "されている",
    "保持" + "を確認",
    "保持" + "している",
    "facts were " + "preserved",
    "fully " + "preserved",
]


def _write(tmp_path: Path, name: str, text: str, *, bom: bool = False) -> Path:
    p = tmp_path / name
    p.write_text(("﻿" if bom else "") + text, encoding="utf-8")
    return p


def _run(before: Path | None, after: Path | None, **options) -> CheckResult:
    load_builtin_checks()
    cls = get_check(CHECK_ID)
    assert cls is not None, "text.fact_preservation must be registered"
    return cls().run(CheckContext(paths=[], options=dict(options), before=before, after=after))


def _pair(tmp_path: Path, before: str, after: str, **options) -> CheckResult:
    b = _write(tmp_path, "before.md", before)
    a = _write(tmp_path, "after.md", after)
    return _run(b, a, **options)


def _ids(res: CheckResult) -> list[str]:
    out = []
    for f in res.findings:
        m = RULE_ID_RE.match(f.message)
        assert m, f"message must start with [rule_id]: {f.message!r}"
        out.append(m.group(1))
    return out


def _by_id(res: CheckResult, rule_id: str):
    return [f for f in res.findings if f.message.startswith(f"[{rule_id}]")]


def test_number_candidates_in_input_order(tmp_path: Path) -> None:
    res = _pair(
        tmp_path,
        "1mm 2kg 3 4cm 5mm",
        "5mm 1kg 2 2m 8mm 6mm 9mm 7mm 2s 2g 2h 8 9 10 4",
    )
    assert _ids(res) == [
        "number.changed", "number.changed", "number.bare_changed", "number.dropped",
    ]
    assert "（8 mm、6 mm、9 mm）" in res.findings[0].message
    assert "（1 kg）" in res.findings[1].message
    assert "（2、8、9）" in res.findings[2].message
    changed = _pair(tmp_path, "2kg", "2 2m 2s 2g 2h")
    assert _ids(changed) == ["number.unit_changed"]
    assert "（2 m、2 s、2 g）" in changed.findings[0].message


def test_number_comparison_bounds_candidate_reads() -> None:
    from dataclasses import replace

    from agent_core.checks.fact_preservation import compare, extract

    # Count candidate accesses instead of relying on wall-clock timings.
    reads = 0

    class CountedParts(tuple):
        def __iter__(self):
            nonlocal reads
            reads += 1
            return super().__iter__()

        def __getitem__(self, index):
            nonlocal reads
            reads += 1
            return super().__getitem__(index)

    before = extract("\n".join(f"{i}mm" for i in range(100)), ())
    after = extract("\n".join(f"{i}mm" for i in range(100, 200)), ())
    for key, token in after.numbers.items():
        after.numbers[key] = replace(token, extra=CountedParts(token.extra))
    assert len(compare(before, after)) == 100
    assert 0 < reads <= 4 * len(after.numbers)


def test_best_match_skips_impossible_candidates_and_keeps_first_tie(tmp_path: Path) -> None:
    from agent_core.checks import fact_preservation as facts

    # Both possible partners share three of five characters, exactly the threshold.
    with patch.object(facts, "_similar", wraps=facts._similar) as score:
        result = _pair(tmp_path, "Abbbc", "Zyxwv\nAbbde\nAbbfg")
    assert _ids(result) == ["noun.changed"]
    assert "「Abbde」" in result.findings[0].message
    score.assert_called_once_with("Abbbc", "Abbde")


def test_best_match_counts_repeated_characters_and_prefers_higher_score(tmp_path: Path) -> None:
    result = _pair(tmp_path, "「あああああああいいう」", "「ああああああけけけけ」\n「あああああああいいえ」")
    assert _ids(result) == ["quote.changed"]
    assert "「あああああああいいえ」" in result.findings[0].message


# ---------------------------------------------------------------- contract


def test_registered() -> None:
    load_builtin_checks()
    cls = get_check(CHECK_ID)
    assert cls is not None and cls.id == CHECK_ID


@pytest.mark.parametrize("which", ["before", "after", "both"])
def test_missing_before_or_after_is_skip(tmp_path: Path, which: str) -> None:
    p = _write(tmp_path, "x.md", "架空の文である。\n")
    before = None if which in ("before", "both") else p
    after = None if which in ("after", "both") else p
    res = _run(before, after)
    assert res.status == "skip"
    assert res.skip_reason and "--before" in res.skip_reason and "--after" in res.skip_reason


def test_nonexistent_file_is_error(tmp_path: Path) -> None:
    p = _write(tmp_path, "x.md", "架空の文である。\n")
    res = _run(p, tmp_path / "missing.md")
    assert res.status == "error"
    assert any("missing.md" in f.message for f in res.findings)
    report = run_single_check(CHECK_ID, paths=[], before=p, after=tmp_path / "missing.md", repo_root=REPO_ROOT)
    assert report.verdict == "ERROR"


def test_invalid_utf8_is_error(tmp_path: Path) -> None:
    p = _write(tmp_path, "x.md", "架空の文である。\n")
    bad = tmp_path / "bad.md"
    bad.write_bytes(b"\x82\xa0\xff\xfe invalid")
    res = _run(p, bad)
    assert res.status == "error"


def test_unsupported_suffix_is_skip(tmp_path: Path) -> None:
    p = _write(tmp_path, "x.md", "架空の文である。\n")
    d = tmp_path / "after.pdf"
    d.write_bytes(b"%PDF-1.4 dummy")
    res = _run(p, d)
    assert res.status == "skip"
    assert res.skip_reason and ".pdf" in res.skip_reason


@pytest.mark.parametrize(
    "options",
    [
        {"strict_refs": "yes"},
        {"escalation_checks": 1},
        {"exclude_sections": "生成AI"},
        {"ai_note_check": "true"},
    ],
)
def test_invalid_options_are_error(tmp_path: Path, options: dict) -> None:
    res = _pair(tmp_path, "架空の文である。\n", "架空の文である。\n", **options)
    assert res.status == "error"


def test_bom_is_accepted(tmp_path: Path) -> None:
    b = _write(tmp_path, "b.md", "長さは12.5 mmだった。\n", bom=True)
    a = _write(tmp_path, "a.md", "長さは12.5 mmだった。\n")
    res = _run(b, a)
    assert res.status == "pass", res.findings


# ---------------------------------------------------------------- no false positives

BASE_DOC = """# 架空の振り子実験

## 方法

架空大学の物理実験室で、長さ0.50 mの糸と質量120 gの重りを用いた。
室温は23.5 ℃、測定は10回行った[1]。
解析にはPythonを使い、ISO 9001に準じた手順書（架空工学会, 2024）に従った。
指導教員は「振れ幅は10度以内に保つこと」と説明した。

## 結果

周期の平均は1.42 sで、理論値との差は2.1%だった（図1、表2）。
式(1)の近似が成り立つ範囲であった[2-3]。

## 参考文献

[1] 架空著者, 架空の振り子入門, 2020.
[2] 架空著者, 架空の続編, 2021.
[3] 架空著者, 架空の完結編, 2022.
"""

# Same facts; only wording and order changed.
STYLE_EDIT_DOC = """# 架空の振り子実験

## 方法

架空大学の物理実験室において、重り（質量120 g）と長さ0.50 mの糸を使った。
測定は10回で、室温は23.5 ℃であった[1]。
手順書（架空工学会、2024）はISO 9001に準じており、解析はPythonで行った。
指導教員からは「振れ幅は10度以内に保つこと」と説明を受けた。

## 結果

周期は平均1.42 sとなり、理論値との差は2.1%であった（図1、表2）。
この範囲では式(1)の近似が成り立った[2-3]。

## 参考文献

[1] 架空著者, 架空の振り子入門, 2020.
[2] 架空著者, 架空の続編, 2021.
[3] 架空著者, 架空の完結編, 2022.
"""


def test_identical_documents_have_no_findings(tmp_path: Path) -> None:
    res = _pair(tmp_path, BASE_DOC, BASE_DOC)
    assert res.status == "pass"
    assert res.findings == []


def test_style_only_edit_has_no_findings(tmp_path: Path) -> None:
    res = _pair(tmp_path, BASE_DOC, STYLE_EDIT_DOC)
    assert res.findings == [], [f.message for f in res.findings]
    assert res.status == "pass"


def test_equivalent_number_notation_is_not_flagged(tmp_path: Path) -> None:
    res = _pair(
        tmp_path,
        "費用は1,000円、長さは１２.５ mm、温度は45℃、比は3.2％、係数は1.2e-3だった。\n",
        "費用は1000円、長さは12.50 mm、温度は45 °C、比は3.2%、係数は0.0012だった。\n",
    )
    assert res.findings == [], [f.message for f in res.findings]


def test_short_emphasis_quotes_are_ignored(tmp_path: Path) -> None:
    res = _pair(tmp_path, "「速さ」より「正確さ」を重んじた。\n", "正確さを速さより重んじた。\n")
    assert not [i for i in _ids(res) if i.startswith("quote.")]


def test_fenced_code_and_bibliography_are_not_compared(tmp_path: Path) -> None:
    before = "本文である。\n\n```\nx = 42\n```\n\n## 参考文献\n\n[1] 架空著者, 2019.\n"
    after = "本文である。\n"
    res = _pair(tmp_path, before, after)
    assert res.findings == [], [f.message for f in res.findings]


# ---------------------------------------------------------------- numbers


def test_number_with_unit_dropped_is_warning(tmp_path: Path) -> None:
    res = _pair(tmp_path, "糸は0.50 mで、重りは120 gだった。\n", "糸は0.50 mだった。\n")
    hits = _by_id(res, "number.dropped")
    assert len(hits) == 1 and hits[0].severity == "warning"
    assert "120 g" in hits[0].message or "120g" in hits[0].message
    assert hits[0].line == 1
    assert res.status == "warn"


def test_number_value_changed_is_error(tmp_path: Path) -> None:
    res = _pair(tmp_path, "長さは12.5 mmだった。\n", "長さは13.5 mmだった。\n")
    hits = _by_id(res, "number.changed")
    assert len(hits) == 1 and hits[0].severity == "error"
    assert "12.5" in hits[0].message and "13.5" in hits[0].message
    assert res.status == "fail"


@pytest.mark.parametrize(
    "before,after",
    [
        ("荷重は150 Nだった。\n", "荷重は150 kNだった。\n"),
        ("長さは12.5 mmだった。\n", "長さは12.5 cmだった。\n"),
    ],
)
def test_unit_changed_is_error(tmp_path: Path, before: str, after: str) -> None:
    res = _pair(tmp_path, before, after)
    hits = _by_id(res, "number.unit_changed")
    assert len(hits) == 1 and hits[0].severity == "error"


@pytest.mark.parametrize(
    "before,after,rule",
    [
        ("比は3.2%だった。\n", "比は3.5%だった。\n", "number.changed"),
        ("2026年に始めた。\n", "2025年に始めた。\n", "number.changed"),
        ("温度は45℃だった。\n", "温度は54℃だった。\n", "number.changed"),
        ("係数は1.2e-3だった。\n", "係数は1.3e-3だった。\n", "number.bare_changed"),
    ],
)
def test_number_change_variants(tmp_path: Path, before: str, after: str, rule: str) -> None:
    assert rule in _ids(_pair(tmp_path, before, after))


def test_bare_number_dropped_is_warning(tmp_path: Path) -> None:
    res = _pair(tmp_path, "班は7つあった。\n", "班がいくつかあった。\n")
    hits = _by_id(res, "number.bare_dropped")
    assert len(hits) == 1 and hits[0].severity == "warning"


# ---------------------------------------------------------------- references


def test_citation_numbers_dropped(tmp_path: Path) -> None:
    res = _pair(tmp_path, "先行研究がある[1-3]。別の報告もある［5］。\n", "先行研究がある[1, 3]。\n")
    hits = _by_id(res, "refs.citation")
    dropped = sorted(h.excerpt for h in hits)
    assert dropped == ["2", "5"]
    assert {h.severity for h in hits} == {"warning"}


def test_strict_refs_makes_dropped_refs_error(tmp_path: Path) -> None:
    res = _pair(tmp_path, "結果を図1に示す[4]。\n", "結果を示す。\n", strict_refs=True)
    assert {h.severity for h in _by_id(res, "refs.figure")} == {"error"}
    assert {h.severity for h in _by_id(res, "refs.citation")} == {"error"}
    assert res.status == "fail"


@pytest.mark.parametrize(
    "token,rule",
    [
        ("図1", "refs.figure"),
        ("Fig. 3", "refs.figure"),
        ("表2", "refs.table"),
        ("Table 4", "refs.table"),
        ("式(1)", "refs.equation"),
        ("Eq. (5)", "refs.equation"),
    ],
)
def test_figure_table_equation_refs_dropped(tmp_path: Path, token: str, rule: str) -> None:
    res = _pair(tmp_path, f"詳細は{token}を参照。\n", "詳細は別に示す。\n")
    hits = _by_id(res, rule)
    assert len(hits) == 1 and hits[0].severity == "warning"
    # reference numbers are not double-reported as plain numbers
    assert not [i for i in _ids(res) if i.startswith("number.")]


def test_reference_in_bibliography_is_not_counted(tmp_path: Path) -> None:
    before = "本文に引用はない。\n\n## 参考文献\n\n[1] 架空著者, 架空書, 2020.\n"
    after = "本文に引用はない。\n"
    assert not [i for i in _ids(_pair(tmp_path, before, after)) if i.startswith("refs.")]


# ---------------------------------------------------------------- parenthetical sources


def test_source_match_precedence_and_input_order(tmp_path: Path) -> None:
    res = _pair(
        tmp_path,
        "(demo, 2021) (demo, 2022) (test, 2021 p3)",
        "(demo, 2021) (dema, 2022) (demo, 2024) (demo, 2023) "
        "(tesy, 2021 p4) (testa, 2021 p3) (testb, 2021 p3)",
    )
    assert _ids(res) == ["source.changed", "source.changed"]
    assert "(demo, 2024)" in res.findings[0].message
    assert "(testa, 2021 p3)" in res.findings[1].message


def test_source_comparison_bounds_candidate_reads() -> None:
    from dataclasses import replace

    from agent_core.checks.fact_preservation import compare, extract

    reads = 0

    class CountedParts(tuple):
        def __getitem__(self, index):
            nonlocal reads
            reads += 1
            return super().__getitem__(index)

        def __iter__(self):
            nonlocal reads
            reads += 1
            return super().__iter__()

    before = extract("\n".join(f"(demo{i}, 2020)" for i in range(100)), ())
    after = extract("\n".join(f"(item{i}, 2021)" for i in range(100)), ())
    for key, token in after.sources.items():
        after.sources[key] = replace(token, extra=CountedParts(token.extra))
    assert len(compare(before, after)) == 100
    assert 0 < reads <= 4 * len(after.sources)


def test_source_dropped_is_warning(tmp_path: Path) -> None:
    res = _pair(tmp_path, "この傾向は知られている（架空 2023）。\n", "この傾向は知られている。\n")
    hits = _by_id(res, "source.dropped")
    assert len(hits) == 1 and hits[0].severity == "warning"
    # the year inside the source is not double-reported as a number
    assert not [i for i in _ids(res) if i.startswith("number.")]


@pytest.mark.parametrize(
    "before,after",
    [
        ("先行研究がある(Smith et al., 2023)。\n", "先行研究がある(Smith et al., 2024)。\n"),
        ("報告がある（架空省、2025）。\n", "報告がある（架空省、2015）。\n"),
        ("報告がある(Author, 2024)。\n", "報告がある(Autor, 2024)。\n"),
    ],
)
def test_source_changed_is_error(tmp_path: Path, before: str, after: str) -> None:
    res = _pair(tmp_path, before, after)
    hits = _by_id(res, "source.changed")
    assert len(hits) == 1 and hits[0].severity == "error"


def test_source_punctuation_only_change_is_not_flagged(tmp_path: Path) -> None:
    res = _pair(tmp_path, "知られている(Smith et al., 2023)。\n", "知られている（Smith et al. 2023）。\n")
    assert res.findings == [], [f.message for f in res.findings]


# ---------------------------------------------------------------- proper nouns


@pytest.mark.parametrize(
    "noun",
    ["架空大学", "架空材料研究所", "NIST", "ISO 9001", "Python"],
)
def test_proper_noun_dropped_is_warning(tmp_path: Path, noun: str) -> None:
    res = _pair(tmp_path, f"手順は{noun}の資料に基づく。\n", "手順は資料に基づく。\n")
    hits = _by_id(res, "noun.dropped")
    assert len(hits) == 1, [f.message for f in res.findings]
    assert hits[0].severity == "warning"
    assert not [i for i in _ids(res) if i.startswith("number.")]


def test_proper_noun_changed_is_warning(tmp_path: Path) -> None:
    res = _pair(tmp_path, "架空北大学で測った。\n", "架空南大学で測った。\n")
    hits = _by_id(res, "noun.changed")
    assert len(hits) == 1 and hits[0].severity == "warning"


# ---------------------------------------------------------------- quotations


def test_quote_dropped_is_warning(tmp_path: Path) -> None:
    res = _pair(
        tmp_path,
        "先生は「測定の前に必ず糸の長さを確かめなさい」と言った。\n",
        "先生は糸の長さを確かめるよう言った。\n",
    )
    hits = _by_id(res, "quote.dropped")
    assert len(hits) == 1 and hits[0].severity == "warning"


def test_quote_changed_is_warning(tmp_path: Path) -> None:
    res = _pair(
        tmp_path,
        "先生は『測定の前に必ず糸の長さを確かめなさい』と言った。\n",
        "先生は『測定の前に糸の長さを確かめなさい』と言った。\n",
    )
    hits = _by_id(res, "quote.changed")
    assert len(hits) == 1 and hits[0].severity == "warning"


# ---------------------------------------------------------------- scholarship-derived options

ESC_BEFORE = "## 活動\n\n架空の装置は劣化が疑われた。\n掲示板の記録は確認できなかった。\n"
ESC_AFTER = "## 活動\n\n架空の装置は劣化が原因だった。\n掲示板の記録は残っていない。\n"


def test_escalation_is_off_by_default(tmp_path: Path) -> None:
    res = _pair(tmp_path, ESC_BEFORE, ESC_AFTER)
    assert not [i for i in _ids(res) if i.startswith("escalation.")]


def test_escalation_option_flags_as_warning(tmp_path: Path) -> None:
    res = _pair(tmp_path, ESC_BEFORE, ESC_AFTER, escalation_checks=True)
    ids = _ids(res)
    assert "escalation.causal_hedge" in ids
    assert "escalation.evidence_absence" in ids
    assert {f.severity for f in res.findings if "escalation." in f.message} == {"warning"}


def test_escalation_causal_hedge_active_voice(tmp_path: Path) -> None:
    # Passive hedge -> active hedge keeps uncertainty and must not escalate.
    keep_res = _pair(
        tmp_path,
        "架空の装置は劣化が疑われた。\n",
        "私は架空の装置の劣化を疑った。\n",
        escalation_checks=True,
    )
    assert "escalation.causal_hedge" not in _ids(keep_res)

    # Active hedge -> causal assertion must still be flagged.
    esc_res = _pair(
        tmp_path,
        "私は架空の装置の劣化を疑った。\n",
        "架空の装置は劣化が原因だった。\n",
        escalation_checks=True,
    )
    hits = _by_id(esc_res, "escalation.causal_hedge")
    assert len(hits) == 1 and hits[0].severity == "warning"


def test_escalation_absence_with_scope_word_is_not_flagged(tmp_path: Path) -> None:
    res = _pair(
        tmp_path,
        "記録は確認できなかった。\n",
        "共有チャンネルには記録が残っていない。\n",
        escalation_checks=True,
    )
    assert "escalation.evidence_absence" not in _ids(res)


def test_ai_note_dropped_option(tmp_path: Path) -> None:
    before = "## 志望動機\n\n架空の活動をした。\n\n## 生成AIの利用について\n\n表現の確認に使った。\n"
    after = "## 志望動機\n\n架空の活動をした。\n"
    assert "ai_note.dropped" not in _ids(_pair(tmp_path, before, after))
    res = _pair(tmp_path, before, after, ai_note_check=True, exclude_sections=["生成AI"])
    hits = _by_id(res, "ai_note.dropped")
    assert len(hits) == 1 and hits[0].severity == "error"


# ---------------------------------------------------------------- wording rules


def _all_messages(tmp_path: Path) -> list[str]:
    msgs: list[str] = []
    cases = [
        (BASE_DOC, BASE_DOC, {}),
        (BASE_DOC, "# 架空\n\n短くした。\n", {"strict_refs": True}),
        (ESC_BEFORE, ESC_AFTER, {"escalation_checks": True}),
        ("長さは12.5 mmだった（架空 2023）。\n", "長さは13.5 cmだった（架空 2024）。\n", {}),
    ]
    for i, (b, a, opts) in enumerate(cases):
        sub = tmp_path / f"c{i}"
        sub.mkdir()
        res = _pair(sub, b, a, **opts)
        msgs += [f.message for f in res.findings]
        if res.skip_reason:
            msgs.append(res.skip_reason)
    msgs.append(_run(None, None).skip_reason or "")
    return msgs


def test_messages_never_claim_facts_were_kept(tmp_path: Path) -> None:
    msgs = _all_messages(tmp_path)
    assert len(msgs) > 10
    for m in msgs:
        for bad in FORBIDDEN_WORDING:
            assert bad not in m, m


def test_no_findings_summary_says_not_detected(tmp_path: Path) -> None:
    from agent_core.checks.fact_preservation import describe_result

    res = _pair(tmp_path, BASE_DOC, BASE_DOC)
    text = describe_result(res)
    assert "検出されなかった" in text
    assert "保証" in text
    for bad in FORBIDDEN_WORDING:
        assert bad not in text
    warn_res = _pair(tmp_path, BASE_DOC, "# 架空\n\n短くした。\n")
    assert "検出" in describe_result(warn_res)


def test_source_and_report_files_do_not_claim_preservation() -> None:
    required_files = [
        REPO_ROOT / "agent_core" / "checks" / "fact_preservation.py",
        REPO_ROOT / "README.md",
    ]
    optional_report = REPO_ROOT / "docs" / "plans" / "reports" / "WP-C.md"
    files = list(required_files)
    if optional_report.is_file():
        files.append(optional_report)
    for p in files:
        if not p.is_file():
            pytest.fail(f"missing {p}")
        text = p.read_text(encoding="utf-8")
        for bad in FORBIDDEN_WORDING:
            assert bad not in text, f"{p.name}: {bad}"


# ---------------------------------------------------------------- CLI


def _cli(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "agent_core", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )


def test_cli_check_fact_json(tmp_path: Path) -> None:
    b = _write(tmp_path, "b.md", BASE_DOC)
    a = _write(tmp_path, "a.md", BASE_DOC)
    proc = _cli(["check", "fact", "--before", str(b), "--after", str(a), "--json"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["verdict"] == "PASS"
    assert data["results"][0]["check_id"] == CHECK_ID

    a2 = _write(tmp_path, "a2.md", BASE_DOC.replace("1.42 s", "1.52 s"))
    proc2 = _cli(["check", "fact", "--before", str(b), "--after", str(a2), "--json"], tmp_path)
    data2 = json.loads(proc2.stdout)
    assert data2["verdict"] == "FAIL"
    assert proc2.returncode != 0


def test_cli_profile_without_before_after_is_partial(tmp_path: Path) -> None:
    prof = tmp_path / "fact-only.toml"
    prof.write_text(
        '[[check]]\nid = "text.fact_preservation"\nrequired = true\nfail_on = "error"\n',
        encoding="utf-8",
    )
    proc = _cli(["check", "--profile", str(prof), "--json"], tmp_path)
    data = json.loads(proc.stdout)
    assert data["verdict"] == "PARTIAL"
    assert proc.returncode == 3
    assert data["results"][0]["status"] == "skip"
