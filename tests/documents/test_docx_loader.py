"""`agent_core.documents.load_text` (WP-X, design §4.2 and WP-S3 X1–X12).

Each Word element in the §4.2 table is checked for "included / not included". All DOCX
files are built inside the tests with zipfile and contain only fictional text.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from agent_core.documents import DocumentLoadError, LoadedText, load_text
from tests.documents.docx_fixtures import (
    FIELD_END, NS, build, cell, field, h, omath, p, part, r, table, textbox,
)


def _load(tmp_path: Path, body: str, name: str = "t.docx", **kw) -> LoadedText:
    return load_text(build(tmp_path / name, body, **kw))


def _lines(lt: LoadedText) -> list[str]:
    return lt.text.split("\n") if lt.text else []


def _line_of(lt: LoadedText, text: str) -> int:
    for i, line in enumerate(_lines(lt), 1):
        if text in line:
            return i
    raise AssertionError(f"{text!r} not in {lt.text!r}")


# ---------------------------------------------------------------- plain text inputs


def test_markdown_is_returned_as_is(tmp_path: Path) -> None:
    f = tmp_path / "a.md"
    f.write_text("﻿# 見出し\n\n架空の本文である。\n", encoding="utf-8")
    lt = load_text(f)
    assert lt.text == "# 見出し\n\n架空の本文である。\n"
    assert lt.locate(1) is None
    assert lt.meta["input_type"] == "markdown"


def test_txt_is_returned_as_is(tmp_path: Path) -> None:
    f = tmp_path / "a.txt"
    f.write_text("架空の本文である。\n", encoding="utf-8")
    lt = load_text(f)
    assert lt.text == "架空の本文である。\n"
    assert lt.meta["input_type"] == "text"


def test_invalid_utf8_text_is_load_error(tmp_path: Path) -> None:
    f = tmp_path / "a.md"
    f.write_bytes(b"\x82\xa0\xff\xfe")
    with pytest.raises(DocumentLoadError, match="UTF-8"):
        load_text(f)


def test_unsupported_suffix_is_load_error(tmp_path: Path) -> None:
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1.4")
    with pytest.raises(DocumentLoadError):
        load_text(f)


# ---------------------------------------------------------------- broken DOCX


@pytest.mark.parametrize(
    "maker",
    [
        lambda f: f.write_bytes(b"PK\x03\x04dummy"),
        lambda f: f.write_bytes(b"not a zip"),
        lambda f: zipfile.ZipFile(f, "w").close(),
        lambda f: build(f, "", document="<w:document <broken"),
        lambda f: build(f, "", document=f"<w:document {NS}></w:document>"),
    ],
    ids=["truncated_zip", "not_zip", "no_document_xml", "invalid_xml", "no_body"],
)
def test_broken_docx_is_load_error(tmp_path: Path, maker) -> None:
    f = tmp_path / "broken.docx"
    maker(f)
    with pytest.raises(DocumentLoadError):
        load_text(f)


def test_invalid_styles_xml_is_load_error(tmp_path: Path) -> None:
    f = tmp_path / "s.docx"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("word/document.xml",
                   f"<w:document {NS}><w:body>{p('本文')}</w:body></w:document>")
        z.writestr("word/styles.xml", "<w:styles <broken")
    with pytest.raises(DocumentLoadError):
        load_text(f)


# ---------------------------------------------------------------- headings (X1)


def test_heading_styles_become_markdown_headings(tmp_path: Path) -> None:
    body = (
        h(1, "英語版見出し")
        + p("日本語版見出し", "2")          # styleId "2", name "heading 2"
        + p("和名見出し", "JP1")            # name "見出し 1"
        + p("全角数字見出し", "JPW1")       # name "見出し １" (Unicode \d, parity)
        + p("七段目", "Heading7")
        + p("本文である。")
    )
    lt = _load(tmp_path, body)
    assert _lines(lt) == [
        "# 英語版見出し",
        "## 日本語版見出し",
        "# 和名見出し",
        "# 全角数字見出し",
        "###### 七段目",
        "本文である。",
    ]
    assert lt.meta["heading_count"] == 5


def test_non_heading_styles_are_not_headings(tmp_path: Path) -> None:
    body = h(1, "見出し") + p("表題スタイル", "Title") + p("文字スタイル", "Heading1Char")
    lt = _load(tmp_path, body)
    assert _lines(lt) == ["# 見出し", "表題スタイル", "文字スタイル"]


def test_heading_without_styles_xml_uses_style_id(tmp_path: Path) -> None:
    lt = _load(tmp_path, h(1, "見出し") + p("本文である。"), styles=None)
    assert _lines(lt) == ["# 見出し", "本文である。"]


# ---------------------------------------------------------------- body paragraphs (X2)


def test_one_paragraph_is_one_line_and_tabs_breaks_are_spaces(tmp_path: Path) -> None:
    inner = r("値は1.5") + "<w:r><w:tab/></w:r>" + r("2.0") + "<w:r><w:br/></w:r>" + r("である。")
    lt = _load(tmp_path, h(1, "結果") + p(inner=inner) + p() + p("次の段落である。"))
    assert _lines(lt) == ["# 結果", "値は1.5 2.0 である。", "次の段落である。"]


def test_markdown_like_paragraph_is_escaped(tmp_path: Path) -> None:
    body = h(1, "章") + p("#### 四段目の見出し") + p("- 手入力の記号") + p("| 縦棒 |") + p("---")
    lt = _load(tmp_path, body)
    assert _lines(lt)[1:] == ["\\#### 四段目の見出し", "\\- 手入力の記号", "\\| 縦棒 |", "\\---"]
    assert lt.meta["escaped_paragraphs"] == 4


# ---------------------------------------------------------------- lists (X3)


def test_numbering_reuses_resolved_parents_and_stops_at_cycles() -> None:
    from agent_core.documents import _StyleTable

    calls = []

    class Parents(dict):
        def get(self, key):
            calls.append(key)
            return super().get(key)

    styles = _StyleTable(None)
    styles.num = {"list": True, "disabled": False}
    styles.based_on = Parents(
        a="b", b="list", c="b", disabled="list", d="disabled", x="y", y="x"
    )
    for _ in range(10):
        assert styles.numbered("a") and styles.numbered("c")
        assert not styles.numbered("d")
        assert not styles.numbered("x") and not styles.numbered("y")
    assert len(calls) <= 6


def test_numbered_paragraphs_become_bullets(tmp_path: Path) -> None:
    body = (
        h(1, "章")
        + p("直接番号", num_id="3")
        + p("番号解除", num_id="0")
        + p("スタイル箇条", "ListBullet")
        + p("継承箇条", "MyList")
        + p("番号なしスタイル", "NoNum")
    )
    lt = _load(tmp_path, body)
    assert _lines(lt)[1:] == ["- 直接番号", "番号解除", "- スタイル箇条", "- 継承箇条", "番号なしスタイル"]
    assert lt.meta["list_paragraphs"] == 3


# ---------------------------------------------------------------- tables (X4)


def test_table_is_one_cell_per_line_with_locations(tmp_path: Path) -> None:
    t1 = table([
        ["項目", "内容"],
        [cell(p("費目"), p("その2")), ""],
        ["縦|棒", cell(p("外側"), table([["入れ子"]]))],
    ])
    t2 = table([["二つ目"]])
    lt = _load(tmp_path, h(1, "章") + t1 + p("間の段落である。") + t2)
    lines = _lines(lt)
    assert lines == [
        "# 章",
        "| 項目 |",
        "| 内容 |",
        "| 費目 その2 |",
        "| 縦｜棒 |",
        "| 外側 入れ子 |",
        "間の段落である。",
        "| 二つ目 |",
    ]
    assert lt.locate(2) == "表 1 行 1 列 1"
    assert lt.locate(3) == "表 1 行 1 列 2"
    assert lt.locate(4) == "表 1 行 2 列 1"
    assert lt.locate(6) == "表 1 行 3 列 2"
    assert lt.locate(8) == "表 2 行 1 列 1"
    assert lt.meta["table_count"] == 2


# ---------------------------------------------------------------- captions (X5)


def test_captions(tmp_path: Path) -> None:
    body = h(1, "章") + p("表1 架空の一覧") + p("図2 架空の図", "Caption") + p("架空の写真", "Caption")
    lt = _load(tmp_path, body)
    assert _lines(lt)[1:] == ["表1 架空の一覧", "図2 架空の図", "架空の写真"]
    assert lt.meta["caption_style_paragraphs"] == 2
    assert lt.meta["caption_style_as_prose"] == 1


# ---------------------------------------------------------------- math (X6)


def test_omml_is_replaced_with_placeholder(tmp_path: Path) -> None:
    inline = r("式は") + omath("E=mc2") + r("である。")
    display = "<m:oMathPara>" + omath("a+b") + "</m:oMathPara>"
    lt = _load(tmp_path, h(1, "章") + p(inner=inline) + p(inner=display))
    assert _lines(lt)[1:] == ["式は〔数式〕である。", "〔数式〕"]
    assert "E=mc2" not in lt.text and "a+b" not in lt.text
    assert lt.meta["math_count"] == 2


# ---------------------------------------------------------------- TOC (X7, X8)


def test_toc_is_excluded_but_pageref_body_is_kept(tmp_path: Path) -> None:
    body = (
        p("目次")
        + p(inner=field('TOC \\o "1-3"', "第1章 架空", end=False))
        + p(inner=r("第2章 架空"))
        + p(inner=r("第3章 架空") + FIELD_END)
        + p("目次スタイルの項目", "TOC1")
        + p(inner='<w:fldSimple w:instr=" TOC \\o "><w:r><w:t>単純フィールド目次</w:t></w:r></w:fldSimple>')
        + h(1, "はじめに")
        + p(inner=r("詳細は") + field("PAGEREF _Ref1 \\h", "3") + r("頁に示す。"))
    )
    lt = _load(tmp_path, body)
    assert _lines(lt) == ["# はじめに", "詳細は3頁に示す。"]
    assert lt.meta["toc_paragraphs_skipped"] == 6
    assert lt.meta["cover_skipped_paragraphs"] == 0


def test_sdt_toc_is_excluded_and_other_sdt_is_read(tmp_path: Path) -> None:
    toc = ('<w:sdt><w:sdtPr><w:docPartObj><w:docPartGallery w:val="Table of Contents"/>'
           "</w:docPartObj></w:sdtPr><w:sdtContent>" + p("目次の項目") + "</w:sdtContent></w:sdt>")
    other = "<w:sdt><w:sdtContent>" + p("入力欄の本文である。") + "</w:sdtContent></w:sdt>"
    inline = p(inner="<w:sdt><w:sdtContent>" + r("行内の入力") + "</w:sdtContent></w:sdt>")
    lt = _load(tmp_path, toc + h(1, "章") + other + inline)
    assert _lines(lt) == ["# 章", "入力欄の本文である。", "行内の入力"]


# ---------------------------------------------------------------- other parts (X9)


def test_header_footer_footnotes_comments_are_not_read(tmp_path: Path) -> None:
    inner = (r("脚注参照あり") + '<w:r><w:footnoteReference w:id="1"/></w:r>'
             + '<w:commentRangeStart w:id="0"/>' + r("コメント範囲") + '<w:commentRangeEnd w:id="0"/>'
             + '<w:r><w:commentReference w:id="0"/></w:r>' + r("。"))
    parts = {
        "word/header1.xml": part("hdr", p("ヘッダー文字")),
        "word/footer1.xml": part("ftr", p("フッター文字")),
        "word/footnotes.xml": part("footnotes", f'<w:footnote w:id="1">{p("脚注本文")}</w:footnote>'),
        "word/comments.xml": part("comments", f'<w:comment w:id="0">{p("コメント本文")}</w:comment>'),
    }
    lt = _load(tmp_path, h(1, "章") + p(inner=inner), parts=parts)
    assert _lines(lt) == ["# 章", "脚注参照ありコメント範囲。"]


# ---------------------------------------------------------------- tracked changes (X10)


def test_tracked_changes_show_accepted_view(tmp_path: Path) -> None:
    inner = (
        r("前")
        + '<w:del w:id="1" w:author="x"><w:r><w:delText>削除語</w:delText></w:r></w:del>'
        + '<w:ins w:id="2" w:author="x"><w:r><w:t>挿入語</w:t></w:r></w:ins>'
        + '<w:moveFrom w:id="3" w:author="x"><w:r><w:t>移動元</w:t></w:r></w:moveFrom>'
        + '<w:moveTo w:id="4" w:author="x"><w:r><w:t>移動先</w:t></w:r></w:moveTo>'
        + r("後")
    )
    lt = _load(tmp_path, h(1, "章") + p(inner=inner))
    assert _lines(lt)[1] == "前挿入語移動先後"
    assert lt.meta["tracked_deletions_skipped"] == 2


# ---------------------------------------------------------------- text boxes (X11)


def test_textbox_is_excluded_and_not_duplicated(tmp_path: Path) -> None:
    lt = _load(tmp_path, h(1, "章") + p(inner=r("図形前") + textbox("箱の中") + r("図形後")))
    assert _lines(lt)[1] == "図形前図形後"
    assert lt.meta["textbox_paragraphs_skipped"] == 1


# ---------------------------------------------------------------- cover and fallback (X12)


def _paras(prefix: str, n: int) -> str:
    return "".join(p(f"{prefix}{i}である。") for i in range(n))


def test_cover_before_first_heading_is_skipped(tmp_path: Path) -> None:
    lt = _load(tmp_path, p("架空の表題", "Title") + p("架空太郎") + h(1, "はじめに") + p("本文である。"))
    assert _lines(lt) == ["# はじめに", "本文である。"]
    m = lt.meta
    assert m["input_type"] == "docx"
    assert m["heading_count"] == 1
    assert m["cover_skipped"] is True
    assert m["cover_skipped_paragraphs"] == 2
    assert m["fallback_full_scan"] is False
    assert m["fallback_reason"] is None
    assert m["body_paragraph_count"] == 1


def test_no_heading_styles_falls_back_to_full_text(tmp_path: Path) -> None:
    lt = _load(tmp_path, p("本文一") + p("本文二"))
    assert _lines(lt) == ["本文一", "本文二"]
    assert lt.meta["fallback_reason"] == "no_heading_styles"
    assert lt.meta["fallback_full_scan"] is True
    assert lt.meta["cover_skipped_paragraphs"] == 0
    assert lt.meta["cover_skipped"] is False


def test_cover_too_large_falls_back(tmp_path: Path) -> None:
    lt = _load(tmp_path, _paras("表紙", 25) + h(1, "見出し") + _paras("本文", 3))
    assert lt.meta["fallback_reason"] == "cover_too_large"
    assert lt.meta["cover_skipped_paragraphs"] == 0
    assert _lines(lt)[0] == "表紙0である。"


def test_cover_boundary_is_kept_when_body_is_larger(tmp_path: Path) -> None:
    lt = _load(tmp_path, _paras("表紙", 21) + h(1, "見出し") + _paras("本文", 30))
    assert lt.meta["fallback_reason"] is None
    assert lt.meta["cover_skipped_paragraphs"] == 21


@pytest.mark.parametrize(
    "body",
    [
        p("本文") + h(1, "最後だけ見出し"),
        _paras("表紙", 3) + h(1, "参考文献") + p("[1] 架空文献"),
    ],
    ids=["heading_last", "bibliography_only"],
)
def test_empty_body_falls_back(tmp_path: Path, body: str) -> None:
    lt = _load(tmp_path, body)
    assert lt.meta["fallback_reason"] == "cover_too_large"
    assert lt.meta["cover_skipped_paragraphs"] == 0


def test_table_paragraphs_count_like_lab_report(tmp_path: Path) -> None:
    # 21 cover paragraphs in one table cell + 2 body paragraphs: 21 > max(20, 2) -> fallback
    cover = table([[cell(*[p(f"表紙{i}") for i in range(21)])]])
    lt = _load(tmp_path, cover + h(1, "見出し") + _paras("本文", 2))
    assert lt.meta["fallback_reason"] == "cover_too_large"


# ---------------------------------------------------------------- locate


def test_paragraph_numbers_match_lab_report_counting(tmp_path: Path) -> None:
    # lab report numbers every body w:p (also empty ones) and every table w:p
    body = (
        p("表紙")                      # 1 (skipped)
        + h(1, "章")                    # 2
        + p()                           # 3 (empty)
        + table([["a", "b"]])           # 4, 5
        + p("本文である。")             # 6
    )
    lt = _load(tmp_path, body)
    assert lt.locate(_line_of(lt, "# 章")) == "段落 2"
    assert lt.locate(_line_of(lt, "本文である。")) == "段落 6"
    assert lt.locate(_line_of(lt, "| a |")) == "表 1 行 1 列 1"
    assert lt.locate(999) is None
    assert lt.meta["paragraph_count"] == 6


def test_bibliography_heading_is_kept_for_exclude_sections(tmp_path: Path) -> None:
    lt = _load(tmp_path, h(1, "章") + p("本文である。") + h(1, "参考文献") + p("[1] 架空文献"))
    assert _lines(lt) == ["# 章", "本文である。", "# 参考文献", "[1] 架空文献"]
    assert lt.meta["heading_count"] == 2


def test_complex_field_keeps_only_toc_prefix(tmp_path: Path, monkeypatch) -> None:
    from agent_core.documents import _Converter

    widths = []
    original = _Converter._in_toc_field

    def observe(self):
        widths.extend(len("".join(f)) for f in self.fields)
        return original(self)

    monkeypatch.setattr(_Converter, "_in_toc_field", observe)

    def fragments(*chunks):
        begin = '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        return begin + "".join(f"<w:r><w:instrText>{s}</w:instrText></w:r>" for s in chunks)

    body = (
        p(inner=fragments("  ", " t", "O", "c", *[" option"] * 64) + field("PAGE", "hidden"))
        + p(inner=r("hidden too") + FIELD_END)
        + p(inner=fragments("T", " ", "OC") + r("visible") + FIELD_END)
        + p(inner=fragments(" ADDIN", *[" data"] * 64) + r("result") + FIELD_END)
    )
    loaded = _load(tmp_path, body)
    assert _lines(loaded) == ["visible", "result"]
    assert loaded.meta["toc_paragraphs_skipped"] == 2
    assert max(widths) <= 3
