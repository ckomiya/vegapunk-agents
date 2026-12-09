# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""FileToolbox (confined read/list/write of Atlas and York), build_toolboxes and default_search's L7 (offline)."""
from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from langgraph.checkpoint.memory import InMemorySaver

from _common import RUNTIME_DIR
from test_graph import (
    ARTIFACT, ATLAS, CRITIQUE_OK, EDISON, FINDING, LILITH, OPS_READY, PROPOSAL_D, PYTHAGORAS, SHAKA, VERDICT, YORK,
    Base,
)
from vegapunk_langgraph.graph import build_graph, resume, start
from vegapunk_langgraph.model_api import FakeModel, ModelReply, ToolCall
from vegapunk_langgraph.tools import FileToolbox, SearchToolbox, build_toolboxes, default_search


def call(name, **args):
    return ToolCall("c1", name, args)


class Files(Base):
    def setUp(self):
        super().setUp()
        self.ws = self.tmp / "ws"
        self.mdir = self.ws / ".vegapunk" / "missions" / "m1"
        self.mdir.mkdir(parents=True)
        (self.ws / "sub").mkdir()
        self.rw = FileToolbox(self.ws, self.mdir, allow_write=True)
        self.ro = FileToolbox(self.ws, self.mdir, allow_write=False)

    def ok(self, box, name, **args):
        r = box.run(call(name, **args))
        self.assertFalse(r.is_error, r.content)
        return r.content

    def err(self, box, name, **args):
        r = box.run(call(name, **args))
        self.assertTrue(r.is_error, r.content)
        return r.content

    def trace_write(self, n, path, is_error=False, name="write_file"):
        folder = self.mdir / "tools"
        folder.mkdir(exist_ok=True)
        row = {"round": 1, "call": {"id": "x", "name": name, "args": {"path": path, "content": "c"}},
               "result": {"tool_call_id": "x", "content": "r", "is_error": is_error}}
        with open(folder / f"{n:02d}-punk-05-atlas.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")

    # --- confinement -------------------------------------------------------------------------
    def test_rejected_paths_name_path_and_reason(self):
        outside = str(self.tmp / "outside.txt")
        (self.tmp / "outside.txt").write_text("x")
        (self.mdir / "ctx.json").write_text("{}")
        cases = [
            ("../x", "outside the workspace"),
            (outside, "outside the workspace"),
            (".vegapunk/x", ".vegapunk"),
            (str(self.mdir / "ctx.json"), ".vegapunk"),
            ("CON.txt", "reserved Windows name"),
            ("a/nul", "reserved Windows name"),
            ("x.", "ends with a dot or a space"),
            ("x ", "ends with a dot or a space"),
            ("informe.md:oculto", "a path component contains ':'"),
            ("a/b:c/x", "a path component contains ':'"),
            ("x::$DATA", "a path component contains ':'"),
            ("", "non-empty string"),
            (3, "non-empty string"),
        ]
        for path, reason in cases:
            for box, name, extra in ((self.rw, "read_file", {}), (self.ro, "list_files", {}), (self.rw, "write_file", {"content": "c"})):
                msg = self.err(box, name, path=path, **extra)
                self.assertIn(repr(path), msg)
                # write_file refuses a backslash before anything else (R5e); absolute paths have one on Windows
                expected = "backslash" if name == "write_file" and isinstance(path, str) and chr(92) in path else reason
                self.assertIn(expected, msg, (path, name))

    def test_mission_dir_outside_vegapunk_is_still_excluded(self):
        mdir = self.ws / "elsewhere"
        mdir.mkdir()
        (mdir / "f.txt").write_text("x")
        box = FileToolbox(self.ws, mdir, allow_write=True)
        self.assertIn("mission folder", self.err(box, "read_file", path="elsewhere/f.txt"))
        self.assertIn("mission folder", self.err(box, "write_file", path="elsewhere/g.txt", content="c"))

    def test_absolute_inside_is_valid(self):
        (self.ws / "sub" / "a.txt").write_text("hi", encoding="utf-8")
        self.assertEqual(self.ok(self.ro, "read_file", path=str(self.ws / "sub" / "a.txt")), "hi")

    @unittest.skipUnless(os.name == "nt", "drive letters are a Windows concept")
    def test_absolute_with_drive_letter_is_valid(self):
        (self.ws / "sub" / "a.txt").write_text("hi", encoding="utf-8")
        path = str(self.ws / "sub" / "a.txt")
        self.assertRegex(path, r"^[A-Za-z]:")
        self.assertEqual(self.ok(self.ro, "read_file", path=path), "hi")
        self.assertIn("contains ':'", self.err(self.ro, "read_file", path=path + ":hidden"))

    @unittest.skipUnless(hasattr(os, "symlink"), "no symlinks")
    def test_symlink_escape_is_rejected(self):
        (self.tmp / "secret.txt").write_text("s")
        try:
            os.symlink(self.tmp / "secret.txt", self.ws / "link.txt")
        except (OSError, NotImplementedError):
            self.skipTest("cannot create symlinks here")
        self.assertIn("outside the workspace", self.err(self.rw, "read_file", path="link.txt"))
        self.assertIn("outside the workspace", self.err(self.rw, "write_file", path="link.txt", content="c"))
        self.assertEqual((self.tmp / "secret.txt").read_text(), "s")

    # --- read / list -------------------------------------------------------------------------
    def test_read_limits_and_utf8(self):
        (self.ws / "ok.txt").write_bytes(b"a" * 200_000)
        (self.ws / "big.txt").write_bytes(b"a" * 200_001)
        (self.ws / "bin.txt").write_bytes(b"\xff\xfe\x00")
        (self.ws / "crlf.txt").write_bytes("l1\r\nl2é".encode("utf-8"))
        self.assertEqual(len(self.ok(self.ro, "read_file", path="ok.txt")), 200_000)
        self.assertIn("too large", self.err(self.ro, "read_file", path="big.txt"))
        self.assertIn("not valid UTF-8", self.err(self.ro, "read_file", path="bin.txt"))
        self.assertEqual(self.ok(self.ro, "read_file", path="crlf.txt"), "l1\r\nl2é")
        self.assertIn("not a regular file", self.err(self.ro, "read_file", path="sub"))
        self.assertIn("does not exist", self.err(self.ro, "read_file", path="nope.txt"))

    def test_list_exact_with_exclusions(self):
        for rel in ["b.txt", "a.txt", "sub/z.txt", "sub/deep/y.txt", ".vegapunk/secret.txt"]:
            p = self.ws / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x")
        (self.mdir / "events.jsonl").write_text("x")
        (self.ws / "emptydir").mkdir()
        self.assertEqual(self.ok(self.ro, "list_files"), "a.txt\nb.txt\nsub/deep/y.txt\nsub/z.txt")
        self.assertEqual(self.ok(self.ro, "list_files", path="sub"), "sub/deep/y.txt\nsub/z.txt")
        self.assertEqual(self.ok(self.ro, "list_files", path="emptydir"), "")
        self.assertIn("not a folder", self.err(self.ro, "list_files", path="a.txt"))

    def test_list_truncates_at_500(self):
        for i in range(502):
            (self.ws / f"f{i:03d}.txt").write_text("x")
        lines = self.ok(self.ro, "list_files").split("\n")
        self.assertEqual(len(lines), 501)
        self.assertEqual(lines[:2], ["f000.txt", "f001.txt"])
        self.assertEqual(lines[499], "f499.txt")
        self.assertEqual(lines[500], "... (truncated)")

    def test_invalid_arguments(self):
        for name, args in [("read_file", {}), ("read_file", {"path": "a", "x": 1}), ("list_files", {"x": 1}),
                           ("write_file", {"path": "a"}), ("write_file", {"path": "a", "content": 3})]:
            self.assertIn("invalid arguments", self.err(self.rw, name, **args), (name, args))

    # --- write -------------------------------------------------------------------------------
    def test_write_new_exact_bytes_and_parents(self):
        r = self.ok(self.rw, "write_file", path="new/dir/f.txt", content="a\r\nb\nñ")
        self.assertEqual(r, "wrote new/dir/f.txt (7 bytes)".replace("(7", f"({len('a\r\nb\nñ'.encode())}"))
        self.assertEqual((self.ws / "new/dir/f.txt").read_bytes(), "a\r\nb\nñ".encode("utf-8"))
        self.assertEqual([p.name for p in (self.ws / "new/dir").iterdir()], ["f.txt"])  # no temp left

    def test_write_size_limit(self):
        self.assertIn("too large", self.err(self.rw, "write_file", path="a.txt", content="x" * 1_000_001))
        self.ok(self.rw, "write_file", path="a.txt", content="x" * 1_000_000)

    def test_overwrite_foreign_file_is_an_error(self):
        (self.ws / "mine.txt").write_text("orig")
        msg = self.err(self.rw, "write_file", path="mine.txt", content="new")
        self.assertIn("exists and was not written by punk-05-atlas in this mission", msg)
        self.assertEqual((self.ws / "mine.txt").read_text(), "orig")
        self.trace_write(1, "mine.txt", is_error=True)       # a failed write does not count
        self.trace_write(1, "mine.txt", name="read_file")    # neither does another tool
        self.err(self.rw, "write_file", path="mine.txt", content="new")

    def test_overwrite_own_file_per_trace(self):
        (self.ws / "mine.txt").write_text("orig")
        self.trace_write(1, "./sub/../mine.txt")  # same resolved path
        self.assertEqual(self.ok(self.rw, "write_file", path="mine.txt", content="v2"), "wrote mine.txt (2 bytes)")
        self.assertEqual((self.ws / "mine.txt").read_text(), "v2")

    def test_fifty_writes_cap(self):
        for i in range(50):
            self.ok(self.rw, "write_file", path=f"o{i}.txt", content="x")
        self.assertIn("write limit", self.err(self.rw, "write_file", path="o50.txt", content="x"))
        self.assertFalse((self.ws / "o50.txt").exists())
        self.err(self.rw, "write_file", path="o0.txt", content="y")  # cap applies to overwrites too

    def test_failed_writes_do_not_count(self):
        for _ in range(60):
            self.err(self.rw, "write_file", path="../x", content="c")
        self.ok(self.rw, "write_file", path="a.txt", content="x")

    # --- York / toolboxes --------------------------------------------------------------------
    def test_york_has_no_write_file_via_run_satellite(self):
        d = self.mission("full")
        box = FileToolbox(self.ws, d, allow_write=False)
        self.assertEqual([s.name for s in box.specs()], ["read_file", "list_files"])
        self.assertEqual([s.name for s in self.rw.specs()], ["read_file", "list_files", "write_file", "delete_file"])
        york = FakeModel([ModelReply("", (call("write_file", path="a.txt", content="c"),)), OPS_READY])
        models = {PYTHAGORAS: FakeModel([FINDING]), EDISON: FakeModel([PROPOSAL_D]), LILITH: FakeModel([CRITIQUE_OK]),
                  SHAKA: FakeModel([VERDICT]), ATLAS: FakeModel([ARTIFACT]), YORK: york}
        graph = build_graph(models, RUNTIME_DIR, InMemorySaver(), toolboxes={YORK: box})
        start(graph, d, "t", runtime_dir=RUNTIME_DIR)
        self.assertEqual(resume(graph, "t", {"decision": "approve"}, runtime_dir=RUNTIME_DIR), {"terminal": "completed"})
        self.assertEqual([s.name for s in york.calls[0][2]], ["read_file", "list_files"])
        tool_msg = [m for m in york.calls[1][1] if m["role"] == "tool"][0]
        self.assertEqual((tool_msg["content"], tool_msg["is_error"]), ("unknown tool: 'write_file'", True))
        self.assertFalse((self.ws / "a.txt").exists())

    def test_build_toolboxes_keys_and_kinds(self):
        boxes = build_toolboxes(self.ws, self.mdir, RUNTIME_DIR)
        self.assertEqual(set(boxes), {PYTHAGORAS, ATLAS, YORK})
        self.assertIsInstance(boxes[PYTHAGORAS], SearchToolbox)
        self.assertTrue(boxes[ATLAS].allow_write)
        self.assertFalse(boxes[YORK].allow_write)
        self.assertEqual(
            [s.name for s in boxes[YORK].specs()], ["read_file", "list_files"])

    # --- L7 ----------------------------------------------------------------------------------
    def test_default_search_no_results_is_empty(self):
        from ddgs.exceptions import DDGSException
        import ddgs.ddgs as inner

        with mock.patch.object(inner.DDGS, "text", side_effect=DDGSException("No results found.")):
            self.assertEqual(default_search("q", 3), [])
        with mock.patch.object(inner.DDGS, "text", side_effect=DDGSException("Timeout")):
            with self.assertRaises(DDGSException):
                default_search("q", 3)
        with mock.patch.object(inner.DDGS, "text", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                default_search("q", 3)

    def test_default_search_retries_no_results(self):
        from ddgs.exceptions import DDGSException
        import ddgs.ddgs as inner

        empty = DDGSException("No results found.")
        row = {"title": "t", "href": "h", "body": "b"}
        with mock.patch.object(inner.DDGS, "text", side_effect=[empty, empty, [row]]) as m:
            self.assertEqual(default_search("q", 3), [row])
            self.assertEqual(m.call_count, 3)
        with mock.patch.object(inner.DDGS, "text", side_effect=[empty, empty, empty]) as m:
            self.assertEqual(default_search("q", 3), [])
            self.assertEqual(m.call_count, 3)
        with mock.patch.object(inner.DDGS, "text", side_effect=RuntimeError("boom")) as m:
            with self.assertRaises(RuntimeError):
                default_search("q", 3)
            self.assertEqual(m.call_count, 1)

    # --- integration -------------------------------------------------------------------------
    def test_full_mission_atlas_writes_york_reads(self):
        d = self.mission("full")
        a_text, b_text = "line1\r\nline2\r\n", "# Title\nñ\n"
        atlas = FakeModel([
            ModelReply("", (call("write_file", path="out/a.txt", content=a_text),
                            ToolCall("c2", "write_file", {"path": "out/b.md", "content": b_text}))),
            ARTIFACT,
        ])
        york = FakeModel([
            ModelReply("", (call("read_file", path="out/a.txt"), ToolCall("c2", "read_file", {"path": "out/b.md"}),
                            ToolCall("c3", "list_files", {}))),
            OPS_READY,
        ])
        models = {PYTHAGORAS: FakeModel([FINDING]), EDISON: FakeModel([PROPOSAL_D]), LILITH: FakeModel([CRITIQUE_OK]),
                  SHAKA: FakeModel([VERDICT]), ATLAS: atlas, YORK: york}
        graph = build_graph(models, RUNTIME_DIR, InMemorySaver(), toolboxes=build_toolboxes(self.ws, d, RUNTIME_DIR))
        self.assertIn("interrupt", start(graph, d, "t", runtime_dir=RUNTIME_DIR))
        self.assertEqual(resume(graph, "t", {"decision": "approve"}, runtime_dir=RUNTIME_DIR), {"terminal": "completed"})
        self.assertEqual((self.ws / "out/a.txt").read_bytes(), a_text.encode("utf-8"))
        self.assertEqual((self.ws / "out/b.md").read_bytes(), b_text.encode("utf-8"))
        tool_msgs = [m for m in york.calls[1][1] if m["role"] == "tool"]
        self.assertEqual([m["content"] for m in tool_msgs], [a_text, b_text, "out/a.txt\nout/b.md"])
        self.assertTrue(any(r["type"] == "artifact" for r in self.records(d)))


if __name__ == "__main__":
    unittest.main()
