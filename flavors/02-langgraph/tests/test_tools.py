# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Tool loop of one satellite, its trace, and the graph with toolboxes (offline, synthetic missions)."""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

from langgraph.checkpoint.memory import InMemorySaver

from _common import RUNTIME_DIR
from test_graph import (
    ATLAS, EDISON, FINDING, LILITH, PROPOSAL_D, PYTHAGORAS, SHAKA, VERDICT, CRITIQUE_OK,
    Base as GraphBase,
)
from test_satellite import INVALID, VALID, Base
from vegapunk_langgraph import satellite
from vegapunk_langgraph.graph import build_graph, start
from vegapunk_langgraph.model_api import (
    FakeModel, ModelReply, ToolCall, ToolResult, ToolSpec, Toolbox,
)
from vegapunk_langgraph.satellite import FINAL_ONLY_INSTRUCTION, MAX_TOOL_ROUNDS, run_satellite

ACTOR = "punk-03-edison"
SPEC = ToolSpec("echo", "Echo the text.", {"type": "object", "properties": {"text": {"type": "string"}}})


class EchoBox:
    def __init__(self):
        self.ran: list[ToolCall] = []

    def specs(self):
        return [SPEC]

    def run(self, call):
        self.ran.append(call)
        return ToolResult(call.id, "echo: " + call.args["text"], False)


class RaisingBox(EchoBox):
    def run(self, call):
        self.ran.append(call)
        raise ValueError("boom")


def call(id_, text="hi", name="echo"):
    return ToolCall(id_, name, {"text": text})


def asks(*calls, text=""):
    return ModelReply(text, tuple(calls))


class Loop(Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(satellite.MAX_TOOL_ROUNDS, {ACTOR: 2})
        patcher.start()
        self.addCleanup(patcher.stop)

    def user_message(self):
        context = Path(self.init["next"]["context_file"]).read_bytes().decode("utf-8")
        return {"role": "user", "content": satellite.build_user_message(context)}

    def test_j1_no_toolbox_is_unchanged(self):
        model = FakeModel([VALID])
        result = run_satellite(self.dir, model, RUNTIME_DIR)
        self.assertTrue(result["ok"])
        self.assertEqual(len(model.calls), 1)
        self.assertIsNone(model.calls[0][2])
        self.assertFalse((self.dir / "tools").exists())
        self.assertIsInstance(EchoBox(), Toolbox)

    def test_j2_one_call_exact_messages_and_ids(self):
        box = EchoBox()
        model = FakeModel([asks(call("c-1", "a"), call("c-2", "b"), text="looking"), VALID])
        result = run_satellite(self.dir, model, RUNTIME_DIR, box)
        self.assertTrue(result["ok"])
        self.assertEqual([c.id for c in box.ran], ["c-1", "c-2"])
        user = self.user_message()
        self.assertEqual(model.calls[0][1], [user])
        self.assertEqual(model.calls[1][1], [
            user,
            {"role": "assistant", "content": "looking", "tool_calls": [
                {"id": "c-1", "name": "echo", "args": {"text": "a"}},
                {"id": "c-2", "name": "echo", "args": {"text": "b"}},
            ]},
            {"role": "tool", "tool_call_id": "c-1", "content": "echo: a", "is_error": False},
            {"role": "tool", "tool_call_id": "c-2", "content": "echo: b", "is_error": False},
        ])
        self.assertEqual([c[2] for c in model.calls], [[SPEC], [SPEC]])
        self.assertEqual((self.dir / "drafts" / "01-punk-03-edison.json").read_bytes(), VALID.encode())

    def test_j3_two_rounds(self):
        box = EchoBox()
        model = FakeModel([asks(call("a")), asks(call("b")), VALID])
        self.assertTrue(run_satellite(self.dir, model, RUNTIME_DIR, box)["ok"])
        self.assertEqual([c.id for c in box.ran], ["a", "b"])
        self.assertEqual([m["role"] for m in model.calls[2][1]], ["user", "assistant", "tool", "assistant", "tool"])
        lines = (self.dir / "tools" / "01-punk-03-edison.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(x)["round"] for x in lines], [1, 2])

    def test_j4_budget_used_final_call_without_tools(self):
        box = EchoBox()
        model = FakeModel([asks(call("a")), asks(call("b")), asks(call("c"), text="more"), VALID])
        result = run_satellite(self.dir, model, RUNTIME_DIR, box)
        self.assertTrue(result["ok"])
        self.assertEqual([c.id for c in box.ran], ["a", "b"])
        self.assertEqual(len(model.calls), 4)
        system, messages, tools = model.calls[3]
        self.assertIsNone(tools)
        self.assertEqual(messages[-2:], [
            {"role": "assistant", "content": "more"},
            {"role": "user", "content": FINAL_ONLY_INSTRUCTION},
        ])

    def test_j4_still_calling_fails_and_leaves_records_untouched(self):
        before = self.state_bytes()
        box = EchoBox()
        model = FakeModel([asks(call("a")), asks(call("b")), asks(call("c")), asks(call("d"))])
        result = run_satellite(self.dir, model, RUNTIME_DIR, box)
        self.assertIs(result["failed"], True)
        self.assertEqual(result["actor"], ACTOR)
        self.assertEqual(self.state_bytes(), before)
        self.assertEqual([c.id for c in box.ran], ["a", "b"])
        self.assertIsNone(model.calls[3][2])

    def test_default_budget_is_zero_for_other_actors(self):
        with mock.patch.dict(satellite.MAX_TOOL_ROUNDS, clear=True):
            box = EchoBox()
            model = FakeModel([asks(call("a")), VALID])
            self.assertTrue(run_satellite(self.dir, model, RUNTIME_DIR, box)["ok"])
            self.assertEqual(box.ran, [])
            self.assertIsNone(model.calls[1][2])

    def test_j5_unknown_tool_is_an_error_and_the_loop_goes_on(self):
        box = EchoBox()
        model = FakeModel([asks(call("a", name="nope")), VALID])
        self.assertTrue(run_satellite(self.dir, model, RUNTIME_DIR, box)["ok"])
        tool_msg = model.calls[1][1][2]
        self.assertEqual(tool_msg["tool_call_id"], "a")
        self.assertIs(tool_msg["is_error"], True)
        self.assertIn("nope", tool_msg["content"])
        self.assertEqual(box.ran, [])

    def test_j6_toolbox_exception_becomes_an_error_result(self):
        box = RaisingBox()
        model = FakeModel([asks(call("a")), VALID])
        self.assertTrue(run_satellite(self.dir, model, RUNTIME_DIR, box)["ok"])
        self.assertEqual(model.calls[1][1][2], {
            "role": "tool", "tool_call_id": "a", "content": "ValueError: boom", "is_error": True,
        })

    def test_j7_format_retry_after_tools_keeps_history_and_runs_nothing(self):
        box = EchoBox()
        model = FakeModel([asks(call("a")), INVALID, asks(call("zzz")), ])
        # the retry reply asks for a tool again: no execution, its text (empty) is just rejected
        result = run_satellite(self.dir, model, RUNTIME_DIR, box)
        self.assertIs(result["failed"], True)
        self.assertEqual([c.id for c in box.ran], ["a"])
        first, second, retry = (c[1] for c in model.calls)
        self.assertEqual([m["role"] for m in retry], ["user", "assistant", "tool", "assistant", "user"])
        self.assertEqual(retry[:3], second[:3])
        self.assertEqual(retry[3], {"role": "assistant", "content": INVALID})
        self.assertIsNone(model.calls[2][2])
        self.assertEqual(len((self.dir / "tools" / "01-punk-03-edison.jsonl").read_text().splitlines()), 1)

    def test_j8_trace_content_is_exact(self):
        box = EchoBox()
        model = FakeModel([asks(call("a", "é"), call("b", name="nope")), VALID])
        run_satellite(self.dir, model, RUNTIME_DIR, box)
        raw = (self.dir / "tools" / "01-punk-03-edison.jsonl").read_bytes()
        self.assertEqual(raw, (
            json.dumps({"round": 1, "call": {"id": "a", "name": "echo", "args": {"text": "é"}},
                        "result": {"tool_call_id": "a", "content": "echo: é", "is_error": False}},
                       ensure_ascii=False) + "\n"
            + json.dumps({"round": 1, "call": {"id": "b", "name": "nope", "args": {"text": "hi"}},
                          "result": {"tool_call_id": "b", "content": "unknown tool: 'nope'", "is_error": True}},
                         ensure_ascii=False) + "\n"
        ).encode("utf-8"))
        self.assertEqual([p.name for p in (self.dir / "tools").iterdir()], ["01-punk-03-edison.jsonl"])
        doc = json.loads((self.dir / "punk-records.json").read_bytes())
        self.assertEqual([r["id"] for r in doc["records"]], ["r-001", "r-002"])  # the trace is not a record

    def test_j9_fake_model_records_specs(self):
        model = FakeModel(["a", ModelReply("b", ())])
        model.complete("s", [], [SPEC])
        model.complete("s", [])
        self.assertEqual([c[2] for c in model.calls], [[SPEC], None])


class Budgets(unittest.TestCase):
    def test_tool_round_budgets(self):
        self.assertEqual(MAX_TOOL_ROUNDS, {"punk-04-pythagoras": 12, "punk-05-atlas": 30, "punk-06-york": 15})
        self.assertEqual(FINAL_ONLY_INSTRUCTION,
                         "Tool budget for this invocation is used. Finish now with only the JSON array of record drafts.")


class GraphWithTools(GraphBase):
    def test_j10_graph_with_toolboxes_completes(self):
        directory = self.mission("standard")
        box = EchoBox()
        models = {
            PYTHAGORAS: FakeModel([asks(call("s1")), FINDING]),
            EDISON: FakeModel([PROPOSAL_D]), LILITH: FakeModel([CRITIQUE_OK]), SHAKA: FakeModel([VERDICT]),
        }
        graph = build_graph(models, RUNTIME_DIR, InMemorySaver(), toolboxes={PYTHAGORAS: box})
        self.assertEqual(start(graph, directory, "t", runtime_dir=RUNTIME_DIR), {"terminal": "completed"})
        self.assertEqual([c.id for c in box.ran], ["s1"])
        self.assertTrue(list((directory / "tools").glob("*-punk-04-pythagoras.jsonl")))
        with self.assertRaises(ValueError):
            build_graph(models, RUNTIME_DIR, InMemorySaver(), toolboxes={"punk-99-x": box})


if __name__ == "__main__":
    unittest.main()
