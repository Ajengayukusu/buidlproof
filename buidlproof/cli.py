"""BuidlProof command line.

    buidlproof audit <github-url-or-folder> [--out report.md] [--no-links]
    buidlproof audit <target> --llm          # add the OpenMinion agent summary
    buidlproof sdk-check                     # prove the SDK facade runs (echo provider)

Audits are read-only. The report is the only file written, and a path outside
the workspace asks for approval first.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .audit import audit_target
from .memory import AuditMemory
from .models import ProofReport
from .permissions import ensure_write_allowed
from .report import render_markdown

RULE = "─" * 56


def _summary_block(report: ProofReport) -> str:
    lines = [
        RULE,
        f"  BuidlProof — {report.target_name}",
        RULE,
        f"  Claims checked : {report.total}",
        f"  ✅ PASS         : {report.passed}",
        f"  ❌ FAIL         : {report.failed}",
        f"  ❔ NOT FOUND    : {report.not_found}",
        f"  Score          : {report.score:.0%}",
    ]
    if report.delta is not None and report.delta.changed:
        d = report.delta
        lines.append(
            f"  Delta          : {len(d.fixed)} fixed, {len(d.regressed)} regressed, "
            f"{len(d.added)} added, {len(d.removed)} removed"
        )
    lines.append(RULE)
    return "\n".join(lines)


def cmd_audit(args: argparse.Namespace) -> int:
    memory = AuditMemory(args.memory_dir)
    report = audit_target(args.target, memory=memory, check_links=not args.no_links)
    print(_summary_block(report))
    if args.out:
        out = ensure_write_allowed(args.out, Path.cwd())
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render_markdown(report), encoding="utf-8")
        print(f"  Report written : {out}")
    if args.llm:
        from . import agent as agent_layer

        choice = agent_layer.select_provider()
        print(f"  Provider       : {choice.name} — {choice.reason}")
        if choice.tool_loop:
            from .audit import _Target, find_readme

            with _Target(args.target) as resolved:
                summary = agent_layer.run_llm_audit(str(find_readme(resolved.path)), str(resolved.path))
            print(f"\nAgent summary:\n{summary}")
        elif choice.name == "cortensor-portal":
            print(f"\nPortal summary:\n{agent_layer.run_portal_summary_turn(report)}")
    if args.strict and report.failed:
        return 1
    return 0


def cmd_sdk_check(_args: argparse.Namespace) -> int:
    from . import agent as agent_layer

    print(agent_layer.sdk_echo_check())
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="buidlproof", description="Audit hackathon submission claims against repo evidence.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser("audit", help="Audit a GitHub repo URL or local folder.")
    p_audit.add_argument("target", help="GitHub repo URL or local folder path.")
    p_audit.add_argument("--out", help="Write the Markdown Proof Report to this path.")
    p_audit.add_argument("--no-links", action="store_true", help="Skip live HTTP link checks.")
    p_audit.add_argument("--llm", action="store_true", help="Add the OpenMinion agent layer (needs a provider key).")
    p_audit.add_argument("--strict", action="store_true", help="Exit 1 when any claim FAILs.")
    p_audit.add_argument("--memory-dir", default=".buidlproof-memory", help="Where audit snapshots are kept.")
    p_audit.set_defaults(fn=cmd_audit)

    p_sdk = sub.add_parser("sdk-check", help="Run a real OpenMinion Agent turn on the echo provider.")
    p_sdk.set_defaults(fn=cmd_sdk_check)

    args = parser.parse_args(argv)
    try:
        return args.fn(args)
    except (FileNotFoundError, NotADirectoryError, PermissionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
