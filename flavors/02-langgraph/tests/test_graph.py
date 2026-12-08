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
ARTIFACT_2 = drafts(ATLAS, "artifact", "Executed the plan again, fixing what was missing.")
OPS_NOT_READY_2 = drafts(YORK, "ops_log", "Something is still missing.", ready_to_close=False)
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
        # the cap is 0: without cycles left the pause does not offer rework
        directory = self.mission("full", max_rework_cycles=0)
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

    def test_g3b_default_cap_offers_rework_first_at_ops_not_ready(self):
        directory = self.mission("full")  # no cap given: the core default (1)
        graph = self.graph({
            PYTHAGORAS: [FINDING], EDISON: [PROPOSAL_D], LILITH: [CRITIQUE_OK], SHAKA: [VERDICT],
            ATLAS: [ARTIFACT], YORK: [OPS_NOT_READY],
        })
        start(graph, directory, "t", runtime_dir=RUNTIME_DIR)
        second = resume(graph, "t", {"decision": "approve"}, runtime_dir=RUNTIME_DIR)
        ops_id = self.records(directory)[-1]["id"]
        self.assertEqual(second, {"interrupt": {
            "kind": "ops_not_ready", "decisions": ["rework", "close", "incomplete", "abort"], "record_id": ops_id,
            "phase": "OPERATIONS", "error": None,
        }})
        self.assertEqual(resume(graph, "t", {"decision": "close"}, runtime_dir=RUNTIME_DIR), {"terminal": "completed"})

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


FULL_SCRIPTS = {PYTHAGORAS: [FINDING], EDISON: [PROPOSAL_D], LILITH: [CRITIQUE_OK], SHAKA: [VERDICT]}
REWORK_NOTE = "Add the missing part."


class Rework(Base):
    """The ``rework`` decision at an ``ops_not_ready`` pause (spec 0.5.0): OPERATIONS -> EXECUTION."""

    def to_ops_pause(self, directory: Path, **scripts):
        """Run a full mission to its first ops_not_ready pause; returns (graph, that pause)."""
        graph = self.graph({**FULL_SCRIPTS, ATLAS: [ARTIFACT], YORK: [OPS_NOT_READY], **scripts})
        start(graph, directory, "t", runtime_dir=RUNTIME_DIR)
        pause = resume(graph, "t", {"decision": "approve"}, runtime_dir=RUNTIME_DIR)["interrupt"]
        self.assertEqual(pause["kind"], "ops_not_ready")
        return graph, pause

    def raw_events(self, directory: Path) -> list[dict]:
        return [json.loads(l) for l in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]

    def status(self, directory: Path) -> dict:
        return self.core.views.mission_status(directory, runtime_dir=RUNTIME_DIR)

    def atlas_context_records(self, directory: Path) -> dict[str, dict]:
        """The records of the newest context written for Atlas, by id."""
        files = sorted((directory / "contexts").glob("*-punk-05-atlas.json"), key=lambda p: int(p.name.split("-")[0]))
        return {r["id"]: r for r in json.loads(files[-1].read_bytes())["records"]}

    def drop_cap_field(self, directory: Path) -> None:
        path = directory / "punk-records.json"
        doc = json.loads(path.read_bytes())
        del doc["mission"]["max_rework_cycles"]
        path.write_bytes(json.dumps(doc, indent=2, ensure_ascii=False).encode("utf-8"))

    def check_rework_to_completed(self, note):
        directory = self.mission("full")
        graph, pause = self.to_ops_pause(directory, **{ATLAS: [ARTIFACT, ARTIFACT_2], YORK: [OPS_NOT_READY, OPS_READY]})
        self.assertEqual(pause["decisions"], ["rework", "close", "incomplete", "abort"])
        before = len(self.events(directory))
        trace: list[str] = []
        answer = {"decision": "rework", **({"note": note} if note is not None else {})}
        self.assertEqual(resume(graph, "t", answer, trace=trace, runtime_dir=RUNTIME_DIR), {"terminal": "completed"})
        self.assertEqual(trace, ["stella", ATLAS, YORK])  # no new pause: York said ready
        expected = ["hitl_resolved"] + (["record_written"] if note is not None else []) + [
            "phase_changed", "satellite_activated",          # OPERATIONS -> EXECUTION, Atlas
            "record_written", "satellite_idle", "phase_changed", "satellite_activated",  # artifact, -> OPERATIONS, York
            "record_written", "satellite_idle", "phase_changed", "mission_completed",
        ]
        events = self.raw_events(directory)[before:]
        self.assertEqual([e["type"] for e in events], expected)
        self.assertEqual(events[0]["payload"], {"decision": "rework"})
        index = 1
        if note is not None:
            index = 2
            note_event = events[1]
            self.assertEqual((note_event["actor"], note_event["payload"]["record_type"]), ("stella", "note"))
            note_record = next(r for r in self.records(directory) if r["id"] == note_event["payload"]["record_id"])
            self.assertEqual(note_record["content"], note)
            self.assertEqual(note_record["refs"], [pause["record_id"]])  # the ops_log of the pause
        self.assertEqual((events[index]["payload"]["from"], events[index]["payload"]["to"]), ("OPERATIONS", "EXECUTION"))
        self.assertEqual((events[index + 1]["actor"], events[index + 1]["payload"]), (ATLAS, {"phase": "EXECUTION"}))
        self.assertEqual(self.events(directory).count("hitl_requested"), 2)  # approval + the first ops_not_ready only
        status = self.status(directory)
        self.assertEqual((status["rework_cycles_used"], status["max_rework_cycles"]), (1, 1))
        self.assertEqual([r["type"] for r in self.records(directory)].count("artifact"), 2)
        # second pass of Atlas: it receives the ops_log of the pause and, if there is one, Stella's note
        seen = self.atlas_context_records(directory)
        self.assertIn(pause["record_id"], seen)
        self.assertEqual(seen[pause["record_id"]]["type"], "ops_log")
        notes = [r for r in seen.values() if r["type"] == "note"]
        self.assertEqual([n["content"] for n in notes], [note] if note is not None else [])
        self.assertEqual(len(self.models[ATLAS].calls), 2)

    def test_rework_with_note_then_ready_completes_with_exact_events(self):
        self.check_rework_to_completed(REWORK_NOTE)

    def test_rework_without_note_then_ready_completes_with_exact_events(self):
        self.check_rework_to_completed(None)

    def test_rework_with_blank_note_writes_no_note(self):
        directory = self.mission("full")
        graph, _ = self.to_ops_pause(directory, **{ATLAS: [ARTIFACT, ARTIFACT_2], YORK: [OPS_NOT_READY, OPS_READY]})
        resume(graph, "t", {"decision": "rework", "note": "   "}, runtime_dir=RUNTIME_DIR)
        self.assertEqual([r["type"] for r in self.records(directory)].count("note"), 0)  # blank = no note

    def test_york_false_again_asks_the_same_pause_and_cap_1_offers_no_more_rework(self):
        directory = self.mission("full")  # cap 1
        graph, first = self.to_ops_pause(directory, **{ATLAS: [ARTIFACT, ARTIFACT_2], YORK: [OPS_NOT_READY, OPS_NOT_READY_2]})
        trace: list[str] = []
        second = resume(graph, "t", {"decision": "rework"}, trace=trace, runtime_dir=RUNTIME_DIR)["interrupt"]
        self.assertEqual(trace, ["stella", ATLAS, YORK])
        self.assertEqual(second["kind"], "ops_not_ready")
        self.assertNotEqual(second["record_id"], first["record_id"])  # the new ops_log
        self.assertEqual(second["decisions"], ["close", "incomplete", "abort"])
        before = self.state_bytes(directory)
        again = resume(graph, "t", {"decision": "rework"}, runtime_dir=RUNTIME_DIR)["interrupt"]
        self.assertEqual(again, {**second, "error": "decision 'rework' is not allowed here; valid: close, incomplete, abort"})
        self.assertEqual(self.state_bytes(directory), before)
        self.assertEqual(self.status(directory)["rework_cycles_used"], 1)
        self.assertEqual(resume(graph, "t", {"decision": "close"}, runtime_dir=RUNTIME_DIR), {"terminal": "completed"})

    def test_cap_2_offers_rework_again_after_the_first_cycle(self):
        directory = self.mission("full", max_rework_cycles=2)
        graph, _ = self.to_ops_pause(directory, **{
            ATLAS: [ARTIFACT, ARTIFACT_2, ARTIFACT_2], YORK: [OPS_NOT_READY, OPS_NOT_READY_2, OPS_READY]})
        second = resume(graph, "t", {"decision": "rework"}, runtime_dir=RUNTIME_DIR)["interrupt"]
        self.assertEqual(second["decisions"], ["rework", "close", "incomplete", "abort"])
        self.assertEqual(resume(graph, "t", {"decision": "rework", "note": REWORK_NOTE}, runtime_dir=RUNTIME_DIR),
                         {"terminal": "completed"})
        status = self.status(directory)
        self.assertEqual((status["rework_cycles_used"], status["max_rework_cycles"]), (2, 2))

    def test_cap_0_does_not_offer_rework_and_asking_for_it_writes_nothing(self):
        directory = self.mission("full", max_rework_cycles=0)
        graph, pause = self.to_ops_pause(directory)
        self.assertEqual(pause["decisions"], ["close", "incomplete", "abort"])
        before = self.state_bytes(directory)
        again = resume(graph, "t", {"decision": "rework", "note": "x"}, runtime_dir=RUNTIME_DIR)["interrupt"]
        self.assertEqual(again["error"], "decision 'rework' is not allowed here; valid: close, incomplete, abort")
        self.assertEqual(self.state_bytes(directory), before)

    def test_mission_without_the_cap_field_does_not_offer_rework(self):
        directory = self.mission("full")
        self.drop_cap_field(directory)
        self.assertEqual(self.status(directory)["max_rework_cycles"], 0)
        graph, pause = self.to_ops_pause(directory)
        self.assertEqual(pause["decisions"], ["close", "incomplete", "abort"])

    def test_roster_without_atlas_does_not_offer_rework(self):
        roster = [SHAKA, LILITH, EDISON, PYTHAGORAS, YORK]
        directory = self.mission("full", roster=roster)  # cap 1, but nobody to send the work back to
        graph = self.graph({**FULL_SCRIPTS, YORK: [OPS_NOT_READY]})
        start(graph, directory, "t", runtime_dir=RUNTIME_DIR)
        pause = resume(graph, "t", {"decision": "approve"}, runtime_dir=RUNTIME_DIR)["interrupt"]
        self.assertEqual(pause["kind"], "ops_not_ready")
        self.assertEqual(pause["decisions"], ["close", "incomplete", "abort"])
        self.assertEqual(self.status(directory)["max_rework_cycles"], 1)

    def test_note_with_a_decision_that_does_not_take_one_is_rejected_and_writes_nothing(self):
        directory = self.mission("full")
        graph, pause = self.to_ops_pause(directory)
        before = self.state_bytes(directory)
        again = resume(graph, "t", {"decision": "close", "note": "x"}, runtime_dir=RUNTIME_DIR)["interrupt"]
        self.assertEqual(again["error"], "note is only valid with decision reactivate or rework")
        self.assertEqual(self.state_bytes(directory), before)

    def test_atlas_second_pass_without_a_new_artifact_follows_the_existing_failure_path(self):
        # Defined by punk_core + the graph, nothing new: a draft of another type in EXECUTION is rejected,
        # the format retry is rejected too, so the node ends in the satellite_failed pause (no event, no record).
        directory = self.mission("full")
        wrong = drafts(ATLAS, "note", "I did nothing.")
        graph, _ = self.to_ops_pause(directory, **{ATLAS: [ARTIFACT, wrong, wrong, ARTIFACT_2], YORK: [OPS_NOT_READY, OPS_READY]})
        trace: list[str] = []
        failed = resume(graph, "t", {"decision": "rework"}, trace=trace, runtime_dir=RUNTIME_DIR)["interrupt"]
        self.assertEqual(trace, ["stella", ATLAS])
        self.assertEqual((failed["kind"], failed["actor"], failed["phase"]), ("satellite_failed", ATLAS, "EXECUTION"))
        self.assertEqual(failed["decisions"], ["retry", "abort"])
        self.assertEqual(self.status(directory)["next"]["actor"], ATLAS)  # the disk still says: Atlas must write the artifact
        self.assertEqual([r["type"] for r in self.records(directory)].count("artifact"), 1)
        self.assertEqual(resume(graph, "t", {"decision": "retry"}, runtime_dir=RUNTIME_DIR), {"terminal": "completed"})
        self.assertEqual([r["type"] for r in self.records(directory)].count("artifact"), 2)
        self.assertEqual(self.status(directory)["rework_cycles_used"], 1)  # the retry does not spend a cycle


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
