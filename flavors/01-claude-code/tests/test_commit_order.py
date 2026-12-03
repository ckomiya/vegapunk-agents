# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""The commit is the last operation of a command that can fail and that does not write.

Every command that saves the mission (init, append, note, flag, approve, decide, abort, fail) also reports the
`next` step, and for a satellite that means building its context. That is computed BEFORE the commit, on the
in-memory state that the commit saves: if it fails, no file of the mission has changed. Only the context FILE
(a write) comes after the commit.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

VEGAPUNK_DIR = Path(__file__).resolve().parent.parent / ".claude" / "vegapunk"
sys.path.insert(0, str(VEGAPUNK_DIR))
try:
    import punk_records
    from punk_core import actions as punk_actions
    from punk_core import context as punk_context
    from punk_core.mission import Mission
    from punk_core.protocol import EngineError
finally:
    sys.path.remove(str(VEGAPUNK_DIR))

FIXED_TS = "2026-01-01T00:00:00Z"
MISSION_ID = "mission-20260101-000000"
EDISON, SHAKA, ATLAS = "punk-03-edison", "punk-01-shaka", "punk-05-atlas"
ATLAS_ROSTER = ("--roster", EDISON, SHAKA, ATLAS)

CONTEXT_FAILS = "unexpected error: RuntimeError: injected context failure"
NEXT_FAILS = "unexpected error: RuntimeError: injected next failure"


def inject_context_failure():
    """The context of a satellite cannot be built (patched where build_context looks the selection up)."""
    return mock.patch("punk_core.context.select_context", side_effect=RuntimeError("injected context failure"))


def inject_next_failure():
    """Reading the next step fails (it is read by every command, with or without a context)."""
    return mock.patch.object(Mission, "_next_info", side_effect=RuntimeError("injected next failure"))


INJECTIONS = {"context": (inject_context_failure, CONTEXT_FAILS), "next": (inject_next_failure, NEXT_FAILS)}


def draft(author, rtype, **extra):
    d = {"author": author, "type": rtype, "content": "Content.", "refs": []}
    d.update(extra)
    return d


def digest_of(out, files) -> str:
    """sha256 of the normalized output and of every file of the mission, as the clean run left them."""
    return hashlib.sha256(json.dumps({"out": out, "files": files}, sort_keys=True).encode("utf-8")).hexdigest()


class Scenario:
    """One command at the state its preparation leaves, with what a clean run must produce."""

    def __init__(self, name, prepare, argv, context, counts, digest):
        self.name, self.prepare, self.argv, self.context = name, prepare, argv, context
        self.counts, self.digest = counts, digest  # counts: (records, events, context files) after the command


# -- preparations: each takes the test case, which gives `cli`, `init` and `draft_file` --------------------------
def prep_none(case):
    pass


def prep_light(case):
    case.init()


def prep_atlas_verdict(case):
    case.init(*ATLAS_ROSTER)
    case.cli("append", "--draft-file", case.draft_file([draft(EDISON, "proposal")]))
    case.cli("append", "--draft-file", case.draft_file([draft(SHAKA, "verdict", verdict="APPROVED")]))


def prep_refusal(case):
    case.init()
    case.cli("append", "--draft-file", case.draft_file(
        [draft(EDISON, "refusal", reason="missing_input", content="I cannot do this: input is missing.")]))


# argv builders get the case and return the command line under test (the mission folder is added by the case)
SCENARIOS = [
    Scenario("init", prep_none, lambda c: ["init", "--goal", "g", "--mode", "light", "--mission-id", MISSION_ID],
             True, (1, 4, 1), "f11dc663188abc235ac8a56c8e33c33ea888ec23ed4213d524b74320e399b521"),
    Scenario("append", prep_light, lambda c: ["append", "--draft-file", c.draft_file([draft(EDISON, "proposal")])],
             True, (2, 8, 2), "06dc3105fda8b421bfd33ffac00d827900a4c23b1b00da9eec9aff17137b0c3a"),
    Scenario("note", prep_light, lambda c: ["note", "--text", "A note."],
             True, (2, 5, 2), "77d362c6def9bdd5617665f7262117df4da153c09dc7c07d632ef7080302840a"),
    Scenario("flag", prep_light, lambda c: ["flag", "--text", "Suspect.", "--refs", "r-001"],
             True, (2, 5, 2), "e35fdb1d47924511d48d83f7c938185ba9819dd9e2c7f5c6a8765ab256ec9b69"),
    Scenario("approve", prep_atlas_verdict, lambda c: ["approve", "--note", "Go."],
             True, (4, 16, 3), "0dfde753fe4fb8566b8c622ca519cf919351bab6d41e9ebdb08b7340248b3566"),
    Scenario("decide-reactivate", prep_refusal, lambda c: ["decide", "--decision", "reactivate", "--note", "Try."],
             True, (3, 10, 2), "80e83da01a76fb9033fc10e8c84d6055ad490002ddc650f9216d71918aaec3aa"),
    Scenario("decide-incomplete", prep_refusal, lambda c: ["decide", "--decision", "incomplete", "--reason", "No."],
             False, (2, 10, 1), "3838f2e9865a72b6d1d353574356bb17225736abdcdcfd3dbf40d6f8ae914701"),
    Scenario("abort", prep_light, lambda c: ["abort", "--reason", "Stop."],
             False, (1, 6, 1), "99846e295b83e231136cd79a6b80a2931ca4cc0bb129bf45f71f5feb6f055f25"),
    Scenario("fail", prep_light, lambda c: ["fail", "--reason", "Broken."],
             False, (1, 6, 1), "d5b9bf6810b4b50ff08952804c914859ea8d4ac4911239b84c11bf51d6986200"),
]


class CommitOrderBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self._count = 0

    # -- helpers ----------------------------------------------------------------------------------------------
    def new_dir(self) -> Path:
        self._count += 1
        self.dir = self.root / f"mission-{self._count}"
        return self.dir

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.ExitStack() as stack:
            for module in ("punk_core.mission", "punk_core.actions", "punk_core.storage"):  # a frozen clock
                stack.enter_context(mock.patch(f"{module}.now", return_value=FIXED_TS))
            code = punk_records.main([*argv, "--mission-dir", str(self.dir)])
        return code, json.loads(out.getvalue())

    def init(self, *extra):
        code, out = self.cli("init", "--goal", "g", "--mode", "light", "--mission-id", MISSION_ID, *extra)
        self.assertEqual(code, 0, out)

    def draft_file(self, drafts) -> str:
        path = self.root / f"draft-{self._count}-{len(list(self.root.iterdir()))}.json"
        path.write_text(json.dumps(drafts), encoding="utf-8")
        return str(path)

    def snapshot(self) -> dict:
        """Every file of the mission folder, by relative path, with the sha256 of its bytes."""
        if not self.dir.exists():
            return {}
        return {p.relative_to(self.dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(self.dir.rglob("*")) if p.is_file()}

    def normalized(self, value):
        """The output with the mission folder replaced, so two folders compare."""
        if isinstance(value, str):
            return value.replace(str(self.dir), "<DIR>")
        if isinstance(value, list):
            return [self.normalized(v) for v in value]
        if isinstance(value, dict):
            return {k: self.normalized(v) for k, v in value.items()}
        return value

    def prepared(self, scenario) -> Path:
        self.new_dir()
        scenario.prepare(self)
        return self.dir

    def command(self, scenario):
        return scenario.argv(self)

    def counts(self):
        records = len(json.loads((self.dir / "punk-records.json").read_text(encoding="utf-8"))["records"]) \
            if (self.dir / "punk-records.json").exists() else 0
        events_file = self.dir / "events.jsonl"
        events = len([l for l in events_file.read_text(encoding="utf-8").split("\n") if l]) if events_file.exists() else 0
        contexts = len(list((self.dir / "contexts").glob("*.json"))) if (self.dir / "contexts").exists() else 0
        return records, events, contexts

    def clean_run(self, scenario):
        """A control: the command on a fresh mission, no failure. Returns (code, output, files)."""
        self.prepared(scenario)
        code, out = self.cli(*self.command(scenario))
        return code, self.normalized(out), self.snapshot()


class FailureBeforeTheCommitTests(CommitOrderBase):
    def test_a_failing_next_step_changes_no_file_and_the_retry_is_one_clean_run(self):
        for scenario in SCENARIOS:
            for kind, (inject, message) in INJECTIONS.items():
                if kind == "context" and not scenario.context:
                    continue  # no satellite is invoked, so no context is built
                with self.subTest(scenario.name, failure=kind):
                    control_code, control_out, control_files = self.clean_run(scenario)
                    self.assertEqual(control_code, 0, control_out)

                    self.prepared(scenario)
                    argv = self.command(scenario)
                    before = self.snapshot()
                    with inject():
                        code, out = self.cli(*argv)
                    self.assertEqual((code, out), (1, {"ok": False, "errors": [message]}))
                    self.assertEqual(self.snapshot(), before, "a failure before the commit must change nothing")

                    code, out = self.cli(*argv)  # the same command, no failure
                    self.assertEqual(code, 0, out)
                    self.assertEqual(self.normalized(out), control_out)
                    self.assertEqual(self.snapshot(), control_files)  # byte for byte one clean run

    def test_one_record_and_one_event_per_logical_operation_after_a_failed_try(self):
        for scenario in SCENARIOS:
            kind = "context" if scenario.context else "next"
            inject, _ = INJECTIONS[kind]
            with self.subTest(scenario.name):
                self.prepared(scenario)
                argv = self.command(scenario)
                before = self.counts()
                with inject():
                    self.cli(*argv)
                with inject():  # two failed tries
                    self.cli(*argv)
                self.assertEqual(self.counts(), before)
                self.assertEqual(self.cli(*argv)[0], 0)
                self.assertEqual(self.counts(), scenario.counts)

    def test_a_failing_commit_writes_no_context_file(self):
        for scenario in SCENARIOS:
            if not scenario.context:
                continue
            with self.subTest(scenario.name):
                self.prepared(scenario)
                argv = self.command(scenario)
                before = self.snapshot()
                with mock.patch.object(punk_actions, "commit", side_effect=EngineError("injected commit failure")):
                    code, out = self.cli(*argv)
                self.assertEqual((code, out), (1, {"ok": False, "errors": ["injected commit failure"]}))
                self.assertEqual(self.snapshot(), before)


class OrderAndCountTests(CommitOrderBase):
    def trace(self, scenario):
        """The operations of one command, in order: the next step, the context, the commit, the context file."""
        calls = []
        real = {
            "next": Mission._next_info,
            "context": punk_context.select_context,
            "commit": punk_actions.commit,
            "file": punk_context.write_context_file,
        }

        def spy(name, function):
            def wrapper(*args, **kwargs):
                calls.append(name)
                return function(*args, **kwargs)
            return wrapper

        self.prepared(scenario)
        argv = self.command(scenario)
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(Mission, "_next_info", spy("next", real["next"])))
            stack.enter_context(mock.patch("punk_core.context.select_context", spy("context", real["context"])))
            stack.enter_context(mock.patch.object(punk_actions, "commit", spy("commit", real["commit"])))
            for module in ("punk_core.actions", "punk_core.mission"):
                if hasattr(sys.modules[module], "write_context_file"):
                    stack.enter_context(mock.patch(f"{module}.write_context_file", spy("file", real["file"])))
            code, out = self.cli(*argv)
        self.assertEqual(code, 0, out)
        return calls

    def test_each_thing_is_computed_once_and_before_the_commit_which_comes_before_the_file(self):
        for scenario in SCENARIOS:
            with self.subTest(scenario.name):
                want = ["next", "context", "commit", "file"] if scenario.context else ["next", "commit"]
                self.assertEqual(self.trace(scenario), want)


class NormalPathTests(CommitOrderBase):
    def test_the_normal_path_is_what_head_produced(self):
        for scenario in SCENARIOS:
            with self.subTest(scenario.name):
                code, out, files = self.clean_run(scenario)
                self.assertEqual(code, 0, out)
                self.assertEqual(self.counts(), scenario.counts)
                self.assertEqual(digest_of(out, files), scenario.digest)


if __name__ == "__main__":
    unittest.main()
