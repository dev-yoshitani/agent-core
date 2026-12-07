"""ローカル専用テスト：既存スキルの非公開ソースが必要なため ``python tools/verify.py --scope ci``
（GitHub Actions）では除外され、ローカルの ``--scope full`` でのみ実行される。

Parity test: `text.fact_preservation` vs. the existing compare commands (WP-C).

Existing scripts are located read-only:
``load_local_config().vars["SKILL_SRC_ROOT"]`` -> env ``SKILL_SRC_ROOT``; if not found the test
is skipped with a reason. They are run with ``python -B -I`` from a temporary cwd and never copied:

- lab-report ``style_audit.py compare BEFORE AFTER --no-yomiyasu-check --json``
- scholarship ``draft_audit.py compare BEFORE AFTER --json``

Fixtures are fictional. Detections both sides share must match exactly (including
severity where the design keeps it); every other difference is pinned in ``KNOWN_DIFFS``.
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
from agent_core.config import ConfigError, load_local_config

LAB_SCRIPT_REL = (
    "lab-report-workflow", "updates", "v2.0.0", "upgrade", "payload", "scripts", "style_audit.py",
)
SCH_SCRIPT_REL = (
    "scholarship-writing-workflow", "package", "payload", ".agents", "skills",
    "japanese-scholarship-writing", "scripts", "draft_audit.py",
)
RULE_ID_RE = re.compile(r"^\[([^\]]+)\]")
LIST_RE = re.compile(r"(\[[^\[\]]*\])\s*$")

# (key, severity) where key identifies one detection
Item = tuple[str, str]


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
    tried = []
    for label, root in _candidate_roots():
        cand = root.joinpath(*rel)
        if cand.is_file():
            return cand
        tried.append(f"{label}: {cand}")
    pytest.skip("既存スクリプトが見つからないためパリティテストを実行できません: " + (" / ".join(tried) or "SKILL_SRC_ROOT（ローカル設定 vars または環境変数）が未設定"))


def _snapshot(directory: Path) -> dict[str, tuple[int, int]]:
    return {
        str(p.relative_to(directory)): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in directory.rglob("*")
    }


def _run_existing(script: Path, args: list[str], cwd: Path) -> dict:
    proc = subprocess.run(
        [sys.executable, "-B", "-I", str(script), *args, "--json"],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert proc.returncode in (0, 1), f"{script.name} exit={proc.returncode}\n{proc.stderr}"
    return json.loads(proc.stdout)


def _run_agent_core(before: Path, after: Path, options: dict) -> list[tuple[str, str, str | None]]:
    load_builtin_checks()
    cls = get_check("text.fact_preservation")
    assert cls is not None
    res = cls().run(CheckContext(paths=[], options=options, before=before, after=after))
    assert res.status in ("pass", "warn", "fail"), res
    out = []
    for f in res.findings:
        m = RULE_ID_RE.match(f.message)
        assert m, f.message
        out.append((m.group(1), f.severity, f.excerpt))
    return out


_SEV = {"FAIL": "error", "WARN": "warning"}


# ---------------------------------------------------------------------------- normalisation

_LAB_REF_CODES = {
    "compare.dropped_figure_refs": "figure",
    "compare.dropped_table_refs": "table",
    "compare.dropped_equation_refs": "equation",
    "compare.dropped_citations": "citation",
}


def _lab_items(result: dict) -> set[Item]:
    items: set[Item] = set()
    for f in result["findings"]:
        kind = _LAB_REF_CODES[f["code"]]
        for num in ast.literal_eval(LIST_RE.search(f["message"]).group(1)):
            items.add((f"refs.{kind}:{num}", _SEV[f["severity"]]))
    return items


def _sch_items(result: dict) -> set[Item]:
    items: set[Item] = set()
    for f in result["findings"]:
        code, sev = f["code"], _SEV[f["severity"]]
        if code == "compare.dropped_citations":
            for num in ast.literal_eval(LIST_RE.search(f["message"]).group(1)):
                items.add((f"refs.citation:{num}", sev))
        elif code == "compare.dropped_ai_note":
            items.add(("ai_note.dropped", sev))
        elif code.startswith("fidelity.escalation."):
            items.add(("escalation." + code[len("fidelity.escalation."):], sev))
        else:
            items.add((code, sev))
    return items


def _ac_items(found: list[tuple[str, str, str | None]]) -> set[Item]:
    items: set[Item] = set()
    for rule_id, sev, excerpt in found:
        if rule_id.startswith("refs."):
            items.add((f"{rule_id}:{excerpt}", sev))
        elif rule_id.startswith(("escalation.", "ai_note.")):
            items.add((rule_id, sev))
        else:
            items.add((f"{rule_id}:{excerpt}", sev))
    return items


# ---------------------------------------------------------------------------- fictional fixtures

LAB_BEFORE = """# 架空の振り子実験

## 方法

架空大学の実験室で、長さ0.50 mの糸を使った。
装置の配置を図1と図2.1に、条件を表1と表3に示す。
周期は式(1)とEq. (2)で求めた[1-3]。先行例もある[5, 6]。
手順は先行研究（架空 2021）に従い、Pythonで集計した。
指導教員は「振れ幅は10度以内に保つこと」と述べた。

## 結果

平均周期は1.42 sであった（Fig. 3、Table 4）。

## 参考文献

[1] 架空著者, 架空書A, 2020.
[2] 架空著者, 架空書B, 2020.
[3] 架空著者, 架空書C, 2020.
[5] 架空著者, 架空書D, 2020.
[6] 架空著者, 架空書E, 2020.
"""

LAB_AFTER = """# 架空の振り子実験

## 方法

実験室で、長さ0.50 mの糸を使った。
装置の配置を図1に、条件を表3に示す。
周期は式(1)で求めた[1, 3]。先行例もある[5]。
手順は先行研究（架空 2022）に従った。
振れ幅は小さく保った。

## 結果

平均周期は1.52 sであった（Fig. 3、Table 4）。

## 参考文献

[1] 架空著者, 架空書A, 2020.
[3] 架空著者, 架空書C, 2020.
[5] 架空著者, 架空書D, 2020.
"""

SCH_BEFORE = """## 志望動機

私は架空の市で科学教室を立ち上げた。
教室で使う装置は劣化が疑われた。
活動の記録は確認できなかった。
運営の対応は季節で変わり得る。
活動は先行例に学んだ[1-3]。地域の報告もある[4, 5]。

## 生成AIの利用について

表現の確認に使った。
"""

SCH_AFTER = """## 志望動機

私は架空の市で科学教室を続けられている。
教室で使う装置は劣化が原因だった。
活動の記録は残っていない。
運営の対応は季節で対応が変わる。
活動は先行例に学んだ[1]。地域の報告もある[4]。
"""

LAB_OPTIONS = {"strict_refs": True}
SCH_OPTIONS = {"escalation_checks": True, "ai_note_check": True, "exclude_sections": ["生成AI"]}

# Pinned intended differences (see WP-C.md "既存スクリプトとの差").
KNOWN_DIFFS: dict[str, dict[str, set[Item]]] = {
    "lab": {
        "only_existing": set(),
        # P1: Agent Core also checks numbers, sources, proper nouns and quotations.
        "only_agent_core": {
            ("number.changed:1.42 s", "error"),
            ("source.changed:(架空 2021)", "error"),
            ("noun.dropped:架空大学", "warning"),
            ("noun.dropped:Python", "warning"),
            ("quote.dropped:「振れ幅は10度以内に保つこと」", "warning"),
            ("number.dropped:10度", "warning"),  # the number inside the dropped quotation
        },
    },
    "sch": {
        # P2: escalation pairs are warning (context-dependent); the existing script uses FAIL
        # for the five non-absence pairs.
        "only_existing": {
            ("escalation.causal_hedge", "error"),
            ("escalation.conditional_change", "error"),
            ("escalation.project_tense", "error"),
        },
        "only_agent_core": {
            ("escalation.causal_hedge", "warning"),
            ("escalation.conditional_change", "warning"),
            ("escalation.project_tense", "warning"),
            # P3: "[4, 5]" lists are fully expanded (the existing script keeps only "4").
            ("refs.citation:5", "warning"),
        },
    },
}

CASES = {
    "lab": (LAB_SCRIPT_REL, LAB_BEFORE, LAB_AFTER, ["--no-yomiyasu-check"], _lab_items, LAB_OPTIONS),
    "sch": (SCH_SCRIPT_REL, SCH_BEFORE, SCH_AFTER, [], _sch_items, SCH_OPTIONS),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_fact_parity(case: str, tmp_path: Path) -> None:
    rel, before_text, after_text, extra_args, normalise, options = CASES[case]
    script = _find_script(rel)
    before = tmp_path / "before.md"
    after = tmp_path / "after.md"
    before.write_text(before_text, encoding="utf-8")
    after.write_text(after_text, encoding="utf-8")
    work = tmp_path / "cwd"
    work.mkdir()

    snap = _snapshot(script.parent)
    existing = normalise(_run_existing(script, ["compare", str(before), str(after), *extra_args], work))
    assert _snapshot(script.parent) == snap, "the existing script directory must not change"
    assert not list(work.iterdir()), "the existing script must not write into its cwd"

    ours = _ac_items(_run_agent_core(before, after, options))
    assert existing, "fixture should trigger the existing script"
    expected = KNOWN_DIFFS[case]
    assert existing - ours == expected["only_existing"], sorted(existing - ours)
    assert ours - existing == expected["only_agent_core"], sorted(ours - existing)
    print(f"[{case}] matched={len(existing & ours)} existing={len(existing)} agent_core={len(ours)}")
