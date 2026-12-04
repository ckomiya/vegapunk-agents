# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Internal parity: the graph with fake models leaves the same mission on disk as a direct conductor.

The direct conductor in this test calls ``punk_core`` in the order flavor 01's SKILL.md prescribes
(init, save the raw reply to ``drafts/<NN>-<actor>.json``, ``append``, one retry, ``approve``/``decide``),
without the graph and without ``run_satellite``. Only timestamps are normalized.
"""
from __future__ import annotations

import json
import re
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from langgraph.checkpoint.memory import InMemorySaver

from _common import RUNTIME_DIR
from test_graph import (
    ARTIFACT, ATLAS, CRITIQUE_BLOCKING, CRITIQUE_OK, EDISON, FINDING, GOAL, LILITH, OPS_NOT_READY,
    PROPOSAL_D, PYTHAGORAS, REFUSAL, REVISION_D, SHAKA, VERDICT, YORK, _no_network,
)
from vegapunk_langgraph.graph import build_graph, resume, start
from vegapunk_langgraph.model_api import FakeModel
from vegapunk_langgraph.satellite import _core

MISSION_ID = "mission-20260101-000000"
BAD = "this is not a JSON array of drafts"
SCRIPTS = {
    PYTHAGORAS: [FINDING],
    EDISON: [BAD, REFUSAL, PROPOSAL_D, REVISION_D],  # rejected, then the retry is a refusal; reactivated; revision
    LILITH: [CRITIQUE_BLOCKING, CRITIQUE_OK],
    SHAKA: [VERDICT],
    ATLAS: [ARTIFACT],
    YORK: [OPS_NOT_READY],
}
DECISIONS = [  # Stella's answers, in the order the pauses come
    {"decision": "reactivate", "note": "Here is the input."},
    {"decision": "approve", "note": "Go ahead."},
    {"decision": "close"},
]
TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)$")


def normalize(value):
    if isinstance(value, dict):
        return {k: normalize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [normalize(v) for v in value]
    if isinstance(value, str) and TIMESTAMP.match(value):
        return "<timestamp>"
    return value


def snapshot(directory: Path) -> dict:
    doc = json.loads((directory / "punk-records.json").read_bytes())
    events = [json.loads(line) for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]

    def tree(sub: str) -> dict[str, bytes]:
        folder = directory / sub
        return {p.name: p.read_bytes() for p in sorted(folder.iterdir())} if folder.is_dir() else {}

    return {"records": normalize(doc), "events": normalize(events), "drafts": tree("drafts"), "contexts": tree("contexts")}


def init(core, directory: Path) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    return core.actions.init_mission(
        directory, runtime_dir=RUNTIME_DIR, mission_id=MISSION_ID, goal=GOAL, mode="full"
    )


def run_graph(core, directory: Path, scripts: dict[str, list[str]]) -> None:
    init(core, directory)
    graph = build_graph({sid: FakeModel(list(t)) for sid, t in scripts.items()}, RUNTIME_DIR, InMemorySaver())
    out = start(graph, directory, "t", runtime_dir=RUNTIME_DIR)
    for decision in DECISIONS:
        out = resume(graph, "t", decision, runtime_dir=RUNTIME_DIR)
    assert out == {"terminal": "completed"}, out


def run_direct(core, directory: Path, scripts: dict[str, list[str]]) -> None:
    """Follow ``next`` like SKILL.md does; each reply is saved raw under drafts/ before ``append``."""
    scripts = {k: list(v) for k, v in scripts.items()}
    answers = list(DECISIONS)
    nxt = init(core, directory)["next"]
    while True:
        action = nxt["action"]
        if action == "invoke_satellite":
            actor = nxt["actor"]
            number = Path(nxt["context_file"]).name.split("-", 1)[0]
            drafts = directory / "drafts"
            drafts.mkdir(exist_ok=True)
            reply = scripts[actor].pop(0)
            (drafts / f"{number}-{actor}.json").write_bytes(reply.encode("utf-8"))
            try:
                nxt = core.actions.append_drafts(directory, runtime_dir=RUNTIME_DIR, drafts=reply)["next"]
            except core.protocol.EngineError:
                reply = scripts[actor].pop(0)  # the one retry
                (drafts / f"{number}-{actor}-retry.json").write_bytes(reply.encode("utf-8"))
                nxt = core.actions.append_drafts(directory, runtime_dir=RUNTIME_DIR, drafts=reply)["next"]
        elif action == "await_hitl":
            answer = answers.pop(0)
            if answer["decision"] == "approve":
                nxt = core.actions.approve(directory, runtime_dir=RUNTIME_DIR, note=answer.get("note"))["next"]
            else:
                nxt = core.actions.decide(
                    directory, runtime_dir=RUNTIME_DIR, decision=answer["decision"], note=answer.get("note"),
                    reason=answer.get("reason"),
                )["next"]
        else:
            assert action == "completed", nxt
            assert not answers
            return


class Parity(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(socket.socket, "connect", _no_network)
        patcher.start()
        self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.core = _core(RUNTIME_DIR)
        # Contexts embed record timestamps and are compared byte for byte, so the two runs share a frozen clock.
        for module in (self.core.actions, self.core.mission):
            patcher = mock.patch.object(module, "now", lambda: "2026-01-01T00:00:00Z")
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_graph_equals_direct_execution_on_a_full_mission(self):
        run_graph(self.core, self.tmp / "graph" / "mission", SCRIPTS)
        run_direct(self.core, self.tmp / "direct" / "mission", SCRIPTS)
        graph, direct = snapshot(self.tmp / "graph" / "mission"), snapshot(self.tmp / "direct" / "mission")
        # the scenario really exercises what it claims to
        types = [r["type"] for r in graph["records"]["records"]]
        for expected in ("refusal", "note", "critique", "revision", "approval", "ops_log"):
            self.assertIn(expected, types)
        self.assertTrue(any(n.endswith("-punk-03-edison-retry.json") for n in graph["drafts"]))
        self.assertEqual(graph["records"], direct["records"])
        self.assertEqual(graph["events"], direct["events"])
        self.assertEqual(sorted(graph["drafts"]), sorted(direct["drafts"]))
        self.assertEqual(graph["drafts"], direct["drafts"])
        self.assertEqual(sorted(graph["contexts"]), sorted(direct["contexts"]))
        self.assertEqual(graph["contexts"], direct["contexts"])


if __name__ == "__main__":
    unittest.main()
