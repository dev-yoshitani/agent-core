"""`text.fact_preservation`: compare a draft before and after editing (WP-C, design §4.5).

Looks for facts that are present in ``before`` but missing or altered in ``after``:

- numbers (with or without units)           -> ``number.*``
- citation / figure / table / equation refs -> ``refs.*``
- parenthetical sources like (Smith, 2023)   -> ``source.*``
- proper nouns (organisations, Latin names)  -> ``noun.*``
- quotations in 「」 / 『』                     -> ``quote.*``
- optional, from the scholarship script: hedge -> assertion escalation (``escalation.*``)
  and a dropped generative-AI note (``ai_note.dropped``)

Inputs are read with ``agent_core.documents.load_text`` (.md / .txt / .docx; before and after
may differ in format). For a .docx, findings carry ``location`` (「段落 N」「表 T 行 R 列 C」)
and ``line`` is the line of the converted text.

This is a mechanical aid, not a guarantee. When nothing is found the correct wording is
"機械検査で欠落・変更は検出されなかった"; it never means the meaning or facts are intact.
Each finding message starts with ``[rule_id]``.

Options (from the profile ``[[check]]`` table):

- ``strict_refs`` (bool, default false): dropped references become ``error`` instead of
  ``warning`` (the lab-report script treats them as FAIL).
- ``escalation_checks`` (bool, default false): hedge -> assertion pairs from the scholarship
  script, reported as ``warning``.
- ``escalation_error_codes`` (list of str, default ``[]``): escalation codes (the suffix after
  ``escalation.``, one of ``ESCALATION_PAIRS``) reported as ``error`` instead of ``warning``,
  to keep the scholarship script's FAIL strength. Only used with ``escalation_checks``.
- ``ai_note_check`` (bool, default false): a dropped 「生成AI」 section is ``error``.
- ``exclude_sections`` (list of str): extra section keywords to skip (e.g. ``["生成AI"]``).
"""

from __future__ import annotations

import difflib
import re
import time
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable

from agent_core.checks.base import CheckContext, CheckResult, Finding, register_check
from agent_core.checks.text_style import Document, segment_markdown
from agent_core.documents import (
    SUPPORTED_SUFFIXES as _DOC_SUFFIXES,
    DocumentLoadError,
    LoadedText,
    load_text,
)

CHECK_ID = "text.fact_preservation"
SUPPORTED_SUFFIXES: frozenset[str] = _DOC_SUFFIXES

# Same section exclusions as the common text.style rules (bibliography and work notes).
DEFAULT_EXCLUDE_SECTIONS: tuple[str, ...] = (
    "参考文献", "引用文献", "確認事項", "チェックリスト", "作業メモ",
)

QUOTE_MIN_CHARS = 8          # shorter 「…」 without sentence punctuation = emphasis / term
SIMILAR_RATIO = 0.6          # pairing threshold for "changed" vs "dropped"
CITATION_RANGE_MAX = 50      # same safe range expansion as both existing scripts
EXCERPT_LEN = 60

NOT_DETECTED_MESSAGE = (
    "機械検査で欠落・変更は検出されなかった。機械検査は補助であり、意味や事実が"
    "変わっていないことの保証ではない。"
)


# ---------------------------------------------------------------------------- tokens


@dataclass(frozen=True)
class Token:
    kind: str     # number | ref | source | noun | quote
    key: str      # normalised comparison key
    display: str  # human readable form
    line: int
    extra: tuple[str, ...] = ()  # kind-specific parts


@dataclass
class Extracted:
    numbers: dict[str, Token]
    refs: dict[str, dict[str, Token]]
    sources: dict[str, Token]
    nouns: dict[str, Token]
    quotes: dict[str, Token]
    body_text: str
    doc: Document


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


# --- references (same patterns as the lab-report script; citation lists fully expanded)

_FIG_RE = re.compile(r"(?:図\s*(\d+(?:[.-]\d+)?)|Fig\.?\s*(\d+(?:[.-]\d+)?))", re.IGNORECASE)
_TABLE_RE = re.compile(r"(?:表\s*(\d+(?:[.-]\d+)?)|Table\s*(\d+(?:[.-]\d+)?))", re.IGNORECASE)
_EQ_RE = re.compile(
    r"(?:式\s*\(\s*(\d+(?:[.-]\d+)?)\s*\)|Eq\.?\s*\(?\s*(\d+(?:[.-]\d+)?)\s*\)?)",
    re.IGNORECASE,
)
_CITE_RE = re.compile(r"\[\s*(\d+(?:\s*[-〜~]\s*\d+|\s*[,、]\s*\d+)*)\s*\](?!\()")

REF_KINDS = (("figure", "図番号"), ("table", "表番号"), ("equation", "式番号"), ("citation", "引用番号"))

# --- parenthetical sources: (name ... year[...])
_PAREN_RE = re.compile(r"\(([^()]{2,80})\)")
_SOURCE_INNER_RE = re.compile(
    r"^(?P<name>[^()]*?[A-Za-z぀-ヿ一-鿿〇△][^()]*?)[\s,、]*"
    r"(?P<year>(?:19|20)\d{2}[a-z]?)(?P<rest>[^()]*)$"
)
_SOURCE_KEY_STRIP_RE = re.compile(r"[\s,、.。]")

# --- proper nouns
_ORG_SUFFIXES_MULTI = (
    "大学院", "大学", "研究所", "研究センター", "センター", "学会", "協会", "財団", "機構",
    "委員会", "株式会社", "高等学校", "高校", "病院", "研究科", "学部",
)
_NAME_CHARS = r"[一-鿿゠-ヿA-Za-z0-9〇△ー・]"
_JP_ORG_RE = re.compile(
    rf"{_NAME_CHARS}{{1,20}}?(?:{'|'.join(_ORG_SUFFIXES_MULTI)})"
    rf"|{_NAME_CHARS}{{2,20}}?(?:省|庁)"
)
_LATIN_RE = re.compile(
    r"(?<![A-Za-z0-9])[A-Z][A-Za-z0-9&+\-]*(?:[ .][A-Z0-9][A-Za-z0-9&+\-]*)*"
)
_LATIN_STOP = frozenset(
    {"Fig", "Fig.", "Figure", "Table", "Eq", "Eq.", "Equation", "TODO", "TBD",
     "The", "This", "In", "We", "It", "A", "An"}
)

# --- numbers
_UNITS = sorted(
    {
        # SI and engineering (ASCII; must not be followed by a letter)
        "mm", "cm", "m", "km", "μm", "nm", "kg", "g", "mg", "N", "kN", "MN", "Pa", "kPa",
        "MPa", "GPa", "J", "kJ", "MJ", "W", "kW", "MW", "V", "mV", "kV", "A", "mA", "Hz",
        "kHz", "MHz", "GHz", "s", "ms", "μs", "min", "h", "K", "°C", "°", "%", "‰", "L",
        "mL", "dB", "rpm", "mol", "mmol", "ppm", "N·m", "Nm", "m/s", "km/h", "m/s2", "m2",
        "m3", "cm2", "cm3", "mm2", "kWh", "Wh", "t",
        # Japanese counters / units
        "年度", "年", "か月", "ヶ月", "カ月", "ケ月", "月", "日間", "日", "時間", "時", "分間",
        "分", "秒", "週間", "週", "万円", "億円", "千円", "円", "万人", "人", "名", "件", "回",
        "個", "本", "枚", "台", "歳", "度", "倍", "割", "点", "字", "ページ", "頁", "位", "校",
        "社", "冊", "部", "班", "世帯", "時限", "単位",
    },
    key=len,
    reverse=True,
)
_ASCII_UNIT_RE = re.compile(r"^[A-Za-z]")
_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_.\-])(?P<sign>[-+−]?)(?P<int>\d{1,3}(?:,\d{3})+|\d+)(?P<frac>\.\d+)?"
    r"(?P<exp>[eE][-+]?\d+)?"
    r"(?:\s?(?P<unit>" + "|".join(re.escape(u) for u in _UNITS) + r"))?"
)
_HEADING_NUM_RE = re.compile(r"^\d+(?:\.\d+)*\.?\s+")
_LIST_NUM_RE = re.compile(r"^\d+[.)]\s+")

_QUOTE_RE = re.compile(r"「([^「」]+)」|『([^『』]+)』")
_SENTENCE_PUNCT_RE = re.compile(r"[。、!?]")


def _mask(text: str, spans: Iterable[tuple[int, int]]) -> str:
    chars = list(text)
    for s, e in spans:
        for i in range(s, e):
            chars[i] = " "
    return "".join(chars)


def _num_key(sign: str, integer: str, frac: str | None, exp: str | None) -> str:
    raw = (("-" if sign in ("-", "−") else "") + integer.replace(",", "") + (frac or "") + (exp or ""))
    try:
        d = Decimal(raw)
    except InvalidOperation:
        return raw
    out = format(d.normalize(), "f")
    return "0" if out in ("-0", "0") else out


def _add(store: dict[str, Token], tok: Token) -> None:
    store.setdefault(tok.key, tok)


def _expand_citations(inner: str) -> list[str]:
    nums: list[str] = []
    for part in re.split(r"[,、]", inner):
        part = part.strip()
        rm = re.match(r"^(\d+)\s*[-〜~]\s*(\d+)$", part)
        if rm:
            lo, hi = int(rm.group(1)), int(rm.group(2))
            if 0 < lo <= hi and hi - lo <= CITATION_RANGE_MAX:
                nums.extend(str(n) for n in range(lo, hi + 1))
            else:
                nums.extend([str(lo), str(hi)])
        elif part.isdigit():
            nums.append(str(int(part)))
    return nums


def extract(text: str, exclude_sections: Iterable[str]) -> Extracted:
    doc = segment_markdown(text, exclude_sections)
    numbers: dict[str, Token] = {}
    refs: dict[str, dict[str, Token]] = {k: {} for k, _ in REF_KINDS}
    sources: dict[str, Token] = {}
    nouns: dict[str, Token] = {}
    quotes: dict[str, Token] = {}
    body_lines: list[str] = []

    for seg in doc.segments:
        raw = seg.text
        body_lines.append(raw)
        t = _nfkc(raw)
        if seg.kind == "heading":
            t = _HEADING_NUM_RE.sub(lambda m: " " * len(m.group(0)), t)
        else:
            t = _LIST_NUM_RE.sub(lambda m: " " * len(m.group(0)), t)
        spans: list[tuple[int, int]] = []

        # quotations (kept in text; numbers inside quotes still count as numbers)
        for m in _QUOTE_RE.finditer(t):
            inner = m.group(1) or m.group(2)
            norm = re.sub(r"\s+", "", inner)
            if len(norm) >= QUOTE_MIN_CHARS or _SENTENCE_PUNCT_RE.search(norm):
                _add(quotes, Token("quote", norm, m.group(0), seg.line))

        # references
        for kind, rx in (("figure", _FIG_RE), ("table", _TABLE_RE), ("equation", _EQ_RE)):
            for m in rx.finditer(t):
                num = m.group(1) or m.group(2)
                if num:
                    _add(refs[kind], Token("ref", num, m.group(0), seg.line, (kind,)))
                    spans.append(m.span())
        for m in _CITE_RE.finditer(t):
            for num in _expand_citations(m.group(1)):
                _add(refs["citation"], Token("ref", num, num, seg.line, ("citation",)))
            spans.append(m.span())
        t = _mask(t, spans)

        # parenthetical sources
        spans = []
        for m in _PAREN_RE.finditer(t):
            sm = _SOURCE_INNER_RE.match(m.group(1).strip())
            if not sm:
                continue
            name = _SOURCE_KEY_STRIP_RE.sub("", sm.group("name"))
            rest = _SOURCE_KEY_STRIP_RE.sub("", sm.group("rest"))
            key = name + sm.group("year") + rest
            _add(sources, Token("source", key, m.group(0), seg.line, (name, sm.group("year"), rest)))
            spans.append(m.span())
        t = _mask(t, spans)

        # proper nouns
        spans = []
        for m in _JP_ORG_RE.finditer(t):
            _add(nouns, Token("noun", m.group(0), m.group(0), seg.line))
            spans.append(m.span())
        for m in _LATIN_RE.finditer(t):
            word = m.group(0).rstrip(".-")
            if len(word) < 2 or word in _LATIN_STOP or word in _UNITS:
                continue
            _add(nouns, Token("noun", re.sub(r"\s+", " ", word), word, seg.line))
            spans.append((m.start(), m.start() + len(word)))
        t = _mask(t, spans)

        # numbers
        for m in _NUMBER_RE.finditer(t):
            unit = m.group("unit") or ""
            if unit and _ASCII_UNIT_RE.match(unit):
                end = m.end("unit")
                if end < len(t) and re.match(r"[A-Za-z]", t[end]):
                    unit = ""  # e.g. "10 men" is not 10 m
            value = _num_key(m.group("sign"), m.group("int"), m.group("frac"), m.group("exp"))
            display = f"{value} {unit}".strip() if unit and _ASCII_UNIT_RE.match(unit) or unit in ("°C", "%") else f"{value}{unit}"
            _add(numbers, Token("number", f"{value}|{unit}", display, seg.line, (value, unit)))

    return Extracted(numbers, refs, sources, nouns, quotes, "\n".join(body_lines), doc)


# ---------------------------------------------------------------------------- escalation (scholarship script)

# (code, hedge pattern, strong pattern, explanation); reported as warning (context-dependent).
ESCALATION_PAIRS: tuple[tuple[str, str, str, str], ...] = (
    ("evidence_absence", r"確認でき(?:なかった|ていない)", r"残っていない",
     "「確認できなかった」が「残っていない」へ変わった可能性"),
    ("excerpt_absence", r"(?:確認した|読んだ)範囲.{0,10}見当たらなかった|抜粋.{0,10}見当たらなかった",
     r"(?:資料|マニュアル)には.{0,20}(?:書かれて|記載されて)いない",
     "「確認範囲に見当たらない」が「資料に書かれていない」へ変わった可能性"),
    ("causal_hedge", r"劣化(?:が疑われた|を疑った)|一因と考え(?:られた|た)", r"劣化が原因だった|劣化により",
     "「劣化が疑われた／劣化を疑った」が原因の断定へ強まった可能性"),
    ("measurement_temporal", r"設計値より大きかった|設計値と異なっていた", r"径が広がっていた",
     "「設計値より大きかった」が経時変化の断定へ変わった可能性"),
    ("conditional_change", r"変わり得る", r"対応が変わる",
     "「変わり得る」の留保が断定に変わった可能性"),
    ("policy_tense", r"実装しない方針が示された", r"廃止された",
     "計画段階の方針が過去の事実として書かれた可能性"),
    ("project_tense", r"立ち上げた", r"続けられている",
     "開始の記述が現在も続いているという記述へ変わった可能性"),
)
ESCALATION_CODES: tuple[str, ...] = tuple(p[0] for p in ESCALATION_PAIRS)
_ABSENCE_CODES = frozenset({"evidence_absence", "excerpt_absence"})
_SCOPED_RE = re.compile(r"共有|チャンネル|見返すだけ|参照できる|作業前に見る|手引き|手順書")
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?])\s*")


def _strong_count(body: str, pat: str, exclude_scoped: bool) -> int:
    if not exclude_scoped:
        return len(re.findall(pat, body))
    total = 0
    for line in body.splitlines():
        for sent in _SENT_SPLIT_RE.split(line):
            if sent.strip() and not _SCOPED_RE.search(sent):
                total += len(re.findall(pat, sent))
    return total


_AI_NOTE_HEADING_RE = re.compile(r"^#{1,3}\s+.*生成AI")


def _has_ai_note(text: str) -> bool:
    return any(_AI_NOTE_HEADING_RE.match(line) for line in text.replace("\r\n", "\n").split("\n"))


# ---------------------------------------------------------------------------- comparison


def _similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def _new_candidates(before: dict[str, Token], after: dict[str, Token]) -> dict[str, set[str]]:
    if before.keys() <= after.keys():
        return {}  # No missing keys need a partner.
    return {key: set(key) for key in after if key not in before}


def _best_match(key: str, candidates: dict[str, set[str]]) -> str | None:
    if not candidates:
        return None
    best, best_r = None, 0.0
    chars = set(key)
    repeats = len(key) - len(chars)
    for c, other in candidates.items():
        # Each distinct matched character must occur on both sides. Additional
        # matches consume repeats on both sides, even when order is ignored.
        limit = len(chars & other) + min(repeats, len(c) - len(other))
        upper = 2 * limit / (len(key) + len(c))
        if upper < SIMILAR_RATIO or upper <= best_r:
            continue
        r = _similar(key, c)
        if r > best_r:
            best, best_r = c, r
    return best if best_r >= SIMILAR_RATIO else None


@dataclass(frozen=True)
class Diff:
    rule_id: str
    severity: str
    message: str
    side: str  # "before" | "after": which file `line` refers to
    line: int | None
    excerpt: str | None


def compare(before: Extracted, after: Extracted, *, strict_refs: bool = False) -> list[Diff]:
    out: list[Diff] = []

    # numbers
    lost = [t for k, t in before.numbers.items() if k not in after.numbers]
    # Keep the first three examples per lookup in document order. The empty
    # unit groups bare numbers, which cannot be candidates for a unit change.
    by_unit: dict[str, list[str]] = {}
    by_value: dict[str, list[str]] = {}
    if lost:
        for key, candidate in after.numbers.items():
            if key in before.numbers:
                continue
            value, unit = candidate.extra
            examples = by_unit.setdefault(unit, [])
            if len(examples) < 3:
                examples.append(candidate.display)
            if unit:
                examples = by_value.setdefault(value, [])
                if len(examples) < 3:
                    examples.append(candidate.display)
    for tok in lost:
        value, unit = tok.extra
        if unit:
            if unit in by_unit:
                shown = "、".join(by_unit[unit])
                out.append(Diff("number.changed", "error",
                                f"推敲前の「{tok.display}」が推敲後に見当たらず、同じ単位の別の値（{shown}）がある。値が変わった可能性",
                                "before", tok.line, tok.display))
            elif value in by_value:
                shown = "、".join(by_value[value])
                out.append(Diff("number.unit_changed", "error",
                                f"推敲前の「{tok.display}」が推敲後に見当たらず、同じ数値で単位が違うもの（{shown}）がある。単位が変わった可能性",
                                "before", tok.line, tok.display))
            else:
                out.append(Diff("number.dropped", "warning",
                                f"推敲前の単位付き数値「{tok.display}」が推敲後に見当たらない",
                                "before", tok.line, tok.display))
        else:
            if "" in by_unit:
                shown = "、".join(by_unit[""])
                out.append(Diff("number.bare_changed", "warning",
                                f"推敲前の数値「{tok.display}」が推敲後に見当たらず、別の数値（{shown}）がある",
                                "before", tok.line, tok.display))
            else:
                out.append(Diff("number.bare_dropped", "warning",
                                f"推敲前の数値「{tok.display}」が推敲後に見当たらない",
                                "before", tok.line, tok.display))

    # references (drop only, like both existing scripts)
    sev = "error" if strict_refs else "warning"
    for kind, label in REF_KINDS:
        for k, tok in before.refs[kind].items():
            if k not in after.refs[kind]:
                out.append(Diff(f"refs.{kind}", sev,
                                f"推敲前にあった{label}「{tok.display if kind != 'citation' else '[' + k + ']'}」の参照が推敲後に見当たらない",
                                "before", tok.line, k))

    # parenthetical sources
    # Keep the first exact name and the original order of fallback candidates.
    first_by_name: dict[str, Token] = {}
    by_year_rest: dict[tuple[str, str], list[Token]] = {}
    for k, tok in after.sources.items():
        if k in before.sources:
            continue
        name, year, rest = tok.extra
        first_by_name.setdefault(name, tok)
        by_year_rest.setdefault((year, rest), []).append(tok)
    for k, tok in before.sources.items():
        if k in after.sources:
            continue
        name, year, rest = tok.extra
        partner = first_by_name.get(name)
        if partner is None:
            partner = next(
                (n for n in by_year_rest.get((year, rest), ())
                 if _similar(n.extra[0], name) >= SIMILAR_RATIO),
                None,
            )
        if partner is not None:
            out.append(Diff("source.changed", "error",
                            f"括弧内の出典「{tok.display}」が「{partner.display}」に変わった可能性",
                            "before", tok.line, tok.display))
        else:
            out.append(Diff("source.dropped", "warning",
                            f"括弧内の出典「{tok.display}」が推敲後に見当たらない",
                            "before", tok.line, tok.display))

    # proper nouns
    new_nouns = _new_candidates(before.nouns, after.nouns)
    for k, tok in before.nouns.items():
        if k in after.nouns:
            continue
        partner = _best_match(k, new_nouns)
        if partner is not None:
            out.append(Diff("noun.changed", "warning",
                            f"固有名詞らしき語「{tok.display}」が「{after.nouns[partner].display}」に変わった可能性",
                            "before", tok.line, tok.display))
        else:
            out.append(Diff("noun.dropped", "warning",
                            f"固有名詞らしき語「{tok.display}」が推敲後に見当たらない",
                            "before", tok.line, tok.display))

    # quotations
    new_quotes = _new_candidates(before.quotes, after.quotes)
    for k, tok in before.quotes.items():
        if k in after.quotes:
            continue
        partner = _best_match(k, new_quotes)
        if partner is not None:
            out.append(Diff("quote.changed", "warning",
                            f"かぎ括弧の引用「{tok.display}」の文言が「{after.quotes[partner].display}」に変わった可能性",
                            "before", tok.line, tok.display))
        else:
            out.append(Diff("quote.dropped", "warning",
                            f"かぎ括弧の引用「{tok.display}」が推敲後に見当たらない",
                            "before", tok.line, tok.display))
    return out


def compare_escalation(
    before_body: str, after_body: str, error_codes: Iterable[str] = ()
) -> list[Diff]:
    out: list[Diff] = []
    errors = frozenset(error_codes)
    for code, hedge, strong, msg in ESCALATION_PAIRS:
        b_h, a_h = len(re.findall(hedge, before_body)), len(re.findall(hedge, after_body))
        absence = code in _ABSENCE_CODES
        b_s = _strong_count(before_body, strong, absence)
        a_s = _strong_count(after_body, strong, absence)
        hit = a_s > b_s if absence else (a_s > b_s and a_h < b_h)
        if hit:
            out.append(Diff(f"escalation.{code}", "error" if code in errors else "warning",
                            f"{msg}（留保 {b_h}→{a_h}／断定 {b_s}→{a_s}）。本人が確認済みなら問題ない",
                            "after", None, None))
    return out


def describe_result(result: CheckResult) -> str:
    """One-line summary for people. Never states that facts are intact."""
    if result.status == "skip":
        return f"未実施: {result.skip_reason}"
    if result.status == "error":
        return "検査を実行できなかった: " + "; ".join(f.message for f in result.findings)
    n = sum(1 for f in result.findings if f.severity in ("error", "warning"))
    if n == 0:
        return NOT_DETECTED_MESSAGE
    return f"機械検査で欠落・変更の候補を {n} 件検出した。元の資料と照らして確認すること。"


# ---------------------------------------------------------------------------- check


class _OptionError(ValueError):
    pass


def _bool_opt(options: dict[str, Any], name: str) -> bool:
    val = options.get(name, False)
    if not isinstance(val, bool):
        raise _OptionError(f"option {name!r} must be true or false: {val!r}")
    return val


def _list_opt(options: dict[str, Any], name: str) -> list[str]:
    val = options.get(name, [])
    if not isinstance(val, list) or not all(isinstance(v, str) and v for v in val):
        raise _OptionError(f"option {name!r} must be a list of strings: {val!r}")
    return list(val)


@register_check
class FactPreservationCheck:
    id = CHECK_ID

    def run(self, ctx: CheckContext) -> CheckResult:
        start = time.perf_counter()

        def done(status: str, findings: list[Finding], skip_reason: str | None = None) -> CheckResult:
            return CheckResult(
                check_id=self.id,
                status=status,  # type: ignore[arg-type]
                findings=findings,
                duration_ms=int((time.perf_counter() - start) * 1000),
                skip_reason=skip_reason,
            )

        def err(msg: str, file: Path | None = None) -> CheckResult:
            return done("error", [Finding(self.id, "error", msg, file=str(file) if file else None)])

        if ctx.before is None or ctx.after is None:
            missing = [n for n, v in (("--before", ctx.before), ("--after", ctx.after)) if v is None]
            return done(
                "skip", [],
                "推敲前後のファイルが指定されていないため未実施（--before と --after の両方が必要。"
                f"未指定: {', '.join(missing)}）。",
            )

        try:
            strict_refs = _bool_opt(ctx.options, "strict_refs")
            escalation = _bool_opt(ctx.options, "escalation_checks")
            ai_note = _bool_opt(ctx.options, "ai_note_check")
            exclude = list(DEFAULT_EXCLUDE_SECTIONS) + _list_opt(ctx.options, "exclude_sections")
            esc_errors = _list_opt(ctx.options, "escalation_error_codes")
            unknown = [c for c in esc_errors if c not in ESCALATION_CODES]
            if unknown:
                raise _OptionError(
                    f"option 'escalation_error_codes' has unknown codes {unknown!r} "
                    f"(allowed: {', '.join(ESCALATION_CODES)})"
                )
        except _OptionError as exc:
            return err(str(exc))

        before, after = Path(ctx.before), Path(ctx.after)
        for p in (before, after):
            if not p.is_file():
                return err(f"ファイルが見つからないため比較できない: {p}", p)
        unsupported = [str(p) for p in (before, after) if p.suffix.lower() not in SUPPORTED_SUFFIXES]
        if unsupported:
            return done(
                "skip", [],
                "未対応の形式のため未実施（対応: " + ", ".join(sorted(SUPPORTED_SUFFIXES)) + "）: "
                + ", ".join(unsupported),
            )
        loaded: list[LoadedText] = []
        for p in (before, after):
            try:
                loaded.append(load_text(p))
            except DocumentLoadError as exc:
                return err(f"読めないため比較できない: {exc}", p)
        texts = [lt.text for lt in loaded]

        b_ex, a_ex = extract(texts[0], exclude), extract(texts[1], exclude)
        diffs = compare(b_ex, a_ex, strict_refs=strict_refs)
        if escalation:
            diffs += compare_escalation(b_ex.body_text, a_ex.body_text, esc_errors)
        if ai_note and _has_ai_note(texts[0]) and not _has_ai_note(texts[1]):
            diffs.append(Diff("ai_note.dropped", "error",
                              "推敲前にあった「生成AIの利用に関する注記」の節が推敲後に見当たらない",
                              "after", None, None))

        findings = [
            Finding(
                check_id=self.id,
                severity=d.severity,  # type: ignore[arg-type]
                message=f"[{d.rule_id}] {d.message}",
                file=str(before if d.side == "before" else after),
                line=d.line,
                excerpt=d.excerpt[:EXCERPT_LEN] if d.excerpt else None,
                location=(
                    loaded[0 if d.side == "before" else 1].locate(d.line)
                    if d.line is not None else None
                ),
            )
            for d in diffs
        ]
        sevs = {f.severity for f in findings}
        status = "fail" if "error" in sevs else "warn" if "warning" in sevs else "pass"
        return done(status, findings)
