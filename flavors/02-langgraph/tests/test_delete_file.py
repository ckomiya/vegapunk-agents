# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""delete_file of Atlas and stop_reason in usage/ (offline: synthetic models, no network, no real keys)."""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from _common import RUNTIME_DIR
import test_files
from test_files import call
from test_graph import (
    ARTIFACT, ARTIFACT_2, ATLAS, CRITIQUE_OK, EDISON, FINDING, LILITH, OPS_NOT_READY, OPS_READY, PROPOSAL_D,
    PYTHAGORAS, SHAKA, VERDICT, YORK, Base as GraphBase,
)
from test_lc_adapter import chat
from test_satellite import VALID, Base as SatelliteBase
from test_tools import ACTOR
from vegapunk_langgraph import satellite
from vegapunk_langgraph.graph import build_graph, resume, start
from vegapunk_langgraph.lc_adapter import LangChainChatModel
from vegapunk_langgraph.model_api import FakeModel, ModelReply, ToolCall
from vegapunk_langgraph.runner import usage_summary
from vegapunk_langgraph.satellite import run_satellite
from vegapunk_langgraph.tools import WRITE_MAX_COUNT, FileToolbox, build_toolboxes


class DeleteFile(GraphBase):
    """Reuses the helpers of ``test_files.Files`` without re-running its tests."""

    def setUp(self):
        super().setUp()
        self.ws = self.tmp / "ws"
        self.mdir = self.ws / ".vegapunk" / "missions" / "m1"
        self.mdir.mkdir(parents=True)
        (self.ws / "sub").mkdir()
        self.rw = FileToolbox(self.ws, self.mdir, allow_write=True)
        self.ro = FileToolbox(self.ws, self.mdir, allow_write=False)

    ok = test_files.Files.ok
    err = test_files.Files.err
    trace_write = test_files.Files.trace_write

    def write(self, path, content="x"):
        self.ok(self.rw, "write_file", path=path, content=content)
        self.trace_write(1, path)  # the satellite loop writes this trace; here it is written by hand

    def test_atlas_deletes_its_own_file_and_the_result_names_it(self):
        self.write("out/a.txt")
        self.assertEqual(self.ok(self.rw, "delete_file", path="out/a.txt"), "deleted out/a.txt")
        self.assertFalse((self.ws / "out" / "a.txt").exists())
        self.assertTrue((self.ws / "out").is_dir())  # only the file goes, not its folder

    def test_delete_is_offered_only_to_atlas(self):
        self.assertEqual([s.name for s in self.rw.specs()], ["read_file", "list_files", "write_file", "delete_file"])
        self.assertNotIn("delete_file", [s.name for s in self.ro.specs()])
        boxes = build_toolboxes(self.ws, self.mdir, RUNTIME_DIR)
        offered = {sid: {s.name for s in box.specs()} for sid, box in boxes.items()}
        self.assertEqual([sid for sid, names in offered.items() if "delete_file" in names], [ATLAS])

    def test_delete_is_refused_to_a_toolbox_without_write(self):
        (self.ws / "a.txt").write_text("x")
        self.trace_write(1, "a.txt")
        self.assertEqual(self.err(self.ro, "delete_file", path="a.txt"), "unknown tool: 'delete_file'")
        self.assertTrue((self.ws / "a.txt").exists())

    def test_york_cannot_invoke_delete_through_the_satellite_loop(self):
        d = self.mission("full")
        (self.ws / "a.txt").write_text("x")
        self.trace_write(1, "a.txt")
        york = FakeModel([ModelReply("", (call("delete_file", path="a.txt"),)), OPS_READY])
        models = {PYTHAGORAS: FakeModel([FINDING]), EDISON: FakeModel([PROPOSAL_D]), LILITH: FakeModel([CRITIQUE_OK]),
                  SHAKA: FakeModel([VERDICT]), ATLAS: FakeModel([ARTIFACT]), YORK: york}
        boxes = build_toolboxes(self.ws, d, RUNTIME_DIR)
        graph = build_graph(models, RUNTIME_DIR, InMemorySaver(), toolboxes=boxes)
        start(graph, d, "t", runtime_dir=RUNTIME_DIR)
        resume(graph, "t", {"decision": "approve"}, runtime_dir=RUNTIME_DIR)
        tool_msg = [m for m in york.calls[1][1] if m["role"] == "tool"][0]
        self.assertEqual((tool_msg["content"], tool_msg["is_error"]), ("unknown tool: 'delete_file'", True))
        self.assertTrue((self.ws / "a.txt").exists())

    def test_cannot_delete_a_file_atlas_never_wrote(self):
        (self.ws / "mine.txt").write_text("orig")
        msg = self.err(self.rw, "delete_file", path="mine.txt")
        self.assertIn("was not written by punk-05-atlas in this mission", msg)
        self.assertEqual((self.ws / "mine.txt").read_text(), "orig")

    def test_a_failed_write_or_a_read_does_not_make_a_file_deletable(self):
        (self.ws / "mine.txt").write_text("orig")
        self.trace_write(1, "mine.txt", is_error=True)
        self.trace_write(1, "mine.txt", name="read_file")
        self.err(self.rw, "delete_file", path="mine.txt")
        self.assertTrue((self.ws / "mine.txt").exists())

    def test_cannot_delete_a_file_written_in_another_mission(self):
        other = self.ws / ".vegapunk" / "missions" / "m2"
        other_traces = other / "tools"
        other_traces.mkdir(parents=True)
        row = {"round": 1, "call": {"id": "x", "name": "write_file", "args": {"path": "old.txt", "content": "c"}},
               "result": {"tool_call_id": "x", "content": "r", "is_error": False}}
        (other_traces / "01-punk-05-atlas.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
        (self.ws / "old.txt").write_text("orig")
        self.err(self.rw, "delete_file", path="old.txt")
        self.assertTrue((self.ws / "old.txt").exists())

    def test_cannot_delete_a_file_written_by_another_satellite(self):
        (self.ws / "york.txt").write_text("orig")
        row = {"round": 1, "call": {"id": "x", "name": "write_file", "args": {"path": "york.txt", "content": "c"}},
               "result": {"tool_call_id": "x", "content": "r", "is_error": False}}
        folder = self.mdir / "tools"
        folder.mkdir(exist_ok=True)
        (folder / "01-punk-03-edison.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
        self.err(self.rw, "delete_file", path="york.txt")
        self.assertTrue((self.ws / "york.txt").exists())

    def test_folders_are_rejected(self):
        self.trace_write(1, "sub")  # even if a folder path were in the trace
        msg = self.err(self.rw, "delete_file", path="sub")
        self.assertIn("is a folder", msg)
        self.assertTrue((self.ws / "sub").is_dir())

    def test_missing_file_is_a_clear_error_not_an_exception(self):
        self.trace_write(1, "gone.txt")
        self.assertIn("does not exist", self.err(self.rw, "delete_file", path="gone.txt"))

    def test_paths_outside_the_workspace_are_rejected_by_confine(self):
        outside = self.tmp / "outside.txt"
        outside.write_text("x")
        for path in ("../outside.txt", str(outside), ".vegapunk/missions/m1/tools", "sub/../../outside.txt"):
            self.trace_write(1, path)
            self.assertIn("rejected", self.err(self.rw, "delete_file", path=path))
        self.assertTrue(outside.exists())

    def test_a_link_that_escapes_the_workspace_is_rejected(self):
        outside = self.tmp / "outside.txt"
        outside.write_text("x")
        try:
            os.symlink(outside, self.ws / "link.txt")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available here")
        self.trace_write(1, "link.txt")
        self.assertIn("outside the workspace", self.err(self.rw, "delete_file", path="link.txt"))
        self.assertTrue(outside.exists())

    def test_invalid_arguments_are_errors(self):
        for args in ({}, {"path": ""}, {"path": 3}, {"path": "a", "extra": 1}):
            self.assertTrue(self.rw.run(call("delete_file", **args)).is_error, args)

    def test_dot_segments_behave_like_write_file(self):
        self.write("out/Mixed.txt")
        # the same spelling write_file accepts as "the same file" works for delete_file (portable)
        self.assertEqual(self.ok(self.rw, "delete_file", path="./out/../out/Mixed.txt"), "deleted out/Mixed.txt")

    def test_write_file_rejects_a_backslash_on_every_platform(self):
        before = sorted(p.relative_to(self.ws).as_posix() for p in self.ws.rglob("*"))
        msg = self.err(self.rw, "write_file", path="out\\Mixed.txt", content="x")
        self.assertIn("backslash", msg)
        self.assertEqual(sorted(p.relative_to(self.ws).as_posix() for p in self.ws.rglob("*")), before)  # no folder, no file

    def test_delete_file_has_no_backslash_rule(self):
        # delete_file is unchanged: on Windows the backslash is a separator, on POSIX a name character; either way
        # the answer comes from the file system, never from the write_file rejection.
        self.write("out/Mixed.txt")
        result = self.rw.run(call("delete_file", path="out\\Mixed.txt"))
        self.assertNotIn("backslash", result.content)
        self.assertNotIn("rejected", result.content)

    @unittest.skipUnless(os.path.normcase("A") == os.path.normcase("a"), "needs a case-insensitive file system")
    def test_case_insensitive_spelling_behaves_like_write_file(self):
        self.write("out/Mixed.txt")
        self.assertEqual(self.ok(self.rw, "delete_file", path="OUT/MIXED.TXT").lower(), "deleted out/mixed.txt")
        self.assertFalse((self.ws / "out" / "Mixed.txt").exists())

    def test_deletions_do_not_count_in_the_write_cap(self):
        for i in range(WRITE_MAX_COUNT):
            self.write(f"o{i}.txt")
        self.assertIn("write limit", self.err(self.rw, "write_file", path="extra.txt", content="x"))
        for i in range(WRITE_MAX_COUNT):
            self.ok(self.rw, "delete_file", path=f"o{i}.txt")  # 50 deletions after 50 writes: all allowed
        self.assertEqual(self.rw.writes, WRITE_MAX_COUNT)  # deletions did not move the counter either way
        self.assertIn("write limit", self.err(self.rw, "write_file", path="extra.txt", content="x"))

    def test_deleting_first_does_not_use_the_write_budget(self):
        self.write("a.txt")
        for _ in range(60):
            self.err(self.rw, "delete_file", path="a.txt.missing")
        self.ok(self.rw, "delete_file", path="a.txt")
        self.assertEqual(self.rw.writes, 1)

    def test_write_after_delete_is_allowed_and_deleting_it_again_works(self):
        # _written_before is unchanged: a deleted path still counts as written by Atlas in this mission
        self.write("a.txt", "v1")
        self.ok(self.rw, "delete_file", path="a.txt")
        self.assertFalse((self.ws / "a.txt").exists())
        self.assertEqual(self.ok(self.rw, "write_file", path="a.txt", content="v2"), "wrote a.txt (2 bytes)")
        self.assertEqual((self.ws / "a.txt").read_text(), "v2")
        self.ok(self.rw, "delete_file", path="a.txt")

    def test_a_deleted_file_is_not_listed(self):
        self.write("a.txt")
        self.write("b.txt")
        self.ok(self.rw, "delete_file", path="a.txt")
        self.assertEqual(self.ok(self.rw, "list_files"), "b.txt")

    def test_delete_is_traced_like_a_write_and_adds_nothing_else(self):
        d = self.mission("full")
        models = {PYTHAGORAS: FakeModel([FINDING]), EDISON: FakeModel([PROPOSAL_D]), LILITH: FakeModel([CRITIQUE_OK]),
                  SHAKA: FakeModel([VERDICT]), YORK: FakeModel([OPS_READY]),
                  ATLAS: FakeModel([ModelReply("", (
                      call("write_file", path="x.txt", content="1"),
                      ToolCall("c2", "delete_file", {"path": "x.txt"}))), ARTIFACT])}
        graph = build_graph(models, RUNTIME_DIR, InMemorySaver(), toolboxes=build_toolboxes(self.ws, d, RUNTIME_DIR))
        start(graph, d, "t", runtime_dir=RUNTIME_DIR)
        resume(graph, "t", {"decision": "approve"}, runtime_dir=RUNTIME_DIR)
        (trace,) = (d / "tools").glob("*-punk-05-atlas.jsonl")
        rows = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(r["call"]["name"], r["result"]["is_error"]) for r in rows],
                         [("write_file", False), ("delete_file", False)])
        self.assertEqual(rows[1]["call"]["args"], {"path": "x.txt"})
        self.assertEqual(rows[1]["result"]["content"], "deleted x.txt")
        self.assertFalse((self.ws / "x.txt").exists())
        # a deletion writes nothing in usage/ (FakeModel reports no usage) and no extra trace file
        self.assertFalse((d / "usage").exists())
        self.assertEqual(len(list((d / "tools").glob("*-punk-05-atlas.jsonl"))), 1)


class ReworkWithDelete(GraphBase):
    def test_rework_atlas_deletes_the_extra_file_then_ready_completes(self):
        ws = self.tmp / "ws"
        d = self.mission("full")
        atlas = FakeModel([
            ModelReply("", (call("write_file", path="out/report.md", content="# r"),
                            ToolCall("c2", "write_file", {"path": "out/extra.md", "content": "oops"}))),
            ARTIFACT,
            ModelReply("", (call("delete_file", path="out/extra.md"),)),
            ARTIFACT_2,
        ])
        york = FakeModel([OPS_NOT_READY, OPS_READY])
        models = {PYTHAGORAS: FakeModel([FINDING]), EDISON: FakeModel([PROPOSAL_D]), LILITH: FakeModel([CRITIQUE_OK]),
                  SHAKA: FakeModel([VERDICT]), ATLAS: atlas, YORK: york}
        graph = build_graph(models, RUNTIME_DIR, InMemorySaver(), toolboxes=build_toolboxes(ws, d, RUNTIME_DIR))
        start(graph, d, "t", runtime_dir=RUNTIME_DIR)
        pause = resume(graph, "t", {"decision": "approve"}, runtime_dir=RUNTIME_DIR)["interrupt"]
        self.assertEqual(pause["kind"], "ops_not_ready")
        self.assertTrue((ws / "out" / "extra.md").exists())
        self.assertEqual(resume(graph, "t", {"decision": "rework"}, runtime_dir=RUNTIME_DIR), {"terminal": "completed"})
        self.assertFalse((ws / "out" / "extra.md").exists())
        self.assertEqual((ws / "out" / "report.md").read_text(), "# r")
        self.assertEqual([r["type"] for r in self.records(d)].count("artifact"), 2)
        # Atlas was offered delete_file in both passes; its second pass is traced in a second trace file
        self.assertTrue(all("delete_file" in [s.name for s in c[2]] for c in atlas.calls))
        traces = sorted((d / "tools").glob("*-punk-05-atlas.jsonl"))
        self.assertEqual(len(traces), 2)
        last = [json.loads(line) for line in traces[-1].read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(r["call"]["name"], r["result"]["is_error"]) for r in last], [("delete_file", False)])


def chat_reply(**meta):
    return LangChainChatModel(chat(AIMessage(content="a", response_metadata=meta))).complete(
        "s", [{"role": "user", "content": "u"}])


class StopReason(SatelliteBase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(satellite.MAX_TOOL_ROUNDS, {ACTOR: 1})
        patcher.start()
        self.addCleanup(patcher.stop)

    def log(self):
        (path,) = (self.dir / "usage").glob("*.jsonl")
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def test_model_reply_with_and_without_stop_reason(self):
        self.assertIsNone(ModelReply("t").stop_reason)
        self.assertEqual(ModelReply("t", (), None, "max_tokens").stop_reason, "max_tokens")

    def test_fake_model_default_is_none(self):
        self.assertIsNone(FakeModel(["x"]).complete("s", []).stop_reason)

    def test_adapter_reads_anthropic_stop_reason(self):
        self.assertEqual(chat_reply(stop_reason="max_tokens").stop_reason, "max_tokens")
        self.assertEqual(chat_reply(stop_reason="end_turn", finish_reason="length").stop_reason, "end_turn")

    def test_adapter_reads_openai_style_finish_reason(self):
        self.assertEqual(chat_reply(finish_reason="length").stop_reason, "length")

    def test_adapter_without_a_known_key_gives_none(self):
        self.assertIsNone(chat_reply().stop_reason)
        self.assertIsNone(chat_reply(done_reason="stop").stop_reason)
        self.assertIsNone(chat_reply(stop_reason=None).stop_reason)

    def test_stop_reason_is_stored_as_the_provider_reports_it(self):
        self.assertEqual(chat_reply(stop_reason="Some-Odd_Value").stop_reason, "Some-Odd_Value")

    def test_usage_lines_carry_stop_reason_and_the_reader_still_reads_them(self):
        def reply(text, n, reason):
            return ModelReply(text, (), {"model": "m-1", "usage": {"input_tokens": n, "output_tokens": 1}}, reason)

        model = FakeModel([ModelReply("", (ToolCall("c1", "echo", {}),),
                                      {"model": "m-1", "usage": {"input_tokens": 1, "output_tokens": 1}}, "tool_use"),
                           reply(VALID, 2, "max_tokens")])
        from test_tools import EchoBox
        run_satellite(self.dir, model, RUNTIME_DIR, EchoBox())
        self.assertEqual([(l["kind"], l["stop_reason"]) for l in self.log()],
                         [("main", "tool_use"), ("tool_round", "max_tokens")])
        summary = usage_summary(self.dir)
        self.assertEqual(summary["total"]["input_tokens"], 3)
        self.assertEqual(summary["total"]["calls"], 2)
        self.assertNotIn("stop_reason", summary["total"])

    def test_old_lines_without_the_field_are_still_read(self):
        folder = self.dir / "usage"
        folder.mkdir()
        old = {"call": 0, "kind": "main", "model": "m", "usage": {"input_tokens": 4, "output_tokens": 1, "total_tokens": 5}}
        new = {**old, "stop_reason": "end_turn"}
        (folder / "01-punk-03-edison.jsonl").write_text(json.dumps(old) + "\n" + json.dumps(new) + "\n", encoding="utf-8")
        summary = usage_summary(self.dir)
        self.assertEqual((summary["total"]["calls"], summary["total"]["input_tokens"]), (2, 8))

    def test_no_usage_means_no_line_even_with_a_stop_reason(self):
        run_satellite(self.dir, FakeModel([ModelReply(VALID, (), None, "max_tokens")]), RUNTIME_DIR)
        self.assertFalse((self.dir / "usage").exists())


if __name__ == "__main__":
    unittest.main()
