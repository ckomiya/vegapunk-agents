# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Run one satellite invocation against Punk Records (no graph).

Mirrors the invoke_satellite step of flavor 01's SKILL.md: the context goes to the
model, the raw reply is saved under ``drafts/`` and appended; one retry if rejected.
"""
from __future__ import annotations

import importlib
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

from vegapunk_langgraph.model_api import ChatModel, ModelReply, ToolCall, ToolResult, Toolbox
from vegapunk_langgraph.prompt import (
    build_retry_message,
    build_user_message,
    compose_system_prompt,
)

MAX_TOOL_ROUNDS = {"punk-04-pythagoras": 12, "punk-05-atlas": 30, "punk-06-york": 15}  # others: 0
FINAL_ONLY_INSTRUCTION = "Tool budget for this invocation is used. Finish now with only the JSON array of record drafts."

_CONTEXT_NAME = re.compile(r"^(\d+)-(punk-\d\d-[a-z]+)\.json$")


def _core(runtime_dir: Path) -> SimpleNamespace:
    """Import the generated ``punk_core`` that lives inside ``runtime_dir``."""
    path = str(Path(runtime_dir).resolve())
    if path not in sys.path:
        sys.path.insert(0, path)
    loaded = importlib.import_module("punk_core")
    root = Path(runtime_dir).resolve()
    where = Path(loaded.__file__).resolve()
    if root not in where.parents:
        raise RuntimeError(
            f"punk_core was imported from {where}, which is not inside the runtime directory {root}; "
            "a different Punk Records package is already loaded in this process"
        )
    names = {
        "actions": "punk_core.actions",
        "views": "punk_core.views",
        "mission": "punk_core.mission",
        "context": "punk_core.context",
        "storage": "punk_core.storage",
        "protocol": "punk_core.protocol",
    }
    return SimpleNamespace(**{k: importlib.import_module(v) for k, v in names.items()})


def _used(mission_dir: Path, number: int, actor: str) -> bool:
    """A context is used once a draft, a tool trace or a usage log exists for it (a crash mid-invocation leaves one)."""
    name = f"{number:02d}-{actor}"
    return (
        (mission_dir / "drafts" / f"{name}.json").exists()
        or (mission_dir / "tools" / f"{name}.jsonl").exists()
        or (mission_dir / "usage" / f"{name}.jsonl").exists()
    )


def _context_for(core: SimpleNamespace, mission_dir: Path, runtime_dir: Path, next_info: dict) -> tuple[Path, str]:
    """(context file, its NN). Reuses the file the last action wrote if it is this actor's and unchanged.

    ``mission_status`` does not write a context, so ``next`` has no ``context_file``: the file written
    by the previous ``init``/``append`` is found on disk. If it is missing, stale or already used by a
    draft or a tool trace, a new one is written (never overwriting), which keeps NN in step with flavor 01.
    """
    actor = next_info["actor"]
    m, _, _ = core.mission.load_mission(mission_dir, runtime_dir)
    context = core.context.build_context(m, actor, False, [])
    data = core.storage.dump_json(context)
    folder = mission_dir / "contexts"
    found = []
    if folder.is_dir():
        for p in folder.glob("*.json"):
            hit = _CONTEXT_NAME.match(p.name)
            if hit:
                found.append((int(hit[1]), hit[2], p))
    if found:
        number, who, path = max(found)
        if who == actor and path.read_bytes() == data and not _used(mission_dir, number, actor):
            return path, f"{number:02d}"
    path, _ = core.context.write_context_file(m, actor, context)
    return path, path.name.split("-", 1)[0]


def _save_draft(mission_dir: Path, name: str, response: str) -> None:
    folder = mission_dir / "drafts"
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / name, "xb") as fh:  # raw reply, never overwriting
        fh.write(response.encode("utf-8"))


def _run_tool(toolbox: Toolbox, known: set[str], call: ToolCall) -> ToolResult:
    """Execute one call; never raises. The result always carries the call's own id."""
    if call.name not in known:
        return ToolResult(call.id, f"unknown tool: {call.name!r}", True)
    try:
        result = toolbox.run(call)
        return ToolResult(call.id, str(result.content), bool(result.is_error))
    except Exception as exc:  # a toolbox must not raise, but a bug in one must not abort the run
        return ToolResult(call.id, f"{type(exc).__name__}: {exc}", True)


def _trace_line(round_n: int, call: ToolCall, result: ToolResult) -> bytes:
    line = {
        "round": round_n,
        "call": {"id": call.id, "name": call.name, "args": call.args},
        "result": {"tool_call_id": result.tool_call_id, "content": result.content, "is_error": result.is_error},
    }
    return (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8")


def run_satellite(
    mission_dir: Path, model: ChatModel, runtime_dir: Path, toolbox: Toolbox | None = None,
    on_reply: Callable[[str, str, ModelReply], None] | None = None,
) -> dict:
    """Invoke ``next.actor`` once (plus one retry). Returns the ``append`` result, ``next`` untouched
    if it is not an ``invoke_satellite``, or ``{"failed": True, "actor", "errors"}``.

    With a ``toolbox`` the satellite may call tools, up to ``MAX_TOOL_ROUNDS[actor]`` rounds; every call
    is traced in ``tools/NN-<actor>.jsonl`` and the usage of each model call that reports one in
    ``usage/NN-<actor>.jsonl`` (neither is a record or an event). The format retry continues the
    same conversation with no tools and executes none.

    ``on_reply(actor, number, reply)``, if given, is called after every model call of the invocation. It only
    observes: nothing it does changes events, records, ``usage/`` or the flow.
    """
    mission_dir, runtime_dir = Path(mission_dir), Path(runtime_dir)
    core = _core(runtime_dir)
    next_info = core.views.mission_status(mission_dir, runtime_dir=runtime_dir)["next"]
    if next_info["action"] != "invoke_satellite":
        return next_info
    actor = next_info["actor"]

    context_path, number = _context_for(core, mission_dir, runtime_dir, next_info)
    system = compose_system_prompt(runtime_dir, actor)
    user = {"role": "user", "content": build_user_message(context_path.read_bytes().decode("utf-8"))}

    specs = toolbox.specs() if toolbox is not None else None
    known = {s.name for s in specs} if specs is not None else set()
    trace_file = None
    usage_file = None
    calls = 0

    def ask(kind: str, messages: list[dict], tools) -> ModelReply:
        """One model call; its usage (if any) is logged in ``usage/NN-<actor>.jsonl``."""
        nonlocal usage_file, calls
        index, calls = calls, calls + 1
        reply = model.complete(system, messages, tools=tools)
        if on_reply is not None:
            on_reply(actor, number, reply)
        if reply.usage is not None:
            if usage_file is None:
                folder = mission_dir / "usage"
                folder.mkdir(parents=True, exist_ok=True)
                usage_file = open(folder / f"{number}-{actor}.jsonl", "xb")
            line = {"call": index, "kind": kind, "model": reply.usage.get("model"), "usage": reply.usage.get("usage"),
                    "stop_reason": reply.stop_reason}
            usage_file.write((json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8"))
            usage_file.flush()
        return reply

    def trace(round_n: int, call: ToolCall, result: ToolResult) -> None:
        nonlocal trace_file
        if trace_file is None:
            folder = mission_dir / "tools"
            folder.mkdir(parents=True, exist_ok=True)
            trace_file = open(folder / f"{number}-{actor}.jsonl", "xb")
        trace_file.write(_trace_line(round_n, call, result))
        trace_file.flush()

    def converse(messages: list[dict]) -> ModelReply | None:
        """Tool loop. Returns the final reply (no tool calls), or None if the budget was not enough."""
        reply = ask("main", messages, specs)
        if toolbox is None:
            return reply
        limit = MAX_TOOL_ROUNDS.get(actor, 0)
        rounds = 0
        while reply.tool_calls and rounds < limit:
            rounds += 1
            messages.append({
                "role": "assistant", "content": reply.text,
                "tool_calls": [{"id": c.id, "name": c.name, "args": c.args} for c in reply.tool_calls],
            })
            for call in reply.tool_calls:
                result = _run_tool(toolbox, known, call)
                trace(rounds, call, result)
                messages.append({
                    "role": "tool", "tool_call_id": result.tool_call_id,
                    "content": result.content, "is_error": result.is_error,
                })
            reply = ask("tool_round", messages, specs)
        if not reply.tool_calls:
            return reply
        messages.append({"role": "assistant", "content": reply.text})
        messages.append({"role": "user", "content": FINAL_ONLY_INSTRUCTION})
        final = ask("final_only", messages, None)
        return None if final.tool_calls else final

    def attempt(response: str, name: str):
        _save_draft(mission_dir, name, response)
        try:
            return response, core.actions.append_drafts(mission_dir, runtime_dir=runtime_dir, drafts=response), None
        except core.protocol.EngineError as exc:
            return response, None, exc

    try:
        messages = [user]
        reply = converse(messages)
        if reply is None:
            return {
                "failed": True, "actor": actor,
                "errors": ["the model kept calling tools after the tool budget was used"],
            }
        response, result, error = attempt(reply.text, f"{number}-{actor}.json")
        if error is None:
            return result
        retry = messages + [
            {"role": "assistant", "content": response},
            {"role": "user", "content": build_retry_message(error.errors)},
        ]
        retry_reply = ask("retry", retry, None)
        _, result, error = attempt(retry_reply.text, f"{number}-{actor}-retry.json")
        if error is None:
            return result
        return {"failed": True, "actor": actor, "errors": list(error.errors)}
    finally:
        if trace_file is not None:
            trace_file.close()
        if usage_file is not None:
            usage_file.close()
