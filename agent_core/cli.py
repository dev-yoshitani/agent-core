"""CLI dispatcher for `agent-core` / `python -m agent_core` (§4.2)."""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import sys
from pathlib import Path
from typing import Sequence

from agent_core import __version__
from agent_core.api import Report, run_fact, run_profile
from agent_core.verdict import exit_code_for


def _describe_fact_result(res) -> str | None:
    if res.check_id != "text.fact_preservation":
        return None
    if importlib.util.find_spec("agent_core.checks.fact_preservation") is None:
        return None
    mod = importlib.import_module("agent_core.checks.fact_preservation")
    fn = getattr(mod, "describe_result", None)
    return str(fn(res)) if callable(fn) else None


def _format_check_report(report: Report) -> str:
    lines: list[str] = [
        f"Profile: {report.profile}",
        f"Verdict: {report.verdict} (exit {report.exit_code})",
    ]
    for res in report.results:
        line = f"  - [{res.status.upper()}] {res.check_id} ({res.duration_ms}ms)"
        if res.skip_reason:
            line += f" — skipped: {res.skip_reason}"
        lines.append(line)
        summary = _describe_fact_result(res)
        if summary and res.status not in ("skip", "error"):
            lines.append(f"      {summary}")
        for f in res.findings:
            loc_parts: list[str] = []
            if f.file:
                loc_parts.append(f"{f.file}:{f.line}" if f.line is not None else f.file)
            if f.location:
                loc_parts.append(f.location)
            loc = f" ({' / '.join(loc_parts)})" if loc_parts else ""
            lines.append(f"      [{f.severity}] {f.message}{loc}")
            if f.excerpt:
                lines.append(f"        > {f.excerpt}")
    return "\n".join(lines)


def _emit_report(report: Report, *, as_json: bool) -> int:
    if as_json:
        print(json.dumps(report.to_json(), ensure_ascii=False, indent=2))
    elif (
        report.verdict == "ERROR"
        and len(report.results) == 1
        and report.results[0].check_id == "profile"
        and report.results[0].findings
    ):
        print(f"ERROR: {report.results[0].findings[0].message}", file=sys.stderr)
    else:
        print(_format_check_report(report))
    return report.exit_code


def _cmd_check(argv: Sequence[str]) -> int:
    if argv and argv[0] == "fact":
        parser = argparse.ArgumentParser(
            prog="agent-core check fact",
            description="Run text.fact_preservation check between --before and --after files.",
        )
        parser.add_argument("--before", required=True, type=Path, help="Path before editing")
        parser.add_argument("--after", required=True, type=Path, help="Path after editing")
        parser.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")
        args = parser.parse_args(list(argv[1:]))

        report = run_fact(args.before, args.after)
        return _emit_report(report, as_json=args.as_json)

    parser = argparse.ArgumentParser(
        prog="agent-core check",
        description="Run quality checks using a profile, or use `check fact --before <a> --after <b>`.",
    )
    parser.add_argument("--profile", required=True, help="Profile name or TOML path")
    parser.add_argument("paths", nargs="*", type=Path, help="Target files or directories")
    parser.add_argument("--before", type=Path, default=None, help="Optional before path for fact check")
    parser.add_argument("--after", type=Path, default=None, help="Optional after path for fact check")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")
    args = parser.parse_args(list(argv))

    report = run_profile(
        args.profile,
        paths=list(args.paths),
        before=args.before,
        after=args.after,
    )
    return _emit_report(report, as_json=args.as_json)


def _cmd_doctor(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="agent-core doctor",
        description="Diagnose Python, registry, profiles, local config, and portability.",
    )
    parser.add_argument(
        "--repo-only",
        action="store_true",
        help="Validate repository contents without requiring local config or targets",
    )
    parser.add_argument("--config", type=Path, default=None, help="Path to local config.toml")
    parser.add_argument("--registry", type=Path, default=None, help="Path to registry.toml overlay")
    parser.add_argument("--lock", type=Path, default=None, help="Path to registry.lock.toml")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")
    args = parser.parse_args(list(argv))

    if importlib.util.find_spec("agent_core.doctor") is None:
        print("ERROR: doctor module is not implemented yet (WP-D).", file=sys.stderr)
        return exit_code_for("ERROR")

    doctor_mod = importlib.import_module("agent_core.doctor")
    return int(doctor_mod.cli_doctor(args))


def _cmd_skills(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="agent-core skills",
        description="Manage skills via Skill Registry (list / status / lock / sync / rollback).",
    )
    sub = parser.add_subparsers(dest="skills_command")

    p_list = sub.add_parser("list", help="List registered skills, install modes, and lock versions")
    p_list.add_argument("--config", type=Path, default=None)
    p_list.add_argument("--registry", type=Path, default=None)
    p_list.add_argument("--lock", type=Path, default=None)
    p_list.add_argument("--json", action="store_true", dest="as_json")

    p_status = sub.add_parser("status", help="Show diff between lock, source, and targets")
    p_status.add_argument("name", nargs="?", default=None)
    p_status.add_argument("--config", type=Path, default=None)
    p_status.add_argument("--registry", type=Path, default=None)
    p_status.add_argument("--lock", type=Path, default=None)
    p_status.add_argument("--json", action="store_true", dest="as_json")

    p_lock = sub.add_parser("lock", help="Lock current source commit into registry.lock.toml")
    p_lock.add_argument("name", nargs="?", default=None)
    p_lock.add_argument("--allow-dirty", action="store_true")
    p_lock.add_argument("--config", type=Path, default=None)
    p_lock.add_argument("--registry", type=Path, default=None)
    p_lock.add_argument("--lock", type=Path, default=None)

    p_sync = sub.add_parser("sync", help="Sync skills from locked commit (dry-run by default)")
    p_sync.add_argument("name", nargs="?", default=None)
    p_sync.add_argument("--target", choices=["claude", "codex", "antigravity"], default=None)
    p_sync.add_argument("--apply", action="store_true")
    p_sync.add_argument("--force", action="store_true")
    p_sync.add_argument("--config", type=Path, default=None)
    p_sync.add_argument("--registry", type=Path, default=None)
    p_sync.add_argument("--lock", type=Path, default=None)

    p_rb = sub.add_parser("rollback", help="Restore the latest backup for a skill and target")
    p_rb.add_argument("name")
    p_rb.add_argument("--target", required=True, choices=["claude", "codex", "antigravity"])
    p_rb.add_argument("--config", type=Path, default=None)
    p_rb.add_argument("--registry", type=Path, default=None)
    p_rb.add_argument("--lock", type=Path, default=None)

    args = parser.parse_args(list(argv))
    if not args.skills_command:
        parser.print_help()
        return exit_code_for("ERROR")

    if importlib.util.find_spec("agent_core.registry") is None:
        print("ERROR: registry module is not implemented yet (WP-A).", file=sys.stderr)
        return exit_code_for("ERROR")

    reg_mod = importlib.import_module("agent_core.registry")
    return int(reg_mod.cli_skills(args))


def build_root_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-core",
        description=f"Agent Core v{__version__} — Skill Registry and Quality Gate CLI.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=["doctor", "skills", "check"],
        help="Subcommand to run (doctor | skills | check)",
    )
    parser.add_argument(
        "args",
        nargs=argparse.REMAINDER,
        help="Arguments forwarded to the subcommand",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if not raw_args or raw_args[0] in ("-h", "--help"):
        build_root_parser().print_help()
        return 0

    cmd, rest = raw_args[0], raw_args[1:]
    if cmd == "check":
        return _cmd_check(rest)
    if cmd == "doctor":
        return _cmd_doctor(rest)
    if cmd == "skills":
        return _cmd_skills(rest)

    print(f"ERROR: Unknown command: {cmd!r}", file=sys.stderr)
    build_root_parser().print_help(sys.stderr)
    return exit_code_for("ERROR")
