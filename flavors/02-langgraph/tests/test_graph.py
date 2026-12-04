# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""The LangGraph graph (topology A) against synthetic missions and scripted fake models (offline)."""
from __future__ import annotations

import json
import shutil
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START

from _common import RUNTIME_DIR
from vegapunk_langgraph.graph import RECURSION_LIMIT, build_graph, resume, start
from vegapunk_langgraph.model_api import FakeModel
from vegapunk_langgraph.satellite import _core

SHAKA, LILITH, EDISON, PYTHAGORAS, ATLAS, YORK = (
    "punk-01-shaka", "punk-02-lilith", "punk-03-edison", "punk-04-pythagoras", "punk-05-atlas", "punk-06-york",
)
SATELLITES = [SHAKA, LILITH, EDISON, PYTHAGORAS, ATLAS, YORK]
GOAL = "Choose a naming convention for the items in a shared folder."
PROPOSAL = "## Summary\nName each item by date and topic.\n\n## Approach\n1. Date.\n2. Topic.\n\n" \
    "## Alternatives considered\n1. Numbers.\n\n## Assumptions\n- Dates exist.\n\n## Risks\n- Collisions."


def drafts(author: str, rtype: str, content: str = "Short content.", refs=("r-001",), **extra) -> str:
    return json.dumps([{"author": author, "type": rtype, "content": content, "refs": list(refs), **extra}])


FINDING = drafts(PYTHAGORAS, "finding", provenance="internal", sources=[], confidence=0.7)
PROPOSAL_D = drafts(EDISON, "proposal", PROPOSAL, confidence=0.6)
REVISION_D = drafts(EDISON, "revision", "Revised: fixed the issue.", confidence=0.7)
CRITIQUE_BLOCKING = drafts(LILITH, "critique", "Blocking: unclear.", blocking=True)
CRITIQUE_OK = drafts(LILITH, "critique", "No blocking issue.", blocking=False)
VERDICT = drafts(SHAKA, "verdict", "Approved.", verdict="APPROVED", confidence=0.9)
ARTIFACT = drafts(ATLAS, "artifact", "Executed the plan.")
OPS_READY = drafts(YORK, "ops_log", "All done.", ready_to_close=True)
OPS_NOT_READY = drafts(YORK, "ops_log", "Something is missing.", ready_to_close=False)
REFUSAL = drafts(EDISON, "refusal", "I lack the input.", reason="missing_input")


def _no_network(*args, **kwargs):
    raise OSError("network access is not allowed in tests")


class Base(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(socket.socket, "connect", _no_network)
        patcher.start()
        self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.core = _core(RUNTIME_DIR)

    def mission(self, mode: str, **kw) -> Path:
        directory = self.tmp / "mission"
        directory.mkdir(exist_ok=True)
        self.core.actions.init_mission(
            directory, runtime_dir=RUNTIME_DIR, mission_id="mission-20260101-000000", goal=GOAL, mode=mode, **kw
        )
        return directory

    def graph(self, scripts: dict[str, list[str]]):
        self.models = {sid: FakeModel(texts) for sid, texts in scripts.items()}
        return build_graph(self.models, RUNTIME_DIR, InMemorySaver())

    def events(self, directory: Path) -> list[str]:
        lines = (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line)["type"] for line in lines]

    def records(self, directory: Path) -> list[dict]:
        return json.loads((directory / "punk-records.json").read_bytes())["records"]

    def state_bytes(self, directory: Path):
        return (directory / "punk-records.json").read_bytes(), (directory / "events.jsonl").read_bytes()


LIGHT_EVENTS = [
    "mission_started", "record_written", "phase_changed", "satellite_activated",
    "record_written", "satellite_idle", "phase_changed", "satellite_activated",
    "record_written", "satellite_idle", "phase_changed", "mission_completed",
]


class Synthetic(Base):
    def test_g1_light_completes_with_exact_nodes_and_events(self):
        directory = self.mission("light")
        graph = self.graph({EDISON: [PROPOSAL_D], SHAKA: [VERDICT]})
        trace: list[str] = []
        self.assertEqual(start(graph, directory, "t", trace=trace, runtime_dir=RUNTIME_DIR), {"terminal": "completed"})
        self.assertEqual(trace, [EDISON, SHAKA])
        self.assertEqual(self.events(directory), LIGHT_EVENTS)

    def test_g2_standard_with_one_blocking_critique(self):
        directory = self.mission("standard")
        graph = self.graph({
            PYTHAGORAS: [FINDING], EDISON: [PROPOSAL_D, REVISION_D],
            LILITH: [CRITIQUE_BLOCKING, CRITIQUE_OK], SHAKA: [VERDICT],
        })
        trace: list[str] = []
        self.assertEqual(start(graph, directory, "t", trace=trace, runtime_dir=RUNTIME_DIR), {"terminal": "completed"})
        self.assertEqual(trace, [PYTHAGORAS, EDISON, LILITH, EDISON, LILITH, SHAKA])

    def test_g3_full_approval_then_ops_not_ready_then_close(self):
        directory = self.mission("full")
        graph = self.graph({
            PYTHAGORAS: [FINDING], EDISON: [PROPOSAL_D], LILITH: [CRITIQUE_OK], SHAKA: [VERDICT],
            ATLAS: [ARTIFACT], YORK: [OPS_NOT_READY],
        })
        trace: list[str] = []
        first = start(graph, directory, "t", trace=trace, runtime_dir=RUNTIME_DIR)
        self.assertEqual(trace, [PYTHAGORAS, EDISON, LILITH, SHAKA])
        verdict_id = self.records(directory)[-1]["id"]
        self.assertEqual(first, {"interrupt": {
            "kind": "approval", "decisions": ["approve", "abort"], "record_id": verdict_id,
            "phase": "HITL_APPROVAL", "error": None,
        }})
        trace.clear()
        second = resume(graph, "t", {"decision": "approve", "note": "Go ahead."}, trace=trace, runtime_dir=RUNTIME_DIR)
        self.assertEqual(trace, ["stella", ATLAS, YORK])
        ops_id = self.records(directory)[-1]["id"]
        self.assertEqual(second, {"interrupt": {
            "kind": "ops_not_ready", "decisions": ["close", "incomplete", "abort"], "record_id": ops_id,
            "phase": "OPERATIONS", "error": None,
        }})
        approval = next(r for r in self.records(directory) if r["type"] == "approval")
        self.assertEqual(approval["content"], "Approved.\n\nGo ahead.")
        trace.clear()
        self.assertEqual(resume(graph, "t", {"decision": "close"}, trace=trace, runtime_dir=RUNTIME_DIR), {"terminal": "completed"})
        self.assertEqual(trace, ["stella"])
        self.assertEqual(self.events(directory)[-1], "mission_completed")

    def test_g4_refusal_reactivate_runs_the_same_satellite_again(self):
        directory = self.mission("light")
        graph = self.graph({EDISON: [REFUSAL, PROPOSAL_D], SHAKA: [VERDICT]})
        trace: list[str] = []
        first = start(graph, directory, "t", trace=trace, runtime_dir=RUNTIME_DIR)
        self.assertEqual(trace, [EDISON])
        self.assertEqual(first, {"interrupt": {
            "kind": "refusal", "decisions": ["reactivate", "incomplete", "abort"], "record_id": "r-002",
            "phase": "IDEATION", "error": None,
        }})
        trace.clear()
        self.assertEqual(resume(graph, "t", {"decision": "reactivate", "note": "Here is the input."}, trace=trace, runtime_dir=RUNTIME_DIR),
                         {"terminal": "completed"})
        self.assertEqual(trace, ["stella", EDISON, SHAKA])
        self.assertEqual(len(self.models[EDISON].calls), 2)
        notes = [r for r in self.records(directory) if r["type"] == "note"]
        self.assertEqual([n["content"] for n in notes], ["Here is the input."])

    def test_incomplete_and_abort_end_the_mission(self):
        directory = self.mission("light")
        graph = self.graph({EDISON: [REFUSAL]})
        start(graph, directory, "t", runtime_dir=RUNTIME_DIR)
        self.assertEqual(resume(graph, "t", {"decision": "incomplete", "reason": "No input."}, runtime_dir=RUNTIME_DIR), {"terminal": "incomplete"})
        directory2 = self.tmp / "other"
        directory2.mkdir()
        self.core.actions.init_mission(directory2, runtime_dir=RUNTIME_DIR, mission_id="m-2", goal=GOAL, mode="light")
        graph = self.graph({EDISON: [REFUSAL]})
        start(graph, directory2, "u", runtime_dir=RUNTIME_DIR)
        self.assertEqual(resume(graph, "u", {"decision": "abort", "reason": "Stop."}, runtime_dir=RUNTIME_DIR), {"terminal": "aborted"})

    def test_g5_invalid_decision_changes_nothing_and_asks_again(self):
        directory = self.mission("light", hitl_after_verdict=True)
        graph = self.graph({EDISON: [PROPOSAL_D], SHAKA: [VERDICT]})
        first = start(graph, directory, "t", runtime_dir=RUNTIME_DIR)["interrupt"]
        before = self.state_bytes(directory)
        for bad, message in [
            ({"decision": "close"}, "decision 'close' is not allowed here; valid: approve, abort"),
            ({"decision": "reactivate", "note": "x"}, "decision 'reactivate' is not allowed here; valid: approve, abort"),
            ({"note": "x"}, "decision None is not allowed here; valid: approve, abort"),
            ("approve", "decision None is not allowed here; valid: approve, abort"),
        ]:
            again = resume(graph, "t", bad, runtime_dir=RUNTIME_DIR)["interrupt"]
            self.assertEqual(again, {**first, "error": message})
            self.assertEqual(self.state_bytes(directory), before)
        # abort without a reason is rejected by punk_core: still nothing changes
        again = resume(graph, "t", {"decision": "abort"}, runtime_dir=RUNTIME_DIR)["interrupt"]
        self.assertIn("reason", again["error"])
        self.assertEqual(self.state_bytes(directory), before)
        self.assertEqual(resume(graph, "t", {"decision": "approve"}, runtime_dir=RUNTIME_DIR), {"terminal": "completed"})

    def test_g6_resume_does_not_duplicate_effects(self):
        directory = self.mission("light", hitl_after_verdict=True)
        graph = self.graph({EDISON: [PROPOSAL_D], SHAKA: [VERDICT]})
        start(graph, directory, "t", runtime_dir=RUNTIME_DIR)
        before = len(self.records(directory))
        self.assertEqual(resume(graph, "t", {"decision": "approve"}, runtime_dir=RUNTIME_DIR), {"terminal": "completed"})
        self.assertEqual(len(self.records(directory)), before + 1)  # only the approval
        events = self.events(directory)
        self.assertEqual(events.count("hitl_resolved"), 1)
        self.assertEqual(events.count("mission_completed"), 1)
        self.assertIsNone(graph.get_state({"configurable": {"thread_id": "t"}}).values["stella_error"])
        self.assertEqual([len(m.calls) for m in self.models.values()], [1, 1])

    def test_g7_graph_has_the_six_satellites_stella_start_and_end(self):
        graph = self.graph({})
        nodes = set(graph.get_graph().nodes)
        self.assertEqual(nodes, {*SATELLITES, "stella", START, END})

    def test_recursion_limit_is_explicit(self):
        self.assertIsInstance(RECURSION_LIMIT, int)


class Errors(Base):
    def test_missing_model_is_a_clear_error(self):
        directory = self.mission("light")
        graph = self.graph({SHAKA: [VERDICT]})
        with self.assertRaisesRegex(RuntimeError, "no model configured for 'punk-03-edison'"):
            start(graph, directory, "t", runtime_dir=RUNTIME_DIR)

    def test_unknown_satellite_model(self):
        with self.assertRaises(ValueError):
            build_graph({"punk-99-nobody": FakeModel([])}, RUNTIME_DIR, InMemorySaver())

    def test_double_failure_pauses_with_satellite_failed_then_retry_runs_it_again(self):
        directory = self.mission("light")
        before = self.state_bytes(directory)
        graph = self.graph({EDISON: ["nope", "still nope", PROPOSAL_D], SHAKA: [VERDICT]})
        trace: list[str] = []
        first = start(graph, directory, "t", trace=trace, runtime_dir=RUNTIME_DIR)
        self.assertEqual(trace, [EDISON])
        errors = first["interrupt"]["errors"]
        self.assertTrue(errors and all(isinstance(e, str) for e in errors))
        self.assertEqual(first, {"interrupt": {
            "kind": "satellite_failed", "decisions": ["retry", "abort"], "actor": EDISON,
            "errors": errors, "phase": "IDEATION", "error": None,
        }})
        self.assertEqual(self.state_bytes(directory), before)  # the pause writes no event and no record
        trace.clear()
        self.assertEqual(resume(graph, "t", {"decision": "retry"}, trace=trace, runtime_dir=RUNTIME_DIR), {"terminal": "completed"})
        self.assertEqual(trace, ["stella", EDISON, SHAKA])
        self.assertEqual(len(self.models[EDISON].calls), 3)
        self.assertIsNone(graph.get_state({"configurable": {"thread_id": "t"}}).values["engine_pause"])

    def test_satellite_failed_abort_without_reason_is_an_error_and_changes_nothing(self):
        directory = self.mission("light")
        before = self.state_bytes(directory)
        graph = self.graph({EDISON: ["nope", "still nope"]})
        first = start(graph, directory, "t", runtime_dir=RUNTIME_DIR)["interrupt"]
        for bad in ({"decision": "abort"}, {"decision": "abort", "reason": "  "}):
            again = resume(graph, "t", bad, runtime_dir=RUNTIME_DIR)["interrupt"]
            self.assertEqual(again["kind"], "satellite_failed")
            self.assertIn("reason", again["error"])
            self.assertEqual(self.state_bytes(directory), before)
        again = resume(graph, "t", {"decision": "close"}, runtime_dir=RUNTIME_DIR)["interrupt"]
        self.assertEqual(again["error"], "decision 'close' is not allowed here; valid: retry, abort")
        self.assertEqual({**again, "error": None}, first)

    def test_satellite_failed_abort_with_reason_aborts_with_that_reason(self):
        directory = self.mission("light")
        graph = self.graph({EDISON: ["nope", "still nope"]})
        start(graph, directory, "t", runtime_dir=RUNTIME_DIR)
        self.assertEqual(resume(graph, "t", {"decision": "abort", "reason": "Giving up."}, runtime_dir=RUNTIME_DIR), {"terminal": "aborted"})
        doc = json.loads((directory / "punk-records.json").read_bytes())
        self.assertEqual(doc["state"]["status"], "aborted")
        last = json.loads((directory / "events.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(last["payload"]["reason"], "Giving up.")
        self.assertEqual(self.events(directory)[-1], "mission_aborted")
        self.assertEqual(len(self.models[EDISON].calls), 2)

    def test_f6_punk_core_must_come_from_the_runtime_dir(self):
        _core(RUNTIME_DIR)
        other = self.tmp / "runtime-copy"
        shutil.copytree(RUNTIME_DIR, other, ignore=shutil.ignore_patterns("__pycache__"))
        with self.assertRaisesRegex(RuntimeError, "not inside the runtime directory"):
            _core(other)


if __name__ == "__main__":
    unittest.main()
