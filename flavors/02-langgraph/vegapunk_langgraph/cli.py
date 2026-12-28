# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Command line of flavor 02 (``vegapunk-lg``): run or resume a mission with Stella's pauses in the terminal.

``run`` creates a mission and executes it, ``resume`` continues one from the disk (a NEW runner: the
disk is the truth, nothing is kept in memory between processes) and ``status`` reads one.
Exit codes: 0 completed, 3 failed, aborted or incomplete, 1 error during the run, 2 bad usage or setup,
130 paused (Ctrl+C or end of input). ``status`` always returns 0.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Callable, TextIO

from vegapunk_langgraph.models import SATELLITES, load_models_file, make_model, resolve_models
from vegapunk_langgraph.runner import (
    DEFAULT_DRAFT_WORDS, DEFAULT_MAX_ITERATIONS, DEFAULT_RESEARCH_ROUNDS, DEFAULT_SEARCH_LIMIT,
    MissionRunner, create_mission, default_runtime_dir, usage_summary,
)
from vegapunk_langgraph.satellite import _core

MODES = ("light", "standard", "full")
NEEDS_NOTE = {"reactivate"}
OPTIONAL_NOTE = {"approve", "rework"}
NEEDS_REASON = {"incomplete", "abort"}


TRUNCATING_STOP_REASONS = ("max_tokens", "length")


def _warn_if_truncated(actor: str, number: str, reply) -> None:
    """Observer of every satellite model call: a warning on stderr when the reply may be cut off."""
    if reply.stop_reason in TRUNCATING_STOP_REASONS:
        print(f"warning: {actor} (invocation {number}) stopped with stop_reason={reply.stop_reason}; "
              "its reply may be truncated", file=sys.stderr)


class _Paused(Exception):
    """Ctrl+C or end of input while waiting for the human."""


class _SetupError(Exception):
    """Bad usage or setup: exit code 2."""


def _default_rework_cycles() -> int:
    return _core(default_runtime_dir()).protocol.DEFAULT_MAX_REWORK_CYCLES


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="vegapunk-lg", description="Run a Vegapunk mission with the LangGraph flavor.")
    sub = ap.add_subparsers(dest="command", required=True)

    models = argparse.ArgumentParser(add_help=False)
    models.add_argument("--models", metavar="M.toml", help="TOML file with a [models] table (default: built-in models)")

    p = sub.add_parser("run", parents=[models], help="create a mission and run it")
    p.add_argument("--workspace", required=True, help="workspace root; missions live in <W>/.vegapunk/missions")
    p.add_argument("--goal-file", required=True, metavar="FILE",
                   help="file holding the goal text, used as given (final line break dropped)")
    p.add_argument("--mode", required=True, choices=MODES)
    p.add_argument("--constraint", action="append")
    p.add_argument("--done-criterion", action="append", metavar="TEXT")
    p.add_argument("--roster", nargs="+", metavar="ID")
    p.add_argument("--max-iterations", type=int, default=DEFAULT_MAX_ITERATIONS)
    p.add_argument("--research-rounds", type=int, default=DEFAULT_RESEARCH_ROUNDS, metavar="N",
                   help=f"max entries into RESEARCH, at least 1 (default: {DEFAULT_RESEARCH_ROUNDS})")
    p.add_argument("--hitl-after-verdict", action="store_true")
    p.add_argument("--draft-words", type=int, default=DEFAULT_DRAFT_WORDS, metavar="N",
                   help=f"approximate max words per draft (default: {DEFAULT_DRAFT_WORDS})")
    p.add_argument("--search-limit", type=int, default=DEFAULT_SEARCH_LIMIT, metavar="N",
                   help=f"max web searches per research round, shared by all Pythagoras calls of that round "
                        f"(default: {DEFAULT_SEARCH_LIMIT})")
    p.add_argument("--max-rework-cycles", type=int, default=None, metavar="N",
                   help="max times stella may send the work back from OPERATIONS to Atlas, at least 0 "
                        f"(default: {_default_rework_cycles()})")
    p.add_argument("--mission-id", help="mission id (default: mission-<UTC date>-<time>)")

    p = sub.add_parser("resume", parents=[models], help="continue a mission from its folder")
    p.add_argument("--workspace", required=True)
    p.add_argument("--mission-dir", required=True)

    p = sub.add_parser("status", help="phase, state, next step and token usage of a mission")
    p.add_argument("--mission-dir", required=True)
    return ap


def _say(output: TextIO, text: str = "") -> None:
    output.write(text + "\n")
    output.flush()


def _ask(input_fn: Callable[[str], str], output: TextIO, prompt: str) -> str:
    output.write(prompt)
    output.flush()
    try:
        return input_fn("")
    except (EOFError, KeyboardInterrupt):
        raise _Paused from None


def _read_goal(path: str) -> str:
    try:
        text = Path(path).read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise _SetupError(f"cannot read goal from {path}: {exc}") from None
    if text.endswith("\r\n"):
        return text[:-2]
    return text[:-1] if text.endswith("\n") else text


def _resume_line(workspace: str, mission_dir: Path | str) -> str:
    return f"Resume with: vegapunk-lg resume --workspace {workspace} --mission-dir {mission_dir}"


def _build_models(args, runtime_dir: Path, roster: list[str], model_factory) -> dict:
    try:
        specs = load_models_file(args.models) if args.models else resolve_models()
    except (OSError, ValueError) as exc:  # TOMLDecodeError is a ValueError
        raise _SetupError(f"cannot load models: {exc}") from None
    built = {}
    for sid in roster:
        if sid not in SATELLITES:
            continue
        try:
            built[sid] = model_factory(specs[sid])
        except Exception as exc:  # a missing extra, a missing key...
            raise _SetupError(f"cannot build the model of {sid} ({specs[sid]}): {type(exc).__name__}: {exc}") from None
    return built


def _print_usage(output: TextIO, mission_dir: Path) -> None:
    usage = usage_summary(mission_dir)
    if not usage["measured"]:
        _say(output, "usage: not measured")
        return
    total = usage["total"]
    _say(output, "usage: " + ", ".join(f"{k}={total[k]}" for k in total))
    for actor, counters in usage["by_actor"].items():
        _say(output, f"  {actor}: " + ", ".join(f"{k}={counters[k]}" for k in counters))


def _show_pause(output: TextIO, payload: dict, mission_dir: Path, runtime_dir: Path) -> None:
    views = _core(runtime_dir).views
    if payload.get("error"):
        _say(output, f"error: {payload['error']}")
    kind = payload["kind"]
    _say(output)
    _say(output, f"== Pause: {kind} (phase {payload.get('phase')}) ==")
    if kind == "satellite_failed":
        _say(output, f"satellite: {payload.get('actor')}")
        for err in payload.get("errors") or []:
            _say(output, f"  - {err}")
    else:
        record_id = payload.get("record_id")
        if record_id:
            shown = views.show_records(mission_dir, runtime_dir=runtime_dir, ids=[record_id])
            _say(output, f"record {record_id}:")
            _say(output, json.dumps(shown["records"][0], indent=2, ensure_ascii=False))
        if kind == "approval":
            _say(output)
            _say(output, views.render_sources(mission_dir, runtime_dir=runtime_dir).rstrip("\n"))
            warning = views.mission_status(mission_dir, runtime_dir=runtime_dir)["next"].get("warning")
            if warning:
                _say(output)
                _say(output, warning)
            if views.load_mission(mission_dir, runtime_dir)[0].final_correction_due():
                _say(output)
                _say(output, "Approving starts the final correction: punk-03-edison applies the points under "
                             "\"Apply at execution\". Your approval covers the verdict, not the corrected text; "
                             "you will see the corrected text at the end.")
    _say(output, f"valid decisions: {', '.join(payload['decisions'])}")


def _ask_decision(payload: dict, input_fn, output: TextIO) -> dict:
    decisions = list(payload["decisions"])
    while True:
        decision = _ask(input_fn, output, "decision> ").strip()
        if decision in decisions:
            break
        _say(output, f"'{decision}' is not valid; choose one of: {', '.join(decisions)}")
    answer: dict = {"decision": decision}
    if decision in NEEDS_NOTE | OPTIONAL_NOTE:
        optional = decision in OPTIONAL_NOTE
        while True:
            note = _ask(input_fn, output, "note (optional)> " if optional else "note (required)> ")
            if note.strip():
                answer["note"] = note
                break
            if optional:
                break
            _say(output, "a note is required for this decision")
    if decision in NEEDS_REASON:
        while True:
            reason = _ask(input_fn, output, "reason (required)> ")
            if reason.strip():
                answer["reason"] = reason
                break
            _say(output, "a reason is required for this decision")
    return answer


def _print_final_report(output: TextIO, mission_dir: Path, runtime_dir: Path) -> None:
    """Write deliverable.md (and answer.md after a final correction) and show where they are."""
    views = _core(runtime_dir).views
    report = views.write_report(mission_dir, runtime_dir=runtime_dir)
    _say(output, f"deliverable: {report['path']}")
    if report.get("answer_path"):
        _say(output)
        _say(output, "== Final revision (after the final correction) ==")
        _say(output, Path(report["answer_path"]).read_bytes().decode("utf-8"))
        _say(output)
        _say(output, f"answer: {report['answer_path']}")
    warning = views.mission_status(mission_dir, runtime_dir=runtime_dir)["next"].get("warning")
    if warning:
        _say(output)
        _say(output, warning)


def _drive(runner: MissionRunner, mission_dir: Path, runtime_dir: Path, input_fn, output: TextIO) -> int:
    result = runner.start()
    while "interrupt" in result:
        payload = result["interrupt"]
        _show_pause(output, payload, mission_dir, runtime_dir)
        decision = _ask_decision(payload, input_fn, output)
        result = runner.resume(decision)
    _say(output)
    _say(output, f"Mission {result['terminal']}.")
    _print_final_report(output, mission_dir, runtime_dir)
    _print_usage(output, mission_dir)
    return 0 if result["terminal"] == "completed" else 3  # failed, aborted and incomplete are not a success


def _execute(args, mission_dir: Path, input_fn, output, model_factory, search_fn) -> int:
    runtime_dir = default_runtime_dir()
    workspace = args.workspace
    try:
        roster = _core(runtime_dir).views.mission_status(mission_dir, runtime_dir=runtime_dir)["roster"]
        models = _build_models(args, runtime_dir, list(roster), model_factory)
    except _SetupError as exc:
        _say(output, f"error: {exc}")
        _say(output, f"The mission is on disk: {mission_dir}")
        return 2
    try:
        runner = MissionRunner(mission_dir, workspace_root=workspace, models=models, search_fn=search_fn,
                               on_reply=_warn_if_truncated)
        return _drive(runner, mission_dir, runtime_dir, input_fn, output)
    except (_Paused, KeyboardInterrupt):
        _say(output)
        _say(output, f"Paused. {_resume_line(workspace, mission_dir)}")
        return 130
    except Exception as exc:
        _say(output, f"error: {exc}")
        _say(output, _resume_line(workspace, mission_dir))
        return 1


def _cmd_run(args, input_fn, output, model_factory, search_fn) -> int:
    runtime_dir = default_runtime_dir()
    goal = _read_goal(args.goal_file)
    if args.models:  # fail before creating anything
        try:
            load_models_file(args.models)
        except (OSError, ValueError) as exc:
            raise _SetupError(f"cannot load models: {exc}") from None
    core = _core(runtime_dir)
    max_rework = args.max_rework_cycles
    if max_rework is not None and max_rework < 0:  # before creating anything
        raise _SetupError("--max-rework-cycles must be an integer >= 0")
    try:
        mission_dir = create_mission(
            Path(args.workspace) / ".vegapunk" / "missions", goal=goal, mode=args.mode,
            max_iterations=args.max_iterations, research_rounds=args.research_rounds,
            search_limit=args.search_limit, draft_words=args.draft_words,
            hitl_after_verdict=args.hitl_after_verdict, roster=args.roster, constraints=args.constraint,
            done_criteria=args.done_criterion, mission_id=args.mission_id, runtime_dir=runtime_dir,
            max_rework_cycles=max_rework,
        )
    except core.protocol.EngineError as exc:
        raise _SetupError("; ".join(exc.errors)) from None
    _say(output, f"Mission created: {mission_dir}")
    return _execute(args, mission_dir, input_fn, output, model_factory, search_fn)


def _cmd_resume(args, input_fn, output, model_factory, search_fn) -> int:
    mission_dir = Path(args.mission_dir)
    if not mission_dir.is_dir():
        raise _SetupError(f"mission folder not found: {mission_dir}")
    return _execute(args, mission_dir, input_fn, output, model_factory, search_fn)


def _cmd_status(args, output) -> int:
    runtime_dir = default_runtime_dir()
    mission_dir = Path(args.mission_dir)
    if not mission_dir.is_dir():
        raise _SetupError(f"mission folder not found: {mission_dir}")
    core = _core(runtime_dir)
    try:
        status = core.views.mission_status(mission_dir, runtime_dir=runtime_dir)
    except core.protocol.EngineError as exc:
        raise _SetupError("; ".join(exc.errors)) from None
    nxt = status["next"]
    _say(output, f"mission: {status['mission_id']}")
    _say(output, f"phase: {status['phase']} (iteration {status['iteration']}/{status['max_iterations']})")
    _say(output, f"status: {status['status']}")
    _say(output, f"rework cycles: {status['rework_cycles_used']}/{status['max_rework_cycles']}")
    detail = nxt.get("kind") or nxt.get("actor") or ""
    _say(output, f"next: {nxt['action']}" + (f" ({detail})" if detail else ""))
    if nxt.get("warning"):
        _say(output, nxt["warning"])
    _print_usage(output, mission_dir)
    return 0


def main(
    argv: list[str] | None = None, *, input_fn: Callable[[str], str] = input, output: TextIO | None = None,
    model_factory: Callable = make_model, search_fn: Callable | None = None,
) -> int:
    if output is None:
        output = sys.stdout
        try:
            output.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:  # --help (0) or a usage error (2)
        return exc.code if isinstance(exc.code, int) else 0
    try:
        if args.command == "run":
            return _cmd_run(args, input_fn, output, model_factory, search_fn)
        if args.command == "resume":
            return _cmd_resume(args, input_fn, output, model_factory, search_fn)
        return _cmd_status(args, output)
    except _SetupError as exc:
        _say(output, f"error: {exc}")
        return 2
