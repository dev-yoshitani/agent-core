"""`text.style`: common Japanese writing-style check (WP-B, design §4.5).

Detects AI-like phrasing, defensive "auditor" tone, meta previews and rhythm problems in
Markdown / plain-text drafts and Word (.docx) files. Files are read with
``agent_core.documents.load_text`` (a .docx becomes Markdown-like text; findings then carry
``location`` such as 「段落 N」). An unreadable .docx makes the check ``error``.
Rules live in TOML:

- common rules: ``agent_core/checks/rules/common_style.toml`` (rules that both existing
  scripts share and that mean the same thing for every use)
- use-specific rules: ``options["extra_rules"]`` (string or list of paths; relative paths are
  resolved against ``options["repo_root"]``). An extra rule with the same ``id`` as a common
  rule replaces it.

Each finding message starts with ``[rule_id]`` so callers can tell rules apart without a
change to the frozen ``Finding`` contract. This is a mechanical aid, not a guarantee of
good writing.
"""

from __future__ import annotations

import re
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from agent_core.checks.base import CheckContext, CheckResult, Finding, register_check
from agent_core.documents import (
    DOCX_SUFFIXES,
    SUPPORTED_SUFFIXES as _DOC_SUFFIXES,
    DocumentLoadError,
    load_text,
)

CHECK_ID = "text.style"
COMMON_RULES_PATH = Path(__file__).resolve().parent / "rules" / "common_style.toml"
SUPPORTED_SUFFIXES: frozenset[str] = _DOC_SUFFIXES

VALID_SEVERITIES = ("error", "warning", "info")
PATTERN_SCOPES = ("body", "heading", "all", "raw")
EXCERPT_LEN = 60


class RuleFileError(ValueError):
    """Raised when a style rule file is missing or malformed."""


# ---------------------------------------------------------------------------- data model


@dataclass(frozen=True)
class Rule:
    id: str
    kind: str  # "pattern" | "builtin"
    severity: str
    message: str
    scope: str = "body"
    pattern: re.Pattern[str] | None = None
    builtin: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    source: str = ""


@dataclass(frozen=True)
class YomiyasuExport:
    label: str
    rule_ids: tuple[str, ...]
    pattern: str


@dataclass
class RuleSet:
    rules: list[Rule]
    exclude_sections: list[str]
    sources: list[Path]


@dataclass(frozen=True)
class Segment:
    line: int
    kind: str  # heading | prose | list | quote | table_cell | caption | annotation
    text: str
    level: int = 0


@dataclass(frozen=True)
class Hit:
    rule_id: str
    severity: str
    message: str
    line: int | None
    excerpt: str | None


@dataclass
class Document:
    segments: list[Segment]
    raw_lines: list[tuple[int, str]]

    @property
    def body(self) -> list[Segment]:
        return [s for s in self.segments if s.kind != "heading"]


# ---------------------------------------------------------------------------- builtins

_ENDING_RE = re.compile(r"(である|だった|ました|ません|です|ます|だ)[。．！？!?」』）)]*$")
_POLITE = frozenset({"です", "ます", "ました", "ません"})
_PLAIN = frozenset({"である", "だった", "だ"})


def split_sentences(text: str) -> list[str]:
    """Split Japanese prose on 。！？!? and on ． except between digits (e.g. 1．5)."""
    parts: list[str] = []
    buf: list[str] = []
    n = len(text)
    for i, ch in enumerate(text):
        buf.append(ch)
        is_end = ch in "。！？!?"
        if ch == "．":
            prev_c = text[i - 1] if i > 0 else ""
            next_c = text[i + 1] if i + 1 < n else ""
            is_end = not (prev_c.isdigit() and next_c.isdigit())
        if is_end:
            if i + 1 < n and text[i + 1] in "」』）)］]":
                continue
            seg = "".join(buf).strip()
            if seg:
                parts.append(seg)
            buf = []
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _sentences(doc: Document) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for seg in doc.segments:
        if seg.kind == "prose":
            out.extend((seg.line, s) for s in split_sentences(seg.text))
    return out


def _hit(rule: Rule, line: int | None, excerpt: str | None, detail: str = "") -> Hit:
    msg = f"[{rule.id}] {rule.message}"
    if detail:
        msg += f"（{detail}）"
    return Hit(rule.id, rule.severity, msg, line, excerpt[:EXCERPT_LEN] if excerpt else None)


def _b_unconfirmed_dump(rule: Rule, doc: Document) -> list[Hit]:
    assert rule.pattern is not None
    threshold = int(rule.params.get("threshold", 2))
    hits: list[Hit] = []
    title = "冒頭"
    found: list[tuple[int, str]] = []

    def flush() -> None:
        if len(found) >= threshold:
            hits.append(_hit(rule, found[0][0], found[0][1], f"節「{title}」に {len(found)} 箇所"))

    for seg in doc.segments:
        if seg.kind == "heading":
            flush()
            title, found = seg.text, []
            continue
        for _ in rule.pattern.findall(seg.text):
            found.append((seg.line, seg.text))
    flush()
    return hits


def _b_colon_headings(rule: Rule, doc: Document) -> list[Hit]:
    threshold = int(rule.params.get("threshold", 2))
    hits: list[Hit] = []
    streak = 0
    for seg in doc.segments:
        if seg.kind != "heading":
            streak = 0
            continue
        if "：" in seg.text or (":" in seg.text and "http" not in seg.text):
            streak += 1
            if streak >= threshold:
                hits.append(_hit(rule, seg.line, seg.text))
        else:
            streak = 0
    return hits


def _b_em_dash_overuse(rule: Rule, doc: Document) -> list[Hit]:
    threshold = int(rule.params.get("threshold", 2))
    count = sum(s.text.count("――") + s.text.count("──") for s in doc.body)
    return [_hit(rule, None, None, f"{count} 箇所")] if count >= threshold else []


def _b_repeated_ending(rule: Rule, doc: Document) -> list[Hit]:
    run = int(rule.params.get("run", 3))
    hits: list[Hit] = []
    endings: list[str] = []
    for line, sent in _sentences(doc):
        m = _ENDING_RE.search(sent)
        endings.append(m.group(1) if m else "")
        tail = endings[-run:]
        if len(tail) == run and tail[0] and len(set(tail)) == 1:
            hits.append(_hit(rule, line, sent, f"文末「{tail[0]}」"))
    return hits


def _b_connective_run(rule: Rule, doc: Document) -> list[Hit]:
    assert rule.pattern is not None
    run = int(rule.params.get("run", 3))
    hits: list[Hit] = []
    flags: list[bool] = []
    for line, sent in _sentences(doc):
        flags.append(bool(rule.pattern.search(sent)))
        if len(flags) >= run and all(flags[-run:]):
            hits.append(_hit(rule, line, sent))
    return hits


def _b_mixed_register(rule: Rule, doc: Document) -> list[Hit]:
    regs: set[str] = set()
    for _, sent in _sentences(doc):
        m = _ENDING_RE.search(sent)
        end = m.group(1) if m else ""
        if end in _POLITE:
            regs.add("polite")
        elif end in _PLAIN:
            regs.add("plain")
    return [_hit(rule, None, None)] if regs == {"polite", "plain"} else []


def _prose_texts(doc: Document) -> Iterable[str]:
    return (s.text for s in doc.segments if s.kind == "prose")


def _b_mixed_comma(rule: Rule, doc: Document) -> list[Hit]:
    touten = sum(t.count("、") for t in _prose_texts(doc))
    zen = sum(t.count("，") for t in _prose_texts(doc))
    if touten and zen:
        return [_hit(rule, None, None, f"「，」{zen} 箇所 / 「、」{touten} 箇所")]
    return []


_ZEN_PERIOD_RE = re.compile(r"(?<!\d)．(?!\d)")


def _b_mixed_period(rule: Rule, doc: Document) -> list[Hit]:
    kuten = sum(t.count("。") for t in _prose_texts(doc))
    zen = sum(len(_ZEN_PERIOD_RE.findall(t)) for t in _prose_texts(doc))
    if kuten and zen:
        return [_hit(rule, None, None, f"「．」{zen} 箇所 / 「。」{kuten} 箇所")]
    return []


def _b_long_sentence(rule: Rule, doc: Document) -> list[Hit]:
    limit = int(rule.params.get("max_chars", 120))
    return [
        _hit(rule, line, sent, f"{len(sent)} 字")
        for line, sent in _sentences(doc)
        if len(sent) > limit
    ]


def _b_one_line_preview(rule: Rule, doc: Document) -> list[Hit]:
    assert rule.pattern is not None
    hits: list[Hit] = []
    after_heading = False
    for seg in doc.segments:
        if seg.kind == "heading":
            after_heading = True
            continue
        if seg.kind == "table_cell" or not after_heading:
            continue
        after_heading = False
        sents = split_sentences(seg.text)
        if len(sents) == 1 and rule.pattern.search(sents[0]):
            hits.append(_hit(rule, seg.line, seg.text))
    return hits


BuiltinFn = Callable[[Rule, Document], list[Hit]]

# name -> (function, needs_pattern)
BUILTINS: dict[str, tuple[BuiltinFn, bool]] = {
    "unconfirmed_dump": (_b_unconfirmed_dump, True),
    "colon_headings": (_b_colon_headings, False),
    "em_dash_overuse": (_b_em_dash_overuse, False),
    "repeated_ending": (_b_repeated_ending, False),
    "connective_run": (_b_connective_run, True),
    "mixed_register": (_b_mixed_register, False),
    "mixed_comma": (_b_mixed_comma, False),
    "mixed_period": (_b_mixed_period, False),
    "long_sentence": (_b_long_sentence, False),
    "one_line_preview": (_b_one_line_preview, True),
}

_BUILTIN_PARAMS = ("threshold", "run", "max_chars")


# ---------------------------------------------------------------------------- rule loading


def _parse_rule(entry: Any, source: Path, idx: int) -> Rule:
    where = f"{source} [[rule]] #{idx}"
    if not isinstance(entry, dict):
        raise RuleFileError(f"{where}: must be a table")
    rid = entry.get("id")
    if not isinstance(rid, str) or not rid.strip():
        raise RuleFileError(f"{where}: missing 'id'")
    where = f"{source} rule {rid!r}"
    kind = entry.get("kind")
    severity = entry.get("severity")
    message = entry.get("message")
    if kind not in ("pattern", "builtin"):
        raise RuleFileError(f"{where}: invalid kind {kind!r}")
    if severity not in VALID_SEVERITIES:
        raise RuleFileError(f"{where}: invalid severity {severity!r}")
    if not isinstance(message, str) or not message.strip():
        raise RuleFileError(f"{where}: missing 'message'")

    compiled: re.Pattern[str] | None = None
    raw_pat = entry.get("pattern")
    if raw_pat is not None:
        if not isinstance(raw_pat, str) or not raw_pat:
            raise RuleFileError(f"{where}: 'pattern' must be a non-empty string")
        try:
            compiled = re.compile(raw_pat)
        except re.error as exc:
            raise RuleFileError(f"{where}: invalid regex: {exc}") from exc

    if kind == "pattern":
        scope = entry.get("scope", "body")
        if scope not in PATTERN_SCOPES:
            raise RuleFileError(f"{where}: invalid scope {scope!r}")
        if compiled is None:
            raise RuleFileError(f"{where}: pattern rule needs 'pattern'")
        return Rule(rid, kind, severity, message, scope=scope, pattern=compiled, source=str(source))

    name = entry.get("builtin")
    if name not in BUILTINS:
        raise RuleFileError(f"{where}: unknown builtin {name!r}")
    if BUILTINS[name][1] and compiled is None:
        raise RuleFileError(f"{where}: builtin {name!r} needs 'pattern'")
    params: dict[str, Any] = {}
    for key in _BUILTIN_PARAMS:
        if key in entry:
            val = entry[key]
            if not isinstance(val, int) or isinstance(val, bool) or val < 1:
                raise RuleFileError(f"{where}: {key!r} must be a positive integer")
            params[key] = val
    return Rule(
        rid, kind, severity, message, pattern=compiled, builtin=name, params=params, source=str(source)
    )


def _read_rule_file(path: Path) -> tuple[list[Rule], list[str]]:
    if not path.is_file():
        raise RuleFileError(f"Style rule file not found: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise RuleFileError(f"Failed to read style rule file {path}: {exc}") from exc
    version = data.get("version", 1)
    if version != 1:
        raise RuleFileError(f"{path}: unsupported rule file version {version!r}")
    raw_rules = data.get("rule", [])
    if not isinstance(raw_rules, list):
        raise RuleFileError(f"{path}: 'rule' must be an array of tables")
    rules = [_parse_rule(e, path, i) for i, e in enumerate(raw_rules)]
    seen: set[str] = set()
    for r in rules:
        if r.id in seen:
            raise RuleFileError(f"{path}: duplicate rule id {r.id!r}")
        seen.add(r.id)
    seg = data.get("segmentation", {})
    excl = seg.get("exclude_sections", []) if isinstance(seg, dict) else None
    if not isinstance(excl, list) or not all(isinstance(x, str) and x for x in excl):
        raise RuleFileError(f"{path}: segmentation.exclude_sections must be a list of strings")
    return rules, list(excl)


def load_ruleset(extra_paths: Iterable[Path] = (), common_path: Path = COMMON_RULES_PATH) -> RuleSet:
    """Load common rules then extra rules; an extra rule with an existing id replaces it."""
    merged: dict[str, Rule] = {}
    exclude: list[str] = []
    sources: list[Path] = []
    for path in (common_path, *extra_paths):
        rules, excl = _read_rule_file(path)
        sources.append(path)
        for r in rules:
            merged[r.id] = r  # dict keeps the original position on replace
        exclude.extend(x for x in excl if x not in exclude)
    return RuleSet(rules=list(merged.values()), exclude_sections=exclude, sources=sources)


def load_yomiyasu_exports(common_path: Path = COMMON_RULES_PATH) -> list[YomiyasuExport]:
    """Load [[yomiyasu_export]] entries from `common_style.toml` (SSOT for yomiyasu_lint)."""
    if not common_path.is_file():
        raise RuleFileError(f"Style rule file not found: {common_path}")
    data = tomllib.loads(common_path.read_text(encoding="utf-8"))
    rules, _ = _read_rule_file(common_path)
    rules_by_id = {r.id: r for r in rules}
    raw_exports = data.get("yomiyasu_export", [])
    if not isinstance(raw_exports, list) or not raw_exports:
        raise RuleFileError(f"{common_path}: missing [[yomiyasu_export]] entries")
    exports: list[YomiyasuExport] = []
    seen_labels: set[str] = set()
    for idx, entry in enumerate(raw_exports):
        if not isinstance(entry, dict):
            raise RuleFileError(f"{common_path}: yomiyasu_export[{idx}] must be a table")
        label = entry.get("label")
        rule_ids = entry.get("rule_ids")
        if not isinstance(label, str) or not label.strip():
            raise RuleFileError(f"{common_path}: yomiyasu_export[{idx}] missing label")
        if label in seen_labels:
            raise RuleFileError(f"{common_path}: duplicate yomiyasu_export label {label!r}")
        seen_labels.add(label)
        if not isinstance(rule_ids, list) or not rule_ids or not all(isinstance(r, str) and r for r in rule_ids):
            raise RuleFileError(f"{common_path}: yomiyasu_export[{idx}] rule_ids must be a non-empty list of strings")
        for rid in rule_ids:
            if rid not in rules_by_id:
                raise RuleFileError(f"{common_path}: yomiyasu_export {label!r} references unknown rule {rid!r}")
        explicit_pattern = entry.get("pattern")
        if explicit_pattern is not None:
            if not isinstance(explicit_pattern, str) or not explicit_pattern.strip():
                raise RuleFileError(f"{common_path}: yomiyasu_export {label!r} has invalid pattern")
            pattern = explicit_pattern
        else:
            parts: list[str] = []
            for rid in rule_ids:
                r = rules_by_id[rid]
                if r.pattern is None:
                    raise RuleFileError(
                        f"{common_path}: yomiyasu_export {label!r} rule {rid!r} has no pattern; specify pattern explicitly"
                    )
                parts.append(r.pattern.pattern)
            pattern = "|".join(parts)
        try:
            re.compile(pattern)
        except re.error as exc:
            raise RuleFileError(f"{common_path}: yomiyasu_export {label!r} invalid regex: {exc}") from exc
        exports.append(YomiyasuExport(label=label, rule_ids=tuple(rule_ids), pattern=pattern))
    return exports


def export_yomiyasu_common_patterns(common_path: Path = COMMON_RULES_PATH) -> str:
    """Deterministically derive `writing/words/flag-patterns.common.txt` from `common_style.toml`."""
    exports = load_yomiyasu_exports(common_path)
    lines = [
        "# Generated from agent_core/checks/rules/common_style.toml ([[yomiyasu_export]])",
        "# Do not edit directly; update common_style.toml and regenerate.",
        "# 形式: ラベル<TAB>正規表現（yomiyasu 複雑度上限 512 以内）",
    ]
    for exp in exports:
        lines.append(f"{exp.label}\t{exp.pattern}")
    return "\n".join(lines) + "\n"


def resolve_extra_rule_paths(value: Any, repo_root: Any = None) -> list[Path]:
    from agent_core.resources import resolve_rules_path

    if value is None or value == "":
        return []
    items = [value] if isinstance(value, (str, Path)) else value
    if not isinstance(items, list) or not all(isinstance(v, (str, Path)) and str(v) for v in items):
        raise RuleFileError(f"'extra_rules' must be a path string or a list of path strings: {value!r}")
    root_path = Path(repo_root).expanduser() if repo_root else None
    return [resolve_rules_path(v, root_path) for v in items]


# ---------------------------------------------------------------------------- segmentation

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")
_HR_RE = re.compile(r"^---+$")
_TABLE_SEP_RE = re.compile(r"^\|[\s\-:|]+\|$")
_BULLET_RE = re.compile(r"^[-*+]\s+")
_CAPTION_RE = re.compile(r"^(?:図|表|Fig\.?|Table)\s*\d+", re.IGNORECASE)
_ANNOTATION_RE = re.compile(r"^[（(]\d[\d,]*\s*字[）)]$")
_FENCE_RE = re.compile(r"^(```|~~~)")


def strip_inline_md(text: str) -> str:
    # Both patterns require this delimiter. Avoid rescanning unmatched '[' tails.
    if "](" in text:
        text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return text.replace("**", "").replace("__", "").replace("`", "")


def segment_markdown(text: str, exclude_sections: Iterable[str] = ()) -> Document:
    """Split Markdown/plain text into checkable segments.

    Sections whose heading contains an excluded keyword are skipped (including their
    sub-headings) until the next H1 heading. Fenced code blocks are skipped.
    """
    excl = list(exclude_sections)
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    segments: list[Segment] = []
    raw_lines: list[tuple[int, str]] = []
    excluded = False
    in_fence = False
    for no, line in enumerate(norm.split("\n"), 1):
        raw_lines.append((no, line))
        s = line.strip()
        if _FENCE_RE.match(s):
            in_fence = not in_fence
            continue
        if in_fence or not s or _HR_RE.match(s) or _TABLE_SEP_RE.match(s):
            continue
        hm = _HEADING_RE.match(s)
        if hm:
            title = strip_inline_md(hm.group(2).strip())
            if any(k in title for k in excl):
                excluded = True
                continue
            if len(hm.group(1)) == 1:
                excluded = False
            if excluded:
                continue
            segments.append(Segment(no, "heading", title, len(hm.group(1))))
            continue
        if excluded:
            continue
        if s.startswith("|") and s.endswith("|") and len(s) > 1:
            for cell in s.strip("|").split("|"):
                if cell.strip():
                    segments.append(Segment(no, "table_cell", strip_inline_md(cell.strip())))
            continue
        if _BULLET_RE.match(s):
            segments.append(Segment(no, "list", strip_inline_md(_BULLET_RE.sub("", s, count=1))))
        elif s.startswith(">"):
            segments.append(Segment(no, "quote", strip_inline_md(re.sub(r"^>\s*", "", s))))
        elif _ANNOTATION_RE.match(s):
            segments.append(Segment(no, "annotation", s))
        else:
            t = strip_inline_md(s)
            segments.append(Segment(no, "caption" if _CAPTION_RE.match(t) else "prose", t))
    return Document(segments=segments, raw_lines=raw_lines)


# ---------------------------------------------------------------------------- audit


def _pattern_hits(rule: Rule, doc: Document) -> list[Hit]:
    assert rule.pattern is not None
    if rule.scope == "raw":
        items: Iterable[tuple[int, str]] = doc.raw_lines
    elif rule.scope == "heading":
        items = ((s.line, s.text) for s in doc.segments if s.kind == "heading")
    elif rule.scope == "body":
        items = ((s.line, s.text) for s in doc.body)
    else:
        items = ((s.line, s.text) for s in doc.segments)
    hits: list[Hit] = []
    seen_lines: set[int] = set()
    for line, text in items:
        if line in seen_lines or not rule.pattern.search(text):
            continue
        seen_lines.add(line)
        hits.append(_hit(rule, line, text.strip()))
    return hits


def audit_text(text: str, ruleset: RuleSet) -> list[Hit]:
    doc = segment_markdown(text, ruleset.exclude_sections)
    hits: list[Hit] = []
    for rule in ruleset.rules:
        if rule.kind == "pattern":
            hits.extend(_pattern_hits(rule, doc))
        else:
            assert rule.builtin is not None
            hits.extend(BUILTINS[rule.builtin][0](rule, doc))
    return hits


@register_check
class TextStyleCheck:
    id = CHECK_ID

    def run(self, ctx: CheckContext) -> CheckResult:
        start = time.perf_counter()

        def elapsed() -> int:
            return int((time.perf_counter() - start) * 1000)

        if not ctx.paths:
            return CheckResult(
                check_id=self.id,
                status="skip",
                findings=[],
                duration_ms=elapsed(),
                skip_reason="検査対象ファイルがありません（paths が空）。text.style は何も検査していません。",
            )

        try:
            extra = resolve_extra_rule_paths(
                ctx.options.get("extra_rules"), ctx.options.get("repo_root")
            )
            ruleset = load_ruleset(extra)
        except RuleFileError as exc:
            return CheckResult(
                check_id=self.id,
                status="error",
                findings=[Finding(check_id=self.id, severity="error", message=str(exc))],
                duration_ms=elapsed(),
            )

        findings: list[Finding] = []
        unsupported: list[str] = []
        load_failed = False
        for raw_path in ctx.paths:
            path = Path(raw_path)
            if not path.is_file():
                findings.append(
                    Finding(
                        check_id=self.id,
                        severity="error",
                        message=f"検査対象ファイルが見つかりません: {path}",
                        file=str(path),
                    )
                )
                continue
            if path.suffix.lower() not in SUPPORTED_SUFFIXES:
                unsupported.append(str(path))
                continue
            try:
                loaded = load_text(path)
            except DocumentLoadError as exc:
                is_docx = path.suffix.lower() in DOCX_SUFFIXES
                load_failed = load_failed or is_docx
                findings.append(
                    Finding(
                        check_id=self.id,
                        severity="error",
                        message=(
                            f"検査対象ファイルを読めません: {exc}" if is_docx
                            else f"検査対象ファイルを UTF-8 として読めません: {path}: {exc.__cause__ or exc}"
                        ),
                        file=str(path),
                    )
                )
                continue
            for h in audit_text(loaded.text, ruleset):
                findings.append(
                    Finding(
                        check_id=self.id,
                        severity=h.severity,  # type: ignore[arg-type]
                        message=h.message,
                        file=str(path),
                        line=h.line,
                        excerpt=h.excerpt,
                        location=loaded.locate(h.line) if h.line is not None else None,
                    )
                )

        severities = {f.severity for f in findings}
        if load_failed:
            return CheckResult(check_id=self.id, status="error", findings=findings, duration_ms=elapsed())
        if "error" in severities:
            status = "fail"
        elif unsupported:
            return CheckResult(
                check_id=self.id,
                status="skip",
                findings=findings,
                duration_ms=elapsed(),
                skip_reason=(
                    "未対応の形式のため検査していないファイルがあります（対応: "
                    + ", ".join(sorted(SUPPORTED_SUFFIXES))
                    + "）: "
                    + ", ".join(unsupported)
                ),
            )
        elif "warning" in severities:
            status = "warn"
        else:
            status = "pass"
        return CheckResult(check_id=self.id, status=status, findings=findings, duration_ms=elapsed())
