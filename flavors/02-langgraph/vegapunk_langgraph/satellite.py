# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Run one satellite invocation against Punk Records (no graph).

Mirrors the invoke_satellite step of flavor 01's SKILL.md: the context goes to the
model, the raw reply is saved under ``drafts/`` and appended; one retry if rejected.
"""
from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path
from types import SimpleNamespace

from vegapunk_langgraph.model_api import ChatModel
from vegapunk_langgraph.prompt import (
    build_retry_message,
    build_user_message,
    compose_system_prompt,
)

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


def _context_for(core: SimpleNamespace, mission_dir: Path, runtime_dir: Path, next_info: dict) -> tuple[Path, str]:
    """(context file, its NN). Reuses the file the last action wrote if it is this actor's and unchanged.

    ``mission_status`` does not write a context, so ``next`` has no ``context_file``: the file written
    by the previous ``init``/``append`` is found on disk. If it is missing, stale or already used by a
    draft, a new one is written (never overwriting), which keeps NN in step with flavor 01.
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
        if who == actor and path.read_bytes() == data and not (mission_dir / "drafts" / f"{number:02d}-{actor}.json").exists():
            return path, f"{number:02d}"
    path, _ = core.context.write_context_file(m, actor, context)
    return path, path.name.split("-", 1)[0]


def _save_draft(mission_dir: Path, name: str, response: str) -> None:
    folder = mission_dir / "drafts"
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / name, "xb") as fh:  # raw reply, never overwriting
        fh.write(response.encode("utf-8"))


def run_satellite(mission_dir: Path, model: ChatModel, runtime_dir: Path) -> dict:
    """Invoke ``next.actor`` once (plus one retry). Returns the ``append`` result, ``next`` untouched
    if it is not an ``invoke_satellite``, or ``{"failed": True, "actor", "errors"}``."""
    mission_dir, runtime_dir = Path(mission_dir), Path(runtime_dir)
    core = _core(runtime_dir)
    next_info = core.views.mission_status(mission_dir, runtime_dir=runtime_dir)["next"]
    if next_info["action"] != "invoke_satellite":
        return next_info
    actor = next_info["actor"]

    context_path, number = _context_for(core, mission_dir, runtime_dir, next_info)
    system = compose_system_prompt(runtime_dir, actor)
    user = {"role": "user", "content": build_user_message(context_path.read_bytes().decode("utf-8"))}

    def attempt(messages: list[dict], name: str):
        response = model.complete(system, messages)
        _save_draft(mission_dir, name, response)
        try:
            return response, core.actions.append_drafts(mission_dir, runtime_dir=runtime_dir, drafts=response), None
        except core.protocol.EngineError as exc:
            return response, None, exc

    response, result, error = attempt([user], f"{number}-{actor}.json")
    if error is None:
        return result
    retry = [
        user,
        {"role": "assistant", "content": response},
        {"role": "user", "content": build_retry_message(error.errors)},
    ]
    _, result, error = attempt(retry, f"{number}-{actor}-retry.json")
    if error is None:
        return result
    return {"failed": True, "actor": actor, "errors": list(error.errors)}
