# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""The LangGraph graph of flavor 02 (topology A): one node per satellite plus ``stella``.

The graph holds no phase logic. A single ``route`` re-reads ``mission_status`` from disk and
translates ``next`` into a node name; ``punk_core`` decides everything else. The ``stella`` node
pauses with ``interrupt`` and applies the human decision through ``punk_core``.

A satellite whose two attempts were both rejected does not raise: the node records an
``engine_pause`` of kind ``satellite_failed`` in the graph state and ``route`` sends it to ``stella``,
who may ``retry`` (the same satellite runs again, as the disk says) or ``abort``. As in flavor 01
this pause writes no event and no record: it lives only in the graph state, so if the process dies
the satellite is invoked again on resume.

The ``rework`` decision at an ``ops_not_ready`` pause needs no special code here: ``decide`` moves the
mission OPERATIONS -> EXECUTION, ``route`` reads ``next`` from disk (Atlas), then York checks again and
``route`` lands on the pause again (with ``rework`` only while cycles remain) or on the end.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from vegapunk_langgraph.model_api import ChatModel, ModelReply, Toolbox
from vegapunk_langgraph.satellite import MAX_TOOL_ROUNDS, _core, run_satellite

STELLA = "stella"
RECURSION_LIMIT = 200  # explicit; a whole full-mode mission is far below this


class State(TypedDict):
    mission_dir: str
    stella_error: str | None
    engine_pause: dict | None  # {"kind": "satellite_failed", "actor", "errors"} or None


def _satellite_ids(runtime_dir: Path) -> list[str]:
    roles = json.loads((Path(runtime_dir) / "roles.json").read_text(encoding="utf-8"))
    return [rid for rid in roles if rid.startswith("punk-")]  # roles.json also has $comment/_generated/stella


def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}


def build_graph(
    models: dict[str, ChatModel], runtime_dir: Path, checkpointer: Any,
    toolboxes: dict[str, Toolbox] | None = None, on_reply: Callable[[str, str, ModelReply], None] | None = None,
):
    """Compile the graph. ``models`` maps satellite ids to models; a missing one fails when routed to.
    ``toolboxes`` optionally maps satellite ids to the tools that satellite may use. ``on_reply`` is passed to
    ``run_satellite`` (an observer of every model call; off by default)."""
    toolboxes = dict(toolboxes or {})
    runtime_dir = Path(runtime_dir)
    satellites = _satellite_ids(runtime_dir)
    unknown = sorted(set(models) - set(satellites))
    if unknown:
        raise ValueError(f"models given for unknown satellites: {unknown}")
    unknown_tb = sorted(set(toolboxes) - set(satellites))
    if unknown_tb:
        raise ValueError(f"toolboxes given for unknown satellites: {unknown_tb}")

    no_tools = sorted(sid for sid in toolboxes if MAX_TOOL_ROUNDS.get(sid, 0) <= 0)
    if no_tools:
        raise ValueError(f"toolboxes given for satellites that have no tool rounds: {no_tools}")

    def status_of(state: State) -> dict:
        core = _core(runtime_dir)
        return core.views.mission_status(Path(state["mission_dir"]), runtime_dir=runtime_dir)

    def next_of(state: State) -> dict:
        return status_of(state)["next"]

    def route(state: State) -> str:
        if state.get("engine_pause") is not None:
            return STELLA
        info = next_of(state)
        action = info["action"]
        if action == "invoke_satellite":
            actor = info["actor"]
            if actor not in models:
                raise RuntimeError(f"no model configured for {actor!r} (models given: {sorted(models)})")
            return actor
        if action == "await_hitl":
            return STELLA
        return END  # completed | incomplete | failed | aborted

    def make_satellite(sid: str):
        def node(state: State) -> dict:
            result = run_satellite(Path(state["mission_dir"]), models[sid], runtime_dir, toolboxes.get(sid), on_reply)
            if result.get("failed"):
                pause = {"kind": "satellite_failed", "actor": result["actor"], "errors": list(result["errors"])}
                return {"stella_error": None, "engine_pause": pause}
            return {"stella_error": None, "engine_pause": None}

        return node

    def engine_pause_node(state: State, pause: dict) -> dict:
        decisions = ["retry", "abort"]
        resume = interrupt(
            {
                "kind": "satellite_failed", "decisions": decisions, "actor": pause["actor"],
                "errors": list(pause["errors"]), "phase": status_of(state)["phase"],
                "error": state.get("stella_error"),
            }
        )
        decision = resume.get("decision") if isinstance(resume, dict) else None
        if decision not in decisions:
            return {"stella_error": f"decision {decision!r} is not allowed here; valid: {', '.join(decisions)}"}
        if decision == "retry":
            return {"stella_error": None, "engine_pause": None}
        core = _core(runtime_dir)
        try:
            core.actions.abort_mission(
                Path(state["mission_dir"]), runtime_dir=runtime_dir, reason=resume.get("reason") or "", reject_blank=True
            )
        except core.protocol.EngineError as exc:
            return {"stella_error": "; ".join(exc.errors)}
        return {"stella_error": None, "engine_pause": None}

    def stella(state: State) -> dict:
        if state.get("engine_pause") is not None:
            return engine_pause_node(state, state["engine_pause"])
        info = next_of(state)  # read-only: nothing with effects before the interrupt
        if info["action"] != "await_hitl":
            raise RuntimeError(f"stella node reached without a pending pause (next: {info})")
        decisions = list(info["decisions"])
        resume = interrupt(
            {
                "kind": info["kind"],
                "decisions": decisions,
                "record_id": info.get("record_id"),
                "phase": info["phase"],
                "error": state.get("stella_error"),
            }
        )
        core = _core(runtime_dir)
        directory = Path(state["mission_dir"])
        decision = resume.get("decision") if isinstance(resume, dict) else None
        if decision not in decisions:
            return {"stella_error": f"decision {decision!r} is not allowed here; valid: {', '.join(decisions)}"}
        note, reason = resume.get("note"), resume.get("reason")
        try:
            if decision == "approve":
                core.actions.approve(directory, runtime_dir=runtime_dir, note=note)
            elif decision == "abort":
                core.actions.abort_mission(directory, runtime_dir=runtime_dir, reason=reason or "", reject_blank=True)
            else:  # reactivate | rework | incomplete | close
                core.actions.decide(directory, runtime_dir=runtime_dir, decision=decision, note=note, reason=reason)
        except core.protocol.EngineError as exc:
            return {"stella_error": "; ".join(exc.errors)}
        return {"stella_error": None}

    builder = StateGraph(State)
    targets = {name: name for name in [*satellites, STELLA, END]}
    for sid in satellites:
        builder.add_node(sid, make_satellite(sid))
    builder.add_node(STELLA, stella)
    builder.add_conditional_edges(START, route, targets)
    for name in [*satellites, STELLA]:
        builder.add_conditional_edges(name, route, targets)
    return builder.compile(checkpointer=checkpointer)


def _run(graph, graph_input: Any, thread_id: str, runtime_dir: Path, trace: list[str] | None) -> dict:
    payload = None
    for chunk in graph.stream(graph_input, _config(thread_id), stream_mode="updates"):
        for name, value in chunk.items():
            if name == "__interrupt__":
                payload = value[0].value
            elif trace is not None:
                trace.append(name)
    if payload is not None:
        return {"interrupt": payload}
    runtime_dir = Path(runtime_dir)
    state = graph.get_state(_config(thread_id)).values
    status = _core(runtime_dir).views.mission_status(Path(state["mission_dir"]), runtime_dir=runtime_dir)
    return {"terminal": status["status"]}


def start(graph, mission_dir: Path | str, thread_id: str, *, runtime_dir: Path, trace: list[str] | None = None) -> dict:
    """Run from the mission's ``next``. Returns ``{"interrupt": payload}`` or ``{"terminal": status}``.

    ``trace``, if given, receives the names of the nodes that ran, in order.
    """
    return _run(graph, {"mission_dir": str(mission_dir), "stella_error": None, "engine_pause": None}, thread_id, runtime_dir, trace)


def resume(graph, thread_id: str, decision: dict, *, runtime_dir: Path, trace: list[str] | None = None) -> dict:
    """Answer the pending interrupt with ``{"decision", "note"?, "reason"?}``; same return as ``start``."""
    return _run(graph, Command(resume=decision), thread_id, runtime_dir, trace)
