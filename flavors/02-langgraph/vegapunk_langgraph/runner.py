# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""High-level entry points of flavor 02: ``MissionRunner``, ``create_mission`` and ``usage_summary``.

``MissionRunner`` wires the graph, the models and the default toolboxes for one mission directory.
``create_mission`` mirrors ``init`` of flavor 01 (same defaults, same mission id format, same folder),
without importing it. ``usage_summary`` totals the token usage logged in ``usage/*.jsonl``.
"""
from __future__ import annotations

import importlib.resources
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from langgraph.checkpoint.memory import InMemorySaver

from vegapunk_langgraph import graph as _graph
from vegapunk_langgraph.model_api import ChatModel, ModelReply, Toolbox
from vegapunk_langgraph.satellite import _core
from vegapunk_langgraph.tools import build_toolboxes

# Fixed here (not read from punk_core) so that a change in the core defaults shows up in the parity test.
DEFAULT_MAX_ITERATIONS = 2
DEFAULT_RESEARCH_ROUNDS = 1
DEFAULT_SEARCH_LIMIT = 3
DEFAULT_DRAFT_WORDS = 250

_TOKEN_KEYS = ("input_tokens", "output_tokens", "total_tokens")
_COUNTERS = ("calls", *_TOKEN_KEYS, "cache_read", "cache_creation")


def default_runtime_dir() -> Path:
    """The ``runtime/`` folder of the installed package."""
    return Path(str(importlib.resources.files("vegapunk_langgraph").joinpath("runtime")))


class MissionRunner:
    def __init__(
        self,
        mission_dir: Path | str,
        *,
        workspace_root: Path | str,
        models: dict[str, ChatModel],
        runtime_dir: Path | str | None = None,
        toolboxes: dict[str, Toolbox] | None = None,
        search_fn: Callable[[str, int], list[dict]] | None = None,
        thread_id: str | None = None,
        on_reply: Callable[[str, str, ModelReply], None] | None = None,
    ):
        self.mission_dir = Path(mission_dir)
        self.runtime_dir = Path(runtime_dir) if runtime_dir is not None else default_runtime_dir()
        self.thread_id = thread_id or self.mission_dir.name
        if toolboxes is None:
            toolboxes = build_toolboxes(Path(workspace_root), self.mission_dir, self.runtime_dir, search_fn)
        self.graph = _graph.build_graph(models, self.runtime_dir, InMemorySaver(), toolboxes=toolboxes, on_reply=on_reply)

    def start(self) -> dict:
        """Run from the mission's ``next``: ``{"interrupt": payload}`` or ``{"terminal": status}``."""
        return _graph.start(self.graph, self.mission_dir, self.thread_id, runtime_dir=self.runtime_dir)

    def resume(self, decision: dict) -> dict:
        """Answer the pending interrupt; same return as ``start``."""
        return _graph.resume(self.graph, self.thread_id, decision, runtime_dir=self.runtime_dir)

    def status(self) -> dict:
        return _core(self.runtime_dir).views.mission_status(self.mission_dir, runtime_dir=self.runtime_dir)


def create_mission(
    missions_root: Path | str,
    *,
    goal: str,
    mode: str,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    research_rounds: int = DEFAULT_RESEARCH_ROUNDS,
    search_limit: int = DEFAULT_SEARCH_LIMIT,
    draft_words: int = DEFAULT_DRAFT_WORDS,
    hitl_after_verdict: bool = False,
    roster: Sequence[str] | None = None,
    constraints: Sequence[str] | None = None,
    done_criteria: Sequence[str] | None = None,
    mission_id: str | None = None,
    runtime_dir: Path | str | None = None,
    max_rework_cycles: int | None = None,
) -> Path:
    """Create a mission in ``missions_root/<mission_id>`` and return its directory."""
    runtime_dir = Path(runtime_dir) if runtime_dir is not None else default_runtime_dir()
    mission_id = mission_id or datetime.now(timezone.utc).strftime("mission-%Y%m%d-%H%M%S")
    core = _core(runtime_dir)
    if max_rework_cycles is None:  # the default lives in the core, not here
        max_rework_cycles = core.protocol.DEFAULT_MAX_REWORK_CYCLES
    directory = Path(missions_root) / mission_id
    directory.mkdir(parents=True, exist_ok=True)
    core.actions.init_mission(
        directory, runtime_dir=runtime_dir, mission_id=mission_id, goal=goal, mode=mode, roster=roster,
        constraints=constraints, done_criteria=done_criteria, max_iterations=max_iterations,
        research_rounds=research_rounds, hitl_after_verdict=hitl_after_verdict,
        search_limit=search_limit, draft_words=draft_words, max_rework_cycles=max_rework_cycles,
    )
    return directory


def _zeros() -> dict:
    return {key: 0 for key in _COUNTERS}


def _count(target: dict, usage: dict) -> None:
    details = usage.get("input_token_details")
    details = details if isinstance(details, dict) else {}
    target["calls"] += 1
    for key in _TOKEN_KEYS:
        target[key] += int(usage.get(key) or 0)
    target["cache_read"] += int(details.get("cache_read") or 0)
    target["cache_creation"] += int(details.get("cache_creation") or 0)


def usage_summary(mission_dir: Path | str) -> dict:
    """Token usage of a mission by actor, from ``usage/NN-<actor>.jsonl``."""
    files = sorted((Path(mission_dir) / "usage").glob("*.jsonl"))
    by_actor: dict[str, dict] = {}
    total = _zeros()
    for path in files:
        actor = path.stem.split("-", 1)[1] if "-" in path.stem else path.stem
        bucket = by_actor.setdefault(actor, _zeros())
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            usage = json.loads(line).get("usage")
            if not isinstance(usage, dict):
                continue
            _count(bucket, usage)
            _count(total, usage)
    return {"measured": bool(files), "by_actor": by_actor, "total": total}
