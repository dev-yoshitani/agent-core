"""The project page must show what agent_core really answers, and point at the right words."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import unicodedata
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from agent_core import cli
from agent_core.checks import fact_preservation as fact
from agent_core.verdict import exit_code_for
from tools import build_site
from tools.build_site import SITE, inspect, load_samples, run_sample

DATA = load_samples()
SAMPLES = {sample["id"]: sample for sample in DATA["samples"]}
LABELS = {"error": "不合格", "warning": "注意"}
PROFILES = ("lab-report", "scholarship", "structural-review")


def cut(text: str, mark: dict[str, Any]) -> str:
    """The marked words, counted in UTF-16 units like JavaScript's ``slice``."""
    return text.encode("utf-16-le")[2 * mark["from"] : 2 * mark["to"]].decode("utf-16-le")


def check_texts(folder: Path, profile: str, before: str, after: str) -> dict[str, Any]:
    old, new = folder / "before.md", folder / "after.md"
    old.write_text(before, encoding="utf-8")
    new.write_text(after, encoding="utf-8")
    return inspect(profile, old, new)


class Page(HTMLParser):
    """The text of every element of index.html that a test asks for, by tag, id and class."""

    VOID = {"meta", "link", "br", "img", "input", "hr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.open: list[dict[str, Any]] = []
        self.all: list[dict[str, Any]] = []
        self.feed((SITE / "index.html").read_text(encoding="utf-8"))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        given = dict(attrs)
        node = {"tag": tag, "id": given.get("id"), "class": (given.get("class") or "").split(),
                "attrs": given, "text": "", "up": self.open[-1] if self.open else None}
        self.all.append(node)
        if tag not in self.VOID:
            self.open.append(node)

    def handle_endtag(self, tag: str) -> None:
        while self.open and self.open.pop()["tag"] != tag:
            pass

    def handle_data(self, data: str) -> None:
        for node in self.open:
            node["text"] += data

    def find(self, name: str, inside: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        def within(node: dict[str, Any] | None) -> bool:
            while node is not None and node is not inside:
                node = node["up"]
            return node is inside

        key, kind = name[1:], name[0]
        return [node for node in self.all
                if (node["id"] == key if kind == "#" else key in node["class"] if kind == "." else node["tag"] == name)
                and (inside is None or within(node["up"]))]

    def one(self, name: str, inside: dict[str, Any] | None = None) -> str:
        (node,) = self.find(name, inside)
        return node["text"]


@pytest.fixture(scope="module")
def page() -> Page:
    return Page()


# --- the samples --------------------------------------------------------------------------------


@pytest.mark.parametrize("sample", SAMPLES.values(), ids=SAMPLES)
def test_sample_gives_the_verdict_the_page_promises(sample: dict[str, Any]) -> None:
    result = run_sample(sample)
    assert (result["verdict"], result["exit"]) == (sample["verdict"], exit_code_for(sample["verdict"]))
    for side in ("before", "after"):
        for mark in result[side]["marks"]:
            words = unicodedata.normalize("NFKC", cut(result[side]["text"], mark))
            number = mark["key"].split("|")[0]
            assert (number if mark["kind"] == "number" else mark["name"]) in words.replace(",", "")


def test_changed_value_ties_the_old_words_to_the_new_ones() -> None:
    result = run_sample(SAMPLES["changed"])
    (broken,) = [t for t in result["threads"] if t["state"] == "broken"]
    before, after = result["before"], result["after"]
    assert cut(before["text"], before["marks"][broken["from"]]) == "36.2 V"
    assert cut(after["text"], after["marks"][broken["to"]]) == "32.6 V"
    assert "32.6 V" in result["findings"][broken["finding"]]["text"]


def test_stronger_claim_ties_the_doubt_to_the_claim() -> None:
    result = run_sample(SAMPLES["claim"])
    (broken,) = [t for t in result["threads"] if t["state"] == "broken"]
    assert cut(result["before"]["text"], result["before"]["marks"][broken["from"]]) == "劣化が疑われた"
    assert cut(result["after"]["text"], result["after"]["marks"][broken["to"]]) == "劣化が原因だった"


@pytest.mark.parametrize("name", ["pdf", "broken"])
def test_unread_file_leaves_every_thread_open(name: str) -> None:
    result = run_sample(SAMPLES[name])
    assert result["after"]["text"] is None
    assert result["threads"] and {t["state"] for t in result["threads"]} == {"open"}


# --- positions ----------------------------------------------------------------------------------


def test_positions_count_as_the_browser_counts(tmp_path: Path) -> None:
    text = "# 結果\n\n😀重さは**３ kg**、`x`の長さは１２ cmだった[4]。\n\n- 😀温度は25 ℃\n"
    result = check_texts(tmp_path, "lab-report", text, text)
    words = [cut(text, mark) for mark in result["before"]["marks"]]
    assert [unicodedata.normalize("NFKC", w) for w in words if w != "[4]"] == ["3 kg", "12 cm", "25 °C"]
    assert "[4]" in words
    assert {t["state"] for t in result["threads"]} == {"kept"}


def test_style_marks_cover_the_words_that_the_rule_matched(tmp_path: Path) -> None:
    text = "😀見せ方が**ポイントになる**。来館者数は要確認。"
    result = check_texts(tmp_path, "scholarship", text, text)
    words = {cut(text, mark) for mark in result["after"]["style"]}
    assert "要確認" in words and any("ポイントになる" in w for w in words)


def test_reading_positions_leaves_agent_core_as_it_was(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    keep = fact._add
    check_texts(tmp_path, "lab-report", "長さは3 mだった。", "長さは3 mだった。")
    assert fact._add is keep

    sys.modules["report"]._facts("長さは3 mだった。", [])
    monkeypatch.setattr(fact, "extract", lambda *_: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        sys.modules["report"]._facts("長さは3 mだった。", [])
    assert fact._add is keep


# --- what index.html says -----------------------------------------------------------------------


def test_page_opens_on_the_first_sample(page: Page) -> None:
    sample = DATA["samples"][0]
    result = run_sample(sample)
    lost = sum(t["state"] == "broken" for t in result["threads"])
    assert page.one("#text-before") == sample["before"]
    assert page.one("#text-after") == sample["after"]
    assert page.one("#word") == result["verdict"]
    assert page.one("#count") == (f"見比べた事実は{len(result['threads'])}つ、変わったか消えた疑いは{lost}つ。"
                                  f"終了コードは{result['exit']}です。")
    (listed,) = page.find("#findings")
    assert [n["text"] for n in page.find("span", listed)] == [f["text"] for f in result["findings"]]
    assert [n["text"] for n in page.find("b", listed)] == [LABELS[f["severity"]] for f in result["findings"]]


def test_page_offers_every_sample_and_profile(page: Page) -> None:
    (group,) = page.find(".samples")
    assert [(n["attrs"]["data-sample"], n["text"]) for n in page.find("button", group)] == [(s["id"], s["tab"]) for s in DATA["samples"]]
    assert {n["attrs"]["value"] for n in page.find("option")} == set(PROFILES)
    (bands,) = page.find(".bands")
    for band in page.find("button", bands):
        verdict = page.one("b", band)
        assert SAMPLES[band["attrs"]["data-sample"]]["verdict"] == verdict
        assert page.one(".exit", band) == str(exit_code_for(verdict))


@pytest.mark.parametrize("number", range(len(DATA["pairs"])), ids=[p["what"] for p in DATA["pairs"]])
def test_page_grades_each_change_as_agent_core_does(page: Page, tmp_path: Path, number: int) -> None:
    pair = DATA["pairs"][number]
    grades = {}
    for profile in PROFILES:
        found = [f for f in check_texts(tmp_path, profile, pair["before"], pair["after"])["findings"] if f["rule"] == pair["rule"]]
        grades[profile] = LABELS[found[0]["severity"]] if found else None

    row = [n for n in page.find("li") if "pairs" in n["up"]["class"]][number]
    (shown,), (grade,) = page.find(".pair", row), page.find(".grade", row)
    old, new = (n["text"] for n in page.find("span", shown))
    note = "".join(n["text"] for n in page.find("small", grade))
    label = grade["text"].removesuffix(note)
    assert page.one("h3", row) == pair["what"] and old in pair["before"] and new in pair["after"]
    expected = {
        "": dict.fromkeys(PROFILES, label),
        "実験レポートでは不合格": dict.fromkeys(PROFILES, label) | {"lab-report": "不合格"},
        "奨学金・小論文のときだけ調べます": dict.fromkeys(PROFILES) | {"scholarship": label},
    }
    assert grades == expected[note]


def test_page_lists_the_real_remarks_on_wording(page: Page, tmp_path: Path) -> None:
    text = DATA["style"]["text"]
    result = check_texts(tmp_path, DATA["style"]["profile"], text, text)
    (passage,), (remarks,) = page.find(".passage"), page.find(".remarks")
    words, marked = passage["text"], []
    for node in page.find("mark", passage):
        marked.append(node["text"].removesuffix(page.one("sup", node)))
        words = words.replace(node["text"], marked[-1])
    assert words == text
    assert marked == [cut(text, mark) for mark in sorted(result["after"]["style"], key=lambda m: m["from"])]
    shown = [(page.one("b", n), n["text"].split(page.one("b", n), 1)[1]) for n in page.find("li", remarks)]
    assert sorted(shown) == sorted((LABELS[f["severity"]], f["text"]) for f in result["findings"])


def test_page_shows_the_real_terminal(page: Page, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    sample = DATA["samples"][0]
    (tmp_path / "before.md").write_text(sample["before"], encoding="utf-8")
    (tmp_path / "after.md").write_text(sample["after"], encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    (command,) = [n["text"] for n in page.find("code") if n["text"].startswith("agent-core check")]
    assert cli.main(command.split()[1:]) == 1
    untimed = [re.sub(r"\(\d+ms\)", "(ms)", text).strip() for text in (page.one(".terminal"), capsys.readouterr().out)]
    assert untimed[0] == untimed[1]


# --- the built files ----------------------------------------------------------------------------


def test_built_files_answer_like_this_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    built = tmp_path / "built"
    monkeypatch.setattr(build_site, "BUILT", built)
    built.mkdir()
    build_site.build_results()
    build_site.pack_agent_core()
    results = json.loads((built / "results.json").read_text(encoding="utf-8"))["samples"]
    assert list(results) == list(SAMPLES)

    # The browser unpacks the archive next to report.py and has nothing else of this repository.
    alone = tmp_path / "alone"
    with zipfile.ZipFile(built / "agent_core.zip") as archive:
        archive.extractall(alone)
    (alone / "report.py").write_bytes((SITE / "report.py").read_bytes())
    sample = SAMPLES["changed"]
    (alone / "draft_before.md").write_text(sample["before"], encoding="utf-8")
    (alone / "draft_after.md").write_text(sample["after"], encoding="utf-8")
    code = """if True:
        import sys
        from pathlib import Path
        sys.path.insert(0, ".")
        import agent_core, report
        assert Path(agent_core.__file__).resolve().is_relative_to(Path.cwd().resolve()), agent_core.__file__
        sys.stdout.reconfigure(encoding="utf-8")
        print(report.inspect_json("lab-report", "draft_before.md", "draft_after.md"))
    """
    answer = subprocess.run([sys.executable, "-I", "-c", code], cwd=alone, capture_output=True, encoding="utf-8", check=False)
    assert answer.returncode == 0, answer.stderr
    assert json.loads(answer.stdout) == results["changed"]


def test_a_changed_verdict_stops_the_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(build_site, "BUILT", tmp_path)
    monkeypatch.setattr(build_site, "load_samples", lambda: {"samples": [SAMPLES["changed"] | {"verdict": "PASS"}]})
    with pytest.raises(SystemExit, match="FAIL"):
        build_site.build_results()
    assert not (tmp_path / "results.json").exists()
