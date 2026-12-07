"""Build small fictional DOCX files with `zipfile` inside tests (no binary fixtures, AGENTS.md).

Only the parts a reader needs are written: ``[Content_Types].xml``, ``word/document.xml`` and,
optionally, ``word/styles.xml`` and any extra parts (footer, footnotes, comments).
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
    'xmlns:v="urn:schemas-microsoft-com:vml"'
)
CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/'
    'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
)


def style(sid: str, name: str, *, based_on: str | None = None, num_id: str | None = None,
          kind: str = "paragraph") -> str:
    extra = f'<w:basedOn w:val="{based_on}"/>' if based_on else ""
    if num_id is not None:
        extra += f'<w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="{num_id}"/></w:numPr></w:pPr>'
    return f'<w:style w:type="{kind}" w:styleId="{sid}"><w:name w:val="{escape(name)}"/>{extra}</w:style>'


# styleIds as English Word ("Heading1") and Japanese Word ("1", name "heading 1") write them.
DEFAULT_STYLES = "".join(
    [
        style("Normal", "Normal"),
        style("Heading1", "heading 1"),
        style("Heading2", "heading 2"),
        style("Heading3", "heading 3"),
        style("1", "heading 1"),
        style("2", "heading 2"),
        style("JP1", "見出し 1"),
        style("JP2", "見出し 2"),
        style("JPW1", "見出し １"),
        style("Heading7", "heading 7"),
        style("Heading1Char", "heading 1 Char", kind="character"),
        style("Title", "Title"),
        style("Caption", "caption"),
        style("TOC1", "toc 1"),
        style("TOCHeading", "TOC Heading"),
        style("ListBullet", "List Bullet", based_on="Normal", num_id="1"),
        style("MyList", "My List", based_on="ListBullet"),
        style("NoNum", "No Num", num_id="0"),
    ]
)


def r(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def p(text: str = "", style_id: str | None = None, *, inner: str | None = None,
      num_id: str | None = None) -> str:
    ppr = ""
    if style_id or num_id is not None:
        ppr = "<w:pPr>"
        if style_id:
            ppr += f'<w:pStyle w:val="{style_id}"/>'
        if num_id is not None:
            ppr += f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="{num_id}"/></w:numPr>'
        ppr += "</w:pPr>"
    body = inner if inner is not None else (r(text) if text else "")
    return f"<w:p>{ppr}{body}</w:p>"


def h(level: int, text: str) -> str:
    return p(text, f"Heading{level}")


def cell(*paras: str) -> str:
    return "<w:tc>" + "".join(paras or (p(),)) + "</w:tc>"


def table(rows: list[list[str]]) -> str:
    """rows of cells; a cell given as str is one paragraph of that text ("" = empty)."""
    out = "<w:tbl>"
    for row in rows:
        out += "<w:tr>"
        for c in row:
            out += c if c.startswith("<w:tc>") else cell(p(c))
        out += "</w:tr>"
    return out + "</w:tbl>"


def field(instr: str, result: str = "", *, end: bool = True) -> str:
    s = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
         f'<w:r><w:instrText xml:space="preserve"> {escape(instr)} </w:instrText></w:r>'
         '<w:r><w:fldChar w:fldCharType="separate"/></w:r>')
    s += r(result) if result else ""
    if end:
        s += '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
    return s


FIELD_END = '<w:r><w:fldChar w:fldCharType="end"/></w:r>'


def omath(text: str = "x") -> str:
    return f"<m:oMath><m:r><m:t>{escape(text)}</m:t></m:r></m:oMath>"


def textbox(text: str) -> str:
    box = f"<w:txbxContent>{p(text)}</w:txbxContent>"
    return ('<w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wps:txbx>'
            f"{box}</wps:txbx></w:drawing></mc:Choice><mc:Fallback><w:pict><v:textbox>"
            f"{box}</v:textbox></w:pict></mc:Fallback></mc:AlternateContent></w:r>")


def build(path: Path, body: str, *, styles: str | None = DEFAULT_STYLES,
          parts: dict[str, str] | None = None, document: str | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        if styles is not None:
            z.writestr("word/styles.xml", f"<w:styles {NS}>{styles}</w:styles>")
        z.writestr(
            "word/document.xml",
            document if document is not None
            else f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>",
        )
        for name, xml in (parts or {}).items():
            z.writestr(name, xml)
    return path


def part(root: str, inner: str) -> str:
    return f"<w:{root} {NS}>{inner}</w:{root}>"
