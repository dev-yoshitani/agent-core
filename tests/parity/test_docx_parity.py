"""ローカル専用テスト：既存スキルの非公開ソースが必要なため ``python tools/verify.py --scope ci``
（GitHub Actions）では除外され、ローカルの ``--scope full`` でのみ実行される。

Parity test: DOCX reading vs. the lab-report ``style_audit.py`` (WP-X, design §4.2).

The existing script is not copied into this repository. It is located read-only like the other
parity tests (local config ``vars.SKILL_SRC_ROOT`` -> env ``SKILL_SRC_ROOT``) and run with
``-B -I`` in a temporary ``cwd``; if it cannot be found the test is skipped with a reason.

Compared, on fictional DOCX files built with zipfile:

- extraction ``meta``: heading count, skipped cover paragraphs, fallback, segment count
- ``audit --json`` findings vs. ``text.style`` with the lab rules, keyed by (rule id, paragraph
  number). Agent Core's 「段落 N」 uses the same paragraph counting as the script.
- ``compare --no-yomiyasu-check --json`` reference drops vs. ``text.fact_preservation``
  (``strict_refs = true``), reference items only (other fact kinds are WP-C P1).

Two fixture families: *plain* files avoid every element where the design intends a difference
(they must match exactly), *with* files contain them; every difference is pinned in
``KNOWN_DIFFS`` with its design X number.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from agent_core.checks import load_builtin_checks
from agent_core.checks.base import CheckContext, get_check
from agent_core.config import ConfigError, find_repo_root, load_local_config
from agent_core.documents import load_text
from tests.documents.docx_fixtures import (
    FIELD_END, cell, field, h, omath, p, r, table, textbox,
)

REPO_ROOT = find_repo_root(Path(__file__))
LAB_SCRIPT_RELS = {
    "v2.0.0": ("lab-report-workflow", "updates", "v2.0.0", "upgrade", "payload", "scripts", "style_audit.py"),
    "v1.16.1": ("lab-report-workflow", "updates", "v1.16.1", "upgrade", "payload", "scripts", "style_audit.py"),
}
LAB_EXTRA = "rules/lab_report_style.toml"
RULE_ID_RE = re.compile(r"^\[([^\]]+)\]")
PARA_RE = re.compile(r"^段落 (\d+)$")
LIST_RE = re.compile(r"(\[[^\]]*\])\s*$")

Key = tuple[str, "int | str | None"]


# ---------------------------------------------------------------------------- locating / running


def _candidate_roots() -> list[tuple[str, Path]]:
    roots: list[tuple[str, Path]] = []
    try:
        val = load_local_config().vars.get("SKILL_SRC_ROOT", "").strip()
        if val:
            roots.append(("local config vars.SKILL_SRC_ROOT", Path(val).expanduser()))
    except ConfigError:
        pass
    env = os.environ.get("SKILL_SRC_ROOT", "").strip()
    if env:
        roots.append(("env SKILL_SRC_ROOT", Path(env).expanduser()))
    return roots


def _find_script(rel: tuple[str, ...]) -> Path:
    tried: list[str] = []
    for label, root in _candidate_roots():
        cand = root.joinpath(*rel)
        if cand.is_file():
            return cand
        tried.append(f"{label}: {cand}")
    pytest.skip("既存スクリプトが見つからないため DOCX パリティを実行できません: " + (" / ".join(tried) or "SKILL_SRC_ROOT（ローカル設定 vars または環境変数）が未設定"))


def _run_existing(script: Path, args: list[str], cwd: Path) -> dict:
    proc = subprocess.run(
        [sys.executable, "-B", "-I", str(script), *args, "--json"],
        cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert proc.returncode in (0, 1), f"{script.name} exit={proc.returncode}\n{proc.stderr}"
    return json.loads(proc.stdout)


def _loc_key(location: str | None, line: int | None) -> int | str | None:
    if location is None:
        return None if line is None else f"line {line}"
    m = PARA_RE.match(location)
    return int(m.group(1)) if m else location


def _existing_style_keys(result: dict) -> set[Key]:
    return {(f["code"], f.get("location")) for f in result["findings"]}


def _agent_style_keys(fixture: Path) -> set[Key]:
    load_builtin_checks()
    cls = get_check("text.style")
    assert cls is not None
    res = cls().run(CheckContext(paths=[fixture],
                                 options={"repo_root": str(REPO_ROOT), "extra_rules": LAB_EXTRA}))
    assert res.status in ("pass", "warn", "fail"), res
    keys: set[Key] = set()
    for f in res.findings:
        m = RULE_ID_RE.match(f.message)
        assert m, f.message
        keys.add((m.group(1), _loc_key(f.location, f.line)))
    return keys


_LAB_REF_CODES = {
    "compare.dropped_figure_refs": "figure",
    "compare.dropped_table_refs": "table",
    "compare.dropped_equation_refs": "equation",
    "compare.dropped_citations": "citation",
}


def _existing_ref_items(result: dict) -> set[str]:
    items: set[str] = set()
    for f in result["findings"]:
        kind = _LAB_REF_CODES[f["code"]]
        for num in ast.literal_eval(LIST_RE.search(f["message"]).group(1)):
            items.add(f"refs.{kind}:{num}")
    return items


def _agent_ref_items(before: Path, after: Path) -> set[str]:
    load_builtin_checks()
    cls = get_check("text.fact_preservation")
    assert cls is not None
    res = cls().run(CheckContext(paths=[], options={"strict_refs": True}, before=before, after=after))
    assert res.status in ("pass", "warn", "fail"), res
    items: set[str] = set()
    for f in res.findings:
        rid = RULE_ID_RE.match(f.message).group(1)  # type: ignore[union-attr]
        if rid.startswith("refs."):
            assert f.severity == "error"
            items.add(f"{rid}:{f.excerpt}")
    return items


# ---------------------------------------------------------------------------- fictional fixtures

COVER = p("架空の振り子実験", "Title") + p("架空太郎") + p("架空大学 2026年")

PLAIN_BODY = (
    COVER
    + h(1, "目的")
    + p("本節では測定の目的を説明する。")
    + p("方法：準備", "2")                   # Japanese Word: styleId "2", name "heading 2"
    + p("糸の長さを0.50 mにした。")
    + p("抜粋しか見ておらず、装置の型番は書かない。")
    + p("手元のデータから確認できなかった値は表に入れなかった。")
    + p("結果：周期", "JP1")                 # name 「見出し 1」
    + table([["長さ", "周期"], ["0.50 m", "1.4 s"]])
    + p("図1 周期と長さの関係")
    + p("周期は長さとともに伸びた。また、伸び方は緩やかだった。さらに、ばらつきも小さかった。"
        "したがって、測定は安定していた。")
    + p("この傾向は非常に重要である。")
    + p()
    + h(2, "考察")
    + p("誤差の要因は未確認である。温度も未検証である。")
    + p("結果は理論と合う，と判断した．")
    + h(1, "参考文献")
    + p("[1] 架空著者, 架空の振り子入門, 架空出版, 2020.")
)

# Same document plus every element with an intended difference (X3, X6, X7, X8, X10, X11).
# The sdt (X8) is placed last so that it does not shift the other paragraph numbers.
WITH_BODY = (
    COVER
    + h(1, "目的")
    + p("本節では測定の目的を説明する。")
    + p("方法：準備", "2")
    + p("糸の長さを0.50 mにした。")
    + p("糸を用意します。", "ListBullet")                                    # X3
    + p("台を用意します。", "ListBullet")                                    # X3
    + p(inner=r("周期は") + omath("T=2pi") + r("で表せる。"))               # X6
    + p(inner="<m:oMathPara>" + omath("a+b") + "</m:oMathPara>")             # X6
    + p(inner=r("詳細は") + field("PAGEREF _Ref1 \\h", "3") + r("頁に示すが、抜粋のみを確認した。"))  # X7
    + p(inner=r("図形の説明である。") + textbox("結局のところ箱の中の文である。"))  # X11
    + p(inner=r("移動の例である。")
        + '<w:moveFrom w:id="1" w:author="x"><w:r><w:t>結局のところ</w:t></w:r></w:moveFrom>')  # X10
    + p("結果：周期", "JP1")
    + table([["長さ", "周期"], ["0.50 m", "1.4 s"]])
    + p("図1 周期と長さの関係")
    + h(2, "考察")
    + p("誤差の要因は未確認である。温度も未検証である。")
    + "<w:sdt><w:sdtContent>" + p("推測で補うことは避けた。") + "</w:sdtContent></w:sdt>"  # X8
    + h(1, "参考文献")
    + p("[1] 架空著者, 架空の振り子入門, 架空出版, 2020.")
)

COVER_CASES = {
    "plain": PLAIN_BODY,
    "no_heading": p("架空の本文である。") + p("二つ目の段落である。"),
    "cover_too_large": "".join(p(f"表紙{i}") for i in range(25)) + h(1, "見出し") + p("本文である。"),
    "cover_boundary": "".join(p(f"表紙{i}") for i in range(21)) + h(1, "見出し")
    + "".join(p(f"本文{i}である。") for i in range(30)),
    "bib_only": "".join(p(f"表紙{i}") for i in range(3)) + h(1, "参考文献") + p("[1] 架空文献"),
    "table_cover": table([[cell(*[p(f"表紙{i}") for i in range(21)])]]) + h(1, "見出し")
    + p("本文一である。") + p("本文二である。"),
    "toc": p("目次") + p("目次の項目", "TOC1") + h(1, "見出し") + p("本文である。"),
}

COMPARE_BEFORE_PLAIN = (
    h(1, "結果")
    + p("図1に示すように周期は伸びた[1]。表1に値を示す[2-3]。")
    + p("式(1)で周期を求めた。")
)
COMPARE_AFTER_PLAIN = h(1, "結果") + p("周期は伸びた[1]。表1に値を示す[2]。") + p("式(1)で周期を求めた。")
# X7: a reference in a body paragraph with a PAGEREF field; X11: a reference only in a text box.
COMPARE_BEFORE_WITH = COMPARE_BEFORE_PLAIN + p(
    inner=r("図2は") + field("PAGEREF _Ref2 \\h", "4") + r("頁にある。")
) + p(inner=r("箱の前。") + textbox("表3を参照。"))
COMPARE_AFTER_WITH = COMPARE_AFTER_PLAIN + p(inner=r("箱の前。"))

# Every intended difference. Keys: (rule id, paragraph number | location | None).
KNOWN_STYLE_DIFFS: dict[str, dict[str, set[Key]]] = {
    "plain": {"only_existing": set(), "only_agent_core": set()},
    "with": {
        "only_existing": {
            ("rhythm.mixed_register", None),   # X3 (= v0.1 D2): bullet items are not used for rhythm
            ("ai_slop.kekkyoku", 13),          # X11: text box text is not read
            ("rhythm.repeated_ending", 13),    # X11: ... so its sentence is not part of the rhythm
            ("ai_slop.kekkyoku", 14),          # X10: moved-away text (w:moveFrom) is not read
            ("rhythm.repeated_ending", 14),    # X10: ... so the run of endings is shorter
        },
        "only_agent_core": {
            ("ai_perspective.excerpt_only", 12),  # X7: a body paragraph with PAGEREF is kept
            ("rhythm.repeated_ending", 22),       # X10/X11: endings counted without the two
                                                  # skipped sentences reach three here instead
            ("auditor.rule_echo", 23),            # X8: content controls (w:sdt) are read
        },
    },
}
KNOWN_REF_DIFFS: dict[str, dict[str, set[str]]] = {
    "plain": {"only_existing": set(), "only_agent_core": set()},
    "with": {
        "only_existing": {"refs.table:3"},       # X11: text box text is not read
        "only_agent_core": {"refs.figure:2"},    # X7: a body paragraph with PAGEREF is kept
    },
}

META_KEYS = ("heading_count", "cover_skipped", "cover_skipped_paragraphs",
             "fallback_full_scan", "fallback_reason", "segment_count")


@pytest.fixture(params=sorted(LAB_SCRIPT_RELS))
def lab_script(request) -> Path:
    return _find_script(LAB_SCRIPT_RELS[request.param])


def _work(tmp_path: Path) -> Path:
    work = tmp_path / "cwd"
    work.mkdir(exist_ok=True)
    return work


@pytest.mark.parametrize("case", sorted(COVER_CASES))
def test_docx_meta_parity(case: str, lab_script: Path, tmp_path: Path) -> None:
    from tests.documents.docx_fixtures import build

    doc = build(tmp_path / f"{case}.docx", COVER_CASES[case])
    existing = _run_existing(lab_script, ["audit", str(doc)], _work(tmp_path))["meta"]
    ours = load_text(doc).meta
    assert existing["input_type"] == ours["input_type"] == "docx"
    for key in META_KEYS:
        assert ours[key] == existing[key], (key, ours[key], existing[key])


@pytest.mark.parametrize("case", ["plain", "with"])
def test_docx_style_parity(case: str, lab_script: Path, tmp_path: Path) -> None:
    from tests.documents.docx_fixtures import build

    doc = build(tmp_path / f"{case}.docx", PLAIN_BODY if case == "plain" else WITH_BODY)
    existing = _existing_style_keys(_run_existing(lab_script, ["audit", str(doc)], _work(tmp_path)))
    ours = _agent_style_keys(doc)
    assert existing, "fixture should trigger the existing script"
    expected = KNOWN_STYLE_DIFFS[case]
    assert existing - ours == expected["only_existing"], sorted(existing - ours, key=str)
    assert ours - existing == expected["only_agent_core"], sorted(ours - existing, key=str)
    print(f"[style {case}] matched={len(existing & ours)} existing={len(existing)} agent_core={len(ours)}")


@pytest.mark.parametrize("case", ["plain", "with"])
def test_docx_compare_parity(case: str, lab_script: Path, tmp_path: Path) -> None:
    from tests.documents.docx_fixtures import build

    b_body, a_body = (
        (COMPARE_BEFORE_PLAIN, COMPARE_AFTER_PLAIN) if case == "plain"
        else (COMPARE_BEFORE_WITH, COMPARE_AFTER_WITH)
    )
    before = build(tmp_path / "before.docx", b_body)
    after = build(tmp_path / "after.docx", a_body)
    existing = _existing_ref_items(_run_existing(
        lab_script, ["compare", str(before), str(after), "--no-yomiyasu-check"], _work(tmp_path)))
    ours = _agent_ref_items(before, after)
    assert existing, "fixture should trigger the existing script"
    expected = KNOWN_REF_DIFFS[case]
    assert existing - ours == expected["only_existing"], sorted(existing - ours)
    assert ours - existing == expected["only_agent_core"], sorted(ours - existing)
    print(f"[compare {case}] matched={len(existing & ours)} existing={len(existing)} agent_core={len(ours)}")
