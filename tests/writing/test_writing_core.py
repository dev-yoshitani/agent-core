"""Unit tests for consolidated agent-core/writing assets (WP-B)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

WRITING_ROOT = Path(__file__).resolve().parents[2] / "writing"
sys.path.insert(0, str(WRITING_ROOT / "scripts"))

import install_core  # noqa: E402
import merge_yomiyasu_words  # noqa: E402
import review_packet_core  # noqa: E402
import skill_resolver  # noqa: E402


class TestWritingCore(unittest.TestCase):
    def test_frontmatter_skips_regex_without_closing_delimiter(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "SKILL.md"
            header = "---\n" + "\n" * 100 + "version: 2.3.4\n"
            path.write_text(header, encoding="utf-8")
            with mock.patch.object(skill_resolver, "re", wraps=skill_resolver.re) as regex:
                self.assertIsNone(skill_resolver.parse_frontmatter_version(path))
                regex.match.assert_not_called()
            path.write_text(header + "---\n", encoding="utf-8")
            self.assertEqual(skill_resolver.parse_frontmatter_version(path), "2.3.4")

    def test_vendor_skills_match_canonical_manifest(self):
        mf = skill_resolver.load_manifest()
        self.assertEqual(mf.get("core_version"), "1.0.0")
        ts = skill_resolver.classify_skill("tsuzuri", WRITING_ROOT / "vendor" / "tsuzuri", mf)
        ym = skill_resolver.classify_skill("yomiyasu", WRITING_ROOT / "vendor" / "yomiyasu", mf)
        self.assertEqual(ts["status"], "canonical", ts)
        self.assertEqual(ym["status"], "canonical", ym)
        self.assertEqual(ym["detected_version"], "3.4.1")
        self.assertTrue((WRITING_ROOT / "vendor/tsuzuri/references/templates/論文（LaTeX）.md").is_file())
        self.assertTrue((WRITING_ROOT / "vendor/tsuzuri/references/read-review.md").is_file())
        self.assertTrue((WRITING_ROOT / "vendor/tsuzuri/references/revise.md").is_file())
        # Unverified third-party image must remain excluded (§15.1 #7)
        self.assertFalse((WRITING_ROOT / "vendor/yomiyasu/assets/algo-artis.png").exists())

    def test_tsuzuri_crlf_normalization_keeps_canonical(self):
        with tempfile.TemporaryDirectory() as td:
            dst = Path(td) / "tsuzuri"
            shutil.copytree(WRITING_ROOT / "vendor" / "tsuzuri", dst)
            for rel in ("SKILL.md", "scripts/tsuzuri.py"):
                p = dst / rel
                raw = p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
                p.write_bytes(raw)
            info = skill_resolver.classify_skill("tsuzuri", dst)
            self.assertEqual(info["status"], "canonical", info)

    def test_anti_shadowing_skips_obsolete_workspace_yomiyasu_and_uses_global(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ws = base / "ws"
            glb = base / "global_skills"

            ws_ym = ws / ".agents" / "skills" / "yomiyasu"
            (ws_ym / "scripts").mkdir(parents=True)
            (ws_ym / "SKILL.md").write_text("---\nname: yomiyasu\nmetadata:\n  version: \"3.4.0\"\n---\n", encoding="utf-8")
            (ws_ym / "scripts" / "yomiyasu_lint.py").write_text("# old 3.4.0\n", encoding="utf-8")

            shutil.copytree(WRITING_ROOT / "vendor" / "yomiyasu", glb / "yomiyasu")

            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("YOMIYASU_DIR", None)
                res = skill_resolver.resolve_skill(
                    "yomiyasu",
                    project_root=ws,
                    global_roots=[glb],
                    include_core_vendor=False,
                )
            self.assertEqual(res["status"], "canonical", res)
            self.assertEqual(Path(res["path"]), glb / "yomiyasu")
            self.assertTrue(any("スキップ" in w for w in res["warnings"]), res["warnings"])

    def test_anti_shadowing_skips_obsolete_workspace_tsuzuri_by_sha256(self):
        mf = skill_resolver.load_manifest()
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ws = base / "ws"
            glb = base / "global_skills"

            ws_ts = ws / ".agents" / "skills" / "tsuzuri"
            (ws_ts / "scripts").mkdir(parents=True)
            (ws_ts / "SKILL.md").write_text("# old tsuzuri\n", encoding="utf-8")
            (ws_ts / "scripts" / "tsuzuri.py").write_text("# old tsuzuri py\n", encoding="utf-8")

            mf2 = json.loads(json.dumps(mf))
            mf2["skills"]["tsuzuri"]["known_obsolete_hashes"]["scripts/tsuzuri.py"].append(
                skill_resolver.lf_sha256(ws_ts / "scripts" / "tsuzuri.py")
            )
            shutil.copytree(WRITING_ROOT / "vendor" / "tsuzuri", glb / "tsuzuri")

            res = skill_resolver.resolve_skill(
                "tsuzuri",
                project_root=ws,
                manifest=mf2,
                global_roots=[glb],
                include_core_vendor=False,
            )
            self.assertEqual(res["status"], "canonical", res)
            self.assertEqual(Path(res["path"]), glb / "tsuzuri")
            self.assertTrue(res["warnings"])

    def test_clean_legacy_workspace_removes_obsolete_and_protects_custom(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            ws_ym = ws / ".agents" / "skills" / "yomiyasu"
            (ws_ym / "scripts").mkdir(parents=True)
            (ws_ym / "SKILL.md").write_text("---\nname: yomiyasu\nmetadata:\n  version: \"3.4.0\"\n---\n", encoding="utf-8")
            (ws_ym / "scripts" / "yomiyasu_lint.py").write_text("# old\n", encoding="utf-8")

            ws_ts = ws / ".agents" / "skills" / "tsuzuri"
            (ws_ts / "scripts").mkdir(parents=True)
            (ws_ts / "SKILL.md").write_text("# custom tsuzuri\n", encoding="utf-8")
            (ws_ts / "scripts" / "tsuzuri.py").write_text("# custom py\n", encoding="utf-8")

            out = install_core.clean_legacy_workspace_skills(ws)
            by_skill = {r["skill"]: r for r in out["results"]}
            self.assertEqual(by_skill["yomiyasu"]["action"], "removed_with_backup")
            self.assertFalse(ws_ym.exists())
            self.assertTrue(Path(by_skill["yomiyasu"]["backup"]).is_dir())
            self.assertEqual(by_skill["tsuzuri"]["action"], "skipped_custom")
            self.assertTrue(ws_ts.exists())

    def test_sync_global_idempotent_and_protects_custom(self):
        with tempfile.TemporaryDirectory() as td:
            glb = Path(td) / "global"
            r1 = install_core.sync_global_skills(global_roots=[glb])
            acts1 = {a["skill"]: a["action"] for a in r1["actions"]}
            self.assertEqual(acts1["tsuzuri"], "synced")
            self.assertEqual(acts1["yomiyasu"], "synced")
            self.assertEqual(acts1["review-core"], "synced")

            r2 = install_core.sync_global_skills(global_roots=[glb])
            acts2 = {a["skill"]: a["action"] for a in r2["actions"]}
            self.assertEqual(acts2["tsuzuri"], "up_to_date")
            self.assertEqual(acts2["yomiyasu"], "up_to_date")

            (glb / "tsuzuri" / "SKILL.md").write_text("# manual edit\n", encoding="utf-8")
            r3 = install_core.sync_global_skills(global_roots=[glb])
            acts3 = {a["skill"]: a["action"] for a in r3["actions"]}
            self.assertEqual(acts3["tsuzuri"], "skipped_custom")

    def test_merge_yomiyasu_words_and_run_yomiyasu_lint(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            domain = tmp / "domain.txt"
            domain.write_text("AIラベル_主事例\t主事例\n", encoding="utf-8")
            out_dir = tmp / ".yomiyasu-words"
            out_dir.mkdir()
            (out_dir / "allow.txt").write_text("装置\n", encoding="utf-8")

            text, meta = merge_yomiyasu_words.merge_flag_patterns(domain_path=domain)
            self.assertEqual(meta["count"], 14)
            self.assertEqual(meta["complexity_warnings"], [])
            (out_dir / "flag-patterns.txt").write_text(text, encoding="utf-8")

            lint_py = WRITING_ROOT / "vendor" / "yomiyasu" / "scripts" / "yomiyasu_lint.py"
            sample_bad = "確認した抜粋では条件が不明であり、提供資料からは読み取れない。主事例として示す。\n"
            proc_bad = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(lint_py), "--doc-type", "paper", "--words", str(out_dir)],
                input=sample_bad,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc_bad.returncode, 0, proc_bad.stderr)
            self.assertIn("AI目線_抜粋確認", proc_bad.stdout)
            self.assertIn("AI防衛語_資料読取", proc_bad.stdout)
            self.assertIn("AIラベル_主事例", proc_bad.stdout)

            sample_clean = "本実験では引張試験装置を用いて公称応力を測定した。共有メモを見返すだけでは詳細条件は分からない。\n"
            proc_clean = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(lint_py), "--doc-type", "paper", "--words", str(out_dir)],
                input=sample_clean,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc_clean.returncode, 0, proc_clean.stderr)
            self.assertNotIn("AI目線_", proc_clean.stdout)
            self.assertNotIn("AI防衛語_", proc_clean.stdout)

    def test_review_packet_core_adapters(self):
        ctx = review_packet_core.build_review_context(
            domain="lab-report",
            case_name="Demo",
            round_num=1,
            stage=1,
            adapter="antigravity",
        )
        self.assertEqual(ctx["schema_version"], 2)
        self.assertEqual(ctx["roles"]["author"], "Author")

        ag = review_packet_core.render_adapter_prompt(
            adapter="antigravity",
            body="観点別レビューを実施してください。",
            handoff_rel="review/round-01/HANDOFF.md",
            context_rel="review/round-01/REVIEW_CONTEXT.json",
        )
        self.assertTrue(ag["prompt"].startswith("/swarm "))
        self.assertEqual(ag["filename"], "ANTIGRAVITY_SWARM_PROMPT.txt")

        t3 = review_packet_core.render_adapter_prompt(
            adapter="t3-cross-swarm",
            body="分担検証を実施してください。",
            handoff_rel="review/round-01/HANDOFF.md",
            context_rel="review/round-01/REVIEW_CONTEXT.json",
        )
        self.assertTrue(t3["prompt"].startswith("/cross-swarm "))

        gen = review_packet_core.render_adapter_prompt(
            adapter="generic",
            body="独立査読を実施してください。",
            handoff_rel="review/round-01/HANDOFF.md",
            context_rel="review/round-01/REVIEW_CONTEXT.json",
        )
        self.assertFalse(gen["prompt"].startswith("/swarm"))
        self.assertEqual(gen["filename"], "REVIEW_PROMPT.txt")
