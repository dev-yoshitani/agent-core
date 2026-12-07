"""ローカル専用テスト：既存スキルの非公開ソースが必要なため ``python tools/verify.py --scope ci``
（GitHub Actions）では除外され、ローカルの ``--scope full`` でのみ実行される。

Parity test: `text.style` vs. the existing style auditors (WP-B, design §4.5).

The existing scripts are NOT copied into this repository. They are located read-only in
this order:

1. ``load_local_config().vars["SKILL_SRC_ROOT"]``
2. environment variable ``SKILL_SRC_ROOT``

If a script cannot be found, the test is skipped with a reason (which makes verify PARTIAL).
The scripts are run with ``-B -I`` and ``cwd`` set to a temporary directory so that nothing is
written into the existing repositories. Only their ``audit FILE --json`` mode is used
(lab: no ``--yomiyasu-lint``; scholarship: no DB / yomiyasu options).

All fixtures are fictional. Every difference between the two sides must be listed in
``KNOWN_DIFFS``; any other difference fails the test.
"""

from __future__ import annotations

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

REPO_ROOT = find_repo_root(Path(__file__))

LAB_SCRIPT_REL = (
    "lab-report-workflow", "updates", "v2.0.0", "upgrade", "payload", "scripts", "style_audit.py",
)
SCH_SCRIPT_REL = (
    "scholarship-writing-workflow", "package", "payload", ".agents", "skills",
    "japanese-scholarship-writing", "scripts", "draft_audit.py",
)
LAB_EXTRA = "rules/lab_report_style.toml"
SCH_EXTRA = "rules/scholarship_style.toml"

# Scholarship findings that are outside text.style (need arguments / DB / bibliography logic).
OUT_OF_SCOPE_PREFIXES = ("count.", "citation.", "ai_note.", "db.")

RULE_ID_RE = re.compile(r"^\[([^\]]+)\]")

Key = tuple[str, "int | None"]


# ---------------------------------------------------------------------------- locating scripts


def _candidate_roots() -> list[tuple[str, Path]]:
    roots: list[tuple[str, Path]] = []
    try:
        cfg = load_local_config()
        val = cfg.vars.get("SKILL_SRC_ROOT", "").strip()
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
    pytest.skip("既存スクリプトが見つからないためパリティテストを実行できません: " + (" / ".join(tried) or "SKILL_SRC_ROOT（ローカル設定 vars または環境変数）が未設定"))


def _run_existing(script: Path, fixture: Path, cwd: Path) -> dict:
    proc = subprocess.run(
        [sys.executable, "-B", "-I", str(script), "audit", str(fixture), "--json"],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert proc.returncode in (0, 1), f"{script.name} exit={proc.returncode}\n{proc.stderr}"
    return json.loads(proc.stdout)


# ---------------------------------------------------------------------------- normalisation


def _map_sch_code(code: str) -> str:
    for old, new in (
        ("ai_slop.canned_", "ai_slop."),
        ("ai_slop.meta_", "ai_slop.meta."),
        ("ai_slop.artificial_", "ai_slop.artificial."),
        ("auditor.auditor_", "auditor."),
    ):
        if code.startswith(old):
            return new + code[len(old):]
    return code


def _existing_keys(result: dict, *, kind: str) -> set[Key]:
    keys: set[Key] = set()
    for f in result["findings"]:
        code = f["code"]
        if kind == "sch":
            if code.startswith(OUT_OF_SCOPE_PREFIXES):
                continue
            code = _map_sch_code(code)
            line = f.get("line")
        else:
            line = f.get("location")
        keys.add((code, line))
    return keys


def _agent_core_keys(fixture: Path, extra: str) -> set[Key]:
    load_builtin_checks()
    cls = get_check("text.style")
    assert cls is not None
    res = cls().run(
        CheckContext(paths=[fixture], options={"repo_root": str(REPO_ROOT), "extra_rules": extra})
    )
    assert res.status in ("pass", "warn", "fail"), res
    keys: set[Key] = set()
    for f in res.findings:
        m = RULE_ID_RE.match(f.message)
        assert m, f.message
        keys.add((m.group(1), f.line))
    return keys


# ---------------------------------------------------------------------------- fixtures (fictional)

LAB_FIXTURE = """# 架空の振り子による周期測定

## 目的

本節では測定の目的を説明する。

## 方法：準備

糸の長さを0.25 m、0.50 m、1.00 mの三通りにした。
主事例として0.50 mの糸を用いた。
抜粋しか見ておらず、装置の型番は書かない。
手元のデータから確認できなかった値は表に入れなかった。

## 結果：周期

| 長さ | 周期 |
|---|---|
| 0.50 m | 結局のところ1.4 s |

図1 周期と長さの関係

周期は長さとともに伸びた。また、伸び方は緩やかだった。さらに、ばらつきも小さかった。したがって、測定は安定していた。
この傾向は非常に重要である。
測定――記録の順に作業した。記録――確認も行った。
以下では誤差の要因を確認していく。

## 考察

誤差の要因は未確認である。温度も未検証である。
結果は理論と合う，と判断した．
第3章では誤差を整理した。
この比較という点において、方法は妥当である。
この方法は測定誤差と記録漏れの両方を防ぎやすい。

## 変えたところ

yomiyasu-check: partial

## 参考文献

1. 架空著者, 架空の振り子入門, 架空出版, 2020.
"""

SCH_FIXTURE = """## 志望動機

私は架空の市で子ども向けの科学教室を三年間続けてきました。
主事例として、紙コップで作る架空の振り子の回を挙げます。
二つ目の比較事例は、磁石を使う回です。
この経験は非常に重要であると考えています。
以下では活動の広げ方を見ていく。
第2章では資金の使い道を書く。

## 活動の課題

参加者の感想は記録から確認できなかった。
私が行った工夫の効果は未確認である。
参加者のその後はまだ追えていない。
内容を要約すると、教室の運営には人手が足りなかった。
また、教材も不足していた。さらに、会場も狭かった。このように、課題は多かった。
活動日数は［要記入］日である。
今後の計画は TODO として残す。

## 将来の計画

大学では架空の教育学の授業で学んだ方法を取り入れ、地域の小学校や公民館と協力しながら、月に二回の科学教室を開き、参加した子どもが自分で問いを立てて確かめる経験を積めるように、教材の作り方や安全な実験の手順を学生同士で共有する仕組みを整えたいと考えています。

## 生成AIの利用について

結局のところ表現の確認にのみ使った。
"""

COMMON_FIXTURE = """## 背景

確認した抜粋では、装置の色は書かれていない。
現時点で未確認である点が多い。
推測で補うことは避けた。
確認できていないため制約がある。
この方法を抑えつつ、測定を進めた。
結果そのものではなく、過程を見た。
目標に向けた土台が整う。
測定することが可能である。
誤差は小さいということができる。
準備がポイントになる。
観察から見えてきたのは、周期が長さで決まるということである。
次章では応用を扱う。
ここで用語を簡単に説明しておく。
確認できている時系列をたどると、準備は三日で終わった。
手元では分かっておらず、装置の由来は書かない。
資料から読み取れない点は書かなかった。

## 測定――手順

## 「速さ」から「正確さ」へ

## 事実確認の立場

周期を測った。
"""

# Fixture that deliberately hits the segmentation differences listed in WP-B.md.
EDGE_FIXTURE = """# 第一部

## 節A

温度は未確認である。

# 第二部

湿度は未検証である。

周期は一定である。振れ幅も一定である。

図1 周期は一定である。

- 糸の長さを測ります。

```
結局のところ
```

## 作業メモ

メモである。

## 方法：準備

結局のところ未整理。
"""

# Every intended difference, by case. See WP-B.md "既存スクリプトとの差" (D1-D4).
# Any difference not listed here fails the test.
KNOWN_DIFFS: dict[str, dict[str, set[Key]]] = {
    "lab": {"only_existing": set(), "only_agent_core": set()},
    "sch": {"only_existing": set(), "only_agent_core": set()},
    "common_via_lab": {"only_existing": set(), "only_agent_core": set()},
    "common_via_sch": {"only_existing": set(), "only_agent_core": set()},
    "edge_via_lab": {
        "only_existing": {
            ("ai_slop.kekkyoku", 18),  # D1: fenced code block is not prose
            ("rhythm.mixed_register", None),  # D2: bullet items are not used for rhythm
        },
        "only_agent_core": set(),
    },
    "edge_via_sch": {
        "only_existing": {
            ("ai_slop.kekkyoku", 18),  # D1: fenced code block is not prose
            ("ai_perspective.unconfirmed_dump", 5),  # D3: an H1 heading also closes a section
            ("rhythm.repeated_ending", 13),  # D4: figure/table captions are not used for rhythm
        },
        "only_agent_core": set(),
    },
}

CASES = {
    "lab": (LAB_SCRIPT_REL, "lab", LAB_FIXTURE, LAB_EXTRA),
    "sch": (SCH_SCRIPT_REL, "sch", SCH_FIXTURE, SCH_EXTRA),
    "common_via_lab": (LAB_SCRIPT_REL, "lab", COMMON_FIXTURE, LAB_EXTRA),
    "common_via_sch": (SCH_SCRIPT_REL, "sch", COMMON_FIXTURE, SCH_EXTRA),
    "edge_via_lab": (LAB_SCRIPT_REL, "lab", EDGE_FIXTURE, LAB_EXTRA),
    "edge_via_sch": (SCH_SCRIPT_REL, "sch", EDGE_FIXTURE, SCH_EXTRA),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_style_parity(case: str, tmp_path: Path) -> None:
    rel, kind, text, extra = CASES[case]
    script = _find_script(rel)
    fixture = tmp_path / f"{case}.md"
    fixture.write_text(text, encoding="utf-8")
    work = tmp_path / "cwd"
    work.mkdir()

    existing = _existing_keys(_run_existing(script, fixture, work), kind=kind)
    ours = _agent_core_keys(fixture, extra)

    assert existing, "fixture should trigger the existing script"
    only_existing = existing - ours
    only_ours = ours - existing
    expected = KNOWN_DIFFS[case]
    assert only_existing == expected["only_existing"], (
        f"unexpected existing-only findings: {sorted(only_existing, key=str)}"
    )
    assert only_ours == expected["only_agent_core"], (
        f"unexpected agent-core-only findings: {sorted(only_ours, key=str)}"
    )
    # Matching set is reported for the WP-B report.
    print(f"[{case}] matched={len(existing & ours)} existing={len(existing)} agent_core={len(ours)}")
