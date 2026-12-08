# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Deterministic Punk Records engine for the Claude Code flavor.

Validates satellite drafts, assigns ids, writes punk-records.json and
events.jsonl atomically, and computes the next phase of the mission.

All stdout output is JSON. Errors are JSON with an "errors" list and a
non-zero exit code. Schemas and roles.json are loaded from this script's own
folder, never from core/.

Runtime dependency: jsonschema.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
# Makes punk_core importable even if the interpreter does not put the script's folder on sys.path.
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from punk_core.protocol import (
    DEFAULT_SEARCH_LIMIT,
    DEFAULT_RESEARCH_ROUNDS,
    DEFAULT_MAX_REWORK_CYCLES,
    DRAFT_WORDS,
    DECISIONS,
    MODES,
    EngineError,
)
from punk_core.storage import (
    dump_json,
    atomic_write_all,
    load_runtime_files,
)
from punk_core.drafts import (
    validate_drafts,
)
from punk_core.citations import check_citations
from punk_core.context import (
    ATLAS,
    write_context_file,
    runtime_rules,
    build_context,
    readable_types,
)
from punk_core.mission import load_mission
from punk_core.views import (
    mission_status,
    show_records,
    render_timeline,
    render_sources,
    get_context,
    write_report,
)
from punk_core.actions import (
    approve,
    fail_mission,
    record_note,
    record_flag,
    abort_mission,
    decide,
    append_drafts,
    init_mission,
)


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def emit(obj: dict, code: int = 0) -> int:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    return code


def fail(errors) -> int:
    return emit({"ok": False, "errors": [errors] if isinstance(errors, str) else list(errors)}, 1)


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def check_mission_id(mission_id: str) -> None:
    """Apply the rule init applies to a mission id (the schema's id pattern): a single folder name."""
    pattern = load_runtime_files(HERE)[0]["$defs"]["id"]["pattern"]
    if not re.search(pattern, mission_id):
        raise EngineError(f"invalid --mission-id {mission_id!r}: expected a single folder name matching {pattern}")


def resolve_dir(args) -> Path:
    if args.mission_dir:
        return Path(args.mission_dir)
    if args.mission_id is not None:
        check_mission_id(args.mission_id)
        return Path(".vegapunk") / "missions" / args.mission_id
    raise EngineError("pass --mission-dir or --mission-id")


def cmd_init(args) -> dict:
    mission_id = args.mission_id or datetime.now(timezone.utc).strftime("mission-%Y%m%d-%H%M%S")
    directory = Path(args.mission_dir) if args.mission_dir else Path(".vegapunk") / "missions" / mission_id
    goal = args.goal if args.goal_file is None else lambda: read_note_file(args.goal_file, "goal")
    return init_mission(
        directory, runtime_dir=HERE, mission_id=mission_id, goal=goal, mode=args.mode, roster=args.roster,
        constraints=args.constraint, done_criteria=args.done_criterion, max_iterations=args.max_iterations,
        research_rounds=args.research_rounds, hitl_after_verdict=args.hitl_after_verdict,
        search_limit=args.search_limit, draft_words=args.draft_words,
        max_rework_cycles=args.max_rework_cycles,
    )


def read_draft_text(source: str) -> str:
    try:
        if source == "-":
            return sys.stdin.buffer.read().decode("utf-8-sig")
        return Path(source).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise EngineError(f"cannot read drafts from {source}: {exc}") from None


def cmd_append(args) -> dict:
    return append_drafts(
        resolve_dir(args), runtime_dir=HERE, drafts=lambda: read_draft_text(args.draft_file)
    )


def read_note_file(source: str, kind: str = "note") -> str:
    try:
        text = Path(source).read_bytes().decode("utf-8-sig")  # a BOM at the start is not text
    except (OSError, UnicodeDecodeError) as exc:
        raise EngineError(f"cannot read {kind} from {source}: {exc}") from None
    if text.endswith("\r\n"):  # drop only the final line break of the file
        return text[:-2]
    return text[:-1] if text.endswith("\n") else text


def read_reason(args) -> str:
    """The reason read from --reason-file (the callers use it only when that option was given)."""
    return read_note_file(args.reason_file, "reason")


def cmd_note(args) -> dict:
    text = args.text if args.text is not None else lambda: read_note_file(args.text_file, "note")
    return record_note(resolve_dir(args), runtime_dir=HERE, text=text, refs=args.refs)


def cmd_flag(args) -> dict:
    text = args.text if args.text is not None else lambda: read_note_file(args.text_file, "flag")
    return record_flag(resolve_dir(args), runtime_dir=HERE, text=text, refs=args.refs)


def cmd_approve(args) -> dict:
    return approve(resolve_dir(args), runtime_dir=HERE, note=args.note)


def cmd_decide(args) -> dict:
    note = args.note if args.note_file is None else lambda: read_note_file(args.note_file)
    reason = args.reason if args.reason_file is None else lambda: read_reason(args)
    return decide(
        resolve_dir(args), runtime_dir=HERE, decision=args.decision, note=note, reason=reason,
        reason_from_file=args.reason_file is not None,
    )


def cmd_abort(args) -> dict:
    reason = args.reason if args.reason_file is None else lambda: read_reason(args)
    return abort_mission(
        resolve_dir(args), runtime_dir=HERE, reason=reason, reject_blank=args.reason_file is not None
    )


def cmd_fail(args) -> dict:
    return fail_mission(resolve_dir(args), runtime_dir=HERE, reason=args.reason)


def cmd_status(args) -> dict:
    return mission_status(resolve_dir(args), runtime_dir=HERE)


def cmd_show(args) -> dict:
    return show_records(resolve_dir(args), runtime_dir=HERE, ids=args.ids)


def cmd_report(args) -> dict:
    return write_report(resolve_dir(args), runtime_dir=HERE)


def cmd_timeline(args) -> str:
    return render_timeline(resolve_dir(args), runtime_dir=HERE)


def cmd_sources(args) -> str:
    return render_sources(resolve_dir(args), runtime_dir=HERE)


def read_text_file(source: str) -> str:
    try:
        return Path(source).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise EngineError(f"cannot read {source}: {exc}") from None


def cmd_check_citations(args) -> dict:
    """Read-only: check that the deliverables cite sources a reader can open (rules R1, R2, R3, R4)."""
    if not args.file:
        raise EngineError("pass at least one --file")
    m, _, _ = load_mission(resolve_dir(args), HERE)
    texts = {source: read_text_file(source) for source in args.file}
    return check_citations(
        m.doc["records"], texts, readable_types(m, ATLAS), include_content_urls=args.include_content_urls
    )


def cmd_context(args) -> dict:
    return get_context(
        resolve_dir(args), runtime_dir=HERE, full=args.full, include=args.include, write=args.write
    )


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--mission-dir", help="mission folder (default: .vegapunk/missions/<mission-id>/)")
    common.add_argument("--mission-id", help="mission id; used to locate the default mission folder")

    ap = argparse.ArgumentParser(description="Deterministic Punk Records engine (JSON in, JSON out).")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", parents=[common], help="create a mission")
    goal_src = p.add_mutually_exclusive_group(required=True)
    goal_src.add_argument("--goal")
    goal_src.add_argument("--goal-file", metavar="FILE",
                          help="file holding the goal text, used as given (final line break dropped)")
    p.add_argument("--constraint", action="append")
    p.add_argument("--done-criterion", action="append", metavar="TEXT")
    p.add_argument("--mode", required=True, choices=MODES)
    p.add_argument("--roster", nargs="+", metavar="ID")
    p.add_argument("--max-iterations", type=int, default=2)
    p.add_argument("--research-rounds", type=int, default=DEFAULT_RESEARCH_ROUNDS, metavar="N",
                   help="max entries into RESEARCH, at least 1 (default: 1)")
    p.add_argument("--hitl-after-verdict", action="store_true")
    p.add_argument("--max-rework-cycles", type=int, default=DEFAULT_MAX_REWORK_CYCLES, metavar="N",
                   help=f"max times Stella can send the work back to Atlas from an ops_not_ready pause, at least 0 (default: {DEFAULT_MAX_REWORK_CYCLES})")
    p.add_argument("--draft-words", type=int, default=DRAFT_WORDS, metavar="N",
                   help="approximate max words per draft (default: 250)")
    p.add_argument("--search-limit", type=int, default=DEFAULT_SEARCH_LIMIT, metavar="N",
                   help="max web searches per satellite call (default: 3)")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("append", parents=[common], help="append satellite record drafts")
    p.add_argument("--draft-file", required=True, help="JSON array file, or '-' for stdin")
    p.set_defaults(func=cmd_append)

    p = sub.add_parser("note", parents=[common], help="record Stella's own words as a note")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--text", help="note text, recorded as given")
    src.add_argument("--text-file", help="file holding the note text (final line break dropped)")
    p.add_argument("--refs", nargs="+", action="extend", metavar="ID", help="records the note refers to")
    p.set_defaults(func=cmd_note)

    p = sub.add_parser("flag", parents=[common], help="record Stella's flag on suspect records")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--text", help="why the records are suspect, recorded as given")
    src.add_argument("--text-file", help="file holding the flag text (final line break dropped)")
    p.add_argument("--refs", nargs="+", action="extend", required=True, metavar="ID", help="the suspect records")
    p.set_defaults(func=cmd_flag)

    p = sub.add_parser("approve", parents=[common], help="Stella approves at HITL_APPROVAL")
    p.add_argument("--note")
    p.set_defaults(func=cmd_approve)

    p = sub.add_parser("decide", parents=[common], help="Stella decides at a refusal or ops_not_ready pause")
    p.add_argument("--decision", required=True, choices=DECISIONS)
    src = p.add_mutually_exclusive_group()
    src.add_argument("--note", help="reactivate or rework: what was missing or how to proceed, recorded as given")
    src.add_argument("--note-file", metavar="FILE", help="reactivate or rework: file holding the note text")
    why = p.add_mutually_exclusive_group()
    why.add_argument("--reason", help="incomplete: why the mission ends here")
    why.add_argument("--reason-file", metavar="FILE",
                     help="incomplete: file holding the reason (final line break dropped)")
    p.set_defaults(func=cmd_decide)

    p = sub.add_parser("abort", parents=[common], help="Stella aborts the mission")
    why = p.add_mutually_exclusive_group(required=True)
    why.add_argument("--reason", help="why the mission is cancelled")
    why.add_argument("--reason-file", metavar="FILE",
                     help="file holding the reason (final line break dropped)")
    p.set_defaults(func=cmd_abort)

    p = sub.add_parser("fail", parents=[common], help="mark an unrecoverable failure")
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_fail)

    p = sub.add_parser("status", parents=[common], help="show phase, roster, next actor and records")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("context", parents=[common], help="print the context for the active satellite (read-only)")
    p.add_argument("--full", action="store_true", help="pass every record the satellite may read")
    p.add_argument("--include", nargs="+", action="extend", metavar="ID",
                   help="also pass these records (e.g. to answer a note asking for context)")
    p.add_argument("--write", action="store_true",
                   help="write the context to contexts/<NN>-<satellite>-include.json and print only its path and sha256")
    p.set_defaults(func=cmd_context)

    p = sub.add_parser("show", parents=[common], help="print full records by id, in the order requested (read-only)")
    p.add_argument("ids", nargs="+", metavar="ID")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("timeline", parents=[common], help="print the mission history as Markdown, grouped by satellite (read-only)")
    p.set_defaults(func=cmd_timeline)

    p = sub.add_parser("sources", parents=[common], help="print the provenance and sources of every finding as Markdown (read-only)")
    p.set_defaults(func=cmd_sources)

    p = sub.add_parser("check-citations", parents=[common],
                       help="check that deliverable files cite sources a reader can open; exit 1 if a rule fails (read-only)")
    p.add_argument("--file", action="append", metavar="PATH",
                   help="a deliverable file (repeat it for each file; all are checked as one set)")
    p.add_argument("--include-content-urls", action="store_true",
                   help="also count the URLs written in the findings' content as their sources (for missions whose findings carry their URLs only there)")
    p.set_defaults(func=cmd_check_citations)

    p = sub.add_parser("report", parents=[common], help="write deliverable.md for a finished mission or a refusal or ops_not_ready pause")
    p.set_defaults(func=cmd_report)
    return ap


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", newline="\n")
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # --help or argparse usage errors
        if exc.code in (0, None):
            return 0
        return fail("invalid arguments (see --help)")
    try:
        result = args.func(args)
        if isinstance(result, str):  # Markdown output (timeline, sources)
            sys.stdout.write(result)
            return 0
        return emit(result, 0 if result.get("ok", True) else 1)
    except EngineError as exc:
        return fail(exc.errors)
    except Exception as exc:  # never leave a traceback on stdout consumers
        return fail(f"unexpected error: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    sys.exit(main())
