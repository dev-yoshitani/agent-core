"""Read documents into checkable text (WP-X, design §4.2).

``load_text(path)`` returns a :class:`LoadedText`:

- ``.md`` / ``.markdown`` / ``.txt`` / ``.text``: the UTF-8 text as is (BOM removed).
- ``.docx``: a Markdown-like text so that the existing checks reuse their Markdown handling
  (no DOCX-specific code inside the checks). Formatting (fonts, margins, numbering) is not read.
- anything else, or a file that cannot be read: :class:`DocumentLoadError`.

DOCX conversion (standard library only: ``zipfile`` + ``xml.etree``). Only
``word/document.xml`` and ``word/styles.xml`` are read; headers, footers, footnotes,
endnotes and comments live in other parts and are never included.

=================================  ==========================================================
Word element                        Converted text
=================================  ==========================================================
heading style (heading N / 見出し N)  ``#`` x min(N, 6) + text
body paragraph                      one line; tab / line break -> one space
numbered / bulleted paragraph       ``- `` + text (paragraph or style ``w:numPr``, numId != 0)
table                               one line per cell ``| cell |``; cell paragraphs joined by a
                                    space; ``|`` -> ``｜``; empty cells omitted; nested tables
                                    are part of the outer cell
caption                             unchanged line (``図1`` / ``表1`` lines become captions in
                                    the Markdown segmenter; other Caption-style paragraphs stay
                                    prose and are counted in ``meta``)
math (OMML)                         ``〔数式〕``
TOC (field, toc style, 目次, sdt)    not included
tracked deletions / moves away      not included (accepted view)
text boxes                          not included (``mc:Fallback`` copies are never read)
cover (before the first heading)    skipped with the lab-report v1.16.1 rule and fallback
=================================  ==========================================================

``locate(line)`` maps a line of ``text`` (1-based) to 「段落 N」 or 「表 T 行 R 列 C」. Paragraph
numbers follow the lab-report ``style_audit.py`` counting (every body ``w:p`` including empty
ones, and every ``w:p`` inside tables) so that locations can be compared with it.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from xml.etree import ElementTree as ET

__all__ = [
    "CAPTION_RE",
    "COVER_MAX_PARAGRAPHS",
    "DOCX_SUFFIXES",
    "DocumentLoadError",
    "LoadedText",
    "MATH_PLACEHOLDER",
    "SUPPORTED_SUFFIXES",
    "TEXT_SUFFIXES",
    "load_text",
]

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
W = f"{{{W_NS}}}"
M = f"{{{M_NS}}}"
MC = f"{{{MC_NS}}}"

TEXT_SUFFIXES: frozenset[str] = frozenset({".md", ".markdown", ".txt", ".text"})
DOCX_SUFFIXES: frozenset[str] = frozenset({".docx"})
SUPPORTED_SUFFIXES: frozenset[str] = TEXT_SUFFIXES | DOCX_SUFFIXES

# Same value and rule as the lab-report style_audit.py v1.16.1 / v2.0.0.
COVER_MAX_PARAGRAPHS = 20
MATH_PLACEHOLDER = "〔数式〕"
BIB_KEYWORDS = ("参考文献", "引用文献")
# Same as text_style._CAPTION_RE (kept here to avoid an import cycle).
CAPTION_RE = re.compile(r"^(?:図|表|Fig\.?|Table)\s*\d+", re.IGNORECASE)

# Same expression as the lab-report script. No re.ASCII on purpose: \d also matches
# full-width digits (「見出し １」), as in the existing script.
_HEADING_STYLE_RE = re.compile(r"^(?:heading\s*|見出し\s*)(\d+)$")
# Lines the Markdown segmenter would read as structure; such prose gets a leading "\".
_MD_BLOCK_RE = re.compile(r"^(?:#{1,6}\s|[-*+]\s|>|```|~~~|---+$|\|.*\|$)")
_TOC_TEXTS = frozenset({"目次", "目 次"})


class DocumentLoadError(ValueError):
    """The file cannot be read as a supported document (the check becomes ERROR)."""


@dataclass(frozen=True)
class LoadedText:
    text: str
    locate: Callable[[int], str | None]
    meta: dict[str, Any] = field(default_factory=dict)


def _no_location(_line: int) -> str | None:
    return None


def load_text(path: Path) -> LoadedText:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in TEXT_SUFFIXES:
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as exc:
            raise DocumentLoadError(f"UTF-8 として読めません: {path}: {exc}") from exc
        except OSError as exc:
            raise DocumentLoadError(f"ファイルを読めません: {path}: {exc}") from exc
        kind = "markdown" if suffix in (".md", ".markdown") else "text"
        return LoadedText(text, _no_location, {"input_type": kind})
    if suffix in DOCX_SUFFIXES:
        return _load_docx(path)
    raise DocumentLoadError(
        f"未対応の形式です（対応: {', '.join(sorted(SUPPORTED_SUFFIXES))}）: {path}"
    )


# ---------------------------------------------------------------------------- DOCX parts


def _load_docx(path: Path) -> LoadedText:
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if "word/document.xml" not in names:
                raise DocumentLoadError(f"DOCX に word/document.xml がありません: {path}")
            doc = ET.fromstring(z.read("word/document.xml"))
            styles = ET.fromstring(z.read("word/styles.xml")) if "word/styles.xml" in names else None
    except DocumentLoadError:
        raise
    except (OSError, zipfile.BadZipFile, ET.ParseError, KeyError, RuntimeError,
            NotImplementedError, EOFError) as exc:
        raise DocumentLoadError(f"DOCX として読めません: {path}: {exc}") from exc
    body = doc.find(W + "body")
    if body is None:
        raise DocumentLoadError(f"DOCX に w:body がありません: {path}")
    return _Converter(_StyleTable(styles)).convert(body)


class _StyleTable:
    """styleId -> name / basedOn / numbering, from word/styles.xml."""

    def __init__(self, root: ET.Element | None) -> None:
        self.names: dict[str, str] = {}
        self.based_on: dict[str, str] = {}
        self.num: dict[str, bool] = {}
        if root is None:
            return
        for st in root.findall(W + "style"):
            sid = st.get(W + "styleId")
            if not sid:
                continue
            nm = st.find(W + "name")
            if nm is not None:
                self.names[sid] = (nm.get(W + "val") or "").strip().lower()
            b = st.find(W + "basedOn")
            if b is not None and b.get(W + "val"):
                self.based_on[sid] = b.get(W + "val") or ""
            num_id = st.find(f"{W}pPr/{W}numPr/{W}numId")
            if num_id is not None:
                self.num[sid] = (num_id.get(W + "val") or "0") != "0"

    def classify(self, sid: str | None) -> tuple[str, int]:
        """('heading' | 'toc' | 'normal', level) with the lab-report rule (X1)."""
        if not sid:
            return "normal", 0
        sname = self.names.get(sid, "").lower()
        sid_low = sid.lower()
        if "toc" in sname or "目次" in sname or sid_low.startswith("toc"):
            return "toc", 0
        for candidate in (sname, sid_low):
            if "(文字)" in candidate or "char" in candidate:
                continue
            m = _HEADING_STYLE_RE.match(candidate)
            if m:
                return "heading", int(m.group(1))
        return "normal", 0

    def is_caption(self, sid: str | None) -> bool:
        return bool(sid) and self.names.get(sid or "", "") == "caption"

    def numbered(self, sid: str | None) -> bool:
        if not sid or sid in self.num or sid not in self.based_on:
            return self.num.get(sid, False) if sid else False
        seen: set[str] = set()
        while sid and sid not in seen and sid not in self.num:
            seen.add(sid)
            sid = self.based_on.get(sid)
        # All visited styles inherit the same value. Missing parents and
        # cycles without an explicit setting resolve to unnumbered.
        value = self.num.get(sid, False) if sid else False
        for child in seen:
            self.num[child] = value
        return value


# ---------------------------------------------------------------------------- conversion


@dataclass
class _Item:
    kind: str       # heading | prose | list | table_cell | toc
    text: str
    location: str
    level: int = 0
    weight: int = 1  # paragraphs this item stands for in the lab-report counting


@dataclass
class _ParaText:
    text: str
    toc: bool


class _Converter:
    def __init__(self, styles: _StyleTable) -> None:
        self.styles = styles
        self.items: list[_Item] = []
        self.para_no = 0
        self.table_no = 0
        self.fields: list[str] = []  # uppercased instruction prefix per open complex field
        self.counts = {
            "math_count": 0,
            "toc_paragraphs_skipped": 0,
            "textbox_paragraphs_skipped": 0,
            "tracked_deletions_skipped": 0,
            "caption_style_paragraphs": 0,
            "caption_style_as_prose": 0,
            "escaped_paragraphs": 0,
            "list_paragraphs": 0,
        }

    # ------------------------------------------------------------------ runs

    def _in_toc_field(self) -> bool:
        return "TOC" in self.fields

    def _para_text(self, p: ET.Element) -> _ParaText:
        parts: list[str] = []
        toc = self._in_toc_field()

        def walk(node: ET.Element) -> None:
            nonlocal toc
            tag = node.tag
            if tag in (M + "oMathPara", M + "oMath"):
                self.counts["math_count"] += 1
                parts.append(MATH_PLACEHOLDER)
                return
            if tag in (W + "del", W + "moveFrom"):
                self.counts["tracked_deletions_skipped"] += 1
                return
            if tag == MC + "Fallback":
                return
            if tag == W + "txbxContent":
                self.counts["textbox_paragraphs_skipped"] += sum(
                    1 for q in node.iter(W + "p") if "".join(t.text or "" for t in q.iter(W + "t")).strip()
                )
                return
            if tag == W + "fldChar":
                ftype = node.get(W + "fldCharType")
                if ftype == "begin":
                    self.fields.append("")
                elif ftype == "end" and self.fields:
                    self.fields.pop()
                if self._in_toc_field():
                    toc = True
                return
            if tag == W + "instrText":
                if self.fields and len(self.fields[-1]) < 3:
                    # Only the first three characters after leading whitespace matter.
                    # Spaces between instruction fragments must still count.
                    prefix = self.fields[-1]
                    chunk = node.text or ""
                    if not prefix:
                        chunk = chunk.lstrip()
                    self.fields[-1] = (prefix + chunk[:3].upper())[:3]
                if self._in_toc_field():
                    toc = True
                return
            if tag == W + "fldSimple":
                if (node.get(W + "instr") or "").strip().upper().startswith("TOC"):
                    toc = True
            elif tag == W + "t":
                parts.append(node.text or "")
                return
            elif tag in (W + "tab", W + "br", W + "cr"):
                parts.append(" ")
                return
            elif tag == W + "noBreakHyphen":
                parts.append("-")
                return
            for child in node:
                walk(child)

        walk(p)
        text = re.sub(r"[ \t ]+", " ", "".join(parts)).strip()
        return _ParaText(text, toc)

    # ------------------------------------------------------------------ blocks

    def _paragraph(self, p: ET.Element, *, toc_block: bool = False) -> None:
        self.para_no += 1
        pt = self._para_text(p)
        if not pt.text:
            return
        ppr = p.find(W + "pPr")
        sid = None
        num_direct: bool | None = None
        if ppr is not None:
            ps = ppr.find(W + "pStyle")
            if ps is not None:
                sid = ps.get(W + "val")
            nid = ppr.find(f"{W}numPr/{W}numId")
            if nid is not None:
                num_direct = (nid.get(W + "val") or "0") != "0"
        skind, level = self.styles.classify(sid)
        loc = f"段落 {self.para_no}"
        if toc_block or pt.toc or skind == "toc" or pt.text in _TOC_TEXTS:
            self.items.append(_Item("toc", pt.text, loc))
            return
        if skind == "heading":
            self.items.append(_Item("heading", pt.text, loc, level=level))
            return
        if self.styles.is_caption(sid):
            self.counts["caption_style_paragraphs"] += 1
            if not CAPTION_RE.match(pt.text):
                self.counts["caption_style_as_prose"] += 1
        numbered = num_direct if num_direct is not None else self.styles.numbered(sid)
        self.items.append(_Item("list" if numbered else "prose", pt.text, loc))

    def _cell_text(self, tc: ET.Element) -> tuple[str, int]:
        """Text of one cell (nested tables included) and its non-empty paragraph count."""
        texts: list[str] = []
        weight = 0
        # Index excluded paragraphs once per cell, including boxes in nested tables.
        boxed = {p for box in tc.iter(W + "txbxContent") for p in box.iter(W + "p")}
        for q in tc.iter(W + "p"):
            if q in boxed:
                continue
            self.para_no += 1
            t = self._para_text(q).text
            if t:
                texts.append(t)
                weight += 1
        return " ".join(texts).replace("|", "｜"), weight

    def _table(self, tbl: ET.Element) -> None:
        self.table_no += 1
        t_no = self.table_no
        for r_idx, tr in enumerate(tbl.findall(W + "tr"), 1):
            for c_idx, tc in enumerate(tr.findall(W + "tc"), 1):
                text, weight = self._cell_text(tc)
                if text:
                    self.items.append(
                        _Item("table_cell", text, f"表 {t_no} 行 {r_idx} 列 {c_idx}", weight=weight)
                    )

    def _block(self, container: ET.Element, *, toc_block: bool = False) -> None:
        for child in container:
            if child.tag == W + "p":
                self._paragraph(child, toc_block=toc_block)
            elif child.tag == W + "tbl":
                self._table(child)
            elif child.tag == W + "sdt":
                gallery = child.find(f"{W}sdtPr/{W}docPartObj/{W}docPartGallery")
                is_toc = gallery is not None and (gallery.get(W + "val") or "").lower() == "table of contents"
                content = child.find(W + "sdtContent")
                if content is not None:
                    self._block(content, toc_block=toc_block or is_toc)

    # ------------------------------------------------------------------ cover and output

    @staticmethod
    def _cover_split(items: list[_Item], skip_cover: bool) -> tuple[list[_Item], int, int]:
        """(kept items, skipped cover paragraphs, body paragraphs) as in lab-report v1.16.1."""
        started = not skip_cover
        skipped = 0
        body = 0
        in_bib = False
        kept: list[_Item] = []
        for it in items:
            if it.kind == "toc":
                continue
            if not started:
                if it.kind == "heading":
                    started = True
                else:
                    skipped += it.weight
                    continue
            if it.kind == "heading" and any(k in it.text for k in BIB_KEYWORDS):
                in_bib = True
            elif not in_bib and it.kind != "heading":
                body += it.weight
            kept.append(it)
        return kept, skipped, body

    def convert(self, body: ET.Element) -> LoadedText:
        self._block(body)
        items = self.items
        heading_count = sum(1 for it in items if it.kind == "heading")
        self.counts["toc_paragraphs_skipped"] = sum(1 for it in items if it.kind == "toc")

        fallback_reason: str | None = "no_heading_styles" if heading_count == 0 else None
        kept, skipped, body_count = self._cover_split(items, skip_cover=fallback_reason is None)
        if fallback_reason is None and (
            body_count == 0 or skipped > max(COVER_MAX_PARAGRAPHS, body_count)
        ):
            fallback_reason = "cover_too_large"
            kept, skipped, body_count = self._cover_split(items, skip_cover=False)

        lines: list[str] = []
        locations: list[str] = []
        for it in kept:
            if it.kind == "heading":
                line = "#" * max(1, min(it.level, 6)) + " " + it.text
            elif it.kind == "list":
                self.counts["list_paragraphs"] += 1
                line = "- " + it.text
            elif it.kind == "table_cell":
                line = f"| {it.text} |"
            else:
                line = it.text
                if _MD_BLOCK_RE.match(line):
                    self.counts["escaped_paragraphs"] += 1
                    line = "\\" + line
            lines.append(line)
            locations.append(it.location)

        def locate(line_no: int) -> str | None:
            if 1 <= line_no <= len(locations):
                return locations[line_no - 1]
            return None

        meta: dict[str, Any] = {
            # same keys and values as the lab-report style_audit.py meta
            "input_type": "docx",
            "heading_count": heading_count,
            "cover_skipped": skipped > 0,
            "cover_skipped_paragraphs": skipped,
            "fallback_full_scan": fallback_reason is not None,
            "fallback_reason": fallback_reason,
            "segment_count": sum(
                it.weight for it in kept
                if not (it.kind == "heading" and any(k in it.text for k in BIB_KEYWORDS))
            ),
            # Agent Core additions
            "paragraph_count": self.para_no,
            "body_paragraph_count": body_count,
            "line_count": len(lines),
            "table_count": self.table_no,
            **self.counts,
        }
        return LoadedText("\n".join(lines), locate, meta)
