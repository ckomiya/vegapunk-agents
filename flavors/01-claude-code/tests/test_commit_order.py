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


def digests_of(out, files) -> dict:
    """sha256 per component: the canonical output (key order included), and every file of the mission by its relative `/` path.

    A dict, so that a failure names the component that differs instead of one opaque hash.
    """
    digests = {"output": hashlib.sha256(json.dumps(out).encode("utf-8")).hexdigest()}
    digests.update({f"file:{name}": sha for name, sha in files.items()})
    return digests


class Scenario:
    """One command at the state its preparation leaves, with what a clean run must produce."""

    def __init__(self, name, prepare, argv, context, counts):
        self.name, self.prepare, self.argv, self.context = name, prepare, argv, context
        self.counts = counts  # counts: (records, events, context files) after the command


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


# Expected digests per scenario, captured on the commit BEFORE the commit-order fix (B-5a), in canonical form.
# Only the digest of punk-records.json changed since: a new mission always writes `max_rework_cycles` (0.5.0) and `final_correction` (0.6.0).
EXPECTED_DIGESTS = {
    "init": {
        "output":
            "65c7f77ea48213089dc09bd0d557ef8fd281dd7f8db066c21e2b423e276363c5",
        "file:contexts/01-punk-03-edison.json":
            "644126b16db21b473c6df83af321ebbad624ea649ba384c2c16ee7e3d45fe0b5",
        "file:engine.json":
            "b5fe9766cbe1fbefb45db76a29c3bfba1275cdc10c560518dd28a5dd74af3ef9",
        "file:events.jsonl":
            "03dc353e6aa1882ccef8e08fb41144520b424d37424dcc067803d6fa8738b248",
        "file:punk-records.json":
            "8dc4d6928b68be4bf784ba4335a5d19b52973d7b711b922f84d737947bb8cebe",
    },
    "append": {
        "output":
            "e6e97d936c7a6053a0e9b05b0718830d315ce386b4ffc329508982b8b8a9a668",
        "file:contexts/01-punk-03-edison.json":
            "644126b16db21b473c6df83af321ebbad624ea649ba384c2c16ee7e3d45fe0b5",
        "file:contexts/02-punk-01-shaka.json":
            "95759efbd7f3eb0b14ebfa5530c32329110702b257985c974826ce46200eeda4",
        "file:engine.json":
            "b5fe9766cbe1fbefb45db76a29c3bfba1275cdc10c560518dd28a5dd74af3ef9",
        "file:events.jsonl":
            "599029a6529693a2cc076dab8f674d863740e2f2721c400200877a28a8d64f62",
        "file:punk-records.json":
            "f4d62102af11b1dba62ccd7eaa5000182b5e8753f0756f558102f89bf948975f",
    },
    "note": {
        "output":
            "5066113690f37b6358d0a12fef97e903cd19f66a062f76fa792195e1d03f8ee9",
        "file:contexts/01-punk-03-edison.json":
            "644126b16db21b473c6df83af321ebbad624ea649ba384c2c16ee7e3d45fe0b5",
        "file:contexts/02-punk-03-edison.json":
            "d33f74cfb29d67b4f111a4a41b046bccba855d5577d573fdff3d00f6dcfaade5",
        "file:engine.json":
            "b5fe9766cbe1fbefb45db76a29c3bfba1275cdc10c560518dd28a5dd74af3ef9",
        "file:events.jsonl":
            "3d80d9c9c5bd93e4cc9147fecbfec76ad347fba08ac1d6b3c11afd079e573c82",
        "file:punk-records.json":
            "5210adfe9eb2e4931342194e24b8be6cfcd207d649178f99d7b2b0b62b1404c7",
    },
    "flag": {
        "output":
            "6936170afc9b73de9439a5dfccbe0365b7dc1bdfb684f425431fec53027733fe",
        "file:contexts/01-punk-03-edison.json":
            "644126b16db21b473c6df83af321ebbad624ea649ba384c2c16ee7e3d45fe0b5",
        "file:contexts/02-punk-03-edison.json":
            "9a34660f229ccebccf049a4aed36485476e2f4fe60fa40f07d6d0e41d9adb788",
        "file:engine.json":
            "b5fe9766cbe1fbefb45db76a29c3bfba1275cdc10c560518dd28a5dd74af3ef9",
        "file:events.jsonl":
            "8f62e8c56f749fb047004973634439f8efa68f443469d56ef45e89cd444ce734",
        "file:punk-records.json":
            "1397ae7bb010ff4f02ad69920a964246e4645abad78ee56e0133c689baad01d6",
    },
    "approve": {
        "output":
            "cee50e26abc37593365e924556ef528ce9d569eb1b1032a26519610878e8b1aa",
        "file:contexts/01-punk-03-edison.json":
            "b568a9d48cffe382ee997e719f243426375459dbab5e40e71f6fc8d2e070c9e3",
        "file:contexts/02-punk-01-shaka.json":
            "4345c0c2db0ae614e6b070e198a69a125c565cb4593c7b122a290899261ef866",
        "file:contexts/03-punk-05-atlas.json":
            "35a1e449a39c3db14322bc8419e063be9fc911287cf85493a147dae90bb8cb7f",
        "file:engine.json":
            "b5fe9766cbe1fbefb45db76a29c3bfba1275cdc10c560518dd28a5dd74af3ef9",
        "file:events.jsonl":
            "c1939d44cf5397f8b4246fefe361db142606781ed161355a1acbe6358621419d",
        "file:punk-records.json":
            "ab18039cd39b74f9a8f2def8ed3c53d1e6274500a67ab98a60400d6cfb5eedd4",
    },
    "decide-reactivate": {
        "output":
            "d8bbfe85129624e14a2a857693abc92e5dbb50ae7ff5d641367c4521019377b7",
        "file:contexts/01-punk-03-edison.json":
            "644126b16db21b473c6df83af321ebbad624ea649ba384c2c16ee7e3d45fe0b5",
        "file:contexts/02-punk-03-edison.json":
            "68df92a02aef1a5b10b439d3f6f74bbf1ad201e71269a003da3df452a1c45299",
        "file:engine.json":
            "b5fe9766cbe1fbefb45db76a29c3bfba1275cdc10c560518dd28a5dd74af3ef9",
        "file:events.jsonl":
            "6c1c7036634d02f00e047000828fd989a80534bd906ec795377c48319d3e2740",
        "file:punk-records.json":
            "f49a254a1feebaf81ccbbe970bdaa5ac9449c29efe848be4338e9af1c7a40c7c",
    },
    "decide-incomplete": {
        "output":
            "022ec3a7e05349d73efc83e37c0d3010d0f7bea45892371044ac6d70200d4408",
        "file:contexts/01-punk-03-edison.json":
            "644126b16db21b473c6df83af321ebbad624ea649ba384c2c16ee7e3d45fe0b5",
        "file:engine.json":
            "b5fe9766cbe1fbefb45db76a29c3bfba1275cdc10c560518dd28a5dd74af3ef9",
        "file:events.jsonl":
            "aa85f0a1e3d94842ec1226cdb10cf76814793e5ac12e700eb3e922c712338a68",
        "file:punk-records.json":
            "9e95d5c120f83be157e093c46e867806bf9a1a745963dc2d3b6fe05a28fa7140",
    },
    "abort": {
        "output":
            "943e65221cafc90635043b012b27e1a5cfa2a385295fee45e3057a457f02c78c",
        "file:contexts/01-punk-03-edison.json":
            "644126b16db21b473c6df83af321ebbad624ea649ba384c2c16ee7e3d45fe0b5",
        "file:engine.json":
            "b5fe9766cbe1fbefb45db76a29c3bfba1275cdc10c560518dd28a5dd74af3ef9",
        "file:events.jsonl":
            "266124e4dd9ac758ab3f613301e9b7bbe442b97df0c08c47e3f4d201a3c3a60f",
        "file:punk-records.json":
            "bb9f5ed36f0e21805671fae8d9bd762d72240525981082fa8999597c87c48236",
    },
    "fail": {
        "output":
            "0d05dc74bf87b5c529737ced30bb5848dc432ceb37ee3d511d701ed32ec9647c",
        "file:contexts/01-punk-03-edison.json":
            "644126b16db21b473c6df83af321ebbad624ea649ba384c2c16ee7e3d45fe0b5",
        "file:engine.json":
            "b5fe9766cbe1fbefb45db76a29c3bfba1275cdc10c560518dd28a5dd74af3ef9",
        "file:events.jsonl":
            "ed81b53120e6bfbdf41b501efc0a3a965300737fbfb63c474caaa61240128711",
        "file:punk-records.json":
            "36d51bf019b646fb65d0b9a56f18b55509c558acb99b33e268aa2d0ebf179592",
    },
}


# argv builders get the case and return the command line under test (the mission folder is added by the case)
SCENARIOS = [
    Scenario("init", prep_none, lambda c: ["init", "--goal", "g", "--mode", "light", "--mission-id", MISSION_ID],
             True, (1, 4, 1)),
    Scenario("append", prep_light, lambda c: ["append", "--draft-file", c.draft_file([draft(EDISON, "proposal")])],
             True, (2, 8, 2)),
    Scenario("note", prep_light, lambda c: ["note", "--text", "A note."],
             True, (2, 5, 2)),
    Scenario("flag", prep_light, lambda c: ["flag", "--text", "Suspect.", "--refs", "r-001"],
             True, (2, 5, 2)),
    Scenario("approve", prep_atlas_verdict, lambda c: ["approve", "--note", "Go."],
             True, (4, 16, 3)),
    Scenario("decide-reactivate", prep_refusal, lambda c: ["decide", "--decision", "reactivate", "--note", "Try."],
             True, (3, 10, 2)),
    Scenario("decide-incomplete", prep_refusal, lambda c: ["decide", "--decision", "incomplete", "--reason", "No."],
             False, (2, 10, 1)),
    Scenario("abort", prep_light, lambda c: ["abort", "--reason", "Stop."],
             False, (1, 6, 1)),
    Scenario("fail", prep_light, lambda c: ["fail", "--reason", "Broken."],
             False, (1, 6, 1)),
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
        """The output in a form that does not depend on the system or on the folder: the mission folder is replaced
        by a marker and the separators of a path under it are `/` (Windows prints a backslash, Linux a slash)."""
        if isinstance(value, str):
            value = value.replace(str(self.dir), "<DIR>")
            return value.replace("\\", "/") if value.startswith("<DIR>") else value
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
                self.assertEqual(digests_of(out, files), EXPECTED_DIGESTS[scenario.name])


if __name__ == "__main__":
    unittest.main()
