"""What the project page draws: agent_core's own report, and where each fact sits in the text.

This file runs in two places. ``tools/build_site.py`` runs it on the samples when the page is
built, and the visitor's browser runs it (through Pyodide) on text typed into the page.

It decides nothing. The verdict and the messages come from ``agent_core.api``. The positions come
from listening to ``fact_preservation._add``, which agent_core calls once for every fact it reads,
so the page never repeats the search patterns.
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from itertools import accumulate
from pathlib import Path
from typing import Any

from agent_core import __version__, api
from agent_core.checks import fact_preservation as fact
from agent_core.checks import text_style as style
from agent_core.checks.runner import load_profile, resolve_profile_path
from agent_core.documents import DocumentLoadError, load_text

_RULE_RE = re.compile(r"^\[([\w.]+)\]\s*")


class _Places:
    """Turns a span inside a segment into offsets in the whole text (UTF-16, as JavaScript counts)."""

    def __init__(self, text: str) -> None:
        self.lines = text.split("\n")
        self.starts = list(accumulate((len(line) + 1 for line in self.lines), initial=0))
        self.units = list(accumulate((2 if ord(c) > 0xFFFF else 1 for c in text), initial=0))
        self.next: dict[int, int] = {}
        self.known: dict[int, list[int]] = {}
        self._folded_text: str | None = None
        self._back: list[int] | None = None

    def _letters(self, seg: style.Segment) -> list[int]:
        """Index in the line of every letter of a segment, which is the line without Markdown marks."""
        if id(seg) not in self.known:
            line, at = self.lines[seg.line - 1], self.next.get(seg.line, 0)
            found = line.find(seg.text, at)
            letters: list[int] = list(range(found, found + len(seg.text))) if found >= 0 else []
            if found < 0:
                for letter in seg.text:
                    at = line.find(letter, at)
                    if at < 0:
                        letters = []
                        break
                    letters.append(at)
                    at += 1
            self.known[id(seg)] = letters
            if letters:
                self.next[seg.line] = letters[-1] + 1
        return self.known[id(seg)]

    def span(self, seg: style.Segment, start: int, end: int, *, folded: bool) -> tuple[int, int] | None:
        """``folded`` says that start and end count letters of the NFKC form of the segment."""
        letters = self._letters(seg)
        if not letters or end <= start:
            return None
        if folded:
            # Facts arrive in segment order. Only retain the most recent map.
            if seg.text != self._folded_text:
                back = [i for i, c in enumerate(seg.text) for _ in unicodedata.normalize("NFKC", c)]
                self._back = back if len(back) == len(unicodedata.normalize("NFKC", seg.text)) else None
                self._folded_text = seg.text
            if self._back is None:
                return None  # Letters were joined, so the count no longer lines up.
            start, end = self._back[start], self._back[end - 1] + 1
        base = self.starts[seg.line - 1]
        return self.units[base + letters[start]], self.units[base + letters[end - 1] + 1]


def _facts(text: str, exclude: list[str]) -> list[dict[str, Any]]:
    """Every fact agent_core reads in ``text``, in reading order."""
    marks: list[dict[str, Any]] = []
    places = _Places(text)
    keep = fact._add

    def listen(store: dict[str, fact.Token], token: fact.Token) -> None:
        caller = sys._getframe(1).f_locals
        span = places.span(caller["seg"], *caller["m"].span(), folded=True)
        kind = f"refs.{token.extra[0]}" if token.kind == "ref" else token.kind
        if span:
            marks.append({"kind": kind, "key": token.key, "name": token.display, "from": span[0], "to": span[1]})
        keep(store, token)

    fact._add = listen
    try:
        fact.extract(text, exclude)
    finally:
        fact._add = keep
    return sorted(marks, key=lambda mark: mark["from"])


def _partner(message: str, kind: str, fresh: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The new fact that a message names as the changed form of an old one."""
    if kind == "number":
        inside = re.search(r"（(.+?)）がある", message)
        names = inside.group(1).split("、") if inside else []
        return next((m for m in fresh if m["kind"] == kind and m["name"] in names), None)
    return next((m for m in fresh if m["kind"] == kind and f"が「{m['name']}」に変わった" in message), None)


def _index(marks: list[dict[str, Any]], kind: str, key: str) -> int | None:
    return next((i for i, m in enumerate(marks) if m["kind"] == kind and m["key"] == key), None)


def _threads(
    before: list[dict[str, Any]], after: list[dict[str, Any]] | None, findings: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """One thread for each fact in ``before``: where it starts, where it ends, and whether it holds."""
    threads: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    old = {(m["kind"], m["key"]) for m in before}
    fresh = [m for m in after or [] if (m["kind"], m["key"]) not in old]
    for i, mark in enumerate(before):
        name = (mark["kind"], mark["key"])
        if name in seen:
            continue
        seen.add(name)
        if after is None:
            threads.append({"from": i, "to": None, "state": "open", "finding": None})
            continue
        same = _index(after, *name)
        if same is not None:
            threads.append({"from": i, "to": same, "state": "kept", "finding": None})
            continue
        told = next(
            (n for n, f in enumerate(findings)
             if f["rule"].startswith(mark["kind"]) and f["excerpt"] in (mark["key"], mark["name"][: fact.EXCERPT_LEN])),
            None,
        )
        other = _partner(findings[told]["text"], mark["kind"], fresh) if told is not None else None
        threads.append({"from": i, "to": after.index(other) if other else None, "state": "broken", "finding": told})
    return threads


def _style_marks(text: str, findings: list[dict[str, Any]], ruleset: style.RuleSet) -> list[dict[str, Any]]:
    """Where the style findings point: the words a pattern matched, or the sentence a counting rule names."""
    rules = {rule.id: rule for rule in ruleset.rules}
    segments = style.segment_markdown(text, ruleset.exclude_sections).segments
    places = _Places(text)
    marks: list[dict[str, Any]] = []
    for number, found in enumerate(findings):
        rule = rules.get(found["rule"])
        if found["check"] != style.CHECK_ID or found["line"] is None or rule is None:
            continue
        for seg in (s for s in segments if s.line == found["line"]):
            if rule.kind == "pattern" and rule.pattern is not None:
                match = rule.pattern.search(seg.text)
                start, end = match.span() if match else (-1, -1)
            else:
                start = seg.text.find(found["excerpt"] or "\0")
                end = start + len(found["excerpt"] or "")
            span = places.span(seg, start, end, folded=False) if start >= 0 else None
            if span:
                marks.append({"kind": "style", "key": found["rule"], "name": "", "from": span[0], "to": span[1], "finding": number})
                break
    return marks


def _read(path: Path) -> str | None:
    try:
        return load_text(path).text.replace("\r\n", "\n")
    except DocumentLoadError:
        return None


def inspect(profile: str, before: str | Path, after: str | Path) -> dict[str, Any]:
    """Run ``agent-core check --profile <profile> <after> --before <before> --after <after>`` and place its findings."""
    before, after = Path(before), Path(after)
    report = api.run_profile(profile, [after], before=before, after=after)
    findings: list[dict[str, Any]] = []
    for result in report.results:
        for found in result.findings:
            rule = _RULE_RE.match(found.message)
            findings.append({
                "check": result.check_id,
                "rule": rule.group(1) if rule else "",
                "severity": found.severity,
                "text": _RULE_RE.sub("", found.message),
                "line": found.line,
                "place": found.location,
                "excerpt": found.excerpt,
                "side": "before" if found.file == str(before) else "after",
            })

    options = {check.id: check.options for check in load_profile(resolve_profile_path(profile)).checks}
    fact_options = options.get(fact.CHECK_ID, {})
    exclude = [*fact.DEFAULT_EXCLUDE_SECTIONS, *fact_options.get("exclude_sections", [])]
    texts = {"before": _read(before), "after": _read(after)}
    marks = {side: _facts(text, exclude) if text is not None else None for side, text in texts.items()}
    threads = _threads(marks["before"] or [], marks["after"], findings) if marks["before"] is not None else []

    # A hedge that became a claim has two ends as well: the hedge in one text and the claim in the other.
    for number, found in enumerate(findings):
        pair = next((p for p in fact.ESCALATION_PAIRS if found["rule"] == f"escalation.{p[0]}"), None)
        ends: list[int | None] = []
        for side, pattern in (("before", pair[1]), ("after", pair[2])) if pair else ():
            text = texts[side] or ""
            match = re.search(pattern, text)
            if match:
                units = _Places(text).units
                marks[side].append({"kind": "escalation", "key": pair[0], "name": match.group(0),
                                    "from": units[match.start()], "to": units[match.end()]})
            ends.append(len(marks[side]) - 1 if match else None)
        if ends and ends[0] is not None:
            threads.append({"from": ends[0], "to": ends[1], "state": "broken", "finding": number})

    ruleset = style.load_ruleset(style.resolve_extra_rule_paths(options.get(style.CHECK_ID, {}).get("extra_rules")))
    fact_result = next((r for r in report.results if r.check_id == fact.CHECK_ID), None)
    return {
        "version": __version__,
        "profile": profile,
        "verdict": report.verdict,
        "exit": report.exit_code,
        "summary": fact.describe_result(fact_result) if fact_result else "",
        "skipped": [{"check": r.check_id, "reason": r.skip_reason} for r in report.results if r.skip_reason],
        "findings": findings,
        "threads": threads,
        "before": {"text": texts["before"], "marks": marks["before"] or []},
        "after": {
            "text": texts["after"],
            "marks": marks["after"] or [],
            "style": _style_marks(texts["after"], findings, ruleset) if texts["after"] is not None else [],
        },
    }


def inspect_json(profile: str, before: str, after: str) -> str:
    return json.dumps(inspect(profile, before, after), ensure_ascii=False)
