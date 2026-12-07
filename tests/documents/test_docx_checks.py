""".docx through `check --profile` / `check fact` (WP-X acceptance, design §4.2 and §7.3).

All documents are fictional and built with zipfile inside the tests.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from agent_core.api import run_fact, run_profile
from agent_core.cli import main
from tests.documents.docx_fixtures import build, h, p, table

RULE_ID_RE = re.compile(r"^\[([^\]]+)\]")
NO_FACT = {"text.fact_preservation": {"required": False}}

AI_LINE = "抜粋のみを確認したが、架空の装置は動いた。"


def _style_findings(report):
    res = next(r for r in report.results if r.check_id == "text.style")
    return res, res.findings


def test_profile_on_docx_reports_paragraph_location(tmp_path: Path) -> None:
    doc = build(tmp_path / "r.docx", p("表紙") + h(1, "はじめに") + p("架空の本文である。") + p(AI_LINE))
    rep = run_profile("scholarship", [doc], options=NO_FACT)
    res, findings = _style_findings(rep)
    hit = [f for f in findings if "抜粋" in (f.excerpt or "")]
    assert hit, [f.message for f in findings]
    f = hit[0]
    assert f.file == str(doc)
    assert f.location == "段落 4"
    assert f.line == 3  # line in the converted text: "# はじめに", "架空の本文である。", AI_LINE
    assert rep.verdict == "FAIL" and rep.exit_code == 1


def test_profile_on_docx_reports_table_location(tmp_path: Path) -> None:
    doc = build(tmp_path / "t.docx", h(1, "章") + table([["項目", "内容"], ["架空", AI_LINE]]))
    rep = run_profile("scholarship", [doc], options=NO_FACT)
    _, findings = _style_findings(rep)
    locs = {f.location for f in findings if "抜粋" in (f.excerpt or "")}
    assert locs == {"表 1 行 2 列 2"}


def test_clean_docx_passes(tmp_path: Path) -> None:
    doc = build(tmp_path / "c.docx", h(1, "はじめに") + p("架空の装置を作った。") + p("架空の測定をした。"))
    rep = run_profile("scholarship", [doc], options=NO_FACT)
    res, _ = _style_findings(rep)
    assert res.status in ("pass", "warn")
    assert rep.exit_code in (0, 1) and rep.verdict in ("PASS", "WARN")


def test_broken_docx_is_error_verdict(tmp_path: Path) -> None:
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"PK\x03\x04dummy")
    rep = run_profile("scholarship", [bad], options=NO_FACT)
    res, findings = _style_findings(rep)
    assert res.status == "error"
    assert findings and findings[0].severity == "error"
    assert rep.verdict == "ERROR" and rep.exit_code == 2


def test_markdown_findings_have_no_location(tmp_path: Path) -> None:
    md = tmp_path / "a.md"
    md.write_text(f"# はじめに\n\n{AI_LINE}\n", encoding="utf-8")
    rep = run_profile("scholarship", [md], options=NO_FACT)
    _, findings = _style_findings(rep)
    assert findings and all(f.location is None for f in findings)


# ---------------------------------------------------------------- check fact


BEFORE_BODY = h(1, "結果") + p("架空の装置で12.5 mmの変位を測った（図1）。")
AFTER_BODY = h(1, "結果") + p("架空の装置で変位を測った。")


def _fact_ids(rep) -> dict[str, object]:
    res = rep.results[0]
    out = {}
    for f in res.findings:
        m = RULE_ID_RE.match(f.message)
        if m:
            out[m.group(1)] = f
    return out


def test_fact_both_docx(tmp_path: Path) -> None:
    b = build(tmp_path / "before.docx", p("表紙") + BEFORE_BODY)
    a = build(tmp_path / "after.docx", AFTER_BODY)
    rep = run_fact(b, a)
    ids = _fact_ids(rep)
    assert "number.dropped" in ids and "refs.figure" in ids
    f = ids["number.dropped"]
    assert f.file == str(b) and f.location == "段落 3" and f.line == 2


def test_fact_md_before_docx_after(tmp_path: Path) -> None:
    b = tmp_path / "before.md"
    b.write_text("# 結果\n\n架空の装置で12.5 mmの変位を測った（図1）。\n", encoding="utf-8")
    a = build(tmp_path / "after.docx", AFTER_BODY)
    rep = run_fact(b, a)
    ids = _fact_ids(rep)
    assert "number.dropped" in ids and ids["number.dropped"].location is None
    assert ids["number.dropped"].line == 3


def test_fact_docx_before_md_after(tmp_path: Path) -> None:
    b = build(tmp_path / "before.docx", BEFORE_BODY)
    a = tmp_path / "after.md"
    a.write_text("# 結果\n\n架空の装置で12.5 mmの変位を測った（図1）。\n", encoding="utf-8")
    rep = run_fact(b, a)
    assert rep.results[0].status == "pass", [f.message for f in rep.results[0].findings]


def test_fact_with_broken_docx_is_error(tmp_path: Path) -> None:
    b = build(tmp_path / "before.docx", BEFORE_BODY)
    bad = tmp_path / "after.docx"
    bad.write_bytes(b"not a zip")
    rep = run_fact(b, bad)
    assert rep.results[0].status == "error"
    assert rep.verdict == "ERROR" and rep.exit_code == 2


# ---------------------------------------------------------------- CLI


def test_cli_check_profile_docx_json(tmp_path: Path, capsys) -> None:
    doc = build(tmp_path / "r.docx", h(1, "はじめに") + p(AI_LINE))
    code = main(["check", "--profile", "lab-report", str(doc), "--json"])
    out = json.loads(capsys.readouterr().out)
    style = next(r for r in out["results"] if r["check_id"] == "text.style")
    assert any(f["location"] == "段落 2" for f in style["findings"])
    assert code == out["exit_code"]


def test_cli_check_fact_docx_human_output_shows_location(tmp_path: Path, capsys) -> None:
    b = build(tmp_path / "before.docx", BEFORE_BODY)
    a = build(tmp_path / "after.docx", AFTER_BODY)
    code = main(["check", "fact", "--before", str(b), "--after", str(a)])
    out = capsys.readouterr().out
    assert "段落 2" in out
    assert code in (0, 1)
