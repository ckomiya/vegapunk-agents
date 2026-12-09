# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""R5e: read_file on a missing path, the write_file backslash rule and the CLI truncation warning (offline)."""
from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import unittest
from unittest import mock

import test_cli
import test_files
from test_files import call
from test_cli import MISSION_ID
from test_graph import ATLAS, EDISON, FINDING, GOAL, LILITH, PYTHAGORAS, SATELLITES, SHAKA, YORK, Base
from vegapunk_langgraph import cli
from vegapunk_langgraph.model_api import FakeModel, ModelReply, ToolCall
from vegapunk_langgraph.runner import MissionRunner, create_mission
from vegapunk_langgraph.satellite import run_satellite
from vegapunk_langgraph.tools import (
    DELETE_SPEC, LIST_SPEC, READ_SPEC, WRITE_MAX_COUNT, WRITE_SPEC, FileToolbox, PathRejected, confine,
)
from _common import RUNTIME_DIR

BS = chr(92)


class FilesBase(Base):
    ok = test_files.Files.ok
    err = test_files.Files.err
    trace_write = test_files.Files.trace_write

    def setUp(self):
        super().setUp()
        self.ws = self.tmp / "ws"
        self.mdir = self.ws / ".vegapunk" / "missions" / "m1"
        self.mdir.mkdir(parents=True)
        (self.ws / "folder").mkdir()
        self.rw = FileToolbox(self.ws, self.mdir, allow_write=True)
        self.ro = FileToolbox(self.ws, self.mdir, allow_write=False)

    def tree(self):
        return sorted(p.relative_to(self.ws).as_posix() for p in self.ws.rglob("*") if ".vegapunk" not in p.parts)


class ReadMissing(FilesBase):
    def test_a_deleted_file_does_not_exist(self):
        self.ok(self.rw, "write_file", path="out/a.txt", content="x")
        self.trace_write(1, "out/a.txt")
        self.ok(self.rw, "delete_file", path="out/a.txt")
        self.assertEqual(self.err(self.rw, "read_file", path="out/a.txt"), "path 'out/a.txt' does not exist")

    def test_a_path_that_never_existed_does_not_exist(self):
        self.assertEqual(self.err(self.ro, "read_file", path="nope/x.txt"), "path 'nope/x.txt' does not exist")

    def test_an_existing_folder_is_still_not_a_regular_file(self):
        self.assertEqual(self.err(self.ro, "read_file", path="folder"), "path 'folder' is not a regular file")

    def test_an_existing_file_is_still_read(self):
        (self.ws / "a.txt").write_text("hi", encoding="utf-8")
        self.assertEqual(self.ok(self.ro, "read_file", path="a.txt"), "hi")

    def test_outside_the_workspace_is_the_same_error_whether_or_not_it_exists(self):
        (self.tmp / "exists.txt").write_text("x")
        existing = self.err(self.ro, "read_file", path="../exists.txt")
        missing = self.err(self.ro, "read_file", path="../missing.txt")
        self.assertEqual(existing, "path '../exists.txt' rejected: it is outside the workspace")
        self.assertEqual(missing, "path '../missing.txt' rejected: it is outside the workspace")
        absolute = str(self.tmp / "missing-abs.txt")
        self.assertEqual(self.err(self.ro, "read_file", path=absolute),
                         f"path {absolute!r} rejected: it is outside the workspace")

    def test_confinement_comes_before_existence_for_every_rule(self):
        self.assertIn("rejected: the .vegapunk folder is not reachable", self.err(self.ro, "read_file", path=".vegapunk/none"))
        self.assertIn("reserved Windows name", self.err(self.ro, "read_file", path="CON.txt"))
        self.assertIn("contains ':'", self.err(self.ro, "read_file", path="a:b"))


class WriteBackslash(FilesBase):
    CASES = ("a" + BS + "b.md", "x/y" + BS + "z.md", BS + "top.md", "dir" + BS, ".." + BS + "up.md")

    def test_every_backslash_path_is_rejected_with_a_clear_message(self):
        for path in self.CASES:
            msg = self.err(self.rw, "write_file", path=path, content="c")
            self.assertEqual(msg, f"path {path!r} rejected: a path contains a backslash; use '/' as the separator")

    def test_nothing_is_created(self):
        before = self.tree()
        for path in self.CASES:
            self.err(self.rw, "write_file", path=path, content="c")
        self.assertEqual(self.tree(), before)
        self.assertEqual(before, ["folder"])  # no folder from the part before the backslash, no temp file

    def test_the_rejection_does_not_use_up_the_write_limit(self):
        # same as the ':' rejection: it comes out of confine, before the counter, and the counter does not move
        for path in self.CASES + ("a:b",):
            self.err(self.rw, "write_file", path=path, content="c")
        self.assertEqual(self.rw.writes, 0)
        for n in range(WRITE_MAX_COUNT):
            self.ok(self.rw, "write_file", path=f"f{n}.txt", content="c")
        self.assertIn("write limit reached", self.err(self.rw, "write_file", path="over.txt", content="c"))
        self.assertIn("backslash", self.err(self.rw, "write_file", path="a" + BS + "b", content="c"))  # still the rule

    def test_the_rejection_comes_before_the_write_limit_like_the_colon_one(self):
        self.rw.writes = WRITE_MAX_COUNT
        self.assertIn("backslash", self.err(self.rw, "write_file", path="a" + BS + "b", content="c"))
        self.assertIn("contains ':'", self.err(self.rw, "write_file", path="a:b", content="c"))

    def test_the_rule_does_not_depend_on_the_platform_name(self):
        # ``tools.os`` is replaced by a proxy that reports another platform, so a rule gated on ``os.name`` (or on
        # ``os.sep``) fails here on Windows and on Linux alike. Only the name tools.py sees changes; pathlib does not.
        from vegapunk_langgraph import tools as tools_module

        class FakeOs:
            def __init__(self, name, sep):
                self.name, self.sep = name, sep

            def __getattr__(self, attr):
                return getattr(os, attr)

        path = "a" + BS + "b.md"
        for name, sep in (("posix", "/"), ("nt", BS)):
            with mock.patch.object(tools_module, "os", FakeOs(name, sep)):
                self.assertIn("backslash", self.err(self.rw, "write_file", path=path, content="c"), name)
        self.assertEqual(self.tree(), ["folder"])

    def test_forward_slashes_still_work(self):
        self.assertEqual(self.ok(self.rw, "write_file", path="a/b.md", content="c"), "wrote a/b.md (1 bytes)")

    def test_read_file_and_list_files_have_no_backslash_rule(self):
        for box, name in ((self.ro, "read_file"), (self.ro, "list_files")):
            msg = self.err(box, name, path="nope" + BS + "x")
            self.assertNotIn("backslash", msg)
            self.assertNotIn("rejected", msg)

    def test_confine_forbids_it_only_when_asked(self):
        confine("a" + BS + "b", self.ws, self.mdir)  # the default is unchanged
        with self.assertRaisesRegex(PathRejected, "backslash"):
            confine("a" + BS + "b", self.ws, self.mdir, forbid_backslash=True)

    def test_the_tool_descriptions_the_model_sees_are_unchanged(self):
        for spec in (READ_SPEC, LIST_SPEC, WRITE_SPEC, DELETE_SPEC):
            self.assertNotIn("backslash", spec.description.lower())
        self.assertEqual(WRITE_SPEC.description, (
            "Write a UTF-8 text file in the workspace (at most 1000000 bytes), creating parent folders. "
            "An existing file can be overwritten only if you wrote it earlier in this mission."))


class Warn(Base):
    """The CLI warning; borrows the helpers of ``test_cli.Cli`` without re-running its tests."""

    scripts = test_cli.Cli.scripts
    factory = test_cli.Cli.factory
    run_args = test_cli.Cli.run_args

    def setUp(self):
        super().setUp()
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.goal = self.tmp / "goal.txt"
        self.goal.write_text(GOAL + "\n", encoding="utf-8")
        self.models_file = self.tmp / "models.toml"
        self.models_file.write_text(
            "[models]\n" + "".join(f'{sid} = "fake:{sid}"\n' for sid in SATELLITES), encoding="utf-8")
        self.built = []
        self.mission_dir = self.ws / ".vegapunk" / "missions" / MISSION_ID

    def stop(self, text, reason, calls=()):
        return ModelReply(text, tuple(calls), None, reason)

    def reasons(self, search="tool_use", finding="end_turn", other="end_turn"):
        search_call = (ToolCall("c1", "web_search", {"query": "naming"}),)
        return self.scripts(**{
            PYTHAGORAS: [self.stop("", search, search_call), self.stop(FINDING, finding)],
            EDISON: [self.stop(test_cli.PROPOSAL_D, other)], LILITH: [self.stop(test_cli.CRITIQUE_OK, other)],
            SHAKA: [self.stop(test_cli.VERDICT, other)], ATLAS: [self.stop(test_cli.ARTIFACT, other)],
            YORK: [self.stop(test_cli.OPS_NOT_READY, other)],
        })

    def run_err(self, scripts, answers=("approve", "Go ahead.", "close"), argv=None):
        err, out = io.StringIO(), io.StringIO()
        input_fn = test_cli.scripted(answers)
        with contextlib.redirect_stderr(err):
            code = cli.main(argv or self.run_args(), input_fn=input_fn, output=out,
                            model_factory=self.factory(scripts), search_fn=test_cli.fake_search)
        return code, out.getvalue(), err.getvalue()

    def number_of(self, actor):
        (path,) = (self.mission_dir / "contexts").glob(f"*-{actor}.json")
        return path.name.split("-", 1)[0]

    def test_no_warning_for_normal_stop_reasons(self):
        code, out, err = self.run_err(self.reasons())
        self.assertEqual(code, 0, out)
        self.assertEqual(err, "")

    def test_no_warning_without_a_stop_reason(self):
        code, out, err = self.run_err(self.scripts())
        self.assertEqual((code, err), (0, ""))

    def test_max_tokens_on_a_final_call_warns_with_the_exact_line(self):
        code, out, err = self.run_err(self.reasons(finding="max_tokens"))
        self.assertEqual(code, 0, out)
        n = self.number_of(PYTHAGORAS)
        self.assertEqual(err, f"warning: {PYTHAGORAS} (invocation {n}) stopped with stop_reason=max_tokens; "
                              "its reply may be truncated\n")
        self.assertNotIn("warning", out)  # stdout is untouched

    def test_length_warns_too(self):
        code, out, err = self.run_err(self.reasons(finding="length"))
        n = self.number_of(PYTHAGORAS)
        self.assertEqual(err, f"warning: {PYTHAGORAS} (invocation {n}) stopped with stop_reason=length; "
                              "its reply may be truncated\n")

    def test_an_intermediate_call_of_the_tool_loop_warns_and_the_final_one_does_not_repeat_it(self):
        code, out, err = self.run_err(self.reasons(search="max_tokens"))
        self.assertEqual(code, 0, out)
        self.assertEqual(len(err.splitlines()), 1)
        self.assertIn("stop_reason=max_tokens", err)

    def test_every_truncated_call_warns_once_and_across_satellites(self):
        code, out, err = self.run_err(self.reasons(search="max_tokens", finding="length", other="max_tokens"))
        self.assertEqual(code, 0, out)
        lines = err.splitlines()
        pattern = re.compile(r"^warning: (punk-\d\d-[a-z]+) \(invocation \d\d\) stopped with "
                             r"stop_reason=(max_tokens|length); its reply may be truncated$")
        self.assertTrue(all(pattern.match(l) for l in lines), lines)
        actors = [pattern.match(l)[1] for l in lines]
        self.assertEqual(actors.count(PYTHAGORAS), 2)
        for sid in (EDISON, LILITH, SHAKA, ATLAS, YORK):
            self.assertEqual(actors.count(sid), 1, sid)

    def test_the_warning_changes_nothing_else(self):
        plain = self.run_err(self.reasons())
        plain_events = (self.mission_dir / "events.jsonl").read_text(encoding="utf-8").count("\n")
        plain_tree = sorted(p.relative_to(self.mission_dir).as_posix() for p in self.mission_dir.rglob("*"))
        shutil.rmtree(self.ws / ".vegapunk")
        warned = self.run_err(self.reasons(search="max_tokens", finding="length", other="max_tokens"))
        norm = lambda text: re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+Z", "T", text.replace(str(self.ws), "WS"))
        self.assertEqual((warned[0], norm(warned[1])), (plain[0], norm(plain[1])))
        self.assertEqual(warned[0], 0)  # the exit code is the mission's, not the warning's
        self.assertEqual((self.mission_dir / "events.jsonl").read_text(encoding="utf-8").count("\n"), plain_events)
        self.assertEqual(sorted(p.relative_to(self.mission_dir).as_posix() for p in self.mission_dir.rglob("*")), plain_tree)

    def test_the_exit_code_of_a_failed_mission_is_the_same_with_a_warning(self):
        rejected = test_cli.drafts(SHAKA, "verdict", "Rejected.", verdict="REJECTED", confidence=0.9)
        script = self.reasons(other="max_tokens")
        script[SHAKA] = [self.stop(rejected, "max_tokens")]
        code, out, err = self.run_err(script, answers=())
        self.assertEqual(code, 3, out)
        self.assertIn("stop_reason=max_tokens", err)

    def test_the_graph_used_as_a_library_prints_nothing(self):
        err, out = io.StringIO(), io.StringIO()
        script = self.reasons(search="max_tokens", finding="length")
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            runner = MissionRunner(
                create_mission(self.ws / ".vegapunk" / "missions", goal=GOAL, mode="full",
                                        mission_id=MISSION_ID),
                workspace_root=self.ws, models={sid: FakeModel(r) for sid, r in script.items()},
                search_fn=test_cli.fake_search)
            result = runner.start()
        self.assertIn("interrupt", result)
        self.assertEqual((err.getvalue(), out.getvalue()), ("", ""))

    def test_run_satellite_calls_the_observer_for_every_model_call(self):
        seen = []
        mission = create_mission(self.ws / ".vegapunk" / "missions", goal=GOAL, mode="full",
                                 mission_id="mission-20260101-000001")
        run_satellite(mission, FakeModel([self.stop(FINDING, "max_tokens")]), RUNTIME_DIR, None,
                      on_reply=lambda actor, number, reply: seen.append((actor, number, reply.stop_reason)))
        self.assertEqual(seen, [(PYTHAGORAS, "01", "max_tokens")])


if __name__ == "__main__":
    unittest.main()
