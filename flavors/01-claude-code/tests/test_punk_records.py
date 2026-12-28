# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Tests for .claude/vegapunk/punk_records.py (run: python -m unittest discover -s <this dir>)."""
from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import inspect
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from jsonschema import Draft202012Validator, FormatChecker

VEGAPUNK_DIR = Path(__file__).resolve().parent.parent / ".claude" / "vegapunk"
sys.path.insert(0, str(VEGAPUNK_DIR))
try:
    import punk_records
    from punk_core import views as punk_views
    from punk_core import actions as punk_actions
    from punk_core import mission as punk_mission
    from punk_core import protocol as punk_protocol
finally:
    sys.path.remove(str(VEGAPUNK_DIR))

SCRIPT = VEGAPUNK_DIR / "punk_records.py"
TERMINAL_EVENTS = {"mission_completed", "mission_incomplete", "mission_failed", "mission_aborted"}


def load_schema(name: str) -> Draft202012Validator:
    schema = json.loads((VEGAPUNK_DIR / name).read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=FormatChecker())


RECORDS_VALIDATOR = load_schema("punk-records.schema.json")
EVENT_VALIDATOR = load_schema("event.schema.json")


def draft(author, rtype, content="Content.", refs=None, **extra):
    d = {"author": author, "type": rtype, "content": content, "refs": refs or []}
    if rtype == "finding":
        d.update(provenance="unsourced", sources=[])
    elif rtype == "ops_log":
        d.update(ready_to_close=True)
    d.update(extra)
    return d


APPROVAL_PAUSE = {"phase": "HITL_APPROVAL", "actor": "stella", "action": "await_hitl",
                  "kind": "approval", "decisions": ["approve", "abort"], "record_id": "r-003"}


def without_context(nxt):
    return {k: v for k, v in nxt.items() if k not in ("context_file", "context_sha256")}


def ctx_of(nxt):
    """The context a satellite would read: the file that `next` points to."""
    return json.loads(Path(nxt["context_file"]).read_text(encoding="utf-8"))


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name) / "mission"

    # -- CLI helpers -----------------------------------------------------
    def run_cli(self, *args, stdin=None, mission=True):
        cmd = [sys.executable, str(SCRIPT), *args]
        if mission and args[0] != "init":
            cmd += ["--mission-dir", str(self.dir)]
        proc = subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8")
        try:
            out = json.loads(proc.stdout)
        except ValueError:
            self.fail(f"stdout is not JSON: {proc.stdout!r} / stderr: {proc.stderr!r}")
        return proc.returncode, out

    def init(self, mode, *extra):
        if "--max-rework-cycles" not in extra:  # the old tests run without rework unless a test passes its own cap
            extra = (*extra, "--max-rework-cycles", "0")
        code, out = self.run_cli("init", "--goal", "Test goal", "--constraint", "Be short",
                                 "--mode", mode, "--mission-dir", str(self.dir), *extra)
        self.assertEqual(code, 0, out)
        return out

    def set_rework_cap(self, cap):
        path = self.dir / "punk-records.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["mission"]["max_rework_cycles"] = cap
        path.write_bytes((json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))

    def append(self, *drafts):
        code, out = self.run_cli("append", "--draft-file", "-", stdin=json.dumps(list(drafts)))
        self.assertEqual(code, 0, out)
        return out

    def append_error(self, text):
        before = self.snapshot()
        code, out = self.run_cli("append", "--draft-file", "-", stdin=text)
        self.assertNotEqual(code, 0, out)
        self.assertFalse(out["ok"])
        self.assertTrue(out["errors"])
        self.assertEqual(self.snapshot(), before, "a rejected draft must not write anything")
        return out["errors"]

    def snapshot(self):
        return {p.relative_to(self.dir).as_posix(): p.read_bytes() for p in sorted(self.dir.rglob("*")) if p.is_file()}

    # -- invariants ------------------------------------------------------
    def doc(self):
        return json.loads((self.dir / "punk-records.json").read_text(encoding="utf-8"))

    def events(self):
        text = (self.dir / "events.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("\r", text)
        return [json.loads(line) for line in text.split("\n") if line]

    def assert_valid(self):
        doc = self.doc()
        self.assertEqual([], [e.message for e in RECORDS_VALIDATOR.iter_errors(doc)])
        events = self.events()
        for ev in events:
            self.assertEqual([], [e.message for e in EVENT_VALIDATOR.iter_errors(ev)], ev)
        self.assertEqual([e["seq"] for e in events], list(range(1, len(events) + 1)))
        terminal = [e for e in events if e["type"] in TERMINAL_EVENTS]
        if doc["state"]["status"] == "active":
            self.assertEqual(terminal, [])
        else:
            self.assertEqual(len(terminal), 1)
            self.assertEqual(events[-1], terminal[0])
        return doc, events

    def phases(self):
        return [e["payload"]["to"] for e in self.events() if e["type"] == "phase_changed"]


class LifecycleTests(Base):
    def test_1_light_without_hitl(self):
        out = self.init("light")
        self.assertEqual(without_context(out["next"]), {"phase": "IDEATION", "actor": "punk-03-edison", "action": "invoke_satellite"})
        out = self.append(draft("punk-03-edison", "proposal", refs=["r-001"]))
        self.assertEqual(out["next"]["phase"], "VERDICT")
        out = self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED", refs=["r-002"]))
        self.assertEqual(out["next"], {"phase": "COMPLETED", "actor": None, "action": "completed"})
        doc, events = self.assert_valid()
        self.assertEqual(doc["state"]["status"], "completed")
        self.assertEqual(self.phases(), ["IDEATION", "VERDICT", "COMPLETED"])
        self.assertNotIn("hitl_requested", [e["type"] for e in events])
        goal = doc["records"][0]
        self.assertEqual((goal["id"], goal["author"], goal["type"]), ("r-001", "stella", "goal"))
        self.assertIn("## Outcome", goal["content"])
        self.assertIn("## Constraints", goal["content"])
        self.assertIn("## Done-criteria\nNone.", goal["content"])

    def test_init_goal_has_three_sections(self):
        code, out = self.run_cli(
            "init", "--goal", "Pick a name", "--constraint", "One page", "--constraint", "No tooling",
            "--done-criterion", "Covers every item", "--done-criterion", "Readable once",
            "--mode", "light", "--mission-dir", str(self.dir),
        )
        self.assertEqual(code, 0, out)
        doc, _ = self.assert_valid()
        self.assertEqual(
            doc["records"][0]["content"],
            "## Outcome\nPick a name\n\n## Constraints\n- One page\n- No tooling\n\n"
            "## Done-criteria\n- Covers every item\n- Readable once",
        )

    def test_2_light_with_hitl_after_verdict(self):
        self.init("light", "--hitl-after-verdict")
        self.append(draft("punk-03-edison", "proposal"))
        out = self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.assertEqual(out["next"], APPROVAL_PAUSE)
        events = self.events()
        requested = [e for e in events if e["type"] == "hitl_requested"]
        self.assertEqual(requested[0]["payload"]["record_id"], "r-003")
        out = self.run_cli("approve", "--note", "Go.")[1]
        self.assertEqual(out["next"]["action"], "completed")
        doc, events = self.assert_valid()
        self.assertEqual(doc["records"][-1]["type"], "approval")
        self.assertEqual(self.phases()[-2:], ["HITL_APPROVAL", "COMPLETED"])
        self.assertIn("hitl_resolved", [e["type"] for e in events])

    def test_3_standard_blocking_critiques_hit_loop_limit(self):
        self.init("standard")
        self.append(draft("punk-04-pythagoras", "finding", refs=["r-001"]))
        self.append(draft("punk-03-edison", "proposal"))
        for expected_iteration in (1, 2):
            out = self.append(draft("punk-02-lilith", "critique", blocking=True))
            self.assertEqual(out["next"]["phase"], "REVISION")
            self.assertEqual(self.doc()["state"]["iteration"], expected_iteration)
            self.append(draft("punk-03-edison", "revision"))
        out = self.append(draft("punk-02-lilith", "critique", blocking=True))
        self.assertEqual(without_context(out["next"]), {"phase": "VERDICT", "actor": "punk-01-shaka", "action": "invoke_satellite"})
        self.assertEqual(self.doc()["state"]["iteration"], 2)
        errors = self.append_error(json.dumps([draft("punk-01-shaka", "verdict", verdict="NEEDS_REVISION")]))
        self.assertTrue(any("NEEDS_REVISION" in e for e in errors))
        out = self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.assertEqual(out["next"]["action"], "completed")
        doc, _ = self.assert_valid()
        self.assertEqual(doc["state"]["iteration"], 2)
        self.assertEqual(
            self.phases(),
            ["RESEARCH", "IDEATION", "CRITIQUE", "REVISION", "CRITIQUE", "REVISION", "CRITIQUE", "VERDICT", "COMPLETED"],
        )

    def test_3b_needs_revision_goes_back_to_revision(self):
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"))
        out = self.append(draft("punk-01-shaka", "verdict", verdict="NEEDS_REVISION"))
        self.assertEqual(out["next"]["phase"], "REVISION")
        self.assertEqual(self.doc()["state"]["iteration"], 1)
        out = self.append(draft("punk-03-edison", "revision"))
        self.assertEqual(out["next"]["phase"], "VERDICT")  # no lilith in light mode
        self.assert_valid()

    def test_4_max_iterations_zero_blocking_goes_to_verdict(self):
        self.init("standard", "--max-iterations", "0")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        out = self.append(draft("punk-02-lilith", "critique", blocking=True))
        self.assertEqual(out["next"]["phase"], "VERDICT")
        self.assertEqual(self.doc()["state"]["iteration"], 0)
        self.assertTrue(self.append_error(json.dumps([draft("punk-01-shaka", "verdict", verdict="NEEDS_REVISION")])))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.assert_valid()
        self.assertNotIn("REVISION", self.phases())

    def test_5_full_egghead(self):
        out = self.init("full")
        self.assertEqual(out["next"]["phase"], "RESEARCH")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        out = self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.assertEqual(out["next"], {**APPROVAL_PAUSE, "record_id": "r-005"})
        self.assertTrue(self.append_error(json.dumps([draft("punk-05-atlas", "artifact")])))  # no drafts at HITL
        out = self.run_cli("approve")[1]
        self.assertEqual(without_context(out["next"]), {"phase": "EXECUTION", "actor": "punk-05-atlas", "action": "invoke_satellite"})
        out = self.append(draft("punk-05-atlas", "artifact"))
        self.assertEqual(out["next"]["phase"], "OPERATIONS")
        out = self.append(draft("punk-06-york", "ops_log", "Done."))
        self.assertEqual(out["next"]["action"], "completed")
        doc, events = self.assert_valid()
        self.assertEqual(
            self.phases(),
            ["RESEARCH", "IDEATION", "CRITIQUE", "VERDICT", "HITL_APPROVAL", "EXECUTION", "OPERATIONS", "COMPLETED"],
        )
        self.assertEqual(len([e for e in events if e["type"] == "hitl_requested"]), 1)
        self.assertEqual(len([e for e in events if e["type"] == "satellite_activated"]), 6)

    def test_5b_atlas_without_york_skips_operations(self):
        self.init("light", "--roster", "punk-03-edison", "punk-01-shaka", "punk-05-atlas")
        self.append(draft("punk-03-edison", "proposal"))
        out = self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.assertEqual(out["next"]["action"], "await_hitl")  # mandatory with atlas
        self.run_cli("approve")
        self.append(draft("punk-05-atlas", "artifact"))
        self.assertEqual(self.doc()["state"]["status"], "completed")
        self.assert_valid()

    def test_6a_rejected_fails(self):
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"))
        out = self.append(draft("punk-01-shaka", "verdict", verdict="REJECTED"))
        self.assertEqual(out["next"], {"phase": "FAILED", "actor": None, "action": "failed"})
        doc, events = self.assert_valid()
        self.assertEqual(doc["state"]["status"], "failed")
        self.assertEqual(events[-1]["type"], "mission_failed")
        self.assertIn("REJECTED", events[-1]["payload"]["reason"])
        code, out = self.run_cli("append", "--draft-file", "-", stdin="[]")
        self.assertNotEqual(code, 0)

    def test_6b_abort_midway(self):
        self.init("standard")
        self.append(draft("punk-04-pythagoras", "finding"))
        code, out = self.run_cli("abort", "--reason", "Wrong goal")
        self.assertEqual(code, 0)
        self.assertEqual(out["next"]["action"], "aborted")
        doc, events = self.assert_valid()
        self.assertEqual(doc["state"]["phase"], "ABORTED")
        self.assertEqual(doc["state"]["status"], "aborted")
        self.assertEqual(events[-1]["type"], "mission_aborted")
        self.assertNotIn("hitl_resolved", [e["type"] for e in events])
        self.assertNotEqual(self.run_cli("abort", "--reason", "again")[0], 0)

    def test_6c_abort_at_hitl_emits_hitl_resolved(self):
        self.init("light", "--hitl-after-verdict")
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.run_cli("abort", "--reason", "No")
        _, events = self.assert_valid()
        self.assertEqual([e["type"] for e in events[-3:]], ["hitl_resolved", "phase_changed", "mission_aborted"])
        self.assertEqual(events[-3]["payload"]["decision"], "aborted")

    def test_6d_fail_command(self):
        self.init("light")
        code, _ = self.run_cli("fail", "--reason", "Boom")
        self.assertEqual(code, 0)
        doc, events = self.assert_valid()
        self.assertEqual((doc["state"]["status"], events[-1]["type"]), ("failed", "mission_failed"))

    def test_approve_outside_hitl_is_rejected(self):
        self.init("light")
        before = self.snapshot()
        self.assertNotEqual(self.run_cli("approve")[0], 0)
        self.assertEqual(self.snapshot(), before)

    def test_status_hides_content(self):
        self.init("standard")
        code, out = self.run_cli("status")
        self.assertEqual(code, 0)
        self.assertEqual(out["phase"], "RESEARCH")
        self.assertEqual(out["roster"], ["punk-04-pythagoras", "punk-03-edison", "punk-02-lilith", "punk-01-shaka"])
        self.assertEqual(out["records"], [{"id": "r-001", "author": "stella", "type": "goal", "phase": "DEFINED", "iteration": 0}])
        self.assertNotIn("content", json.dumps(out))

    def test_draft_file_argument(self):
        self.init("light")
        path = Path(self._tmp.name) / "d.json"
        path.write_text(json.dumps([draft("punk-03-edison", "proposal")]), encoding="utf-8")
        code, out = self.run_cli("append", "--draft-file", str(path))
        self.assertEqual(code, 0, out)

    def test_notes_are_accepted_alongside_the_main_record(self):
        self.init("light")
        out = self.append(draft("punk-03-edison", "note", "Aside."), draft("punk-03-edison", "proposal"))
        self.assertEqual(out["records"], ["r-002", "r-003"])
        self.assert_valid()

    def test_status_returns_the_whole_document_in_a_fixed_key_order(self):
        self.init("standard", "--mission-id", "m-status", "--hitl-after-verdict")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=True))
        self.append(draft("punk-03-edison", "revision"))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        code, out = self.run_cli("status")
        self.assertEqual(code, 0, out)

        def row(number, author, rtype, phase, iteration, **extra):
            return {"id": f"r-{number:03d}", "author": author, "type": rtype, "phase": phase,
                    "iteration": iteration, **extra}

        self.assertEqual(out, {
            "ok": True,
            "mission_id": "m-status",
            "phase": "HITL_APPROVAL",
            "iteration": 1,
            "max_iterations": 2,
            "max_rework_cycles": 0,
            "rework_cycles_used": 0,
            "status": "active",
            "roster": ["punk-04-pythagoras", "punk-03-edison", "punk-02-lilith", "punk-01-shaka"],
            "next": {"phase": "HITL_APPROVAL", "actor": "stella", "action": "await_hitl",
                     "kind": "approval", "decisions": ["approve", "abort"], "record_id": "r-007"},
            "records": [
                row(1, "stella", "goal", "DEFINED", 0),
                row(2, "punk-04-pythagoras", "finding", "RESEARCH", 0),
                row(3, "punk-03-edison", "proposal", "IDEATION", 0),
                row(4, "punk-02-lilith", "critique", "CRITIQUE", 0, blocking=True),
                row(5, "punk-03-edison", "revision", "REVISION", 1),
                row(6, "punk-02-lilith", "critique", "CRITIQUE", 1, blocking=False),
                row(7, "punk-01-shaka", "verdict", "VERDICT", 1, verdict="APPROVED"),
            ],
        })
        self.assertEqual(list(out), ["ok", "mission_id", "phase", "iteration", "max_iterations",
                                     "max_rework_cycles", "rework_cycles_used", "status",
                                     "roster", "next", "records"])

    def test_approve_response_key_order(self):
        cases = (
            ("satellite", ("--roster", "punk-03-edison", "punk-01-shaka", "punk-05-atlas"),
             ["phase", "actor", "action", "context_file", "context_sha256"]),
            ("completed", ("--hitl-after-verdict",), ["phase", "actor", "action"]),
        )
        for name, options, next_keys in cases:
            with self.subTest(name):
                self.dir = Path(self._tmp.name) / name
                self.init("light", *options)
                self.append(draft("punk-03-edison", "proposal"))
                self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
                code, out = self.run_cli("approve")
                self.assertEqual(code, 0, out)
                self.assertIs(out["ok"], True)
                self.assertEqual(list(out), ["ok", "next"])
                self.assertEqual(list(out["next"]), next_keys)

    def test_fail_response_key_order(self):
        self.init("light")
        code, out = self.run_cli("fail", "--reason", "Boom")
        self.assertEqual(code, 0, out)
        self.assertIs(out["ok"], True)
        self.assertEqual(list(out), ["ok", "next"])
        self.assertEqual(list(out["next"]), ["phase", "actor", "action"])


class InvalidDraftTests(Base):
    def setUp(self):
        super().setUp()
        self.init("standard")  # active: RESEARCH / pythagoras
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))  # now CRITIQUE / lilith

    def test_wrong_author(self):
        self.append_error(json.dumps([draft("punk-03-edison", "critique", blocking=False)]))

    def test_lilith_writing_verdict(self):
        self.append_error(json.dumps([draft("punk-02-lilith", "verdict", verdict="APPROVED")]))

    def test_critique_without_blocking(self):
        errors = self.append_error(json.dumps([draft("punk-02-lilith", "critique")]))
        self.assertTrue(any("blocking" in e for e in errors))

    def test_two_critiques(self):
        self.append_error(json.dumps([draft("punk-02-lilith", "critique", blocking=False)] * 2))

    def test_note_only(self):
        self.append_error(json.dumps([draft("punk-02-lilith", "note")]))

    def test_nonexistent_ref(self):
        errors = self.append_error(json.dumps([draft("punk-02-lilith", "critique", refs=["r-099"], blocking=False)]))
        self.assertTrue(any("r-099" in e for e in errors))

    def test_draft_with_id_field(self):
        errors = self.append_error(json.dumps([draft("punk-02-lilith", "critique", blocking=False, id="r-010")]))
        self.assertTrue(any("'id'" in e for e in errors))

    def test_runtime_fields_rejected(self):
        for field, value in (("phase", "CRITIQUE"), ("iteration", 0), ("created_at", "2026-01-01T00:00:00Z")):
            self.append_error(json.dumps([draft("punk-02-lilith", "critique", blocking=False, **{field: value})]))

    def test_not_json(self):
        self.append_error("this is not json")

    def test_not_an_array_or_empty(self):
        self.append_error("{}")
        self.append_error("[]")
        self.append_error("[1]")

    def test_blocking_on_non_critique(self):
        self.append_error(json.dumps([draft("punk-02-lilith", "critique", blocking=False),
                                      draft("punk-02-lilith", "note", blocking=True)]))

    def test_out_of_range_confidence(self):
        self.append_error(json.dumps([draft("punk-02-lilith", "critique", blocking=False, confidence=1.5)]))

    def test_rejected_drafts_do_not_advance_state(self):
        self.append_error("nope")
        self.assertEqual(self.run_cli("status")[1]["phase"], "CRITIQUE")


class InitTests(Base):
    def test_8_roster_without_shaka(self):
        code, out = self.run_cli("init", "--goal", "G", "--mode", "light",
                                 "--roster", "punk-03-edison", "punk-02-lilith",
                                 "--mission-dir", str(self.dir))
        self.assertNotEqual(code, 0)
        self.assertTrue(any("punk-01-shaka" in e for e in out["errors"]))
        self.assertFalse(self.dir.exists())

    def test_non_canonical_roster_id(self):
        code, out = self.run_cli("init", "--goal", "G", "--mode", "light",
                                 "--roster", "punk-01-shaka", "punk-07-nobody",
                                 "--mission-dir", str(self.dir))
        self.assertNotEqual(code, 0)
        self.assertFalse(self.dir.exists())

    def test_init_twice_is_rejected(self):
        self.init("light")
        before = self.snapshot()
        code, _ = self.run_cli("init", "--goal", "G", "--mode", "light", "--mission-dir", str(self.dir))
        self.assertNotEqual(code, 0)
        self.assertEqual(self.snapshot(), before)

    def test_engine_json_and_defaults(self):
        self.init("light", "--hitl-after-verdict")
        engine = json.loads((self.dir / "engine.json").read_text(encoding="utf-8"))
        self.assertTrue(engine["hitl_after_verdict"])
        doc = self.doc()
        self.assertEqual(doc["mission"]["max_iterations"], 2)
        self.assertEqual(doc["mission"]["roster"], ["punk-03-edison", "punk-01-shaka"])
        self.assertEqual(doc["mission"]["constraints"], ["Be short"])
        self.assertEqual(doc["state"], {**doc["state"], "iteration": 0, "status": "active"})

    JSON_RULE = "Output must be valid JSON: escape backslashes and double quotes inside strings."

    def assertLimits(self, got, limits):
        self.assertEqual({k: v for k, v in got.items() if k != "rules"}, limits)
        self.assertIn(self.JSON_RULE, got["rules"])

    def test_json_rule_comes_from_the_script_for_every_satellite(self):
        out = self.init("standard")
        self.assertIn(self.JSON_RULE, ctx_of(out["next"])["runtime_limits"]["rules"])
        nxt = self.append(draft("punk-04-pythagoras", "finding"))["next"]
        self.assertIn(self.JSON_RULE, ctx_of(nxt)["runtime_limits"]["rules"])
        self.assertNotEqual(nxt["actor"], "punk-04-pythagoras")

    def test_json_contract_covers_the_final_response_only(self):
        new = ("Your final response is only the JSON array of record drafts; "
               "before it, use your tools whenever your task needs them.")
        old = "Respond with only the JSON array of record drafts."
        rules = ctx_of(self.init("standard")["next"])["runtime_limits"]["rules"]
        self.assertIn(new, rules)
        self.assertNotIn(old, rules)

    def test_search_limit_defaults_to_3(self):
        out = self.init("light")
        engine = json.loads((self.dir / "engine.json").read_text(encoding="utf-8"))
        self.assertEqual(engine["search_limit"], 3)
        limits = {"web_searches": 3, "draft_words": 250}
        self.assertLimits(ctx_of(out["next"])["runtime_limits"], limits)
        code, ctx = self.run_cli("context")
        self.assertEqual(code, 0, ctx)
        self.assertLimits(ctx["runtime_limits"], limits)

    def test_search_limit_reaches_context_and_next_context(self):
        out = self.init("standard", "--search-limit", "6")
        limits = {"web_searches": 6, "draft_words": 250}
        self.assertLimits(ctx_of(out["next"])["runtime_limits"], limits)
        code, ctx = self.run_cli("context")
        self.assertEqual(code, 0, ctx)
        self.assertLimits(ctx["runtime_limits"], limits)
        nxt = self.append(draft("punk-04-pythagoras", "finding"))["next"]
        self.assertLimits(ctx_of(nxt)["runtime_limits"], limits)

    def test_search_limit_zero_is_allowed(self):
        out = self.init("light", "--search-limit", "0")
        self.assertEqual(ctx_of(out["next"])["runtime_limits"]["web_searches"], 0)

    def test_negative_search_limit_is_rejected(self):
        code, out = self.run_cli("init", "--goal", "G", "--mode", "light",
                                 "--mission-dir", str(self.dir), "--search-limit", "-1")
        self.assertNotEqual(code, 0)
        self.assertFalse(out["ok"])
        self.assertFalse((self.dir / "punk-records.json").exists())

    def test_mission_without_search_limit_uses_3(self):
        self.init("light")
        (self.dir / "engine.json").write_text('{"hitl_after_verdict": false}\n', encoding="utf-8")
        code, ctx = self.run_cli("context")
        self.assertEqual(code, 0, ctx)
        self.assertLimits(ctx["runtime_limits"], {"web_searches": 3, "draft_words": 250})

    def init_raw(self, *args):
        return self.run_cli("init", "--mode", "light", "--mission-dir", str(self.dir), *args)

    def test_goal_from_file_is_used_exactly(self):
        text = "Line one\n\n  Indented line with \"quotes\" and accents: café\nLast line"
        goal_file = Path(self._tmp.name) / "goal.txt"
        goal_file.write_bytes((text + "\n").encode("utf-8"))
        code, out = self.init_raw("--goal-file", str(goal_file))
        self.assertEqual(code, 0, out)
        doc = self.doc()
        self.assertEqual(doc["mission"]["goal"], text)
        self.assertTrue(doc["records"][0]["content"].startswith(f"## Outcome\n{text}\n\n## Constraints"))

    def test_empty_goal_file_is_rejected(self):
        goal_file = Path(self._tmp.name) / "goal.txt"
        goal_file.write_text("  \n", encoding="utf-8")
        code, out = self.init_raw("--goal-file", str(goal_file))
        self.assertNotEqual(code, 0)
        self.assertFalse(out["ok"])
        self.assertFalse((self.dir / "punk-records.json").exists())

    def test_goal_and_goal_file_together_are_rejected(self):
        goal_file = Path(self._tmp.name) / "goal.txt"
        goal_file.write_text("G", encoding="utf-8")
        code, out = self.init_raw("--goal", "G", "--goal-file", str(goal_file))
        self.assertNotEqual(code, 0)
        self.assertFalse((self.dir / "punk-records.json").exists())

    def test_no_goal_is_rejected(self):
        code, out = self.init_raw()
        self.assertNotEqual(code, 0)
        self.assertFalse((self.dir / "punk-records.json").exists())

    def test_draft_words_defaults_to_250(self):
        out = self.init("light")
        engine = json.loads((self.dir / "engine.json").read_text(encoding="utf-8"))
        self.assertEqual(engine["draft_words"], 250)
        self.assertEqual(ctx_of(out["next"])["runtime_limits"]["draft_words"], 250)

    def test_draft_words_reaches_context_and_next_context(self):
        out = self.init("standard", "--draft-words", "500")
        self.assertEqual(ctx_of(out["next"])["runtime_limits"]["draft_words"], 500)
        code, ctx = self.run_cli("context")
        self.assertEqual(code, 0, ctx)
        self.assertEqual(ctx["runtime_limits"]["draft_words"], 500)
        nxt = self.append(draft("punk-04-pythagoras", "finding"))["next"]
        self.assertEqual(ctx_of(nxt)["runtime_limits"]["draft_words"], 500)

    def test_invalid_draft_words_is_rejected(self):
        for value in ("0", "-5"):
            code, out = self.init_raw("--goal", "G", "--draft-words", value)
            self.assertNotEqual(code, 0, value)
            self.assertFalse(out["ok"])
            self.assertFalse((self.dir / "punk-records.json").exists())

    def test_mission_without_draft_words_uses_250(self):
        self.init("light")
        (self.dir / "engine.json").write_text('{"hitl_after_verdict": false}\n', encoding="utf-8")
        code, ctx = self.run_cli("context")
        self.assertEqual(code, 0, ctx)
        self.assertEqual(ctx["runtime_limits"]["draft_words"], 250)

    def test_default_mission_dir_uses_mission_id(self):
        cwd = Path(self._tmp.name)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "init", "--goal", "G", "--mode", "light", "--mission-id", "m-1"],
            capture_output=True, text=True, cwd=cwd, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue((cwd / ".vegapunk" / "missions" / "m-1" / "punk-records.json").is_file())


class ContextTests(Base):
    def context(self, *args):
        code, out = self.run_cli("context", *args)
        self.assertEqual(code, 0, out)
        return out

    def ids(self, out):
        return [r["id"] for r in out["records"]]

    def write_mission(self, phase, iteration, records, roster=None):
        """Hand-write a mission folder (for scenarios the real cycle cannot reach)."""
        ts = "2026-01-01T00:00:00Z"
        full = []
        for i, (author, rtype, rphase, riter, refs, extra) in enumerate(records, 1):
            rec = {"id": f"r-{i:03d}", "author": author, "type": rtype, "phase": rphase,
                   "iteration": riter, "content": f"{rtype} {i}", "refs": refs, **extra, "created_at": ts}
            full.append(rec)
        doc = {
            "schema_version": "0.3.0",
            "mission": {"id": "m-hand", "goal": "G", "mode": "standard", "constraints": [],
                        "roster": roster or ["punk-04-pythagoras", "punk-03-edison", "punk-02-lilith", "punk-01-shaka"],
                        "max_iterations": 2, "research_rounds": 1, "created_at": ts},
            "state": {"phase": phase, "iteration": iteration, "research_round": 1, "status": "active",
                      "updated_at": ts},
            "records": full,
        }
        self.assertEqual([], [e.message for e in RECORDS_VALIDATOR.iter_errors(doc)])
        self.dir.mkdir(parents=True)
        (self.dir / "punk-records.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        (self.dir / "events.jsonl").write_text("", encoding="utf-8")
        (self.dir / "engine.json").write_text('{"hitl_after_verdict": false}\n', encoding="utf-8")

    def loop_to_revision_2(self):
        """Standard mission stopped at REVISION, iteration 2. Record ids:
        r-001 goal, r-002 finding, r-003/r-004 notes (it 0), r-005 proposal, r-006 blocking critique (it 0),
        r-007 revision (it 1, cites r-004), r-008 blocking critique (it 1)."""
        self.init("standard")
        self.append(draft("punk-04-pythagoras", "finding", refs=["r-001"]),
                    draft("punk-04-pythagoras", "note", "Uncited."),
                    draft("punk-04-pythagoras", "note", "Cited later."))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=True))
        self.append(draft("punk-03-edison", "revision", refs=["r-004"]))
        self.append(draft("punk-02-lilith", "critique", blocking=True))
        self.assertEqual(self.doc()["state"]["iteration"], 2)

    def test_1_pythagoras_never_receives_unreadable_types(self):
        self.write_mission("RESEARCH", 0, [
            ("stella", "goal", "DEFINED", 0, [], {}),
            ("punk-03-edison", "proposal", "IDEATION", 0, ["r-001"], {}),
            ("punk-02-lilith", "critique", "CRITIQUE", 0, ["r-002"], {"blocking": False}),
            ("punk-02-lilith", "note", "CRITIQUE", 0, [], {}),
        ])
        out = self.context()
        self.assertEqual(out["satellite"], "punk-04-pythagoras")
        self.assertEqual(self.ids(out), ["r-001", "r-003", "r-004"])
        self.assertNotIn("proposal", {r["type"] for r in out["records"]})
        self.assertEqual(out["selection"], {"mode": "selective", "records_passed": 3, "records_readable": 3,
                                            "content_chars": sum(len(r["content"]) for r in out["records"])})
        self.assertEqual(out["mission"], {"goal": "G", "mode": "standard", "constraints": [],
                                          "roster": ["punk-04-pythagoras", "punk-03-edison", "punk-02-lilith", "punk-01-shaka"],
                                          "max_iterations": 2, "research_rounds": 1})
        self.assertEqual(out["state"], {"phase": "RESEARCH", "iteration": 0, "research_round": 1})

    def test_2_edison_in_revision_selects_recent_iterations_and_refs(self):
        self.loop_to_revision_2()
        out = self.context()
        self.assertEqual(out["satellite"], "punk-03-edison")
        # r-003 (uncited it-0 note), r-005 (proposal it 0) and r-006 (critique it 0) are left out;
        # r-004 (it 0) comes in through the ref of r-007.
        self.assertEqual(self.ids(out), ["r-001", "r-002", "r-004", "r-007", "r-008"])
        self.assertEqual(out["selection"]["records_readable"], 8)

    def test_3_shaka_receives_old_blocking_critiques(self):
        self.loop_to_revision_2()
        self.append(draft("punk-03-edison", "revision"))
        self.append(draft("punk-02-lilith", "critique", blocking=True))
        out = self.context()
        self.assertEqual(out["satellite"], "punk-01-shaka")
        self.assertEqual(out["state"], {"phase": "VERDICT", "iteration": 2, "research_round": 1})
        self.assertIn("r-006", self.ids(out))  # blocking critique of iteration 0, cited by no one
        self.assertNotIn("r-003", self.ids(out))

    def test_4_records_are_unaltered_and_in_original_order(self):
        self.loop_to_revision_2()
        by_id = {r["id"]: r for r in self.doc()["records"]}
        for args in ((), ("--full",), ("--include", "r-003")):
            out = self.context(*args)
            self.assertEqual(self.ids(out), sorted(self.ids(out)))
            for rec in out["records"]:
                self.assertEqual(rec, by_id[rec["id"]])

    def test_5_full_returns_every_readable_record(self):
        self.loop_to_revision_2()
        selective, full = self.context(), self.context("--full")
        self.assertEqual(full["selection"]["mode"], "full")
        self.assertEqual(self.ids(full), [f"r-{i:03d}" for i in range(1, 9)])
        self.assertLessEqual(selective["selection"]["records_passed"], full["selection"]["records_passed"])
        self.assertLess(selective["selection"]["content_chars"], full["selection"]["content_chars"])

    def test_5b_full_still_filters_by_type(self):
        self.write_mission("RESEARCH", 0, [
            ("stella", "goal", "DEFINED", 0, [], {}),
            ("punk-03-edison", "proposal", "IDEATION", 0, [], {}),
        ])
        self.assertEqual(self.ids(self.context("--full")), ["r-001"])

    def test_6_include_adds_old_readable_record(self):
        self.loop_to_revision_2()
        out = self.context("--include", "r-003")
        self.assertIn("r-003", self.ids(out))
        self.assertEqual(out["selection"]["records_passed"], self.context()["selection"]["records_passed"] + 1)
        out = self.context("--include", "r-003", "--include", "r-005")  # repeated flags accumulate
        self.assertTrue({"r-003", "r-005"} <= set(self.ids(out)))

    def test_6b_include_also_passes_readable_refs_of_the_included_record(self):
        self.write_mission("REVISION", 2, [
            ("stella", "goal", "DEFINED", 0, [], {}),
            ("punk-04-pythagoras", "note", "RESEARCH", 0, [], {}),
            ("punk-04-pythagoras", "note", "RESEARCH", 0, ["r-002"], {}),
            ("punk-04-pythagoras", "note", "RESEARCH", 0, [], {}),
        ])
        self.assertEqual(self.ids(self.context()), ["r-001"])
        self.assertEqual(self.ids(self.context("--include", "r-003")), ["r-001", "r-002", "r-003"])

    def test_6c_include_rejects_missing_or_unreadable_ids(self):
        self.write_mission("RESEARCH", 0, [
            ("stella", "goal", "DEFINED", 0, [], {}),
            ("punk-03-edison", "proposal", "IDEATION", 0, [], {}),
        ])
        for bad in ("r-099", "r-002"):  # nonexistent / proposal, unreadable for pythagoras
            code, out = self.run_cli("context", "--include", bad)
            self.assertNotEqual(code, 0)
            self.assertFalse(out["ok"])
            self.assertNotIn("records", out)
            self.assertTrue(any(bad in e for e in out["errors"]))
        code, out = self.run_cli("context", "--include", "r-001", "r-099")
        self.assertNotEqual(code, 0)
        self.assertNotIn("records", out)

    def test_7_context_requires_an_active_satellite(self):
        self.init("light", "--hitl-after-verdict")
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        code, out = self.run_cli("context")
        self.assertNotEqual((code, out["ok"]), (0, True))
        self.assertTrue(out["errors"])
        self.run_cli("approve")
        self.assertEqual(self.doc()["state"]["phase"], "COMPLETED")
        self.assertNotEqual(self.run_cli("context")[0], 0)
        self.run_cli("init", "--goal", "G", "--mode", "light", "--mission-dir", str(self.dir.parent / "m2"))
        aborted = self.dir.parent / "m2"
        proc = subprocess.run([sys.executable, str(SCRIPT), "abort", "--reason", "x", "--mission-dir", str(aborted)],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        proc = subprocess.run([sys.executable, str(SCRIPT), "context", "--mission-dir", str(aborted)],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(json.loads(proc.stdout)["ok"])

    def test_8_context_is_read_only(self):
        self.loop_to_revision_2()
        before = self.snapshot()
        self.context()
        self.context("--full")
        self.context("--include", "r-003")
        self.run_cli("context", "--include", "r-099")
        self.assertEqual(self.snapshot(), before)


class ShowTests(Base):
    def setUp(self):
        super().setUp()
        self.init("light", "--hitl-after-verdict")
        self.append(draft("punk-03-edison", "proposal", content="Plan A.", refs=["r-001"]))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED", refs=["r-002"]))

    def test_returns_records_identical_to_stored_in_requested_order(self):
        stored = {r["id"]: r for r in self.doc()["records"]}
        code, out = self.run_cli("show", "r-003", "r-001")
        self.assertEqual(code, 0, out)
        self.assertTrue(out["ok"])
        self.assertEqual(out["records"], [stored["r-003"], stored["r-001"]])

    def test_unknown_id_is_an_error_without_partial_output(self):
        code, out = self.run_cli("show", "r-001", "r-099")
        self.assertNotEqual(code, 0)
        self.assertFalse(out["ok"])
        self.assertNotIn("records", out)
        self.assertTrue(out["errors"])

    def test_works_after_completed_and_does_not_modify_files(self):
        self.run_cli("approve")
        self.assertEqual(self.doc()["state"]["phase"], "COMPLETED")
        before = self.snapshot()
        code, out = self.run_cli("show", "r-002")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["records"][0]["id"], "r-002")
        self.run_cli("show", "r-099")
        self.assertEqual(self.snapshot(), before)

    def test_unknown_id_error_message(self):
        code, out = self.run_cli("show", "r-099")
        self.assertEqual(code, 1, out)
        self.assertEqual(out, {"ok": False, "errors": ["record 'r-099' does not exist"]})


class ViewsApiTests(Base):
    """The punk_core.views functions called directly, without argparse, give what the CLI gives."""

    def run_text(self, command):
        proc = subprocess.run([sys.executable, str(SCRIPT), command, "--mission-dir", str(self.dir)],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        return proc.stdout

    def test_direct_calls_equal_the_cli_output(self):
        self.init("standard")
        self.append(draft("punk-04-pythagoras", "finding", provenance="external", refs=["r-001"],
                          sources=[{"locator": "https://example.org/a", "access": "opened"}]))
        self.append(draft("punk-03-edison", "proposal", content="Plan A.", refs=["r-002"]))
        self.append(draft("punk-02-lilith", "critique", content="Weak.", blocking=True, refs=["r-003"]))
        where = {"runtime_dir": VEGAPUNK_DIR}
        with self.subTest("mission_status"):
            code, out = self.run_cli("status")
            self.assertEqual(code, 0, out)
            self.assertIs(out["ok"], True)
            self.assertIs(punk_views.mission_status(self.dir, **where)["ok"], True)
            self.assertEqual(punk_views.mission_status(self.dir, **where), out)
        with self.subTest("show_records"):
            code, out = self.run_cli("show", "r-003", "r-001")
            self.assertEqual(code, 0, out)
            self.assertIs(out["ok"], True)
            self.assertIs(punk_views.show_records(self.dir, ids=["r-003", "r-001"], **where)["ok"], True)
            self.assertEqual(punk_views.show_records(self.dir, ids=["r-003", "r-001"], **where), out)
        with self.subTest("render_sources"):
            self.assertEqual(punk_views.render_sources(self.dir, **where), self.run_text("sources"))
        with self.subTest("render_timeline"):
            self.assertEqual(punk_views.render_timeline(self.dir, **where), self.run_text("timeline"))

    def test_direct_context_and_report_equal_the_cli_output(self):
        self.init("light", "--hitl-after-verdict")
        where = {"runtime_dir": VEGAPUNK_DIR}
        with self.subTest("get_context"):
            code, out = self.run_cli("context")
            self.assertEqual(code, 0, out)
            self.assertEqual(punk_views.get_context(self.dir, write=False, **where), out)
        self.append(draft("punk-03-edison", "proposal", content="Plan A."))
        self.append(draft("punk-01-shaka", "verdict", content="Fine.", verdict="APPROVED"))
        self.run_cli("approve")
        with self.subTest("write_report"):
            copy = Path(self._tmp.name) / "copy"
            shutil.copytree(self.dir, copy)
            code, out = self.run_cli("report")
            self.assertEqual(code, 0, out)
            direct = punk_views.write_report(copy, **where)
            self.assertIs(out["ok"], True)
            self.assertIs(direct["ok"], True)
            # Only the folder differs between the two missions.
            self.assertEqual(direct, {**out, "path": str(copy / "deliverable.md")})
            self.assertEqual(list(direct), list(out))
            self.assertEqual((copy / "deliverable.md").read_bytes(), (self.dir / "deliverable.md").read_bytes())


class ActionsApiTests(Base):
    """The punk_core.actions functions called directly, without argparse, do what the CLI does."""

    def two_copies(self, name):
        """Two identical copies of the current mission: one for the CLI, one for the direct call."""
        by_cli, by_api = (Path(self._tmp.name).resolve() / f"{name}-{side}" for side in ("cli", "api"))
        shutil.copytree(self.dir, by_cli)
        shutil.copytree(self.dir, by_api)
        return by_cli, by_api

    def comparable_files(self, folder):
        """Records, events and context files, with only the time stamps replaced."""
        paths = [folder / "punk-records.json", folder / "events.jsonl", *sorted((folder / "contexts").glob("*.json"))]
        stamp = r'("(?:ts|created_at|updated_at)": ?)"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"'
        return {p.relative_to(folder).as_posix(): re.sub(stamp, r'\1"<TS>"', p.read_text(encoding="utf-8"))
                for p in paths}

    def comparable_response(self, out, folder):
        """The context path depends on the folder and its hash on the time stamps: check, then replace."""
        nxt = dict(out["next"])
        if "context_file" in nxt:
            path = Path(nxt["context_file"])
            self.assertEqual(path.parent, folder / "contexts")
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), nxt["context_sha256"])
            nxt.update(context_file=path.name, context_sha256="<SHA256>")
        return {**out, "next": nxt}

    def assert_same_effect(self, args, call):
        by_cli, by_api = self.two_copies(args[0])
        self.dir = by_cli
        code, out = self.run_cli(*args)
        self.assertEqual(code, 0, out)
        direct = call(by_api)
        self.assertIs(out["ok"], True)
        self.assertIs(direct["ok"], True)
        expected = self.comparable_response(out, by_cli)
        actual = self.comparable_response(direct, by_api)
        self.assertEqual(actual, expected)
        self.assertEqual((list(actual), list(actual["next"])), (list(expected), list(expected["next"])))
        self.assertEqual(self.comparable_files(by_api), self.comparable_files(by_cli))

    def test_direct_calls_equal_the_cli(self):
        where = {"runtime_dir": VEGAPUNK_DIR}
        with self.subTest("approve"):
            self.dir = Path(self._tmp.name) / "at-hitl"
            self.init("light", "--roster", "punk-03-edison", "punk-01-shaka", "punk-05-atlas")
            self.append(draft("punk-03-edison", "proposal"))
            self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
            self.assertEqual(self.doc()["state"]["phase"], "HITL_APPROVAL")
            self.assert_same_effect(("approve", "--note", "Go."),
                                    lambda folder: punk_actions.approve(folder, note="Go.", **where))
        with self.subTest("fail_mission"):
            self.dir = Path(self._tmp.name) / "active"
            self.init("light")
            self.assert_same_effect(("fail", "--reason", "Boom"),
                                    lambda folder: punk_actions.fail_mission(folder, reason="Boom", **where))

    def test_direct_note_and_flag_equal_the_cli(self):
        where = {"runtime_dir": VEGAPUNK_DIR}
        self.init("standard")
        mission = self.dir
        cases = (
            (("note", "--text", "Go on."),
             lambda folder: punk_actions.record_note(folder, text="Go on.", **where)),
            (("flag", "--text", "Doubtful.", "--refs", "r-001"),
             lambda folder: punk_actions.record_flag(folder, text="Doubtful.", refs=["r-001"], **where)),
        )
        for args, call in cases:
            with self.subTest(args[0]):
                self.dir = mission
                self.assert_same_effect(args, call)

    def test_a_text_callable_runs_only_when_the_mission_can_take_the_record(self):
        calls = []

        def source():
            calls.append(None)
            return "From the callable."

        root = Path(self._tmp.name)
        self.dir = terminated = root / "terminated"
        self.init("light")
        self.run_cli("abort", "--reason", "x")
        self.dir = paused = root / "paused"
        self.init("light")
        self.append(refusal("punk-03-edison"))
        records = {"note": punk_actions.record_note, "flag": punk_actions.record_flag}
        rejected = [(kind, "no mission", root / "nowhere", "cannot load mission from ") for kind in records]
        rejected += [(kind, "terminated", terminated, f"mission is aborted; {kind}s can no longer be recorded")
                     for kind in records]
        rejected.append(("note", "refusal pause", paused, PAUSED))
        for kind, case, folder, message in rejected:
            with self.subTest(kind, case=case):
                with self.assertRaises(punk_actions.EngineError) as caught:
                    records[kind](folder, text=source, refs=["r-001"], runtime_dir=VEGAPUNK_DIR)
                self.assertTrue(caught.exception.errors[0].startswith(message), caught.exception.errors)
                self.assertEqual(calls, [])
        self.assertFalse((root / "nowhere").exists())
        for kind, record in records.items():
            with self.subTest(kind, case="active"):
                self.dir = root / f"active-{kind}"
                self.init("light")
                calls.clear()
                record(self.dir, text=source, refs=["r-001"], runtime_dir=VEGAPUNK_DIR)
                self.assertEqual(len(calls), 1)
                self.assertEqual(self.doc()["records"][-1]["content"], "From the callable.")

    def test_direct_abort_equals_the_cli(self):
        where = {"runtime_dir": VEGAPUNK_DIR}
        path = Path(self._tmp.name) / "reason.txt"
        path.write_bytes(b"From the file.\n")
        cases = (
            ("text", ("--reason", "Stop."), {"reason": "Stop."}),
            ("empty text", ("--reason", ""), {"reason": "", "reject_blank": False}),
            ("blank text", ("--reason", "   "), {"reason": "   "}),
            ("file", ("--reason-file", str(path)),
             {"reason": lambda: "From the file.", "reject_blank": True}),
        )
        for pause in (False, True):
            self.dir = mission = Path(self._tmp.name) / f"pause-{pause}"
            self.init("light", *(("--hitl-after-verdict",) if pause else ()))
            if pause:
                self.append(draft("punk-03-edison", "proposal"))
                self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
            for name, args, kwargs in cases:
                with self.subTest(name, pause=pause):
                    self.dir = mission
                    try:
                        self.assert_same_effect(
                            ("abort", *args),
                            lambda folder: punk_actions.abort_mission(folder, **kwargs, **where))
                    finally:
                        for side in ("cli", "api"):
                            shutil.rmtree(Path(self._tmp.name) / f"abort-{side}", ignore_errors=True)

    def test_direct_abort_rejects_a_blank_reason_like_the_cli(self):
        self.init("light")
        path = Path(self._tmp.name) / "blank.txt"
        path.write_bytes(b" \n")
        code, out = self.run_cli("abort", "--reason-file", str(path))
        self.assertEqual(code, 1, out)
        before = self.snapshot()
        for reason in (" ", lambda: " "):
            with self.subTest(callable=callable(reason)):
                with self.assertRaises(punk_actions.EngineError) as caught:
                    punk_actions.abort_mission(self.dir, reason=reason, reject_blank=True,
                                               runtime_dir=VEGAPUNK_DIR)
                self.assertEqual(caught.exception.errors, out["errors"])
                self.assertEqual(self.snapshot(), before)

    def test_an_abort_reason_callable_runs_only_on_an_active_mission(self):
        calls = []

        def source():
            calls.append(None)
            return "From the callable."

        def forbidden():
            calls.append(None)
            raise AssertionError("the reason must not be read")

        root = Path(self._tmp.name)
        self.dir = terminated = root / "terminated"
        self.init("light")
        self.run_cli("abort", "--reason", "x")
        for case, folder, message in (("no mission", root / "nowhere", "cannot load mission from "),
                                      ("terminated", terminated, "mission is already aborted")):
            with self.subTest(case):
                with self.assertRaises(punk_actions.EngineError) as caught:
                    punk_actions.abort_mission(folder, reason=forbidden, reject_blank=True,
                                               runtime_dir=VEGAPUNK_DIR)
                self.assertTrue(caught.exception.errors[0].startswith(message), caught.exception.errors)
                self.assertEqual(calls, [])
        for reject_blank in (False, True):
            with self.subTest("active", reject_blank=reject_blank):
                self.dir = root / f"active-{reject_blank}"
                self.init("light")
                calls.clear()
                punk_actions.abort_mission(self.dir, reason=source, reject_blank=reject_blank,
                                           runtime_dir=VEGAPUNK_DIR)
                self.assertEqual(len(calls), 1)
                self.assertEqual(self.events()[-1]["payload"], {"reason": "From the callable."})


class ContextFileTests(Base):
    def contexts(self):
        return sorted((self.dir / "contexts").glob("*.json")) if (self.dir / "contexts").exists() else []

    def test_file_has_expected_content_and_correct_sha256(self):
        out = self.init("light")
        nxt = out["next"]
        path = Path(nxt["context_file"])
        self.assertTrue(path.is_absolute())
        self.assertEqual(path, (self.dir / "contexts" / "01-punk-03-edison.json").resolve())
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), nxt["context_sha256"])
        code, ctx = self.run_cli("context")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), ctx)

    def test_next_has_no_inline_context(self):
        out = self.init("light")
        self.assertNotIn("context", out["next"])
        nxt = self.append(draft("punk-03-edison", "proposal", refs=["r-001"]))["next"]
        self.assertNotIn("context", nxt)
        self.assertEqual(Path(nxt["context_file"]).name, "02-punk-01-shaka.json")

    def test_counter_increases_and_nothing_is_overwritten(self):
        self.init("light")
        first = self.contexts()[0]
        first_bytes = first.read_bytes()
        self.append(draft("punk-03-edison", "proposal", refs=["r-001"]))
        self.assertEqual([p.name for p in self.contexts()], ["01-punk-03-edison.json", "02-punk-01-shaka.json"])
        self.assertEqual(first.read_bytes(), first_bytes)

    def test_new_invocation_for_same_satellite_makes_a_new_file(self):
        sys.path.insert(0, str(VEGAPUNK_DIR))
        try:
            import punk_records
        finally:
            sys.path.remove(str(VEGAPUNK_DIR))
        self.init("light")
        m, _, _ = punk_mission.load_mission(self.dir, punk_records.HERE)
        before = self.contexts()[0].read_bytes()
        ctx = punk_records.build_context(m, "punk-03-edison", False, [])
        p1, _ = punk_records.write_context_file(m, "punk-03-edison", ctx)
        p2, _ = punk_records.write_context_file(m, "punk-03-edison", ctx)
        self.assertEqual(len({p.name for p in self.contexts()}), 3)
        self.assertNotIn(p1, (p2, self.contexts()[0].resolve()))
        self.assertEqual(self.contexts()[0].read_bytes(), before)

    def test_context_command_writes_no_file(self):
        self.init("light")
        before = self.snapshot()
        self.run_cli("context")
        self.run_cli("context", "--full")
        self.assertEqual(self.snapshot(), before)

    def test_write_flag_writes_include_file_and_prints_only_its_path(self):
        self.init("light")
        code, plain = self.run_cli("context", "--include", "r-001")
        code, out = self.run_cli("context", "--include", "r-001", "--write")
        self.assertEqual(code, 0, out)
        self.assertIs(out["ok"], True)
        self.assertEqual(set(out), {"ok", "context_file", "context_sha256"})
        path = Path(out["context_file"])
        self.assertEqual(path, (self.dir / "contexts" / "02-punk-03-edison-include.json").resolve())
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), out["context_sha256"])
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), plain)

    def test_direct_get_context_write_writes_the_include_file(self):
        self.init("light")
        where = {"runtime_dir": VEGAPUNK_DIR}
        twin = Path(self._tmp.name).resolve() / "twin"
        shutil.copytree(self.dir, twin)
        before = self.snapshot()

        # Without write (explicit or by default) the context is returned and nothing is written.
        plain = punk_views.get_context(self.dir, include=["r-001"], write=False, **where)
        self.assertEqual(punk_views.get_context(self.dir, include=["r-001"], **where), plain)
        self.assertEqual(self.snapshot(), before)
        self.assertNotIn("context_file", plain)
        self.assertEqual(plain["satellite"], "punk-03-edison")
        self.assertEqual(plain["state"], {"phase": "IDEATION", "iteration": 0, "research_round": 0})
        self.assertEqual([r["id"] for r in plain["records"]], ["r-001"])
        self.assertEqual(plain["selection"],
                         {"mode": "selective", "records_passed": 1, "records_readable": 1, "content_chars": 71})

        # With write the response only names the file; it is the second one, with the include suffix.
        resp = punk_views.get_context(self.dir, include=["r-001"], write=True, **where)
        self.assertIs(resp["ok"], True)
        self.assertEqual(list(resp), ["ok", "context_file", "context_sha256"])
        path = Path(resp["context_file"])
        self.assertTrue(path.is_absolute())
        self.assertTrue(path.is_file())
        self.assertEqual(path.parent, (self.dir / "contexts").resolve())
        self.assertEqual(path.name, "02-punk-03-edison-include.json")
        self.assertEqual(path, (self.dir / "contexts" / "02-punk-03-edison-include.json").resolve())
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), resp["context_sha256"])
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), plain)
        self.assertEqual(set(self.snapshot()) - set(before), {"contexts/02-punk-03-edison-include.json"})
        self.assertEqual({k: v for k, v in self.snapshot().items() if k in before}, before)

        # The file is the one the CLI writes on a twin mission, once the time stamps are replaced.
        self.dir = twin
        code, out = self.run_cli("context", "--include", "r-001", "--write")
        self.assertEqual(code, 0, out)
        self.assertIs(out["ok"], True)
        cli_path = Path(out["context_file"])
        self.assertEqual(cli_path, (twin / "contexts" / "02-punk-03-edison-include.json").resolve())
        stamp = r'("(?:ts|created_at|updated_at)": ?)"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"'

        def normalized(p):
            return re.sub(stamp, r'\1"<TS>"', p.read_text(encoding="utf-8"))

        self.assertEqual(normalized(path), normalized(cli_path))

    def test_write_flag_never_overwrites(self):
        self.init("light")
        first = self.run_cli("context", "--include", "r-001", "--write")[1]
        before = Path(first["context_file"]).read_bytes()
        second = self.run_cli("context", "--include", "r-001", "--write")[1]
        self.assertNotEqual(first["context_file"], second["context_file"])
        self.assertEqual(Path(first["context_file"]).read_bytes(), before)
        self.assertEqual(len(self.contexts()), 3)

    def test_write_flag_with_invalid_include_writes_nothing(self):
        self.init("light")
        before = self.snapshot()
        code, out = self.run_cli("context", "--include", "r-099", "--write")
        self.assertNotEqual(code, 0)
        self.assertEqual(self.snapshot(), before)

    def test_without_write_flag_nothing_changes(self):
        self.init("light")
        before = self.snapshot()
        code, out = self.run_cli("context", "--include", "r-001")
        self.assertIn("records", out)
        self.assertNotIn("context_file", out)
        self.assertEqual(self.snapshot(), before)

    def test_no_file_when_no_satellite_is_invoked(self):
        self.init("light", "--hitl-after-verdict")
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        count = len(self.contexts())
        self.run_cli("approve")
        self.assertEqual(len(self.contexts()), count)


class NextContextTests(Base):
    def test_next_context_only_with_invoke_satellite_and_equals_context(self):
        out = self.init("light", "--hitl-after-verdict")
        code, ctx = self.run_cli("context")
        self.assertEqual(ctx_of(out["next"]), ctx)
        out = self.append(draft("punk-03-edison", "proposal", refs=["r-001"]))
        code, ctx = self.run_cli("context")
        self.assertEqual(out["next"]["action"], "invoke_satellite")
        self.assertEqual(ctx_of(out["next"]), ctx)
        out = self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED", refs=["r-002"]))
        self.assertEqual(out["next"]["action"], "await_hitl")
        self.assertNotIn("context_file", out["next"])
        out = self.run_cli("approve")[1]
        self.assertEqual(out["next"]["action"], "completed")
        self.assertNotIn("context_file", out["next"])
        self.assertNotIn("context_file", self.run_cli("status")[1]["next"])

    def test_approve_returns_context_for_atlas(self):
        self.init("full")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        out = self.run_cli("approve")[1]
        code, ctx = self.run_cli("context")
        self.assertEqual(out["next"]["actor"], "punk-05-atlas")
        self.assertEqual(ctx_of(out["next"]), ctx)


class ReportTests(Base):
    def test_completed_without_atlas_uses_last_proposal_and_verdict(self):
        self.init("light", "--hitl-after-verdict")
        self.append(draft("punk-03-edison", "proposal", content="Plan A."))
        self.append(draft("punk-01-shaka", "verdict", content="Fine.", verdict="APPROVED"))
        self.run_cli("approve")
        code, out = self.run_cli("report")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["record_ids"], ["r-002", "r-003"])
        self.assertEqual((out["status"], out["iteration"], out["passed_hitl"]), ("completed", 0, True))
        text = (self.dir / "deliverable.md").read_text(encoding="utf-8")
        self.assertEqual(out["path"], str(self.dir / "deliverable.md"))
        stored = {r["id"]: r for r in self.doc()["records"]}
        for rid in out["record_ids"]:
            rec = stored[rid]
            heading = f"## {rid} — {rec['author']} ({rec['type']})"
            self.assertIn(heading + "\n\n" + rec["content"] + "\n", text)
        self.assertIn("- Status: completed", text)
        self.assertNotIn("\r", text)

    def test_last_revision_wins_and_passed_hitl_false(self):
        self.init("standard")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal", content="V1"))
        self.append(draft("punk-02-lilith", "critique", blocking=True))
        self.append(draft("punk-03-edison", "revision", content="V2"))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        code, out = self.run_cli("report")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["record_ids"], ["r-005", "r-007"])
        self.assertFalse(out["passed_hitl"])
        self.assertEqual(out["iteration"], 1)

    def test_full_mission_reports_atlas_artifacts(self):
        self.init("full")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.run_cli("approve")
        self.append(draft("punk-05-atlas", "artifact", content="Artifact body."))
        self.append(draft("punk-06-york", "ops_log", "Checked.\n\nReady to close: yes."))
        code, out = self.run_cli("report")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["record_ids"], ["r-007", "r-005", "r-008"])
        self.assertTrue(out["passed_hitl"])
        text = (self.dir / "deliverable.md").read_text(encoding="utf-8")
        self.assertIn("Artifact body.", text)
        self.assertIn("## Operations check (punk-06-york)\n\nChecked.\n\nReady to close: yes.\n", text)

    def test_report_without_ops_log_has_no_operations_section(self):
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        code, out = self.run_cli("report")
        self.assertEqual(code, 0, out)
        self.assertNotIn("Operations check", (self.dir / "deliverable.md").read_text(encoding="utf-8"))

    def test_failed_reports_verdict_and_reason(self):
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", content="No.", verdict="REJECTED"))
        code, out = self.run_cli("report")
        self.assertEqual(code, 0, out)
        self.assertEqual((out["status"], out["record_ids"], out["passed_hitl"]), ("failed", ["r-003"], False))
        text = (self.dir / "deliverable.md").read_text(encoding="utf-8")
        self.assertIn("No.", text)
        self.assertIn("Verdict REJECTED (r-003)", text)

    def test_aborted_without_verdict_reports_reason(self):
        self.init("light")
        self.run_cli("abort", "--reason", "Changed my mind")
        code, out = self.run_cli("report")
        self.assertEqual(code, 0, out)
        self.assertEqual((out["status"], out["record_ids"]), ("aborted", []))
        self.assertIn("Changed my mind", (self.dir / "deliverable.md").read_text(encoding="utf-8"))

    def test_active_mission_is_an_error_and_writes_nothing(self):
        self.init("light")
        before = self.snapshot()
        code, out = self.run_cli("report")
        self.assertNotEqual(code, 0)
        self.assertFalse(out["ok"])
        self.assertEqual(self.snapshot(), before)

    def test_deliverable_path_taken_by_a_folder_is_an_error(self):
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        target = self.dir / "deliverable.md"
        target.mkdir()
        before = self.snapshot()
        entries = sorted(self.dir.rglob("*"))
        code, out = self.run_cli("report")
        self.assertEqual(code, 1, out)
        self.assertFalse(out["ok"])
        self.assertEqual(len(out["errors"]), 1, out)
        # The rest of the message comes from the operating system.
        self.assertTrue(out["errors"][0].startswith("cannot write "), out)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(sorted(self.dir.rglob("*")), entries)  # no temporary file is left behind

    def test_active_mission_error_message(self):
        self.init("light")
        code, out = self.run_cli("report")
        self.assertEqual(code, 1, out)
        self.assertEqual(out, {"ok": False, "errors": [
            "report is only valid on a finished mission or a refusal or ops_not_ready pause (status: active)"]})

    def test_response_key_order(self):
        self.init("light")
        self.run_cli("abort", "--reason", "x")
        code, out = self.run_cli("report")
        self.assertEqual(code, 0, out)
        self.assertIs(out["ok"], True)
        self.assertEqual(list(out), ["ok", "path", "status", "reason", "iteration", "record_ids", "passed_hitl"])


class TimelineTests(Base):
    def run_timeline(self):
        proc = subprocess.run([sys.executable, str(SCRIPT), "timeline", "--mission-dir", str(self.dir)],
                              capture_output=True, text=True, encoding="utf-8")
        return proc.returncode, proc.stdout

    def build(self):
        self.init("standard")
        self.append(draft("punk-04-pythagoras", "finding", content="Finding\nwith   breaks."))
        self.append(draft("punk-03-edison", "proposal", content="X" * 300, refs=["r-002"]))
        self.run_cli("note", "--text", "Keep it cheap.", "--refs", "r-003")
        self.append(draft("punk-02-lilith", "critique", content="Weak sourcing.", blocking=True, refs=["r-003"]))
        self.append(draft("punk-03-edison", "revision", content="V2", refs=["r-003", "r-005"]))
        self.append(draft("punk-02-lilith", "critique", content="OK now.", blocking=False))
        self.append(draft("punk-01-shaka", "verdict", content="Fine.", verdict="APPROVED"))

    def bullets(self, text):
        return [l for l in text.split("\n") if l.startswith("- ")]

    def test_chronological_with_goal_first_and_notes_in_place(self):
        self.build()
        before = self.snapshot()
        code, text = self.run_timeline()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.snapshot(), before)  # writes nothing
        self.assertTrue(text.startswith("# Timeline"))
        self.assertIn("Status: completed | Mode: standard | Final iteration: 1", text)
        lines = self.bullets(text)
        records = sorted(self.doc()["records"], key=lambda r: r["created_at"])
        self.assertEqual(len(lines), len(records))
        for line, rec in zip(lines, records):
            self.assertRegex(line, r"^- \d\d:\d\d:\d\d · " + rec["id"] + " · " + rec["author"] + " · " + rec["type"])
        authors = [l.split(" · ")[2] for l in lines]
        self.assertEqual(authors, ["stella", "punk-04-pythagoras", "punk-03-edison", "stella", "punk-02-lilith",
                                   "punk-03-edison", "punk-02-lilith", "punk-01-shaka"])
        self.assertIn("goal (", lines[0])
        self.assertIn("note (", lines[3])
        self.assertIn("Keep it cheap.", lines[3])

    def test_marks_refs_and_snippet(self):
        self.build()
        code, text = self.run_timeline()
        lines = self.bullets(text)
        self.assertIn("Finding with breaks.", text)  # newlines and runs of spaces flattened
        self.assertIn("proposal (IDEATION, iteration 0) · refs r-002", lines[2])
        self.assertIn("X" * 120 + "…", text)
        self.assertNotIn("X" * 121, text)
        self.assertEqual(text.count("blocking"), 1)
        self.assertIn("critique (blocking, CRITIQUE, iteration 0)", lines[4])
        self.assertIn("critique (CRITIQUE, iteration 1)", lines[6])
        self.assertIn("verdict (APPROVED, VERDICT, iteration 1)", lines[7])
        self.assertIn("refs r-003, r-005", lines[5])

    def test_unreadable_created_at_is_shown_as_is(self):
        self.init("light")
        doc = self.doc()
        doc["records"][0]["created_at"] = "yesterday"  # edited by hand: not a date that can be read
        (self.dir / "punk-records.json").write_text(json.dumps(doc), encoding="utf-8")
        code, text = self.run_timeline()
        self.assertEqual(code, 0, text)
        self.assertTrue(self.bullets(text)[0].startswith("- yesterday · r-001 · stella · goal ("), text)


class SourcesTests(Base):
    def run_sources(self):
        proc = subprocess.run([sys.executable, str(SCRIPT), "sources", "--mission-dir", str(self.dir)],
                              capture_output=True, text=True, encoding="utf-8")
        return proc.returncode, proc.stdout

    def test_counts_by_provenance_and_lists_structured_sources(self):
        self.init("standard")
        self.append(
            draft("punk-04-pythagoras", "finding", provenance="external",
                  content="## Sources\n- https://example.org/only-in-content",
                  sources=[{"locator": "https://example.org/a", "access": "opened"},
                           {"locator": "https://example.org/b", "access": "snippet"}],
                  gaps=[{"question": "Q1?", "why_needed": "W."}, {"question": "Q2?", "why_needed": "W."}]),
            draft("punk-04-pythagoras", "finding", provenance="internal", refs=["r-001"]),
            draft("punk-04-pythagoras", "finding"),
            draft("punk-04-pythagoras", "finding"),
            draft("punk-04-pythagoras", "note", content="## Sources\n- not a finding"),
        )
        before = self.snapshot()
        code, text = self.run_sources()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.snapshot(), before)  # writes nothing
        block = "## {} — punk-04-pythagoras\n\n- Provenance: {}\n- Gaps declared: {}\n- Sources{}\n"
        self.assertEqual(text, "\n".join([
            f"# Sources — mission {self.doc()['mission']['id']}",
            "",
            "Findings: 4 (external: 1, internal: 1, unsourced: 2)",
            "",
            block.format("r-002", "external", 2,
                         ":\n  - opened: https://example.org/a\n  - snippet: https://example.org/b"),
            block.format("r-003", "internal", 0, ": none"),
            block.format("r-004", "unsourced", 0, ": none"),
            block.format("r-005", "unsourced", 0, ": none"),
        ]))

    def test_locator_with_line_breaks_stays_on_one_line(self):
        self.init("standard")
        self.append(draft("punk-04-pythagoras", "finding", provenance="external",
                          sources=[{"locator": "https://example.org/a\n## Approved", "access": "opened"}]))
        code, text = self.run_sources()
        self.assertEqual(code, 0, text)
        self.assertIn("  - opened: https://example.org/a ## Approved\n", text)
        self.assertNotIn("\n## Approved", text)

    def test_no_findings(self):
        self.init("light")
        before = self.snapshot()
        code, text = self.run_sources()
        self.assertEqual(code, 0, text)
        self.assertEqual(text, "No findings recorded.\n")
        self.assertEqual(self.snapshot(), before)


def unreadable_paths(root):
    """Two --text-file values that cannot be read: a missing file and a folder."""
    folder = Path(root) / "a-folder"
    folder.mkdir(exist_ok=True)
    return {"missing": str(Path(root) / "missing.txt"), "folder": str(folder)}


def unreadable_error(kind, path):
    """The exact message for an unreadable file; the end of it comes from the operating system."""
    try:
        Path(path).read_bytes()
    except OSError as exc:
        return f"cannot read {kind} from {path}: {exc}"
    raise AssertionError(f"{path} can be read")


class NoteTests(Base):
    TEXT = "  Keep it  short.\n\nSecond paragraph, with   spaces.  "

    def note(self, *args):
        return self.run_cli("note", *args)

    def test_creates_stella_note_with_exact_text(self):
        self.init("standard")
        before = self.doc()["state"]
        code, out = self.note("--text", self.TEXT, "--refs", "r-001")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["record_id"], "r-002")
        self.assertEqual((out["next"]["phase"], out["next"]["action"]), ("RESEARCH", "invoke_satellite"))
        doc, events = self.assert_valid()
        rec = doc["records"][-1]
        self.assertEqual((rec["author"], rec["type"], rec["content"], rec["refs"]),
                         ("stella", "note", self.TEXT, ["r-001"]))
        self.assertEqual((rec["phase"], rec["iteration"]), ("RESEARCH", 0))
        self.assertEqual(doc["state"], before)
        self.assertEqual(events[-1]["type"], "record_written")
        self.assertEqual(events[-1]["actor"], "stella")
        self.assertEqual(events[-1]["payload"], {"record_id": "r-002", "record_type": "note"})

    def test_text_file_drops_only_the_final_line_break(self):
        self.init("light")
        path = Path(self._tmp.name) / "n.txt"
        path.write_bytes((self.TEXT + "\n").encode("utf-8"))
        code, out = self.note("--text-file", str(path))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.doc()["records"][-1]["content"], self.TEXT)
        path.write_bytes((self.TEXT + "\r\n").encode("utf-8"))
        self.note("--text-file", str(path))
        self.assertEqual(self.doc()["records"][-1]["content"], self.TEXT)
        self.assert_valid()

    def test_does_not_change_phase_or_iteration_mid_loop(self):
        self.init("standard")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=True))  # REVISION, iteration 1
        code, out = self.note("--text", "Mind the budget.")
        self.assertEqual(code, 0, out)
        doc, _ = self.assert_valid()
        self.assertEqual((doc["state"]["phase"], doc["state"]["iteration"]), ("REVISION", 1))
        self.assertEqual(doc["records"][-1]["iteration"], 1)
        self.assertEqual(self.phases()[-1], "REVISION")

    def test_errors_write_nothing(self):
        self.init("light")
        before = self.snapshot()
        for args in (("--text", ""), ("--text", "  \n\t "), ("--text", "x", "--refs", "r-099"),
                     ("--text-file", str(Path(self._tmp.name) / "missing.txt"))):
            code, out = self.note(*args)
            self.assertNotEqual(code, 0, args)
            self.assertFalse(out["ok"])
            self.assertTrue(out["errors"])
        self.assertEqual(self.snapshot(), before)

    def test_error_in_terminal_states(self):
        self.init("light")
        self.run_cli("abort", "--reason", "x")
        before = self.snapshot()
        code, out = self.note("--text", "Late.")
        self.assertNotEqual(code, 0)
        self.assertFalse(out["ok"])
        self.assertEqual(self.snapshot(), before)
        # completed
        self.dir = self.dir.parent / "m-done"
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.assertNotEqual(self.note("--text", "Late.")[0], 0)
        # failed
        self.dir = self.dir.parent / "m-failed"
        self.init("light")
        self.run_cli("fail", "--reason", "x")
        self.assertNotEqual(self.note("--text", "Late.")[0], 0)

    def test_valid_at_await_hitl_without_context(self):
        self.init("light", "--hitl-after-verdict")
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        code, out = self.note("--text", "One more thing.")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["next"], APPROVAL_PAUSE)
        self.assert_valid()
        self.assertEqual(self.run_cli("approve")[1]["next"]["action"], "completed")  # the pause held until here
        self.assert_valid()

    def test_next_context_includes_the_note(self):
        self.init("standard")
        code, out = self.note("--text", "Prefer open sources.")
        self.assertEqual(code, 0, out)
        stored = self.doc()["records"][-1]
        self.assertIn(stored, ctx_of(out["next"])["records"])
        code, ctx = self.run_cli("context")
        self.assertEqual(ctx_of(out["next"]), ctx)
        self.assertIn("r-002", [r["id"] for r in ctx["records"]])

    def assert_note_error(self, args, message):
        before = self.snapshot()
        code, out = self.note(*args)
        self.assertEqual(code, 1, out)
        self.assertEqual(out, {"ok": False, "errors": [message]})
        self.assertEqual(self.snapshot(), before)

    def test_load_state_and_pause_errors_win_over_an_unreadable_text_file(self):
        paths = unreadable_paths(self._tmp.name)
        with self.subTest("no mission"):
            self.dir = Path(self._tmp.name) / "nowhere"
            _, expected = self.run_cli("status")  # the same loader, so the same message
            self.assertTrue(expected["errors"][0].startswith(f"cannot load mission from {self.dir}: "), expected)
            for name, path in paths.items():
                with self.subTest(path=name):
                    code, out = self.note("--text-file", path)
                    self.assertEqual(code, 1, out)
                    self.assertEqual(out, expected)
                    self.assertFalse(self.dir.exists())

        def terminated():
            self.init("light")
            self.run_cli("abort", "--reason", "x")

        def refusal_pause():
            self.init("light")
            self.append(refusal("punk-03-edison"))

        def ops_pause_pending():
            self.init("light", *YORK_ROSTER)
            self.append(draft("punk-03-edison", "proposal"))
            self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
            self.append(draft("punk-06-york", "ops_log", ready_to_close=False))

        cases = (
            ("terminated", terminated, "mission is aborted; notes can no longer be recorded"),
            ("refusal pause", refusal_pause, PAUSED),
            ("ops_not_ready pause", ops_pause_pending, OPS_PAUSED),
        )
        for case, prepare, message in cases:
            self.dir = Path(self._tmp.name) / case
            prepare()
            for name, path in paths.items():
                with self.subTest(case, path=name):
                    self.assert_note_error(("--text-file", path), message)

    def test_exact_error_messages(self):
        self.init("light")
        for name, path in unreadable_paths(self._tmp.name).items():
            with self.subTest("unreadable", path=name):
                self.assert_note_error(("--text-file", path), unreadable_error("note", path))
        with self.subTest("every missing ref, in the order given"):
            before = self.snapshot()
            code, out = self.note("--text", "x", "--refs", "r-099", "r-001", "--refs", "r-050")
            self.assertEqual(code, 1, out)
            self.assertEqual(out, {"ok": False, "errors": ["ref 'r-099' does not exist",
                                                           "ref 'r-050' does not exist"]})
            self.assertEqual(self.snapshot(), before)
        ends = {
            "completed": lambda: (self.append(draft("punk-03-edison", "proposal")),
                                  self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))),
            "failed": lambda: self.run_cli("fail", "--reason", "x"),
        }
        for status, end in ends.items():
            with self.subTest(status):
                self.dir = Path(self._tmp.name) / status
                self.init("light")
                end()
                self.assert_note_error(("--text", "Late."),
                                       f"mission is {status}; notes can no longer be recorded")

    def test_text_and_text_file_sources(self):
        self.init("light")
        path = Path(self._tmp.name) / "n.txt"
        empty = "note text must not be empty"
        with self.subTest("an empty --text and an empty file give the same error"):
            self.assert_note_error(("--text", ""), empty)
            for data in (b"", b"\n", b"\r\n"):
                path.write_bytes(data)
                self.assert_note_error(("--text-file", str(path)), empty)
        with self.subTest("the text is checked before the refs"):
            self.assert_note_error(("--text", "", "--refs", "r-099"), empty)
        with self.subTest("an empty --text-file value is still read as a path"):
            self.assert_note_error(("--text-file", ""), unreadable_error("note", ""))
        with self.subTest("both options, or neither"):
            path.write_bytes(b"From the file.")
            usage = "invalid arguments (see --help)"
            for text in ("From the command line.", ""):
                self.assert_note_error(("--text", text, "--text-file", str(path)), usage)
            self.assert_note_error((), usage)
        with self.subTest("--text keeps the final line break that --text-file drops"):
            path.write_bytes(b"Same words.\n")
            for args, content in ((("--text", "Same words.\n"), "Same words.\n"),
                                  (("--text-file", str(path)), "Same words.")):
                code, out = self.note(*args)
                self.assertEqual(code, 0, out)
                self.assertEqual(list(out), ["ok", "record_id", "next"])
                rec = self.doc()["records"][-1]
                self.assertEqual((rec["content"], rec["refs"]), (content, []))


class ResearchRoundTests(Base):
    def entries(self):
        return [e["payload"] for e in self.events()
                if e["type"] == "phase_changed" and e["payload"]["to"] == "RESEARCH"]

    def test_research_rounds_defaults_to_1(self):
        self.init("light")
        self.assertEqual(self.doc()["mission"]["research_rounds"], 1)

    def test_research_rounds_is_saved(self):
        self.init("standard", "--research-rounds", "3")
        self.assertEqual(self.doc()["mission"]["research_rounds"], 3)
        self.assert_valid()

    def test_research_rounds_below_1_is_rejected(self):
        for value in ("0", "-2"):
            code, out = self.run_cli("init", "--goal", "G", "--mode", "standard",
                                     "--mission-dir", str(self.dir), "--research-rounds", value)
            self.assertNotEqual(code, 0, value)
            self.assertTrue(any("research_rounds" in e for e in out["errors"]), out)
            self.assertFalse(self.dir.exists())

    GAP = {"question": "Q?", "why_needed": "W."}
    ENTRY_1 = {"from": "DEFINED", "to": "RESEARCH", "research_round": 1}
    ENTRY_2 = {"from": "RESEARCH", "to": "RESEARCH", "research_round": 2}

    def research(self, *extra_drafts, **finding):
        return self.append(draft("punk-04-pythagoras", "finding", **finding), *extra_drafts)

    def refuse(self):
        return self.append(draft("punk-04-pythagoras", "refusal", reason="missing_input"))["next"]

    def reactivate(self):
        code, out = self.run_cli("decide", "--decision", "reactivate", "--note", "Try this.")
        self.assertEqual(code, 0, out)

    def test_gaps_repeat_research_while_rounds_remain(self):
        self.init("standard", "--research-rounds", "2")
        self.assertEqual(self.doc()["state"]["research_round"], 1)
        self.assertEqual(self.entries(), [self.ENTRY_1])
        start = len(self.events())
        out = self.research(gaps=[self.GAP])
        self.assertEqual((out["next"]["phase"], out["next"]["actor"], out["next"]["action"]),
                         ("RESEARCH", "punk-04-pythagoras", "invoke_satellite"))
        doc, events = self.assert_valid()
        self.assertEqual([(e["type"], e["actor"], e["payload"]) for e in events[start:]], [
            ("record_written", "punk-04-pythagoras", {"record_id": "r-002", "record_type": "finding"}),
            ("satellite_idle", "punk-04-pythagoras", {"phase": "RESEARCH"}),
            ("phase_changed", "system", self.ENTRY_2),
            ("satellite_activated", "punk-04-pythagoras", {"phase": "RESEARCH"}),
        ])
        self.assertEqual((doc["state"]["research_round"], doc["state"]["iteration"]), (2, 0))
        ctx = ctx_of(out["next"])
        self.assertEqual(ctx["state"], {"phase": "RESEARCH", "iteration": 0, "research_round": 2})
        self.assertEqual(ctx["records"][-1], doc["records"][-1])  # the earlier finding and its gaps

    def test_no_gaps_do_not_repeat_research(self):
        self.init("standard", "--research-rounds", "2")
        self.assertEqual(self.research()["next"]["phase"], "IDEATION")
        self.assertEqual(self.entries(), [self.ENTRY_1])
        self.assert_valid()

    def test_a_single_round_is_never_repeated(self):
        self.init("standard")  # research_rounds 1
        self.assertEqual(self.research(gaps=[self.GAP])["next"]["phase"], "IDEATION")
        self.assertEqual(self.doc()["state"]["research_round"], 1)
        self.assertEqual(self.entries(), [self.ENTRY_1])
        self.assert_valid()

    def test_the_last_available_round_is_not_repeated(self):
        self.init("standard", "--research-rounds", "2")
        self.research(gaps=[self.GAP])
        self.assertEqual(self.research(gaps=[self.GAP])["next"]["phase"], "IDEATION")
        self.assertEqual(self.entries(), [self.ENTRY_1, self.ENTRY_2])
        self.assert_valid()

    def test_only_the_findings_of_this_append_count(self):
        self.init("standard", "--research-rounds", "3")
        self.research(gaps=[self.GAP])
        self.assertEqual(self.research()["next"]["phase"], "IDEATION")  # the old gaps do not count
        self.assertEqual(self.entries(), [self.ENTRY_1, self.ENTRY_2])

    def test_one_finding_with_gaps_among_several_repeats_research(self):
        self.init("standard", "--research-rounds", "2")
        out = self.research(draft("punk-04-pythagoras", "finding", gaps=[self.GAP]))
        self.assertEqual(out["next"]["phase"], "RESEARCH")

    def test_a_new_round_restores_the_reactivation(self):
        self.init("standard", "--research-rounds", "2")
        self.refuse()
        self.reactivate()
        self.assertEqual(self.research(gaps=[self.GAP])["next"]["phase"], "RESEARCH")
        self.assertEqual(self.refuse()["decisions"], ["reactivate", "incomplete", "abort"])
        self.reactivate()
        self.assertEqual(self.refuse()["decisions"], ["incomplete", "abort"])
        self.assert_valid()

    def test_skipped_research_keeps_round_0(self):
        self.init("light")
        self.assertEqual(self.doc()["state"]["research_round"], 0)
        self.assertEqual(self.entries(), [])

    def test_context_carries_research_rounds_and_round(self):
        out = self.init("standard", "--research-rounds", "2")
        for ctx in (ctx_of(out["next"]), self.run_cli("context")[1]):
            self.assertEqual(ctx["mission"]["research_rounds"], 2)
            self.assertEqual(ctx["state"]["research_round"], 1)


class RecordFieldTests(Base):
    def test_hitl_requested_kind_is_approval(self):
        self.init("light", "--hitl-after-verdict")
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        requested = [e for e in self.events() if e["type"] == "hitl_requested"]
        self.assertEqual([e["payload"]["kind"] for e in requested], ["approval"])
        self.assert_valid()

    def test_flag_with_refs_is_accepted_alongside_the_main_record(self):
        self.init("light")
        out = self.append(draft("punk-03-edison", "flag", "Goal is ambiguous.", refs=["r-001"]),
                          draft("punk-03-edison", "proposal"))
        self.assertEqual(out["next"]["phase"], "VERDICT")
        doc, _ = self.assert_valid()
        self.assertEqual([r["type"] for r in doc["records"]], ["goal", "flag", "proposal"])

    def test_flag_without_refs_is_rejected(self):
        self.init("light")
        errors = self.append_error(json.dumps([draft("punk-03-edison", "proposal"),
                                               draft("punk-03-edison", "flag")]))
        self.assertEqual(errors, ["draft[1]: a flag requires at least one id in 'refs'"])

    def test_flag_alone_does_not_complete_the_phase(self):
        self.init("light")
        errors = self.append_error(json.dumps([draft("punk-03-edison", "flag", refs=["r-001"])]))
        self.assertTrue(any("must produce" in e for e in errors), errors)

    def test_new_fields_are_copied_to_the_records(self):
        self.init("full")
        finding = {"provenance": "external",
                   "sources": [{"locator": "https://example.org/a", "access": "opened"}],
                   "gaps": [{"question": "Q?", "why_needed": "W."}]}
        self.append(draft("punk-04-pythagoras", "finding", **finding))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=False),
                    draft("punk-02-lilith", "flag", refs=["r-002"]))
        resolutions = [{"flag": "r-005", "decision": "dismissed"}]
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED", flag_resolutions=resolutions))
        self.run_cli("approve")
        self.append(draft("punk-05-atlas", "artifact"))
        self.append(draft("punk-06-york", "ops_log"))
        doc, _ = self.assert_valid()
        self.assertEqual(doc["state"]["status"], "completed")
        by_type = {r["type"]: r for r in doc["records"]}
        self.assertEqual({k: by_type["finding"][k] for k in finding}, finding)
        self.assertEqual(by_type["verdict"]["flag_resolutions"], resolutions)
        self.assertIs(by_type["ops_log"]["ready_to_close"], True)

    def test_schema_invalid_fields_change_nothing(self):
        self.init("standard")
        no_provenance = draft("punk-04-pythagoras", "finding")
        del no_provenance["provenance"]
        for drafts, message in (
            ([no_provenance], "draft[0]: a finding requires 'provenance'"),
            ([draft("punk-04-pythagoras", "finding", provenance="external")],  # no sources
             "draft[0]: provenance 'external' requires at least one entry"),
            ([draft("punk-04-pythagoras", "finding", gaps=[])], "draft[0]: 'gaps' must not be empty"),
            ([draft("punk-04-pythagoras", "finding", ready_to_close=True)],
             "draft[0]: 'ready_to_close' is only allowed on an ops_log record"),
            ([draft("punk-04-pythagoras", "finding"),
              draft("punk-04-pythagoras", "note", reason="missing_input")],
             "draft[1]: 'reason' is only allowed on a refusal record"),
        ):
            errors = self.append_error(json.dumps(drafts))
            self.assertTrue(any(e.startswith(message) for e in errors), errors)
        self.assertEqual(self.run_cli("status")[1]["phase"], "RESEARCH")


class SchemaVersionTests(Base):
    OLD = ("mission was written with schema 0.1.0; this script reads 0.3.0; "
           "missions written with a different schema version are not read (start a new mission)")
    MISSING = "mission has no schema_version; this script reads 0.3.0 (start a new mission)"
    COMMANDS = (
        ("status",),
        ("show", "r-001"),
        ("context",),
        ("context", "--write"),
        ("append", "--draft-file", "-"),
        ("note", "--text", "x"),
        ("flag", "--refs", "r-001", "--text", "x"),
        ("approve",),
        ("decide", "--decision", "reactivate", "--note", "x"),
        ("abort", "--reason", "x"),
        ("fail", "--reason", "x"),
        ("report",),
        ("timeline",),
        ("sources",),
    )

    def rewrite(self, change):
        self.init("light")
        doc = self.doc()
        change(doc)
        (self.dir / "punk-records.json").write_text(json.dumps(doc) + "\n", encoding="utf-8")

    def assert_every_command_rejects(self, message):
        before = self.snapshot()
        for args in self.COMMANDS:
            with self.subTest(command=args):
                code, out = self.run_cli(*args, stdin="[]")
                self.assertNotEqual(code, 0)
                self.assertEqual(out, {"ok": False, "errors": [message]})
        self.assertEqual(self.snapshot(), before)

    def test_0_1_0_mission_is_rejected_by_every_command(self):
        def downgrade(doc):  # the 0.1.0 format had no research round fields
            doc["schema_version"] = "0.1.0"
            del doc["mission"]["research_rounds"], doc["state"]["research_round"]

        self.rewrite(downgrade)
        self.assert_every_command_rejects(self.OLD)

    def test_mission_without_schema_version_is_rejected_by_every_command(self):
        self.rewrite(lambda doc: doc.pop("schema_version"))
        self.assert_every_command_rejects(self.MISSING)


class DraftFieldTests(Base):
    SOURCE = {"locator": "https://example.org/a", "access": "snippet"}
    GAP = {"question": "Q?", "why_needed": "W."}

    def finding(self, **extra):
        return draft("punk-04-pythagoras", "finding", **extra)

    def assert_rejected(self, drafts, *messages):
        """Each message must be reported by the draft checks, and the mission must stay as it was."""
        errors = self.append_error(json.dumps(drafts))
        for message in messages:
            self.assertIn(message, errors)
        self.assertFalse(any("schema violation" in e or "unexpected error" in e for e in errors), errors)

    def test_valid_findings_of_every_provenance_are_accepted(self):
        self.init("standard")
        self.append(
            self.finding(provenance="external", gaps=[self.GAP],
                         sources=[self.SOURCE, {"locator": "doc-7", "access": "opened"}]),
            self.finding(provenance="internal", refs=["r-001"]),
            self.finding(provenance="internal", refs=["r-001"], sources=[self.SOURCE]),
            self.finding(),
        )
        self.assert_valid()

    def test_finding_requires_provenance_and_sources(self):
        self.init("standard")
        bare = self.finding()
        del bare["provenance"], bare["sources"]
        self.assert_rejected(
            [bare, self.finding(provenance="guessed")],
            "draft[0]: a finding requires 'provenance' external, internal or unsourced",
            "draft[0]: a finding requires 'sources' (use [] when there are none)",
            "draft[1]: a finding requires 'provenance' external, internal or unsourced",
        )

    def test_malformed_sources_are_rejected(self):
        self.init("standard")
        self.assert_rejected(
            [
                self.finding(sources="https://example.org/a"),
                self.finding(provenance="external", sources=["https://example.org/a"]),
                self.finding(provenance="external", sources=[{"access": "opened"}]),
                self.finding(provenance="external", sources=[{"locator": "  ", "access": "read"}]),
                self.finding(provenance="external", sources=[{**self.SOURCE, "title": "T"}]),
            ],
            "draft[0]: 'sources' must be an array of {locator, access} objects",
            "draft[1]: sources[0] must be a {locator, access} object",
            "draft[2]: sources[0] requires a non-empty 'locator'",
            "draft[3]: sources[0] requires a non-empty 'locator'",
            "draft[3]: sources[0] requires 'access' opened or snippet",
            "draft[4]: sources[0] has unknown field 'title'",
        )

    def test_each_provenance_enforces_its_requirement(self):
        self.init("standard")
        self.assert_rejected(
            [
                self.finding(provenance="external"),
                self.finding(provenance="internal"),
                self.finding(sources=[self.SOURCE]),
            ],
            "draft[0]: provenance 'external' requires at least one entry in 'sources'",
            "draft[1]: provenance 'internal' requires at least one id in 'refs'",
            "draft[2]: provenance 'unsourced' requires 'sources' to be []",
        )

    def test_malformed_gaps_are_rejected(self):
        self.init("standard")
        self.assert_rejected(
            [
                self.finding(gaps={}),
                self.finding(gaps=[]),
                self.finding(gaps=["Q?"]),
                self.finding(gaps=[{"question": "", "why_needed": 3}]),
                self.finding(gaps=[{"question": "Q?"}]),
            ],
            "draft[0]: 'gaps' must be an array of {question, why_needed} objects",
            "draft[1]: 'gaps' must not be empty; omit it when there are none",
            "draft[2]: gaps[0] must be a {question, why_needed} object",
            "draft[3]: gaps[0] requires a non-empty 'question'",
            "draft[3]: gaps[0] requires a non-empty 'why_needed'",
            "draft[4]: gaps[0] requires a non-empty 'why_needed'",
        )

    def test_fields_on_the_wrong_type_are_rejected(self):
        self.init("light")
        self.assert_rejected(
            [draft("punk-03-edison", "proposal", provenance="unsourced", sources=[], gaps=[self.GAP],
                   reason="missing_input", flag_resolutions=[], ready_to_close=True)],
            "draft[0]: 'provenance' is only allowed on a finding record",
            "draft[0]: 'sources' is only allowed on a finding record",
            "draft[0]: 'gaps' is only allowed on a finding record",
            "draft[0]: 'reason' is only allowed on a refusal record",
            "draft[0]: 'flag_resolutions' is only allowed on a verdict record",
            "draft[0]: 'ready_to_close' is only allowed on an ops_log record",
        )

    def test_flag_requires_a_ref(self):
        self.init("light")
        proposal = draft("punk-03-edison", "proposal")
        self.assert_rejected([proposal, draft("punk-03-edison", "flag")],
                             "draft[1]: a flag requires at least one id in 'refs'")
        self.append(proposal, draft("punk-03-edison", "flag", refs=["r-001"]))
        self.assert_valid()

    def test_ops_log_requires_boolean_ready_to_close(self):
        self.init("light", "--roster", "punk-03-edison", "punk-01-shaka", "punk-06-york")
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        missing = draft("punk-06-york", "ops_log")
        del missing["ready_to_close"]
        message = "draft[0]: an ops_log requires boolean 'ready_to_close'"
        for bad in (missing, draft("punk-06-york", "ops_log", ready_to_close="yes")):
            self.assert_rejected([bad], message)
        self.append(draft("punk-06-york", "ops_log", ready_to_close=False))
        self.assert_valid()

    def flagged_verdict_phase(self):
        """Light mission at VERDICT with r-002 proposal and r-003 flag."""
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"), draft("punk-03-edison", "flag", refs=["r-001"]))

    def verdict(self, resolutions):
        return draft("punk-01-shaka", "verdict", verdict="APPROVED", flag_resolutions=resolutions)

    def test_flag_resolutions_accept_both_decisions(self):
        for number, decision in enumerate(("upheld", "dismissed")):
            self.dir = Path(self._tmp.name) / f"m-{number}"
            self.flagged_verdict_phase()
            self.append(self.verdict([{"flag": "r-003", "decision": decision}]))
            self.assert_valid()

    def test_invalid_flag_resolutions_are_rejected(self):
        self.flagged_verdict_phase()
        not_a_flag = "draft[0]: flag_resolutions[0]: 'flag' {} is not the id of an existing flag record"
        for resolutions, message in (
            ({}, "draft[0]: 'flag_resolutions' must be an array of {flag, decision} objects"),
            ([], "draft[0]: 'flag_resolutions' must not be empty; omit it when there is nothing to resolve"),
            (["r-003"], "draft[0]: flag_resolutions[0] must be a {flag, decision} object"),
            ([{"flag": "r-003", "decision": "ignored"}],
             "draft[0]: flag_resolutions[0] requires 'decision' upheld or dismissed"),
            ([{"flag": "r-002", "decision": "upheld"}], not_a_flag.format("'r-002'")),  # a proposal
            ([{"flag": "r-099", "decision": "upheld"}], not_a_flag.format("'r-099'")),
            ([{"flag": ["r-003"], "decision": "upheld"}], not_a_flag.format("['r-003']")),
        ):
            with self.subTest(resolutions=resolutions):
                self.assert_rejected([self.verdict(resolutions)], message)
        self.assertEqual(self.run_cli("status")[1]["phase"], "VERDICT")

    def test_non_string_type_or_author_is_a_draft_error(self):
        self.init("light")
        for bad in (["proposal"], {"a": 1}, 3, None):
            with self.subTest(value=bad):
                self.assert_rejected([draft("punk-03-edison", bad)], "draft[0]: 'type' must be a string")
                self.assert_rejected([draft(bad, "proposal")], "draft[0]: 'author' must be a string")

    def test_schema_still_rejects_what_the_draft_checks_do_not_cover(self):
        self.init("light")
        errors = self.append_error(json.dumps([draft("punk-03-edison", "proposal", confidence=2)]))
        self.assertTrue(any("schema violation" in e for e in errors), errors)


PAUSED = "mission paused: waiting for stella's decision (kind: refusal)"
REASONS = ("capability_mismatch", "missing_input", "constraint_conflict")


def refusal(author, reason="missing_input", content="I cannot do this: input is missing.", **extra):
    return draft(author, "refusal", content, reason=reason, **extra)


class RefusalBase(Base):
    def refuse(self, author="punk-03-edison", **extra):
        return self.append(refusal(author, **extra))

    def decide(self, *args):
        return self.run_cli("decide", "--decision", *args)

    def reactivate(self, note="Use the goal as it is."):
        code, out = self.decide("reactivate", "--note", note)
        self.assertEqual(code, 0, out)
        return out

    def incomplete(self, reason="Good enough, not complete."):
        code, out = self.decide("incomplete", "--reason", reason)
        self.assertEqual(code, 0, out)
        return out

    def assert_cli_rejects(self, args, message, stdin=None):
        before = self.snapshot()
        code, out = self.run_cli(*args, stdin=stdin)
        self.assertNotEqual(code, 0, out)
        self.assertEqual(out, {"ok": False, "errors": [message]})
        self.assertEqual(self.snapshot(), before)

    def sequence(self, start=0):
        """Compact view of the events: (type, actor, the payload value that tells them apart)."""
        keys = ("record_type", "decision", "kind", "to", "phase", "mode", "reason")
        return [(e["type"], e["actor"], next((e["payload"][k] for k in keys if k in e["payload"]), None))
                for e in self.events()[start:]]


class RefusalDraftTests(RefusalBase):
    def test_refusal_alone_is_accepted_for_each_reason_and_pauses(self):
        for number, reason in enumerate(REASONS):
            with self.subTest(reason=reason):
                self.dir = Path(self._tmp.name) / f"m-{number}"
                self.init("light")
                state = self.doc()["state"]
                out = self.refuse(reason=reason)
                self.assertEqual(out["next"], {
                    "phase": "IDEATION", "actor": "stella", "action": "await_hitl", "kind": "refusal",
                    "decisions": ["reactivate", "incomplete", "abort"], "record_id": "r-002",
                })
                doc, events = self.assert_valid()
                self.assertEqual(doc["state"], state)
                self.assertEqual(doc["records"][-1]["reason"], reason)
                self.assertEqual(events[-1]["payload"], {"kind": "refusal", "reason": reason, "record_id": "r-002"})
                self.assertEqual(self.sequence(-3), [
                    ("record_written", "punk-03-edison", "refusal"),
                    ("satellite_idle", "punk-03-edison", "IDEATION"),
                    ("hitl_requested", "system", "refusal"),
                ])
                self.assertEqual(self.run_cli("status")[1]["next"], out["next"])

    def test_refusal_may_come_with_flag_and_note(self):
        self.init("light")
        out = self.append(draft("punk-03-edison", "flag", "Suspect.", refs=["r-001"]),
                          refusal("punk-03-edison"), draft("punk-03-edison", "note", "Also."))
        self.assertEqual(out["next"]["kind"], "refusal")
        doc, events = self.assert_valid()
        self.assertEqual([r["type"] for r in doc["records"]], ["goal", "flag", "refusal", "note"])
        self.assertEqual(events[-1]["payload"]["record_id"], "r-003")

    def test_refusal_with_the_main_record_is_rejected(self):
        self.init("light")
        errors = self.append_error(json.dumps([draft("punk-03-edison", "proposal"), refusal("punk-03-edison")]))
        self.assertEqual(errors, ["write the expected proposal or a refusal, not both"])

    def test_two_refusals_are_rejected(self):
        self.init("light")
        errors = self.append_error(json.dumps([refusal("punk-03-edison")] * 2))
        self.assertEqual(errors, ["only one 'refusal' record is allowed per append"])

    def test_invalid_reason_or_empty_content_is_rejected(self):
        self.init("light")
        no_reason = refusal("punk-03-edison")
        del no_reason["reason"]
        message = "draft[0]: a refusal requires 'reason' capability_mismatch, missing_input or constraint_conflict"
        for bad in (no_reason, refusal("punk-03-edison", reason="bored"), refusal("punk-03-edison", reason=["x"])):
            self.assertEqual(self.append_error(json.dumps([bad])), [message])
        for content in ("", " \n "):
            errors = self.append_error(json.dumps([refusal("punk-03-edison", content=content)]))
            self.assertEqual(errors, ["draft[0]: a refusal requires a non-empty 'content'"])

    def test_refusal_from_a_satellite_that_is_not_active_is_rejected(self):
        self.init("light")
        errors = self.append_error(json.dumps([refusal("punk-01-shaka")]))
        self.assertTrue(any("is not the active satellite" in e for e in errors), errors)


class RefusalPauseTests(RefusalBase):
    def setUp(self):
        super().setUp()
        self.init("light")
        self.refuse()

    def test_commands_that_write_or_advance_are_rejected(self):
        proposal = json.dumps([draft("punk-03-edison", "proposal")])
        for args in (("append", "--draft-file", "-"), ("note", "--text", "x"), ("approve",),
                     ("context",), ("context", "--write"), ("fail", "--reason", "x")):
            with self.subTest(command=args):
                self.assert_cli_rejects(args, PAUSED, stdin=proposal)
        self.assertEqual(self.doc()["state"]["phase"], "IDEATION")

    def test_read_only_commands_and_report_still_work(self):
        records, events = self.doc(), self.events()
        code, status = self.run_cli("status")
        self.assertEqual((code, status["next"]["action"]), (0, "await_hitl"))
        self.assertNotIn("context_file", status["next"])
        self.assertEqual(self.run_cli("show", "r-002")[1]["records"][0]["type"], "refusal")
        for command in ("timeline", "sources"):
            proc = subprocess.run([sys.executable, str(SCRIPT), command, "--mission-dir", str(self.dir)],
                                  capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(proc.returncode, 0, proc.stdout)
        code, out = self.run_cli("report")
        self.assertEqual(code, 0, out)
        self.assertEqual((out["status"], out["record_ids"]), ("active", ["r-002"]))
        text = (self.dir / "deliverable.md").read_text(encoding="utf-8")
        self.assertIn("- Status: active (paused: refusal)", text)
        self.assertNotIn("Recorded reason", text)
        self.assertEqual((self.doc(), self.events()), (records, events))

    def test_reactivate_without_a_note_is_rejected(self):
        message = "reactivate requires a non-empty note"
        for extra in ((), ("--note", ""), ("--note", "  ")):
            self.assert_cli_rejects(("decide", "--decision", "reactivate", *extra), message)
        self.assert_cli_rejects(("decide", "--decision", "reactivate", "--note", "n", "--reason", "r"),
                                "reason is only valid with decision incomplete")

    def test_reactivate_records_the_decision_then_the_note_then_the_activation(self):
        start = len(self.events())
        out = self.reactivate("Use the goal as it is.")
        self.assertEqual((out["next"]["phase"], out["next"]["actor"], out["next"]["action"]),
                         ("IDEATION", "punk-03-edison", "invoke_satellite"))
        self.assertEqual(self.sequence(start), [
            ("hitl_resolved", "stella", "reactivate"),
            ("record_written", "stella", "note"),
            ("satellite_activated", "punk-03-edison", "IDEATION"),
        ])
        doc, _ = self.assert_valid()
        note = doc["records"][-1]
        self.assertEqual((note["author"], note["type"], note["content"], note["refs"]),
                         ("stella", "note", "Use the goal as it is.", ["r-002"]))
        self.assertEqual(doc["state"]["phase"], "IDEATION")
        self.assertEqual(self.append(draft("punk-03-edison", "proposal"))["next"]["phase"], "VERDICT")
        self.assert_valid()

    def test_reactivate_with_a_note_file(self):
        path = Path(self._tmp.name) / "n.txt"
        path.write_bytes(b"Line one\n\nLine two\n")
        code, out = self.decide("reactivate", "--note-file", str(path))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.doc()["records"][-1]["content"], "Line one\n\nLine two")

    def test_second_refusal_in_the_same_entry_cannot_be_reactivated(self):
        self.reactivate()
        out = self.refuse()
        self.assertEqual(out["next"]["decisions"], ["incomplete", "abort"])
        self.assert_cli_rejects(
            ("decide", "--decision", "reactivate", "--note", "Again."),
            "punk-03-edison was already reactivated in this entry into IDEATION; only incomplete or abort are valid",
        )
        self.assertEqual(self.incomplete()["next"]["action"], "incomplete")
        self.assert_valid()

    def test_abort_after_the_reactivation_is_used(self):
        self.reactivate()
        self.refuse()
        self.assertEqual(self.run_cli("abort", "--reason", "Stop")[1]["next"]["action"], "aborted")
        self.assert_valid()

    def test_abort_during_the_pause_resolves_it_first(self):
        start = len(self.events())
        code, out = self.run_cli("abort", "--reason", "Stop")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.sequence(start), [
            ("hitl_resolved", "stella", "aborted"),
            ("phase_changed", "system", "ABORTED"),
            ("mission_aborted", "system", "Stop"),
        ])
        self.assert_valid()

    def test_incomplete_requires_a_reason_and_takes_no_note(self):
        message = "incomplete requires a non-empty reason"
        for extra in ((), ("--reason", " ")):
            self.assert_cli_rejects(("decide", "--decision", "incomplete", *extra), message)
        self.assert_cli_rejects(("decide", "--decision", "incomplete", "--reason", "r", "--note", "n"),
                                "note is only valid with decision reactivate or rework")

    def test_incomplete_is_terminal(self):
        start = len(self.events())
        out = self.incomplete("Stopping here.")
        self.assertEqual(out["next"], {"phase": "INCOMPLETE", "actor": None, "action": "incomplete"})
        self.assertEqual(self.sequence(start), [
            ("hitl_resolved", "stella", "incomplete"),
            ("phase_changed", "system", "INCOMPLETE"),
            ("mission_incomplete", "system", "Stopping here."),
        ])
        doc, events = self.assert_valid()  # exactly one terminal event, and it is the last
        self.assertEqual((doc["state"]["phase"], doc["state"]["status"]), ("INCOMPLETE", "incomplete"))
        self.assertEqual(events[-1]["payload"], {"reason": "Stopping here."})
        self.assertEqual(self.run_cli("status")[1]["next"], out["next"])
        before = self.snapshot()
        for args in (("append", "--draft-file", "-"), ("note", "--text", "x"), ("approve",), ("context",),
                     ("decide", "--decision", "reactivate", "--note", "x"),
                     ("decide", "--decision", "incomplete", "--reason", "x"),
                     ("abort", "--reason", "x"), ("fail", "--reason", "x")):
            with self.subTest(command=args):
                code, result = self.run_cli(*args, stdin=json.dumps([draft("punk-03-edison", "proposal")]))
                self.assertNotEqual(code, 0, result)
                self.assertFalse(result["ok"])
        self.assertEqual(self.snapshot(), before)


class RefusalFlowTests(RefusalBase):
    def test_decide_needs_a_refusal_pause(self):
        message = "decide is only valid while a refusal or ops_not_ready pause is pending"
        self.init("light", "--hitl-after-verdict")
        self.assert_cli_rejects(("decide", "--decision", "incomplete", "--reason", "x"), message)
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))  # approval pause
        self.assert_cli_rejects(("decide", "--decision", "incomplete", "--reason", "x"), message)

    def test_a_new_entry_into_the_phase_restores_the_reactivation(self):
        self.init("standard")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        self.refuse("punk-02-lilith")
        self.reactivate()
        self.append(draft("punk-02-lilith", "critique", blocking=True))
        self.append(draft("punk-03-edison", "revision"))  # second entry into CRITIQUE
        out = self.refuse("punk-02-lilith")
        self.assertEqual(out["next"]["decisions"], ["reactivate", "incomplete", "abort"])
        self.reactivate()
        self.assert_valid()

    def test_reactivated_satellite_gets_the_note_and_the_refusal_only_if_it_reads_it(self):
        self.init("standard")
        self.refuse("punk-04-pythagoras")  # r-002
        nxt = self.reactivate()["next"]  # note r-003
        for ctx in (ctx_of(nxt), self.run_cli("context")[1]):
            self.assertEqual([r["id"] for r in ctx["records"]], ["r-001", "r-003"])
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        self.refuse("punk-01-shaka")  # r-007
        nxt = self.reactivate()["next"]  # note r-008
        ids = [r["id"] for r in ctx_of(nxt)["records"]]
        self.assertIn("r-007", ids)
        self.assertIn("r-008", ids)

    def test_report_of_an_incomplete_mission(self):
        self.init("full")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal", content="Plan body."))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        self.append(draft("punk-01-shaka", "verdict", content="Approved plan.", verdict="APPROVED"))
        self.run_cli("approve")
        self.refuse("punk-05-atlas", content="No write access.", reason="capability_mismatch")
        self.incomplete("Execution is not possible here.")
        code, out = self.run_cli("report")
        self.assertEqual(code, 0, out)
        self.assertEqual((out["status"], out["record_ids"]), ("incomplete", ["r-005", "r-007"]))
        text = (self.dir / "deliverable.md").read_text(encoding="utf-8")
        for part in ("- Status: incomplete", "Approved plan.", "No write access.",
                     "## Recorded reason\n\nExecution is not possible here."):
            self.assertIn(part, text)
        self.assertNotIn("Status: completed", text)
        self.assertNotIn("Plan body.", text)

    def test_report_of_an_incomplete_mission_without_verdict(self):
        self.init("light")
        self.refuse()
        self.incomplete()
        self.assertEqual(self.run_cli("report")[1]["record_ids"], ["r-002"])

    def test_event_sequence_with_a_refusal_and_a_reactivation(self):
        self.init("light")
        self.refuse()
        self.reactivate()
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.assertEqual(self.doc()["state"]["status"], "completed")
        self.assert_valid()
        self.assertEqual(self.sequence(), [
            ("mission_started", "stella", "light"),
            ("record_written", "stella", "goal"),
            ("phase_changed", "system", "IDEATION"),
            ("satellite_activated", "punk-03-edison", "IDEATION"),
            ("record_written", "punk-03-edison", "refusal"),
            ("satellite_idle", "punk-03-edison", "IDEATION"),
            ("hitl_requested", "system", "refusal"),
            ("hitl_resolved", "stella", "reactivate"),
            ("record_written", "stella", "note"),
            ("satellite_activated", "punk-03-edison", "IDEATION"),
            ("record_written", "punk-03-edison", "proposal"),
            ("satellite_idle", "punk-03-edison", "IDEATION"),
            ("phase_changed", "system", "VERDICT"),
            ("satellite_activated", "punk-01-shaka", "VERDICT"),
            ("record_written", "punk-01-shaka", "verdict"),
            ("satellite_idle", "punk-01-shaka", "VERDICT"),
            ("phase_changed", "system", "COMPLETED"),
            ("mission_completed", "system", None),
        ])

    def test_event_sequence_with_a_refusal_and_incomplete(self):
        self.init("light")
        self.refuse()
        self.incomplete("Stopping here.")
        self.assert_valid()
        self.assertEqual(self.sequence(), [
            ("mission_started", "stella", "light"),
            ("record_written", "stella", "goal"),
            ("phase_changed", "system", "IDEATION"),
            ("satellite_activated", "punk-03-edison", "IDEATION"),
            ("record_written", "punk-03-edison", "refusal"),
            ("satellite_idle", "punk-03-edison", "IDEATION"),
            ("hitl_requested", "system", "refusal"),
            ("hitl_resolved", "stella", "incomplete"),
            ("phase_changed", "system", "INCOMPLETE"),
            ("mission_incomplete", "system", "Stopping here."),
        ])


YORK_ROSTER = ("--roster", "punk-03-edison", "punk-01-shaka", "punk-06-york")
OPS_PAUSE = {"phase": "OPERATIONS", "actor": "stella", "action": "await_hitl", "kind": "ops_not_ready",
             "decisions": ["close", "incomplete", "abort"]}


def ops_pause(record_id="r-004"):
    """The `next` of an ops_not_ready pause raised by that ops_log."""
    return {**OPS_PAUSE, "record_id": record_id}
OPS_PAUSED = "mission paused: waiting for stella's decision (kind: ops_not_ready)"


class OpsBase(RefusalBase):
    def to_operations(self):
        """Light mission with York, at OPERATIONS: r-002 proposal, r-003 verdict."""
        self.init("light", *YORK_ROSTER)
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))

    def not_ready(self, content="Missing: the second page."):
        return self.append(draft("punk-06-york", "ops_log", content, ready_to_close=False))

    def report_text(self):
        code, out = self.run_cli("report")
        self.assertEqual(code, 0, out)
        return out, (self.dir / "deliverable.md").read_text(encoding="utf-8")


class OpsNotReadyTests(OpsBase):
    def setUp(self):
        super().setUp()
        self.to_operations()

    def test_not_ready_pauses_in_operations_with_the_exact_events(self):
        state, start = self.doc()["state"], len(self.events())
        out = self.not_ready()
        self.assertEqual(out["next"], ops_pause())
        self.assertEqual(self.sequence(start), [
            ("record_written", "punk-06-york", "ops_log"),
            ("satellite_idle", "punk-06-york", "OPERATIONS"),
            ("hitl_requested", "system", "ops_not_ready"),
        ])
        doc, events = self.assert_valid()
        self.assertEqual(doc["state"], state)
        self.assertEqual(events[-1]["payload"], {
            "kind": "ops_not_ready",
            "reason": "punk-06-york reports that the mission is not ready to close.",
            "record_id": "r-004",
        })
        self.assertEqual(self.run_cli("status")[1]["next"], ops_pause())

    def test_one_not_ready_ops_log_among_several_still_pauses(self):
        out = self.append(draft("punk-06-york", "ops_log", "Part A is fine."),
                          draft("punk-06-york", "ops_log", "Part B is missing.", ready_to_close=False),
                          draft("punk-06-york", "ops_log", "Part C is fine."))
        self.assertEqual(out["next"], ops_pause("r-005"))
        self.assertEqual(self.events()[-1]["payload"]["record_id"], "r-005")
        self.assertIn("Part B is missing.", self.report_text()[1])
        self.assert_valid()

    def test_commands_that_write_or_advance_are_rejected(self):
        self.not_ready()
        ops_log = json.dumps([draft("punk-06-york", "ops_log")])
        for args in (("append", "--draft-file", "-"), ("note", "--text", "x"), ("approve",),
                     ("context",), ("context", "--write"), ("fail", "--reason", "x")):
            with self.subTest(command=args):
                self.assert_cli_rejects(args, OPS_PAUSED, stdin=ops_log)
        self.assertEqual(self.doc()["state"]["phase"], "OPERATIONS")

    def test_read_only_commands_and_report_still_work(self):
        self.not_ready()
        records, events = self.doc(), self.events()
        code, status = self.run_cli("status")
        self.assertEqual((code, status["next"]), (0, ops_pause()))
        self.assertEqual(self.run_cli("show", "r-004")[1]["records"][0]["type"], "ops_log")
        for command in ("timeline", "sources"):
            proc = subprocess.run([sys.executable, str(SCRIPT), command, "--mission-dir", str(self.dir)],
                                  capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(proc.returncode, 0, proc.stdout)
        out, text = self.report_text()
        self.assertEqual((out["status"], out["record_ids"]), ("active", ["r-003", "r-004"]))
        self.assertIn("- Status: active (paused: ops_not_ready)", text)
        self.assertIn("## Operations check (punk-06-york)\n\nMissing: the second page.\n", text)
        self.assertNotIn("Recorded reason", text)
        self.assertEqual((self.doc(), self.events()), (records, events))

    def test_close_takes_no_note_and_no_reason(self):
        self.not_ready()
        path = Path(self._tmp.name) / "n.txt"
        path.write_bytes(b"A note.\n")
        for extra in (("--note", "n"), ("--note", ""), ("--note-file", str(path))):
            self.assert_cli_rejects(("decide", "--decision", "close", *extra),
                                    "note is only valid with decision reactivate or rework")
        for reason in ("r", ""):
            self.assert_cli_rejects(("decide", "--decision", "close", "--reason", reason),
                                    "reason is only valid with decision incomplete")

    def test_close_completes_the_mission(self):
        self.not_ready()
        start = len(self.events())
        code, out = self.decide("close")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["next"], {"phase": "COMPLETED", "actor": None, "action": "completed"})
        self.assertEqual(self.sequence(start), [
            ("hitl_resolved", "stella", "close"),
            ("phase_changed", "system", "COMPLETED"),
            ("mission_completed", "system", None),
        ])
        doc, _ = self.assert_valid()  # exactly one terminal event, and it is the last
        self.assertEqual((doc["state"]["phase"], doc["state"]["status"]), ("COMPLETED", "completed"))
        out, text = self.report_text()
        self.assertIn("r-004", out["record_ids"])
        self.assertIn("Missing: the second page.", text)
        self.assertIn("- Status: completed\n", text)
        before = self.snapshot()
        for args in (("decide", "--decision", "close"), ("abort", "--reason", "x")):
            self.assertNotEqual(self.run_cli(*args)[0], 0, args)
        self.assertEqual(self.snapshot(), before)

    def test_incomplete_requires_a_reason_and_takes_no_note(self):
        self.not_ready()
        for extra in ((), ("--reason", " ")):
            self.assert_cli_rejects(("decide", "--decision", "incomplete", *extra),
                                    "incomplete requires a non-empty reason")
        self.assert_cli_rejects(("decide", "--decision", "incomplete", "--reason", "r", "--note", "n"),
                                "note is only valid with decision reactivate or rework")

    def test_incomplete_is_terminal_and_the_report_keeps_the_ops_log(self):
        self.not_ready()
        start = len(self.events())
        out = self.incomplete("The second page will not be written.")
        self.assertEqual(out["next"], {"phase": "INCOMPLETE", "actor": None, "action": "incomplete"})
        self.assertEqual(self.sequence(start), [
            ("hitl_resolved", "stella", "incomplete"),
            ("phase_changed", "system", "INCOMPLETE"),
            ("mission_incomplete", "system", "The second page will not be written."),
        ])
        doc, _ = self.assert_valid()
        self.assertEqual((doc["state"]["phase"], doc["state"]["status"]), ("INCOMPLETE", "incomplete"))
        out, text = self.report_text()
        self.assertEqual((out["status"], out["record_ids"]), ("incomplete", ["r-003", "r-004"]))
        self.assertIn("Missing: the second page.", text)
        self.assertIn("## Recorded reason\n\nThe second page will not be written.", text)

    def test_reactivate_is_not_valid_here(self):
        self.not_ready()
        message = ("reactivate is not valid at this pause (kind: ops_not_ready); "
                   "valid: close, incomplete, abort")
        for extra in ((), ("--note", "Try again.")):
            self.assert_cli_rejects(("decide", "--decision", "reactivate", *extra), message)

    def test_abort_during_the_pause_resolves_it_first(self):
        self.not_ready()
        start = len(self.events())
        code, out = self.run_cli("abort", "--reason", "Stop")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.sequence(start), [
            ("hitl_resolved", "stella", "aborted"),
            ("phase_changed", "system", "ABORTED"),
            ("mission_aborted", "system", "Stop"),
        ])
        self.assert_valid()

    def test_york_refusal_is_still_a_refusal_pause(self):
        out = self.refuse("punk-06-york")
        self.assertEqual(out["next"], {
            "phase": "OPERATIONS", "actor": "stella", "action": "await_hitl", "kind": "refusal",
            "decisions": ["reactivate", "incomplete", "abort"], "record_id": "r-004",
        })
        self.assert_cli_rejects(
            ("decide", "--decision", "close"),
            "close is not valid at this pause (kind: refusal); valid: reactivate, incomplete, abort",
        )
        self.reactivate()
        self.assertEqual(self.not_ready()["next"], ops_pause("r-006"))
        self.assert_valid()


class OpsNotReadyFlowTests(OpsBase):
    def test_standalone_note_is_rejected_at_refusal_and_ops_not_ready(self):
        self.to_operations()
        self.refuse("punk-06-york")
        self.assert_cli_rejects(("note", "--text", "x"), PAUSED)
        self.reactivate()
        self.not_ready()
        self.assert_cli_rejects(("note", "--text", "x"), OPS_PAUSED)

    def test_full_mission_closed_by_stella(self):
        self.init("full")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.run_cli("approve")
        self.append(draft("punk-05-atlas", "artifact", content="Artifact body."))
        self.assertEqual(self.not_ready()["next"], ops_pause("r-008"))
        self.assertEqual(self.decide("close")[0], 0)
        doc, _ = self.assert_valid()
        self.assertEqual(doc["state"]["status"], "completed")
        out, text = self.report_text()
        self.assertEqual(out["record_ids"], ["r-007", "r-005", "r-008"])
        self.assertIn("Artifact body.", text)
        self.assertIn("Missing: the second page.", text)

    def test_event_sequence_with_not_ready_and_close(self):
        self.to_operations()
        self.not_ready()
        self.assertEqual(self.decide("close")[0], 0)
        self.assert_valid()
        self.assertEqual(self.sequence(), [
            ("mission_started", "stella", "light"),
            ("record_written", "stella", "goal"),
            ("phase_changed", "system", "IDEATION"),
            ("satellite_activated", "punk-03-edison", "IDEATION"),
            ("record_written", "punk-03-edison", "proposal"),
            ("satellite_idle", "punk-03-edison", "IDEATION"),
            ("phase_changed", "system", "VERDICT"),
            ("satellite_activated", "punk-01-shaka", "VERDICT"),
            ("record_written", "punk-01-shaka", "verdict"),
            ("satellite_idle", "punk-01-shaka", "VERDICT"),
            ("phase_changed", "system", "OPERATIONS"),
            ("satellite_activated", "punk-06-york", "OPERATIONS"),
            ("record_written", "punk-06-york", "ops_log"),
            ("satellite_idle", "punk-06-york", "OPERATIONS"),
            ("hitl_requested", "system", "ops_not_ready"),
            ("hitl_resolved", "stella", "close"),
            ("phase_changed", "system", "COMPLETED"),
            ("mission_completed", "system", None),
        ])


def resolutions(*flag_ids, decision="dismissed"):
    return [{"flag": rid, "decision": decision} for rid in flag_ids]


class VerdictGateTests(Base):
    MISSING = "draft[0]: a verdict must resolve every earlier flag in 'flag_resolutions'; missing: {}"

    def flagged(self, name="mission"):
        """Light mission at VERDICT: r-002 and r-004 flags, r-003 proposal."""
        self.dir = Path(self._tmp.name) / name
        self.init("light")
        self.append(draft("punk-03-edison", "flag", refs=["r-001"]), draft("punk-03-edison", "proposal"),
                    draft("punk-03-edison", "flag", refs=["r-001"]))
        self.assertEqual([r["type"] for r in self.doc()["records"]], ["goal", "flag", "proposal", "flag"])

    def verdict(self, value="APPROVED", resolved=None):
        extra = {} if resolved is None else {"flag_resolutions": resolved}
        return draft("punk-01-shaka", "verdict", verdict=value, **extra)

    def errors(self, *drafts):
        return self.append_error(json.dumps(list(drafts)))

    def test_every_pending_flag_must_be_resolved(self):
        self.flagged()
        for value in ("APPROVED", "NEEDS_REVISION", "REJECTED"):
            with self.subTest(value=value):
                self.assertEqual(self.errors(self.verdict(value)), [self.MISSING.format("r-002, r-004")])
                self.assertEqual(self.errors(self.verdict(value, resolutions("r-004"))),
                                 [self.MISSING.format("r-002")])
        self.assertEqual(self.run_cli("status")[1]["phase"], "VERDICT")

    def test_resolving_every_flag_is_accepted_for_each_verdict(self):
        for value, phase in (("APPROVED", "COMPLETED"), ("NEEDS_REVISION", "REVISION"), ("REJECTED", "FAILED")):
            with self.subTest(value=value):
                self.flagged(f"m-{value}")
                out = self.append(self.verdict(value, resolutions("r-002", "r-004")))
                self.assertEqual(out["next"]["phase"], phase)
                self.assert_valid()

    def test_the_same_flag_twice_is_rejected(self):
        self.flagged()
        errors = self.errors(self.verdict(resolved=resolutions("r-002", "r-004", "r-002")))
        self.assertEqual(errors, ["draft[0]: flag_resolutions[2]: flag 'r-002' is listed more than once"])

    def test_a_missing_or_non_flag_id_is_rejected(self):
        self.flagged()
        for bad in ("r-003", "r-099"):
            errors = self.errors(self.verdict(resolved=resolutions("r-002", "r-004", bad)))
            self.assertEqual(
                errors, [f"draft[0]: flag_resolutions[2]: 'flag' '{bad}' is not the id of an existing flag record"])

    def test_a_flag_resolved_by_an_earlier_verdict_cannot_be_resolved_again(self):
        self.flagged()
        self.append(self.verdict("NEEDS_REVISION", resolutions("r-002", "r-004")))  # r-005
        self.append(draft("punk-03-edison", "revision"))
        errors = self.errors(self.verdict(resolved=resolutions("r-002")))
        self.assertEqual(errors, ["draft[0]: flag_resolutions[0]: flag 'r-002' was already resolved by verdict 'r-005'"])
        self.append(self.verdict())  # nothing pending: no flag_resolutions needed
        self.assert_valid()

    def test_only_the_flags_still_pending_are_required(self):
        self.flagged()
        self.append(self.verdict("NEEDS_REVISION", resolutions("r-002", "r-004")))
        self.append(draft("punk-03-edison", "revision"), draft("punk-03-edison", "flag", refs=["r-001"]))  # r-007
        self.assertEqual(self.errors(self.verdict()), [self.MISSING.format("r-007")])
        self.append(self.verdict(resolved=resolutions("r-007", decision="upheld")))
        self.assert_valid()

    def test_a_flag_of_the_same_append_does_not_count(self):
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"))
        own_flag = draft("punk-01-shaka", "flag", refs=["r-002"])
        errors = self.errors(self.verdict(resolved=resolutions("r-004")), own_flag)  # it has no id yet
        self.assertEqual(
            errors, ["draft[0]: flag_resolutions[0]: 'flag' 'r-004' is not the id of an existing flag record"])
        self.assertEqual(self.append(self.verdict(), own_flag)["next"]["phase"], "COMPLETED")
        self.assert_valid()

    def test_a_flag_placed_before_the_verdict_is_rejected(self):
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"))
        errors = self.errors(draft("punk-01-shaka", "flag", refs=["r-002"]), self.verdict())
        self.assertEqual(errors, ["draft[0]: a flag written with a verdict must come after the verdict"])

    def test_a_stella_flag_blocks_a_verdict_that_ignores_it(self):
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"))
        code, out = self.run_cli("flag", "--refs", "r-002", "--text", "Check this.")
        self.assertEqual(code, 0, out)
        self.assertIn("r-003", [r["id"] for r in ctx_of(out["next"])["records"]])
        self.assertEqual(self.errors(self.verdict()), [self.MISSING.format("r-003")])


class FlagContextTests(Base):
    """Old flags (iterations 0 and 1) and the verdict that resolved one, read at iteration 4."""
    context = ContextTests.context
    ids = ContextTests.ids
    write_mission = ContextTests.write_mission
    ROSTER = ["punk-01-shaka", "punk-02-lilith", "punk-03-edison", "punk-04-pythagoras",
              "punk-05-atlas", "punk-06-york"]

    def check(self, phase, satellite, expected):
        self.dir = Path(self._tmp.name) / phase
        self.write_mission(phase, 4, [
            ("stella", "goal", "DEFINED", 0, [], {}),
            ("punk-03-edison", "note", "IDEATION", 0, [], {}),      # r-002: suspect record
            ("stella", "flag", "IDEATION", 0, ["r-002"], {}),        # r-003: resolved by r-004
            ("punk-01-shaka", "verdict", "VERDICT", 0, [],
             {"verdict": "NEEDS_REVISION", "flag_resolutions": resolutions("r-003")}),  # r-004
            ("stella", "flag", "REVISION", 1, ["r-001"], {}),        # r-005: unresolved
            ("punk-01-shaka", "verdict", "VERDICT", 1, [], {"verdict": "NEEDS_REVISION"}),  # r-006
            ("punk-03-edison", "note", "REVISION", 1, [], {}),      # r-007: uncited and old
        ], roster=self.ROSTER)
        out = self.context()
        self.assertEqual((out["satellite"], out["selection"]["mode"]), (satellite, "selective"))
        self.assertEqual(self.ids(out), expected)
        stored = {r["id"]: r for r in self.doc()["records"]}
        self.assertEqual(out["records"], [stored[rid] for rid in expected])

    def test_readers_of_verdicts_get_flags_and_the_resolving_verdict(self):
        for phase, satellite in (("REVISION", "punk-03-edison"), ("EXECUTION", "punk-05-atlas"),
                                 ("VERDICT", "punk-01-shaka"), ("OPERATIONS", "punk-06-york")):
            with self.subTest(satellite=satellite):
                # r-002 comes through the ref of r-003; r-006 resolved nothing.
                self.check(phase, satellite, ["r-001", "r-002", "r-003", "r-004", "r-005"])

    def test_other_satellites_get_the_flags_but_no_verdicts(self):
        # r-002 is a note, which both read.
        for phase, satellite in (("CRITIQUE", "punk-02-lilith"), ("RESEARCH", "punk-04-pythagoras")):
            with self.subTest(satellite=satellite):
                self.check(phase, satellite, ["r-001", "r-002", "r-003", "r-005"])


class StellaFlagTests(RefusalBase):
    def flag(self, *args):
        return self.run_cli("flag", *args)

    def assert_flag_rejected(self, *args):
        before = self.snapshot()
        code, out = self.flag(*args)
        self.assertNotEqual(code, 0, args)
        self.assertFalse(out["ok"])
        self.assertTrue(out["errors"])
        self.assertEqual(self.snapshot(), before)
        return out["errors"]

    def test_flag_without_a_pause(self):
        self.init("standard")
        state, start = self.doc()["state"], len(self.events())
        code, out = self.flag("--refs", "r-001", "--text", "The goal is suspect.")
        self.assertEqual(code, 0, out)
        self.assertEqual((out["record_id"], out["next"]["action"]), ("r-002", "invoke_satellite"))
        doc, events = self.assert_valid()
        rec = doc["records"][-1]
        self.assertEqual((rec["author"], rec["type"], rec["content"], rec["refs"]),
                         ("stella", "flag", "The goal is suspect.", ["r-001"]))
        self.assertEqual(doc["state"], state)
        self.assertEqual([(e["type"], e["actor"], e["payload"]) for e in events[start:]],
                         [("record_written", "stella", {"record_id": "r-002", "record_type": "flag"})])

    def test_text_file(self):
        self.init("light")
        path = Path(self._tmp.name) / "f.txt"
        path.write_bytes(b"Line one\n\nLine two\n")
        code, out = self.flag("--refs", "r-001", "--text-file", str(path))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.doc()["records"][-1]["content"], "Line one\n\nLine two")

    def test_flag_at_the_approval_pause(self):
        self.init("light", "--hitl-after-verdict")
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        code, out = self.flag("--refs", "r-002", "--text", "Doubtful.")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["next"], APPROVAL_PAUSE)
        self.assertEqual(self.run_cli("approve")[0], 0)
        self.assert_valid()

    def test_invalid_flags_write_nothing(self):
        self.init("light")
        self.assert_flag_rejected("--text", "x")  # no refs
        self.assert_flag_rejected("--refs", "--text", "x")
        self.assert_flag_rejected("--refs", "r-001")  # no text
        self.assertEqual(self.assert_flag_rejected("--refs", "r-001", "r-099", "--text", "x"),
                         ["ref 'r-099' does not exist"])
        for text in ("", "  \n "):
            self.assertEqual(self.assert_flag_rejected("--refs", "r-001", "--text", text),
                             ["flag text must not be empty"])

    def assert_flag_keeps_the_pause(self, paused_message):
        """The flag is recorded; the pause, its decisions and the state stay as they were."""
        state, pending = self.doc()["state"], self.run_cli("status")[1]["next"]
        start = len(self.events())
        code, out = self.flag("--refs", "r-001", "--text", "Suspect.")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["next"], pending)
        self.assertEqual(self.run_cli("status")[1]["next"], pending)
        self.assertEqual(self.sequence(start), [("record_written", "stella", "flag")])
        self.assertEqual(self.doc()["state"], state)
        self.assert_cli_rejects(("note", "--text", "x"), paused_message)  # a standalone note still is not valid
        self.assert_valid()
        return out["record_id"]

    def test_flag_at_a_refusal_pause_leaves_it_pending(self):
        self.init("light")
        self.refuse()
        flag = self.assert_flag_keeps_the_pause(PAUSED)
        nxt = self.reactivate()["next"]
        self.assertEqual(nxt["action"], "invoke_satellite")
        self.assertIn(flag, [r["id"] for r in ctx_of(nxt)["records"]])
        self.assert_valid()

    def test_flag_at_an_ops_not_ready_pause_leaves_it_pending(self):
        self.init("light", *YORK_ROSTER)
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.append(draft("punk-06-york", "ops_log", ready_to_close=False))
        flag = self.assert_flag_keeps_the_pause(OPS_PAUSED)
        self.assertEqual(self.decide("close")[0], 0)
        self.assert_valid()
        self.assertIn(flag, self.run_cli("report")[1]["record_ids"])

    def test_next_and_status_name_the_record_that_raised_each_pause(self):
        self.init("light", "--hitl-after-verdict", *YORK_ROSTER)
        self.append(draft("punk-03-edison", "proposal"))

        def check(out, kind):
            requested = [e["payload"] for e in self.events() if e["type"] == "hitl_requested"][-1]
            for nxt in (out["next"], self.run_cli("status")[1]["next"]):
                self.assertEqual((nxt["kind"], nxt["record_id"]), (kind, requested["record_id"]))
            return self.run_cli("show", requested["record_id"])[1]["records"][0]["type"]

        self.assertEqual(check(self.append(refusal("punk-01-shaka")), "refusal"), "refusal")
        self.reactivate()
        out = self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.assertEqual(check(out, "approval"), "verdict")
        self.run_cli("approve")
        out = self.append(draft("punk-06-york", "ops_log", ready_to_close=False))
        self.assertEqual(check(out, "ops_not_ready"), "ops_log")

    def test_rejected_on_a_terminal_mission(self):
        self.init("light")
        self.run_cli("abort", "--reason", "x")
        self.assertEqual(self.assert_flag_rejected("--refs", "r-001", "--text", "x"),
                         ["mission is aborted; flags can no longer be recorded"])

    def test_load_and_state_errors_win_over_an_unreadable_text_file(self):
        paths = unreadable_paths(self._tmp.name)
        with self.subTest("no mission"):
            self.dir = Path(self._tmp.name) / "nowhere"
            _, expected = self.run_cli("status")  # the same loader, so the same message
            self.assertTrue(expected["errors"][0].startswith(f"cannot load mission from {self.dir}: "), expected)
            for name, path in paths.items():
                with self.subTest(path=name):
                    code, out = self.flag("--refs", "r-001", "--text-file", path)
                    self.assertEqual(code, 1, out)
                    self.assertEqual(out, expected)
                    self.assertFalse(self.dir.exists())
        self.dir = Path(self._tmp.name) / "terminated"
        self.init("light")
        self.run_cli("abort", "--reason", "x")
        for name, path in paths.items():
            with self.subTest("terminated", path=name):
                self.assert_cli_rejects(("flag", "--refs", "r-001", "--text-file", path),
                                        "mission is aborted; flags can no longer be recorded")

    def test_unreadable_text_file_without_and_with_a_pause(self):
        # A pause does not stop a flag, so there the read error is the one that shows.
        paths = unreadable_paths(self._tmp.name)
        for case in ("no pause", "refusal pause"):
            self.dir = Path(self._tmp.name) / case
            self.init("light")
            if case == "refusal pause":
                self.refuse()
            for name, path in paths.items():
                with self.subTest(case, path=name):
                    self.assert_cli_rejects(("flag", "--refs", "r-001", "--text-file", path),
                                            unreadable_error("flag", path))

    def test_text_and_text_file_sources(self):
        self.init("light")
        path = Path(self._tmp.name) / "f.txt"
        flag = ("flag", "--refs", "r-001")
        empty = "flag text must not be empty"
        path.write_bytes(b"\n")
        self.assert_cli_rejects((*flag, "--text-file", str(path)), empty)
        self.assert_cli_rejects(("flag", "--refs", "r-099", "--text", ""), empty)  # text before refs
        self.assert_cli_rejects((*flag, "--text-file", ""), unreadable_error("flag", ""))
        path.write_bytes(b"From the file.")
        for text in ("From the command line.", ""):
            self.assert_cli_rejects((*flag, "--text", text, "--text-file", str(path)),
                                    "invalid arguments (see --help)")
        code, out = self.flag("--refs", "r-001", "--text", "Kept.\n")
        self.assertEqual(code, 0, out)
        self.assertEqual(list(out), ["ok", "record_id", "next"])
        self.assertEqual(self.doc()["records"][-1]["content"], "Kept.\n")


class FlagReportTests(OpsBase):
    SECTION = "## Flags without a verdict decision"

    def test_only_flags_after_the_last_verdict_are_listed(self):
        self.init("light", *YORK_ROSTER)
        self.append(draft("punk-03-edison", "proposal"),
                    draft("punk-03-edison", "flag", "Old and resolved.", refs=["r-001"]))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED", flag_resolutions=resolutions("r-003")),
                    draft("punk-01-shaka", "flag", "Same append as the verdict.", refs=["r-002"]))
        self.append(draft("punk-06-york", "flag", "Found by York.", refs=["r-002", "r-004"]),
                    draft("punk-06-york", "ops_log", "Checked."))
        out, text = self.report_text()
        self.assertEqual(out["record_ids"], ["r-002", "r-004", "r-007", "r-005", "r-006"])
        self.assertIn(self.SECTION + "\n\n### r-005 — punk-01-shaka (flag)\n\n- Refs: r-002\n\n"
                      "Same append as the verdict.\n", text)
        self.assertIn("### r-006 — punk-06-york (flag)\n\n- Refs: r-002, r-004\n\nFound by York.\n", text)
        self.assertNotIn("Old and resolved.", text)

    def test_no_section_when_every_flag_is_resolved(self):
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"), draft("punk-03-edison", "flag", refs=["r-001"]))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED", flag_resolutions=resolutions("r-003")))
        self.assertNotIn(self.SECTION, self.report_text()[1])

    def test_without_a_verdict_every_flag_is_listed(self):
        self.init("light")
        self.append(draft("punk-03-edison", "flag", "Early doubt.", refs=["r-001"]),
                    draft("punk-03-edison", "proposal"))
        self.run_cli("abort", "--reason", "x")
        out, text = self.report_text()
        self.assertEqual(out["record_ids"], ["r-002"])
        self.assertIn("Early doubt.", text)

    def to_operations_with_artifact(self):
        self.init("full")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.run_cli("approve")
        self.append(draft("punk-05-atlas", "artifact", content="Half the deliverable."))  # r-007

    def assert_artifact_reported(self):
        """At the pause and again after stella ends the mission as incomplete."""
        for status in ("active", "incomplete"):
            out, text = self.report_text()
            self.assertEqual((out["status"], out["record_ids"]), (status, ["r-007", "r-005", "r-008"]))
            self.assertIn("Half the deliverable.", text)
            if status == "active":
                self.incomplete()

    def test_artifacts_in_a_refusal_pause_and_incomplete_report(self):
        self.to_operations_with_artifact()
        self.refuse("punk-06-york")
        self.assert_artifact_reported()

    def test_artifacts_in_an_ops_not_ready_pause_and_incomplete_report(self):
        self.to_operations_with_artifact()
        self.not_ready()
        self.assert_artifact_reported()


class ReasonFileTests(OpsBase):
    TEXT = "  It's \"done\" $HOME `x`.\n\nSecond paragraph.  \n"
    COMMANDS = {"abort": ("abort",), "incomplete": ("decide", "--decision", "incomplete")}

    def reason_file(self, data):
        path = Path(self._tmp.name) / "reason.txt"
        path.write_bytes(data)
        return str(path)

    def pause(self, name="mission"):
        self.dir = Path(self._tmp.name) / name
        self.init("light")
        self.refuse()

    def test_reason_file_drops_only_the_final_line_break(self):
        events_by_command = {"abort": "mission_aborted", "incomplete": "mission_incomplete"}
        for name, command in self.COMMANDS.items():
            for number, ending in enumerate(("\n", "\r\n")):
                with self.subTest(command=name, ending=ending):
                    self.pause(f"{name}-{number}")
                    path = self.reason_file((self.TEXT + ending).encode("utf-8"))
                    code, out = self.run_cli(*command, "--reason-file", path)
                    self.assertEqual(code, 0, out)
                    _, events = self.assert_valid()
                    self.assertEqual((events[-1]["type"], events[-1]["payload"]["reason"]),
                                     (events_by_command[name], self.TEXT))

    def test_exactly_one_of_reason_and_reason_file(self):
        self.pause()
        path = self.reason_file(b"r\n")
        usage = "invalid arguments (see --help)"
        self.assert_cli_rejects(self.COMMANDS["abort"], usage)
        self.assert_cli_rejects(self.COMMANDS["incomplete"], "incomplete requires a non-empty reason")
        for command in self.COMMANDS.values():
            self.assert_cli_rejects((*command, "--reason", "r", "--reason-file", path), usage)

    def test_unreadable_or_blank_reason_file_is_rejected(self):
        self.pause()
        absent = str(Path(self._tmp.name) / "absent.txt")
        for name, command in self.COMMANDS.items():
            for data in (None, b"\xff\xfe\xff"):
                with self.subTest(command=name, data=data):
                    path = absent if data is None else self.reason_file(data)
                    before = self.snapshot()
                    code, out = self.run_cli(*command, "--reason-file", path)
                    self.assertNotEqual(code, 0, out)
                    self.assertTrue(out["errors"][0].startswith(f"cannot read reason from {path}: "), out)
                    self.assertEqual(self.snapshot(), before)
            with self.subTest(command=name, data="blank"):
                self.assert_cli_rejects((*command, "--reason-file", self.reason_file(b" \n\t \n")),
                                        f"{name} requires a non-empty reason read from file")

    def test_reason_file_needs_the_incomplete_decision(self):
        self.pause()
        path = self.reason_file(b"r")
        self.assert_cli_rejects(("decide", "--decision", "reactivate", "--note", "n", "--reason-file", path),
                                "reason read from file is only valid with decision incomplete")
        self.dir = Path(self._tmp.name) / "ops"
        self.to_operations()
        self.not_ready()
        self.assert_cli_rejects(("decide", "--decision", "close", "--reason-file", path),
                                "reason read from file is only valid with decision incomplete")


class ReportReasonTests(RefusalBase):
    def report_reason(self):
        code, out = self.run_cli("report")
        self.assertEqual(code, 0, out)
        return out["status"], out["reason"]

    def test_completed_has_no_reason(self):
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.assertEqual(self.report_reason(), ("completed", None))

    def test_pause_has_no_reason_and_incomplete_has_it(self):
        self.init("light")
        self.refuse()
        self.assertEqual(self.report_reason(), ("active", None))
        self.incomplete("Not all of it.\nSecond line.")
        self.assertEqual(self.report_reason(), ("incomplete", "Not all of it.\nSecond line."))

    def test_failed_has_the_reason(self):
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-01-shaka", "verdict", verdict="REJECTED"))
        self.assertEqual(self.report_reason(), ("failed", "Verdict REJECTED (r-003)"))

    def test_aborted_has_the_reason(self):
        self.init("light")
        self.run_cli("abort", "--reason", "Changed my mind")
        self.assertEqual(self.report_reason(), ("aborted", "Changed my mind"))


class FullMissionWithRoundsAndFlagsTests(RefusalBase):
    def test_two_rounds_a_dismissed_flag_and_a_reactivation(self):
        self.init("full", "--research-rounds", "2")
        self.append(draft("punk-04-pythagoras", "finding", gaps=[{"question": "Q?", "why_needed": "W."}]))
        self.append(draft("punk-04-pythagoras", "finding", refs=["r-002"]))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "flag", "Unsupported.", refs=["r-003"]),  # r-005
                    draft("punk-02-lilith", "critique", blocking=False))
        self.refuse("punk-01-shaka")
        self.reactivate()
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED", refs=["r-005"],
                          flag_resolutions=resolutions("r-005")))
        self.assertEqual(self.run_cli("approve")[0], 0)
        self.append(draft("punk-05-atlas", "artifact"))
        self.assertEqual(self.append(draft("punk-06-york", "ops_log"))["next"]["action"], "completed")
        doc, _ = self.assert_valid()  # document and events against the two schemas of the script
        self.assertEqual((doc["state"]["research_round"], doc["state"]["iteration"]), (2, 0))
        self.assertEqual(self.sequence(), [
            ("mission_started", "stella", "full"),
            ("record_written", "stella", "goal"),
            ("phase_changed", "system", "RESEARCH"),
            ("satellite_activated", "punk-04-pythagoras", "RESEARCH"),
            ("record_written", "punk-04-pythagoras", "finding"),
            ("satellite_idle", "punk-04-pythagoras", "RESEARCH"),
            ("phase_changed", "system", "RESEARCH"),
            ("satellite_activated", "punk-04-pythagoras", "RESEARCH"),
            ("record_written", "punk-04-pythagoras", "finding"),
            ("satellite_idle", "punk-04-pythagoras", "RESEARCH"),
            ("phase_changed", "system", "IDEATION"),
            ("satellite_activated", "punk-03-edison", "IDEATION"),
            ("record_written", "punk-03-edison", "proposal"),
            ("satellite_idle", "punk-03-edison", "IDEATION"),
            ("phase_changed", "system", "CRITIQUE"),
            ("satellite_activated", "punk-02-lilith", "CRITIQUE"),
            ("record_written", "punk-02-lilith", "flag"),
            ("record_written", "punk-02-lilith", "critique"),
            ("satellite_idle", "punk-02-lilith", "CRITIQUE"),
            ("phase_changed", "system", "VERDICT"),
            ("satellite_activated", "punk-01-shaka", "VERDICT"),
            ("record_written", "punk-01-shaka", "refusal"),
            ("satellite_idle", "punk-01-shaka", "VERDICT"),
            ("hitl_requested", "system", "refusal"),
            ("hitl_resolved", "stella", "reactivate"),
            ("record_written", "stella", "note"),
            ("satellite_activated", "punk-01-shaka", "VERDICT"),
            ("record_written", "punk-01-shaka", "verdict"),
            ("satellite_idle", "punk-01-shaka", "VERDICT"),
            ("phase_changed", "system", "HITL_APPROVAL"),
            ("hitl_requested", "system", "approval"),
            ("hitl_resolved", "stella", "approved"),
            ("record_written", "stella", "approval"),
            ("phase_changed", "system", "EXECUTION"),
            ("satellite_activated", "punk-05-atlas", "EXECUTION"),
            ("record_written", "punk-05-atlas", "artifact"),
            ("satellite_idle", "punk-05-atlas", "EXECUTION"),
            ("phase_changed", "system", "OPERATIONS"),
            ("satellite_activated", "punk-06-york", "OPERATIONS"),
            ("record_written", "punk-06-york", "ops_log"),
            ("satellite_idle", "punk-06-york", "OPERATIONS"),
            ("phase_changed", "system", "COMPLETED"),
            ("mission_completed", "system", None),
        ])
        rounds = [e["payload"]["research_round"] for e in self.events()
                  if e["type"] == "phase_changed" and e["payload"]["to"] == "RESEARCH"]
        self.assertEqual(rounds, [1, 2])


class EngineErrorTests(Base):
    def engine_error(self, errors):
        sys.path.insert(0, str(VEGAPUNK_DIR))
        try:
            import punk_records
        finally:
            sys.path.remove(str(VEGAPUNK_DIR))
        return punk_records.EngineError(errors)

    def test_string_is_one_error(self):
        exc = self.engine_error("abc")
        self.assertEqual(str(exc), "abc")
        self.assertEqual(exc.errors, ["abc"])

    def test_list_is_joined(self):
        exc = self.engine_error(["a", "b"])
        self.assertEqual(str(exc), "a; b")
        self.assertEqual(exc.errors, ["a", "b"])

    def test_cli_output_of_a_string_error_is_readable(self):
        self.init("light")
        code, out = self.run_cli("approve")
        self.assertNotEqual(code, 0, out)
        self.assertEqual(out["errors"], ["approve is only valid in HITL_APPROVAL (current phase: IDEATION)"])

    def test_fail_on_a_finished_mission_error_message(self):
        self.init("light")
        self.run_cli("fail", "--reason", "x")
        before = self.snapshot()
        code, out = self.run_cli("fail", "--reason", "again")
        self.assertEqual(code, 1, out)
        self.assertEqual(out, {"ok": False, "errors": ["mission is already failed"]})
        self.assertEqual(self.snapshot(), before)


class AtomicWriteTests(Base):
    """atomic_write_all when the third of three replacements fails."""

    def setUp(self):
        super().setUp()
        self.folder = Path(self._tmp.name)
        self.first, self.new, self.third = (self.folder / n for n in ("first", "new", "third"))
        self.first.write_bytes(b"first before")
        self.third.write_bytes(b"third before")

    def write_failing_on_third_replace(self, *patches):
        """Run the write under the extra patches; assert that the replace error itself propagates."""
        boom = OSError("boom")
        real_replace = os.replace
        calls = []

        def replace(src, dst):
            calls.append(dst)
            if len(calls) == 3:
                raise boom
            real_replace(src, dst)

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(os, "replace", replace))
            for patch in patches:
                stack.enter_context(patch)
            with self.assertRaises(OSError) as caught:
                punk_records.atomic_write_all(
                    {self.first: b"first after", self.new: b"new after", self.third: b"third after"}
                )
        self.assertIs(caught.exception, boom)
        self.assertEqual(calls, [self.first, self.new, self.third])

    def files(self):
        return {p.name: p.read_bytes() for p in self.folder.iterdir()}

    def test_failed_replace_rolls_back_every_file(self):
        self.write_failing_on_third_replace()
        self.assertEqual(self.files(), {"first": b"first before", "third": b"third before"})

    def test_failed_restore_keeps_the_original_error_and_continues_the_rollback(self):
        self.write_failing_on_third_replace(
            mock.patch.object(Path, "write_bytes", side_effect=OSError("secondary"))
        )
        # The file that could not be restored keeps the new bytes; the new file is still removed.
        self.assertEqual(self.files(), {"first": b"first after", "third": b"third before"})

    def test_failed_temp_removal_keeps_the_original_error(self):
        real_unlink = Path.unlink

        def unlink(path, *args, **kwargs):
            if path.suffix == ".tmp":
                raise PermissionError("secondary")
            real_unlink(path, *args, **kwargs)

        self.write_failing_on_third_replace(mock.patch.object(Path, "unlink", unlink))
        files = self.files()
        leftovers = [name for name in files if name.endswith(".tmp")]
        self.assertEqual(len(leftovers), 1)  # the temp file that was never moved into place
        self.assertTrue(leftovers[0].startswith("third."))
        self.assertEqual(files.pop(leftovers[0]), b"third after")
        self.assertEqual(files, {"first": b"first before", "third": b"third before"})


class CommitFailureTests(Base):
    def test_failed_write_is_reported_and_changes_nothing(self):
        self.init("light")
        before = self.snapshot()
        # A StringIO has no reconfigure(), which main() has to tolerate.
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(os, "replace", side_effect=OSError("boom")):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = punk_records.main(["note", "--text", "A note.", "--mission-dir", str(self.dir)])
        self.assertEqual(code, 1)
        self.assertEqual(
            json.loads(stdout.getvalue()),
            {"ok": False, "errors": ["write failed, nothing was changed: boom"]},
        )
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(self.snapshot(), before)

    def test_context_write_failure_after_commit_is_an_unexpected_error(self):
        """Characterization, not endorsement: the mission advances before the next context is written. Known issue to fix separately, not during the refactoring."""
        self.init("light")
        contexts = self.dir / "contexts"
        shutil.rmtree(contexts)
        contexts.write_bytes(b"not a folder")
        code, out = self.run_cli(
            "append", "--draft-file", "-", stdin=json.dumps([draft("punk-03-edison", "proposal")])
        )
        self.assertEqual(code, 1, out)
        self.assertFalse(out["ok"])
        self.assertEqual(len(out["errors"]), 1)
        # The rest of the message comes from the operating system, in its language.
        self.assertTrue(out["errors"][0].startswith("unexpected error: FileExistsError:"), out)
        doc, _ = self.assert_valid()
        self.assertEqual(doc["state"]["phase"], "VERDICT")
        self.assertEqual([(r["id"], r["type"]) for r in doc["records"]], [("r-001", "goal"), ("r-002", "proposal")])
        self.assertEqual(contexts.read_bytes(), b"not a folder")


class DraftErrorMessageTests(Base):
    """The literal error list of one invalid draft; append_error also checks that nothing is written."""

    def assert_errors(self, draft_, expected):
        with self.subTest(expected=expected):
            self.assertEqual(self.append_error(json.dumps([draft_])), [expected])

    def test_invalid_draft_fields(self):
        self.init("light")  # active: IDEATION / edison
        edison = "punk-03-edison"
        without_refs = draft(edison, "proposal")
        del without_refs["refs"]
        self.assert_errors(draft(edison, "proposal", extra="x"), "draft[0]: unknown field 'extra'")
        self.assert_errors(without_refs, "draft[0]: missing required field 'refs'")
        self.assert_errors(draft(edison, "proposal", content=5), "draft[0]: content must be a string")
        for refs in ("r-001", [1]):
            self.assert_errors(draft(edison, "proposal", refs=refs), "draft[0]: refs must be an array of record ids")
        self.assert_errors(draft(edison, "proposal", verdict="APPROVED"),
                           "draft[0]: 'verdict' is only allowed on a verdict record")
        self.append(draft(edison, "proposal"))  # now VERDICT / shaka
        self.assert_errors(draft("punk-01-shaka", "verdict", verdict="MAYBE"),
                           "draft[0]: a verdict requires 'verdict' APPROVED, NEEDS_REVISION or REJECTED")

    def test_needs_revision_without_edison_in_the_roster(self):
        out = self.init("light", "--roster", "punk-01-shaka")
        self.assertEqual(out["next"]["phase"], "VERDICT")
        self.assert_errors(draft("punk-01-shaka", "verdict", verdict="NEEDS_REVISION"),
                           "draft[0]: NEEDS_REVISION is invalid because punk-03-edison is not in the roster")


class IsolatedCopyTests(Base):
    """The script loads roles.json and the schemas from its own folder, wherever that folder is."""

    def setUp(self):
        super().setUp()
        self.copy = Path(self._tmp.name).resolve() / ".claude" / "vegapunk"
        shutil.copytree(VEGAPUNK_DIR, self.copy, ignore=shutil.ignore_patterns("__pycache__"))
        patch = mock.patch.dict(globals(), SCRIPT=self.copy / "punk_records.py")  # run_cli runs the copy
        patch.start()
        self.addCleanup(patch.stop)

    def assert_init_cannot_load(self):
        code, out = self.run_cli("init", "--goal", "G", "--mode", "light", "--mission-dir", str(self.dir))
        self.assertEqual(code, 1, out)
        self.assertEqual(len(out["errors"]), 1, out)
        # The rest of the message comes from the operating system or the JSON parser.
        prefix = f"cannot load schemas/roles.json from {self.copy} (run generate_agents.py): "
        self.assertTrue(out["errors"][0].startswith(prefix), out)
        self.assertFalse(self.dir.exists())

    def test_untouched_copy_runs_a_mission(self):
        self.init("light")
        self.append(draft("punk-03-edison", "proposal"))
        code, out = self.run_cli("status")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["phase"], "VERDICT")
        self.assert_valid()

    def test_roles_file_decides_what_a_satellite_may_write(self):
        path = self.copy / "roles.json"
        roles = json.loads(path.read_text(encoding="utf-8"))
        roles["punk-03-edison"]["writes"].remove("note")
        path.write_text(json.dumps(roles), encoding="utf-8")
        self.init("light")
        errors = self.append_error(json.dumps([draft("punk-03-edison", "note"),
                                               draft("punk-03-edison", "proposal")]))
        self.assertEqual(errors, ["draft[0]: punk-03-edison may not write 'note'"])

    def test_missing_roles_file(self):
        (self.copy / "roles.json").unlink()
        self.assert_init_cannot_load()

    def test_corrupt_schema_file(self):
        (self.copy / "event.schema.json").write_bytes(b"{ not json")
        self.assert_init_cannot_load()

    @unittest.skipIf(sys.version_info < (3, 11), "-P and PYTHONSAFEPATH need Python 3.11+")
    def test_starts_when_the_script_folder_is_not_on_sys_path(self):
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONSAFEPATH")}
        cases = (("-P", ["-P"], {}), ("PYTHONSAFEPATH", [], {"PYTHONSAFEPATH": "1"}))
        for name, options, extra in cases:
            with self.subTest(name):
                cmd = [sys.executable, *options, str(self.copy / "punk_records.py"),
                       "status", "--mission-dir", str(self.dir)]
                proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                      env={**env, **extra})
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertEqual(proc.stderr, "")
                out = json.loads(proc.stdout)
                self.assertEqual(len(out["errors"]), 1, out)
                self.assertTrue(out["errors"][0].startswith("cannot load mission from "), out)

    @unittest.skipIf(sys.version_info < (3, 11), "-P and PYTHONSAFEPATH need Python 3.11+")
    def test_the_script_folder_beats_a_foreign_punk_core_on_pythonpath(self):
        self.init("light")
        foreign = Path(self._tmp.name).resolve() / "foreign"
        (foreign / "punk_core").mkdir(parents=True)
        (foreign / "punk_core" / "__init__.py").write_text("raise SystemExit('FOREIGN punk_core imported')\n",
                                                           encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        env["PYTHONPATH"] = str(foreign)
        cmd = [sys.executable, "-P", str(self.copy / "punk_records.py"), "status", "--mission-dir", str(self.dir)]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("FOREIGN", proc.stdout + proc.stderr)
        self.assertIs(json.loads(proc.stdout)["ok"], True)


class DraftSourceTests(Base):
    def setUp(self):
        super().setUp()
        self.init("light")

    def append_file_error(self, path):
        before = self.snapshot()
        code, out = self.run_cli("append", "--draft-file", str(path))
        self.assertEqual(code, 1, out)
        self.assertEqual(self.snapshot(), before)
        return out["errors"]

    def test_unreadable_draft_file(self):
        folder = Path(self._tmp.name)
        not_utf8 = folder / "not-utf8.json"
        not_utf8.write_bytes(b"\xff[]")
        for path in (folder / "absent.json", not_utf8):
            with self.subTest(path=path.name):
                errors = self.append_file_error(path)
                self.assertEqual(len(errors), 1, errors)
                self.assertTrue(errors[0].startswith(f"cannot read drafts from {path}: "), errors)

    def test_phase_without_a_satellite_takes_no_drafts(self):
        doc = self.doc()
        doc["state"]["phase"] = "DEFINED"  # edited by hand: an active mission never rests here
        (self.dir / "punk-records.json").write_text(json.dumps(doc), encoding="utf-8")
        errors = self.append_error(json.dumps([draft("punk-03-edison", "proposal")]))
        self.assertEqual(errors, ["phase DEFINED takes no satellite drafts"])


class ContextFileFailureTests(Base):
    """write_context_file, in process, on a mission that already has its first context file."""

    def setUp(self):
        super().setUp()
        self.init("light")
        self.mission = punk_mission.load_mission(self.dir, punk_records.HERE)[0]
        self.folder = self.dir / "contexts"
        self.first = self.folder / "01-punk-03-edison.json"
        self.first_bytes = self.first.read_bytes()

    def write(self):
        return punk_records.write_context_file(self.mission, "punk-03-edison", {"x": 1})

    def test_name_collision_takes_the_next_number(self):
        with mock.patch.object(Path, "glob", return_value=[]):  # the existing file goes unseen
            path, digest = self.write()
        self.assertEqual(path, (self.folder / "02-punk-03-edison.json").resolve())
        self.assertEqual(digest, hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(json.loads(path.read_bytes()), {"x": 1})
        self.assertEqual(self.first.read_bytes(), self.first_bytes)

    def test_open_failure_is_an_engine_error(self):
        before = self.snapshot()
        real_open = open
        contexts = self.folder.resolve()

        def deny_context_writes(file, mode="r", *args, **kwargs):
            # builtins.open is patched, so the failure reaches the writer in whichever module it lives.
            if set(mode) & {"w", "x"} and isinstance(file, (str, os.PathLike)) and contexts in Path(file).resolve().parents:
                raise PermissionError("denied")
            return real_open(file, mode, *args, **kwargs)

        with mock.patch("builtins.open", side_effect=deny_context_writes):
            with self.assertRaises(punk_records.EngineError) as caught:
                self.write()
        path = self.folder / "02-punk-03-edison.json"
        self.assertEqual(caught.exception.errors, [f"cannot write context file {path}: denied"])
        self.assertEqual(self.snapshot(), before)


class RuntimeLimitFallbackTests(Base):
    def test_invalid_engine_values_fall_back_to_the_defaults(self):
        self.init("light")
        path = self.dir / "engine.json"
        original = json.loads(path.read_text(encoding="utf-8"))
        cases = (("draft_words", 0), ("draft_words", "x"), ("draft_words", True),
                 ("search_limit", -1), ("search_limit", "x"))
        for key, value in cases:
            with self.subTest(key=key, value=value):
                path.write_text(json.dumps({**original, key: value}), encoding="utf-8")
                code, out = self.run_cli("context")
                self.assertEqual(code, 0, out)
                limits = out["runtime_limits"]
                self.assertEqual((limits["web_searches"], limits["draft_words"]), (3, 250))
                self.assertEqual(limits["rules"][:2], [
                    "Keep the content of each draft under about 250 words.",
                    "punk-04-pythagoras only: use at most 3 web searches.",
                ])


class EditedMissionTests(Base):
    """Missions whose files were edited by hand."""

    def add_events(self, etype, payload, count=1):
        events = self.events()
        for _ in range(count):
            events.append({**events[-1], "seq": len(events) + 1, "type": etype, "actor": "system",
                           "payload": payload})
        self.write_events(events)

    def write_events(self, events):
        (self.dir / "events.jsonl").write_bytes("".join(json.dumps(e) + "\n" for e in events).encode("utf-8"))

    def assert_note_rejected(self, expected):
        before = self.snapshot()
        code, out = self.run_cli("note", "--text", "A note.")
        self.assertEqual(code, 1, out)
        self.assertEqual(out["errors"], [expected])
        self.assertEqual(self.snapshot(), before)

    def test_gap_in_event_seq_blocks_the_commit(self):
        self.init("light")
        events = self.events()
        events[-1]["seq"] += 5
        self.write_events(events)
        self.assert_note_rejected("events seq is not consecutive from 1")

    def test_two_terminal_events_block_the_commit(self):
        self.init("light")
        self.add_events("mission_aborted", {"reason": "Edited."}, count=2)
        self.assert_note_rejected("more than one terminal event")

    def test_status_of_a_missing_folder(self):
        code, out = self.run_cli("status")
        self.assertEqual(code, 1, out)
        self.assertEqual(len(out["errors"]), 1, out)
        self.assertTrue(out["errors"][0].startswith(f"cannot load mission from {self.dir}: "), out)
        self.assertEqual(list(Path(self._tmp.name).iterdir()), [])

    def test_unknown_pause_kind_only_offers_abort(self):
        self.init("light")
        self.add_events("hitl_requested", {"kind": "mystery", "reason": "Edited."})
        before = self.snapshot()
        code, out = self.run_cli("status")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["next"], {"phase": "IDEATION", "actor": "stella", "action": "await_hitl",
                                       "kind": "mystery", "decisions": ["abort"]})
        self.assertEqual(self.snapshot(), before)


class CliAdapterTests(Base):
    """Mission folder resolution and --help, run from a temporary working directory."""

    def run_in_tmp(self, *args, env=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                              encoding="utf-8", cwd=self._tmp.name, env=env)

    def test_mission_id_alone_resolves_under_the_working_directory(self):
        # The mission is created with an explicit folder, so only status relies on the default path.
        folder = Path(self._tmp.name) / ".vegapunk" / "missions" / "m-1"
        code, out = self.run_cli("init", "--goal", "G", "--mode", "light", "--mission-id", "m-1",
                                 "--mission-dir", str(folder))
        self.assertEqual(code, 0, out)
        proc = self.run_in_tmp("status", "--mission-id", "m-1")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(json.loads(proc.stdout)["mission_id"], "m-1")
        # An unknown id is reported with the path as built: relative, not made absolute.
        proc = self.run_in_tmp("status", "--mission-id", "m-2")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        errors = json.loads(proc.stdout)["errors"]
        self.assertEqual(len(errors), 1, errors)
        expected = f"cannot load mission from {Path('.vegapunk') / 'missions' / 'm-2'}: "
        self.assertTrue(errors[0].startswith(expected), errors)

    def test_neither_mission_dir_nor_mission_id(self):
        proc = self.run_in_tmp("status")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"ok": False, "errors": ["pass --mission-dir or --mission-id"]})
        self.assertEqual(list(Path(self._tmp.name).iterdir()), [])

    def test_help_exits_zero_and_prints_usage(self):
        # PYTHON_COLORS=0 keeps escape codes out of the help text on Pythons that colour it.
        proc = self.run_in_tmp("--help", env={**os.environ, "PYTHON_COLORS": "0"})
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue(proc.stdout.startswith("usage:"), proc.stdout)


class AbortTests(OpsBase):
    """abort: which error wins, how the reason is taken, and what it answers and writes."""

    def prepare(self, case, name=None):
        """Put self.dir on a new folder holding a mission in the given state ("no mission": nothing)."""
        self.dir = Path(self._tmp.name) / (name or case)
        if case == "no mission":
            return
        if case == "ops_not_ready pause":
            self.to_operations()
            self.not_ready()
            return
        self.init("light", *(("--hitl-after-verdict",) if case == "approval pause" else ()))
        if case in ("approval pause", "completed"):
            self.append(draft("punk-03-edison", "proposal"))
            self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        elif case == "refusal pause":
            self.refuse()
        elif case == "aborted":
            self.run_cli("abort", "--reason", "x")

    def reason_file(self, data):
        path = Path(self._tmp.name) / "reason.txt"
        path.write_bytes(data)
        return str(path)

    def load_error(self):
        """The exact message for a folder without a mission; the end of it comes from the operating system."""
        try:
            (self.dir / "punk-records.json").read_bytes()
        except OSError as exc:
            return f"cannot load mission from {self.dir}: {exc}"
        raise AssertionError(f"{self.dir} holds a mission")

    def assert_abort_writes(self, args, reason):
        """A successful abort of an active mission without a pause: response and exactly what is written."""
        doc, events = self.doc(), self.events()
        code, out = self.run_cli("abort", *args)
        self.assertEqual(code, 0, out)
        self.assertEqual(out, {"ok": True, "next": {"phase": "ABORTED", "actor": None, "action": "aborted"}})
        after, appended = self.assert_valid()
        state = {**doc["state"], "phase": "ABORTED", "status": "aborted",
                 "updated_at": after["state"]["updated_at"]}
        self.assertEqual(after, {**doc, "state": state})
        self.assertEqual(appended[:len(events)], events)
        self.assertEqual([(e["type"], e["actor"], e["payload"]) for e in appended[len(events):]], [
            ("phase_changed", "system", {"from": doc["state"]["phase"], "to": "ABORTED"}),
            ("mission_aborted", "system", {"reason": reason}),
        ])

    def test_the_mission_is_checked_before_the_reason_file_is_read(self):
        paths = unreadable_paths(self._tmp.name)
        paths["blank"] = self.reason_file(b" \n")
        cases = (
            ("no mission", None),
            ("completed", "mission is already completed"),
            ("aborted", "mission is already aborted"),
        )
        for case, message in cases:
            self.prepare(case)
            for name, path in paths.items():
                with self.subTest(case, path=name):
                    self.assert_cli_rejects(("abort", "--reason-file", path), message or self.load_error())
        self.assertFalse((Path(self._tmp.name) / "no mission").exists())

    def test_a_pause_does_not_hide_an_unreadable_reason_file(self):
        paths = unreadable_paths(self._tmp.name)
        for case in ("active", "approval pause", "refusal pause", "ops_not_ready pause"):
            self.prepare(case)
            for name, path in paths.items():
                with self.subTest(case, path=name):
                    self.assert_cli_rejects(("abort", "--reason-file", path), unreadable_error("reason", path))
            with self.subTest(case, path="empty value"):
                self.assert_cli_rejects(("abort", "--reason-file", ""), unreadable_error("reason", ""))

    def test_a_finished_mission_gives_its_status(self):
        for status in ("completed", "aborted"):
            with self.subTest(status):
                self.prepare(status)
                self.assert_cli_rejects(("abort", "--reason", "Late."), f"mission is already {status}")

    def test_a_mission_folder_must_be_named(self):
        code, out = self.run_cli("abort", "--reason-file", str(Path(self._tmp.name) / "absent.txt"),
                                 mission=False)
        self.assertEqual((code, out), (1, {"ok": False, "errors": ["pass --mission-dir or --mission-id"]}))

    def test_reason_is_taken_as_given_even_if_blank(self):
        for number, reason in enumerate(("", "   ", "Same words.\n")):
            with self.subTest(reason=reason):
                self.prepare("active", f"given-{number}")
                self.assert_abort_writes(("--reason", reason), reason)

    def test_blank_reason_file_is_rejected(self):
        self.prepare("active")
        for data in (b"", b"\n", b"\r\n", b"   ", b" \n\t \n"):
            with self.subTest(data=data):
                self.assert_cli_rejects(("abort", "--reason-file", self.reason_file(data)),
                                        "abort requires a non-empty reason read from file")

    def test_reason_file_content(self):
        accented = "Cancelación: señal débil.\nSegundo párrafo — fin."
        cases = (
            (b"Why.", "Why."),
            (b"Why.\n", "Why."),
            (b"Why.\r\n", "Why."),
            (b"Why.\n\n", "Why.\n"),
            (accented.encode("utf-8") + b"\n", accented),
            (b"\xef\xbb\xbfWhy.\n", "Why."),  # a leading byte order mark is not text
        )
        for number, (data, reason) in enumerate(cases):
            with self.subTest(data=data):
                self.prepare("active", f"file-{number}")
                self.assert_abort_writes(("--reason-file", self.reason_file(data)), reason)
                written = (self.dir / "events.jsonl").read_bytes()
                self.assertIn(json.dumps(reason, ensure_ascii=False).encode("utf-8"), written)

    def test_both_reason_options_or_neither(self):
        usage = "invalid arguments (see --help)"
        self.prepare("active")
        for path in (self.reason_file(b"From the file."), str(Path(self._tmp.name) / "absent.txt")):
            for reason in ("From the command line.", ""):
                with self.subTest(reason=reason, path=path):
                    self.assert_cli_rejects(("abort", "--reason", reason, "--reason-file", path), usage)
        self.assert_cli_rejects(("abort",), usage)

    def test_a_mission_that_fails_validation_is_not_written(self):
        self.prepare("active")
        doc = self.doc()
        doc["extra"] = 1
        (self.dir / "punk-records.json").write_text(json.dumps(doc), encoding="utf-8")
        self.assert_cli_rejects(
            ("abort", "--reason", "x"),
            "punk-records schema violation at <root>: "
            "Additional properties are not allowed ('extra' was unexpected)",
        )

    def test_response_keys_and_their_order(self):
        path = self.reason_file(b"Why.")
        for case in ("active", "approval pause", "refusal pause", "ops_not_ready pause"):
            for option, value in (("--reason", "Why."), ("--reason-file", path)):
                with self.subTest(case, option=option):
                    self.prepare(case, f"{case}{option}")
                    code, out = self.run_cli("abort", option, value)
                    self.assertEqual(code, 0, out)
                    self.assertEqual(list(out), ["ok", "next"])
                    self.assertEqual(list(out["next"]), ["phase", "actor", "action"])


class DecideTests(OpsBase):
    """decide: which error wins, how note and reason are taken, and what each decision answers and writes."""

    NOT_PAUSED = "decide is only valid while a refusal or ops_not_ready pause is pending"
    NOTE_ONLY = "note is only valid with decision reactivate or rework"
    REASON_ONLY = "reason is only valid with decision incomplete"
    REASON_FILE_ONLY = "reason read from file is only valid with decision incomplete"
    EMPTY_NOTE = "reactivate requires a non-empty note"
    USED = ("punk-03-edison was already reactivated in this entry into IDEATION; "
            "only incomplete or abort are valid")
    CLOSE_AT_REFUSAL = "close is not valid at this pause (kind: refusal); valid: reactivate, incomplete, abort"
    CLOSE_AT_USED = "close is not valid at this pause (kind: refusal); valid: incomplete, abort"
    REACTIVATE_AT_OPS = ("reactivate is not valid at this pause (kind: ops_not_ready); "
                         "valid: close, incomplete, abort")
    DECISIONS = ("reactivate", "incomplete", "close")

    load_error = AbortTests.load_error

    def prepare(self, case, name=None):
        """Put self.dir on a new folder holding a mission in the given state ("no mission": nothing)."""
        self.dir = Path(self._tmp.name) / (name or case)
        if case == "no mission":
            return
        if case == "ops_not_ready pause":
            self.to_operations()
            self.not_ready()
            return
        self.init("light", *(("--hitl-after-verdict",) if case == "approval pause" else ()))
        if case in ("approval pause", "completed"):
            self.append(draft("punk-03-edison", "proposal"))
            self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        elif case in ("refusal pause", "reactivation used"):
            self.refuse()
            if case == "reactivation used":
                self.reactivate()
                self.refuse()
        elif case == "incomplete":
            self.refuse()
            self.incomplete()
        elif case in ("aborted", "failed"):
            self.run_cli("abort" if case == "aborted" else "fail", "--reason", "x")

    def text_file(self, data, name="text.txt"):
        path = Path(self._tmp.name) / name
        path.write_bytes(data)
        return str(path)

    def assert_decide_rejects(self, decision, extra, message):
        self.assert_cli_rejects(("decide", "--decision", decision, *extra), message)

    # -- precedence ------------------------------------------------------
    def test_unreadable_files_against_every_state_and_decision(self):
        paths = unreadable_paths(self._tmp.name)
        missing, folder = paths["missing"], paths["folder"]
        options = {  # name: (which files are given, the arguments)
            "note missing": ("note", ("--note-file", missing)),
            "note folder": ("note", ("--note-file", folder)),
            "reason missing": ("reason", ("--reason-file", missing)),
            "reason folder": ("reason", ("--reason-file", folder)),
            "note missing, reason folder": ("both", ("--note-file", missing, "--reason-file", folder)),
            "reason missing, note folder": ("both", ("--reason-file", missing, "--note-file", folder)),
        }
        read_note, read_reason = object(), object()  # "the file is read": the error names it

        def every(message):
            return {"note": message, "reason": message, "both": message}

        def expected_for(state):
            """{decision: {files given: message}} for a mission in that state."""
            if state == "no mission":
                return {d: every(self.load_error()) for d in self.DECISIONS}
            if state in ("completed", "aborted", "incomplete", "failed"):
                return {d: every(f"mission is already {state}") for d in self.DECISIONS}
            if state in ("active", "approval pause"):
                return {d: every(self.NOT_PAUSED) for d in self.DECISIONS}
            incomplete = {"note": self.NOTE_ONLY, "reason": read_reason, "both": self.NOTE_ONLY}
            if state == "ops_not_ready pause":
                return {
                    "reactivate": every(self.REACTIVATE_AT_OPS),
                    "incomplete": incomplete,
                    "close": {"note": self.NOTE_ONLY, "reason": self.REASON_FILE_ONLY, "both": self.NOTE_ONLY},
                }
            used = state == "reactivation used"
            return {
                "reactivate": {"note": self.USED if used else read_note, "reason": self.REASON_FILE_ONLY,
                               "both": self.REASON_FILE_ONLY},
                "incomplete": incomplete,
                "close": every(self.CLOSE_AT_USED if used else self.CLOSE_AT_REFUSAL),
            }

        for state in ("no mission", "completed", "aborted", "incomplete", "failed", "active", "approval pause",
                      "refusal pause", "reactivation used", "ops_not_ready pause"):
            self.prepare(state)
            expected = expected_for(state)
            for decision in self.DECISIONS:
                for name, (given, extra) in options.items():
                    with self.subTest(state, decision=decision, files=name):
                        message = expected[decision][given]
                        if message is read_note:
                            message = unreadable_error("note", extra[1])
                        elif message is read_reason:
                            message = unreadable_error("reason", extra[1])
                        self.assert_decide_rejects(decision, extra, message)
        self.assertFalse((Path(self._tmp.name) / "no mission").exists())

    def test_which_check_wins_with_text_options(self):
        both = ("--note", "n", "--reason", "r")
        cases = (
            ("completed", "close", both, "mission is already completed"),
            ("active", "close", both, self.NOT_PAUSED),
            ("approval pause", "reactivate", both, self.NOT_PAUSED),
            ("refusal pause", "close", both, self.CLOSE_AT_REFUSAL),
            ("ops_not_ready pause", "reactivate", both, self.REACTIVATE_AT_OPS),
            ("refusal pause", "incomplete", ("--note", "n"), self.NOTE_ONLY),  # before the missing reason
            ("ops_not_ready pause", "close", both, self.NOTE_ONLY),  # the note before the reason
            ("reactivation used", "reactivate", both, self.REASON_ONLY),  # before the used reactivation
            ("reactivation used", "reactivate", (), self.USED),  # before the missing note
            ("reactivation used", "reactivate", ("--note", " "), self.USED),
        )
        for number, (state, decision, extra, message) in enumerate(cases):
            with self.subTest(state, decision=decision, extra=extra):
                self.prepare(state, f"order-{number}")
                self.assert_decide_rejects(decision, extra, message)

    def test_a_mission_folder_must_be_named(self):
        absent = str(Path(self._tmp.name) / "absent.txt")
        for decision, option in (("reactivate", "--note-file"), ("incomplete", "--reason-file")):
            with self.subTest(decision):
                code, out = self.run_cli("decide", "--decision", decision, option, absent, mission=False)
                self.assertEqual((code, out), (1, {"ok": False, "errors": ["pass --mission-dir or --mission-id"]}))

    # -- note and reason -------------------------------------------------
    def test_which_options_each_decision_takes(self):
        path = self.text_file(b"From the file.\n")
        note = (("--note", self.NOTE_ONLY), ("--note-file", self.NOTE_ONLY))
        reason = (("--reason", self.REASON_ONLY), ("--reason-file", self.REASON_FILE_ONLY))
        for state, decision, forbidden in (
            ("refusal pause", "reactivate", reason),
            ("refusal pause", "incomplete", note),
            ("ops_not_ready pause", "incomplete", note),
            ("ops_not_ready pause", "close", note + reason),
        ):
            self.prepare(state, f"{state}-{decision}")
            for option, message in forbidden:
                for value in ((path if option.endswith("-file") else "x"), ""):  # empty is still given
                    with self.subTest(state, decision=decision, option=option, value=value):
                        self.assert_decide_rejects(decision, (option, value), message)

    def test_blank_note_or_reason_is_rejected(self):
        self.prepare("refusal pause")
        for decision, option, message, file_message in (
            ("reactivate", "--note", self.EMPTY_NOTE, self.EMPTY_NOTE),
            ("incomplete", "--reason", "incomplete requires a non-empty reason",
             "incomplete requires a non-empty reason read from file"),
        ):
            with self.subTest(decision, given="neither option"):
                self.assert_decide_rejects(decision, (), message)
            for value in ("", "   ", "\n", " \n\t "):
                with self.subTest(decision, text=value):
                    self.assert_decide_rejects(decision, (option, value), message)
            for data in (b"", b"\n", b"\r\n", b"   ", b" \n\t \n"):
                with self.subTest(decision, data=data):
                    self.assert_decide_rejects(decision, (f"{option}-file", self.text_file(data)), file_message)

    def test_a_taken_file_that_is_not_utf8_or_has_an_empty_name(self):
        self.prepare("refusal pause")
        bad = self.text_file(b"\xff\xfe\xff", "bad.txt")
        with self.assertRaises(UnicodeDecodeError) as caught:
            Path(bad).read_bytes().decode("utf-8")
        for decision, kind in (("reactivate", "note"), ("incomplete", "reason")):
            with self.subTest(decision, value="not UTF-8"):
                self.assert_decide_rejects(decision, (f"--{kind}-file", bad),
                                           f"cannot read {kind} from {bad}: {caught.exception}")
            with self.subTest(decision, value="empty name"):
                self.assert_decide_rejects(decision, (f"--{kind}-file", ""), unreadable_error(kind, ""))

    def recorded_text(self, decision):
        """What a successful reactivate or incomplete stored as the note or the reason."""
        if decision == "reactivate":
            return self.doc()["records"][-1]["content"]
        return self.events()[-1]["payload"]["reason"]

    def test_how_note_and_reason_are_taken(self):
        accented = "Reactivación: señal débil.\nSegundo párrafo — fin."
        files = (
            (b"Why.", "Why."),
            (b"Why.\n", "Why."),
            (b"Why.\r\n", "Why."),
            (b"Why.\n\n", "Why.\n"),
            (b"  Why.  \n", "  Why.  "),
            (accented.encode("utf-8"), accented),
            (accented.encode("utf-8") + b"\n", accented),
            (b"\xef\xbb\xbfWhy.\n", "Why."),  # a leading byte order mark is not text
        )
        texts = ("  Why.  ", "Why.\n", accented)  # recorded as given
        for decision, option in (("reactivate", "--note"), ("incomplete", "--reason")):
            cases = [(f"{option}-file", data, stored) for data, stored in files]
            cases += [(option, text, text) for text in texts]
            for number, (name, value, stored) in enumerate(cases):
                with self.subTest(decision, option=name, value=value):
                    self.prepare("refusal pause", f"{decision}-{number}")
                    given = value if name == option else self.text_file(value)
                    code, out = self.run_cli("decide", "--decision", decision, name, given)
                    self.assertEqual(code, 0, out)
                    self.assert_valid()
                    self.assertEqual(self.recorded_text(decision), stored)

    def test_combinations_that_argparse_rejects(self):
        usage = "invalid arguments (see --help)"
        absent = str(Path(self._tmp.name) / "absent.txt")
        self.prepare("refusal pause")
        for args in (
            ("--decision", "reactivate", "--note", "n", "--note-file", absent),
            ("--decision", "reactivate", "--note", "", "--note-file", absent),
            ("--decision", "incomplete", "--reason", "r", "--reason-file", absent),
            ("--decision", "close", "--note", "n", "--note-file", absent),
            ("--decision", "abort"),
            ("--decision", "approved"),
            ("--note", "n"),
            ("--decision", "reactivate", "--note"),
        ):
            with self.subTest(args=args):
                self.assert_cli_rejects(("decide", *args), usage)

    # -- response and effects --------------------------------------------
    def test_response_and_effects_of_every_valid_decision(self):
        def reactivated(note_id, pause_id):
            return {
                "events": [
                    ("hitl_resolved", "stella", {"decision": "reactivate"}),
                    ("record_written", "stella", {"record_id": note_id, "record_type": "note"}),
                    ("satellite_activated", "punk-03-edison", {"phase": "IDEATION"}),
                ],
                "records": [{"id": note_id, "author": "stella", "type": "note", "phase": "IDEATION",
                             "iteration": 0, "content": "Go on.", "refs": [pause_id]}],
                "state": {},  # a reactivation does not move the mission
                "next": {"phase": "IDEATION", "actor": "punk-03-edison", "action": "invoke_satellite"},
            }

        def incomplete(frm):
            return {
                "events": [
                    ("hitl_resolved", "stella", {"decision": "incomplete"}),
                    ("phase_changed", "system", {"from": frm, "to": "INCOMPLETE"}),
                    ("mission_incomplete", "system", {"reason": "Enough."}),
                ],
                "records": [],
                "state": {"phase": "INCOMPLETE", "status": "incomplete"},
                "next": {"phase": "INCOMPLETE", "actor": None, "action": "incomplete"},
            }

        close = {
            "events": [
                ("hitl_resolved", "stella", {"decision": "close"}),
                ("phase_changed", "system", {"from": "OPERATIONS", "to": "COMPLETED"}),
                ("mission_completed", "system", {}),
            ],
            "records": [],
            "state": {"phase": "COMPLETED", "status": "completed"},
            "next": {"phase": "COMPLETED", "actor": None, "action": "completed"},
        }
        cases = (
            ("refusal pause", "reactivate", ("--note", "Go on."), reactivated("r-003", "r-002")),
            ("refusal pause", "incomplete", ("--reason", "Enough."), incomplete("IDEATION")),
            ("reactivation used", "incomplete", ("--reason", "Enough."), incomplete("IDEATION")),
            ("ops_not_ready pause", "incomplete", ("--reason", "Enough."), incomplete("OPERATIONS")),
            ("ops_not_ready pause", "close", (), close),
        )
        for number, (state, decision, extra, expected) in enumerate(cases):
            with self.subTest(state, decision=decision):
                self.prepare(state, f"effects-{number}")
                doc, seen, files = self.doc(), self.events(), self.snapshot()
                code, out = self.run_cli("decide", "--decision", decision, *extra)
                self.assertEqual(code, 0, out)
                after, appended = self.assert_valid()
                self.assertEqual(appended[:len(seen)], seen)
                self.assertEqual([(e["type"], e["actor"], e["payload"]) for e in appended[len(seen):]],
                                 expected["events"])
                self.assertEqual(after["records"][:len(doc["records"])], doc["records"])
                self.assertEqual([{k: v for k, v in r.items() if k != "created_at"}
                                  for r in after["records"][len(doc["records"]):]], expected["records"])
                self.assertEqual(after["mission"], doc["mission"])
                state_after = doc["state"]
                if expected["state"]:
                    state_after = {**state_after, **expected["state"], "updated_at": after["state"]["updated_at"]}
                self.assertEqual(after["state"], state_after)

                self.assertEqual(list(out), ["ok", "next"])
                self.assertEqual((out["ok"], without_context(out["next"])), (True, expected["next"]))
                keys, new_files = ["phase", "actor", "action"], set()
                if decision == "reactivate":
                    keys += ["context_file", "context_sha256"]
                    context = Path(out["next"]["context_file"])
                    self.assertEqual(hashlib.sha256(context.read_bytes()).hexdigest(), out["next"]["context_sha256"])
                    new_files = {context.relative_to(self.dir).as_posix()}
                self.assertEqual(list(out["next"]), keys)
                self.assertEqual(set(self.snapshot()) - set(files), new_files)


class DecideApiTests(OpsBase):
    """punk_core.actions.decide called directly, without argparse, does what the CLI does."""

    prepare = DecideTests.prepare
    text_file = DecideTests.text_file
    two_copies = ActionsApiTests.two_copies
    comparable_files = ActionsApiTests.comparable_files
    comparable_response = ActionsApiTests.comparable_response
    assert_same_effect = ActionsApiTests.assert_same_effect

    def call(self, folder, **kwargs):
        return punk_actions.decide(folder, runtime_dir=VEGAPUNK_DIR, **kwargs)

    def test_direct_decide_equals_the_cli(self):
        note = self.text_file(b"From the file.\n", "note.txt")
        reason = self.text_file(b"From the file.\n", "reason.txt")
        by_text = {
            "reactivate": (("--note", "Go on."), {"note": "Go on."}),
            "incomplete": (("--reason", "Enough."), {"reason": "Enough."}),
            "close": ((), {}),
        }
        by_file = {
            "reactivate": (("--note-file", note), {"note": lambda: "From the file."}),
            "incomplete": (("--reason-file", reason), {"reason": lambda: "From the file.", "reason_from_file": True}),
        }
        valid = (("refusal pause", "reactivate"), ("refusal pause", "incomplete"),
                 ("reactivation used", "incomplete"), ("ops_not_ready pause", "incomplete"),
                 ("ops_not_ready pause", "close"))
        for number, (state, decision) in enumerate(valid):
            self.prepare(state, f"valid-{number}")
            mission = self.dir
            for options in (by_text, by_file):
                if decision not in options:
                    continue
                args, kwargs = options[decision]
                with self.subTest(state, decision=decision, args=args):
                    self.dir = mission
                    try:
                        self.assert_same_effect(("decide", "--decision", decision, *args),
                                                lambda folder: self.call(folder, decision=decision, **kwargs))
                    finally:
                        for side in ("cli", "api"):
                            shutil.rmtree(Path(self._tmp.name) / f"decide-{side}", ignore_errors=True)

    def test_direct_decide_rejects_like_the_cli(self):
        blank = self.text_file(b" \n", "blank.txt")
        reason_file = {"reason": "r", "reason_from_file": True}
        common = ((("--note", "n"), {"note": "n"}), (("--reason", "r"), {"reason": "r"}),
                  (("--reason-file", blank), reason_file), ((), {}))

        def rejected(decision, args, kwargs):
            before = self.snapshot() if self.dir.exists() else None
            code, out = self.run_cli("decide", "--decision", decision, *args)
            self.assertEqual(code, 1, out)
            with self.assertRaises(punk_actions.EngineError) as caught:
                self.call(self.dir, decision=decision, **kwargs)
            self.assertEqual(caught.exception.errors, out["errors"])
            self.assertEqual(self.snapshot() if self.dir.exists() else None, before)

        for state in ("no mission", "completed", "aborted", "active", "approval pause"):
            self.prepare(state)
            for decision in DecideTests.DECISIONS:
                for args, kwargs in common:
                    with self.subTest(state, decision=decision, args=args):
                        rejected(decision, args, kwargs)
        blank_note = (("--note", " "), {"note": " "})
        blank_note_file = (("--note-file", blank), {"note": lambda: " "})
        blank_reason = (("--reason", " "), {"reason": " "})
        blank_reason_file = (("--reason-file", blank), {"reason": lambda: " ", "reason_from_file": True})
        nothing, note, reason = ((), {}), common[0], common[1]
        forbidden_file = (("--reason-file", blank), reason_file)
        for state, decision, cases in (
            ("refusal pause", "reactivate", (nothing, blank_note, blank_note_file, reason, forbidden_file)),
            ("refusal pause", "incomplete", (nothing, blank_reason, blank_reason_file, note)),
            ("refusal pause", "close", (nothing, note, reason)),
            ("reactivation used", "reactivate", (nothing, note, reason)),
            ("reactivation used", "close", (nothing,)),
            ("ops_not_ready pause", "reactivate", (nothing, note, reason)),
            ("ops_not_ready pause", "incomplete", (nothing, blank_reason, blank_reason_file, note)),
            ("ops_not_ready pause", "close", (note, reason, forbidden_file)),
        ):
            self.prepare(state, f"{state}-{decision}")
            for args, kwargs in cases:
                with self.subTest(state, decision=decision, args=args):
                    rejected(decision, args, kwargs)

    def test_a_decide_callable_runs_only_when_its_decision_can_use_it(self):
        calls = []

        def forbidden():
            calls.append("forbidden")
            raise AssertionError("the file must not be read")

        both = {"note": forbidden, "reason": forbidden, "reason_from_file": True}
        note_only, reason_only = {"note": forbidden}, {"reason": forbidden, "reason_from_file": True}
        every = [(d, kwargs) for d in DecideTests.DECISIONS for kwargs in (note_only, reason_only, both)]
        cases = {
            "no mission": every,
            "completed": every,
            "aborted": every,
            "active": every,
            "approval pause": every,
            "refusal pause": [("close", note_only), ("close", reason_only), ("reactivate", reason_only),
                              ("reactivate", both), ("incomplete", note_only), ("incomplete", both)],
            "reactivation used": [("reactivate", note_only), ("reactivate", both), ("close", both),
                                  ("incomplete", both)],
            "ops_not_ready pause": [("reactivate", note_only), ("reactivate", both), ("incomplete", both),
                                    ("close", note_only), ("close", reason_only)],
        }
        for state, rejected in cases.items():
            self.prepare(state)
            for decision, kwargs in rejected:
                with self.subTest(state, decision=decision, given=sorted(kwargs)):
                    with self.assertRaises(punk_actions.EngineError):
                        self.call(self.dir, decision=decision, **kwargs)
                    self.assertEqual(calls, [])
        self.assertFalse((Path(self._tmp.name) / "no mission").exists())

        def source():
            calls.append("read")
            return "From the callable."

        for number, (state, decision, kwargs) in enumerate((
            ("refusal pause", "reactivate", {"note": source}),
            ("refusal pause", "incomplete", {"reason": source, "reason_from_file": True}),
            ("ops_not_ready pause", "incomplete", {"reason": source}),
        )):
            with self.subTest(state, decision=decision):
                self.prepare(state, f"read-{number}")
                calls.clear()
                self.call(self.dir, decision=decision, **kwargs)
                self.assertEqual(calls, ["read"])
                stored = (self.doc()["records"][-1]["content"] if decision == "reactivate"
                          else self.events()[-1]["payload"]["reason"])
                self.assertEqual(stored, "From the callable.")


class AppendTests(OpsBase):
    """append: which error wins, how the draft text is taken, and what each delivery answers and writes."""

    EDISON, LILITH, SHAKA = "punk-03-edison", "punk-02-lilith", "punk-01-shaka"
    PYTHAGORAS, ATLAS, YORK = "punk-04-pythagoras", "punk-05-atlas", "punk-06-york"
    GOOD = '[{"author": "punk-03-edison", "type": "proposal", "content": "C", "refs": []}]'

    load_error = AbortTests.load_error
    text_file = DecideTests.text_file

    def prepare(self, case, name=None):
        if case != "no satellite":
            return DecideTests.prepare(self, case, name)
        DecideTests.prepare(self, "active", name or case)
        doc = self.doc()
        doc["state"]["phase"] = "DEFINED"  # edited by hand: an active mission never rests here
        (self.dir / "punk-records.json").write_text(json.dumps(doc), encoding="utf-8")

    def raw_append(self, data, source="-"):
        """append with the drafts as bytes: on stdin ("-") or in a file. Returns (exit code, output)."""
        if source != "-":
            source = self.text_file(data, "drafts.json")
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "append", "--draft-file", source, "--mission-dir", str(self.dir)],
            input=data if source == "-" else b"", capture_output=True)
        return proc.returncode, json.loads(proc.stdout)

    # -- precedence ------------------------------------------------------
    def test_an_unreadable_draft_file_wins_over_every_mission_state(self):
        paths = unreadable_paths(self._tmp.name)
        not_utf8 = self.text_file(b"\xff[]", "not-utf8.json")
        with self.assertRaises(UnicodeDecodeError) as caught:
            Path(not_utf8).read_text(encoding="utf-8-sig")
        files = {name: (path, unreadable_error("drafts", path)) for name, path in paths.items()}
        files["not UTF-8"] = (not_utf8, f"cannot read drafts from {not_utf8}: {caught.exception}")
        files["empty name"] = ("", unreadable_error("drafts", ""))
        for state in ("no mission", "completed", "aborted", "incomplete", "failed", "active", "no satellite",
                      "approval pause", "refusal pause", "reactivation used", "ops_not_ready pause"):
            self.prepare(state)
            for name, (path, message) in files.items():
                with self.subTest(state, file=name):
                    expected = self.load_error() if state == "no mission" else message
                    self.assert_cli_rejects(("append", "--draft-file", path), expected)
        self.assertFalse((Path(self._tmp.name) / "no mission").exists())

    def test_a_mission_folder_must_be_named_before_anything_is_read(self):
        absent = str(Path(self._tmp.name) / "absent.json")
        code, out = self.run_cli("append", "--draft-file", absent, mission=False)
        self.assertEqual((code, out), (1, {"ok": False, "errors": ["pass --mission-dir or --mission-id"]}))

    def test_which_check_wins_once_the_text_is_read(self):
        texts = {
            "garbage": "garbage",
            "empty": "",
            "empty array": "[]",
            "wrong author": json.dumps([draft(self.LILITH, "critique", blocking=False)]),
            "valid": self.GOOD,
        }
        for state, message in (
            ("completed", "mission is completed; nothing can be appended"),
            ("aborted", "mission is aborted; nothing can be appended"),
            ("incomplete", "mission is incomplete; nothing can be appended"),
            ("failed", "mission is failed; nothing can be appended"),
            ("approval pause", "mission paused: waiting for stella's decision (kind: approval)"),
            ("refusal pause", PAUSED),
            ("reactivation used", PAUSED),
            ("ops_not_ready pause", OPS_PAUSED),
            ("no satellite", "phase DEFINED takes no satellite drafts"),
        ):
            self.prepare(state)
            for name, text in texts.items():
                with self.subTest(state, text=name):
                    self.assert_cli_rejects(("append", "--draft-file", "-"), message, stdin=text)

    def test_the_status_is_checked_before_a_pause(self):
        self.prepare("refusal pause")
        doc = self.doc()
        doc["state"]["status"] = "aborted"  # edited by hand: the engine closes a pause before it ends a mission
        (self.dir / "punk-records.json").write_text(json.dumps(doc), encoding="utf-8")
        self.assert_cli_rejects(("append", "--draft-file", "-"), "mission is aborted; nothing can be appended",
                                stdin=self.GOOD)

    # -- the draft text --------------------------------------------------
    def test_text_that_is_not_a_list_of_drafts(self):
        bom = b"\xef\xbb\xbf"
        no_array = "no JSON array of drafts found"
        not_a_list = "drafts must be a non-empty JSON array"
        self.prepare("active")
        before = self.snapshot()
        for data in (b"", b"   ", b"\n", b"\r\n", bom):
            for source in ("-", "file"):
                with self.subTest(data=data, source=source):
                    self.assertEqual(self.raw_append(data, source), (1, {"ok": False, "errors": [no_array]}))
        for data in (b"{}", b"null", b'"[]"', b"[]"):
            for source in ("-", "file"):
                with self.subTest(data=data, source=source):
                    self.assertEqual(self.raw_append(data, source), (1, {"ok": False, "errors": [not_a_list]}))
        self.assertEqual(self.snapshot(), before)
        # The reader drops one BOM only; a second one is text before the array, so the array is extracted.
        # Each source is a fresh mission, since a delivery that is accepted writes.
        for source in ("-", "file"):
            with self.subTest(source=source):
                self.prepare("active", f"two-boms-{source}")
                code, out = self.raw_append(bom + bom + self.GOOD.encode(), source)
                self.assertEqual((code, out["ok"], out["records"]), (0, True, ["r-002"]))
                self.assertEqual(out["delivery"], {"extracted": True, "leading_chars": 1, "trailing_chars": 0})
        self.prepare("active", "unparseable")
        before = self.snapshot()
        # The message of an array that does not parse names the character of its "[" and json's message only.
        for data in (b'[\r\n{"a" 1}]', b'[\r{"a" 1}]'):
            for source in ("file", "-"):
                with self.subTest(data=data, source=source):
                    message = "unparseable JSON array of drafts at character 0: Expecting ':' delimiter"
                    self.assertEqual(self.raw_append(data, source), (1, {"ok": False, "errors": [message]}))
        self.assertEqual(self.snapshot(), before)

    def test_stdin_that_is_not_utf8(self):
        self.prepare("active")
        before = self.snapshot()
        for data in (b"\xff[]", self.GOOD.encode("utf-16")):
            with self.subTest(data=data[:4]):
                with self.assertRaises(UnicodeDecodeError) as caught:
                    data.decode("utf-8-sig")
                message = f"cannot read drafts from -: {caught.exception}"
                self.assertEqual(self.raw_append(data), (1, {"ok": False, "errors": [message]}))
        self.assertEqual(self.snapshot(), before)

    def test_how_an_accepted_text_is_taken(self):
        content = "﻿  Revisión — señal débil.\r\nSecond line.\n"
        escaped = json.dumps([draft(self.EDISON, "proposal", content)])
        raw = json.dumps([draft(self.EDISON, "proposal", content)], ensure_ascii=False, indent=2)
        bom = b"\xef\xbb\xbf"
        cases = (
            ("escaped", escaped.encode()),
            ("UTF-8", raw.encode("utf-8")),
            ("byte order mark", bom + raw.encode("utf-8")),
            ("final newline", raw.encode("utf-8") + b"\n"),
            ("CRLF lines", raw.replace("\n", "\r\n").encode("utf-8") + b"\r\n"),
            ("blanks around", b" \n\t" + raw.encode("utf-8") + b"\n  \n"),
        )
        for number, (name, data) in enumerate(cases):
            for source in ("-", "file"):
                with self.subTest(name, source=source):
                    self.prepare("active", f"text-{number}-{source}")
                    code, out = self.raw_append(data, source)
                    self.assertEqual(code, 0, out)
                    self.assertEqual(self.doc()["records"][-1]["content"], content)

    def test_blank_content_is_accepted_outside_a_refusal(self):
        for number, content in enumerate(("", "   ")):
            with self.subTest(content=content):
                self.prepare("active", f"blank-{number}")
                self.append(draft(self.EDISON, "proposal", content))
                self.assertEqual(self.doc()["records"][-1]["content"], content)

    def test_what_argparse_does_with_the_draft_file_option(self):
        self.prepare("active")
        before = self.snapshot()
        for args in ((), ("--draft-file",), ("--draft-file", "-", "extra"), ("--draft-file", "a", "b"),
                     ("--draft-text", self.GOOD)):
            with self.subTest(args=args):
                self.assert_cli_rejects(("append", *args), "invalid arguments (see --help)")
        absent = str(Path(self._tmp.name) / "absent.json")
        message = unreadable_error("drafts", absent)
        for name, args in (("the last one wins", ("--draft-file", "-", "--draft-file", absent)),
                           ("abbreviated", ("--draft", absent))):
            with self.subTest(name):
                self.assert_cli_rejects(("append", *args), message, stdin=self.GOOD)
        self.assertEqual(self.snapshot(), before)

    # -- error messages --------------------------------------------------
    def assert_rejected(self, drafts, *errors):
        with self.subTest(errors=errors):
            self.assertEqual(self.append_error(json.dumps(drafts)), list(errors))

    def test_messages_for_any_draft(self):
        self.prepare("active")  # light: IDEATION / edison
        edison, d = self.EDISON, draft(self.EDISON, "proposal")
        none = "IDEATION must produce at least one 'proposal' record"
        self.assert_rejected(["x"], "draft[0]: must be an object", none)
        self.assert_rejected([{**d, "phase": "p", "id": "i", "iteration": 0, "created_at": "c", "zz": 1, "aa": 2}],
                             "draft[0]: 'created_at' is assigned by the runtime and must not be present",
                             "draft[0]: 'id' is assigned by the runtime and must not be present",
                             "draft[0]: 'iteration' is assigned by the runtime and must not be present",
                             "draft[0]: 'phase' is assigned by the runtime and must not be present",
                             "draft[0]: unknown field 'aa'",
                             "draft[0]: unknown field 'zz'")
        self.assert_rejected([{}],
                             "draft[0]: missing required field 'author'",
                             "draft[0]: missing required field 'content'",
                             "draft[0]: missing required field 'refs'",
                             "draft[0]: missing required field 'type'",
                             none)
        self.assert_rejected([{**d, "author": 5}], "draft[0]: 'author' must be a string")
        self.assert_rejected([{**d, "author": "stella"}],
                             "draft[0]: author 'stella' is not the active satellite 'punk-03-edison' for IDEATION")
        self.assert_rejected([{**d, "type": 5}], "draft[0]: 'type' must be a string", none)
        self.assert_rejected(
            [draft(edison, "approval"), d],
            "draft[0]: type 'approval' is not allowed in IDEATION (expected 'proposal', 'refusal', 'note' or 'flag')")
        self.assert_rejected([{**d, "content": None}], "draft[0]: content must be a string")
        self.assert_rejected([{**d, "refs": "r-001"}], "draft[0]: refs must be an array of record ids")
        self.assert_rejected([{**d, "refs": ["r-009", "r-001", "r-008"]}],
                             "draft[0]: ref 'r-009' does not exist", "draft[0]: ref 'r-008' does not exist")
        self.assert_rejected([{**d, "blocking": True}], "draft[0]: 'blocking' is only allowed on a critique")
        self.assert_rejected([{**d, "verdict": "APPROVED"}],
                             "draft[0]: 'verdict' is only allowed on a verdict record")
        self.assert_rejected([{**d, "ready_to_close": True, "flag_resolutions": [], "reason": "x", "gaps": [],
                               "sources": [], "provenance": "x"}],
                             "draft[0]: 'provenance' is only allowed on a finding record",
                             "draft[0]: 'sources' is only allowed on a finding record",
                             "draft[0]: 'gaps' is only allowed on a finding record",
                             "draft[0]: 'reason' is only allowed on a refusal record",
                             "draft[0]: 'flag_resolutions' is only allowed on a verdict record",
                             "draft[0]: 'ready_to_close' is only allowed on an ops_log record")
        self.assert_rejected([draft(edison, "flag"), d], "draft[0]: a flag requires at least one id in 'refs'")
        self.assert_rejected([draft(edison, "note")], none)
        self.assert_rejected([refusal(edison, reason="tired")],
                             "draft[0]: a refusal requires 'reason' capability_mismatch, missing_input "
                             "or constraint_conflict")
        self.assert_rejected([refusal(edison, content="  \n")], "draft[0]: a refusal requires a non-empty 'content'")
        self.assert_rejected([refusal(edison), refusal(edison)], "only one 'refusal' record is allowed per append")
        self.assert_rejected([refusal(edison), d], "write the expected proposal or a refusal, not both")
        self.assert_rejected([refusal(edison), refusal(edison), d, "x"],
                             "draft[3]: must be an object",
                             "only one 'refusal' record is allowed per append",
                             "write the expected proposal or a refusal, not both")
        # Every draft is checked, and their errors come in draft order.
        self.assert_rejected([{**d, "content": 1}, {**d, "refs": ["r-009"]}],
                             "draft[0]: content must be a string", "draft[1]: ref 'r-009' does not exist")
        # The schema has the last word, once the drafts pass.
        self.assert_rejected([{**d, "confidence": 7}],
                             "punk-records schema violation at records/1/confidence: 7 is greater than the maximum of 1")

    def test_messages_for_findings(self):
        self.init("standard")
        p = self.PYTHAGORAS
        base = {"author": p, "type": "finding", "content": "C", "refs": [], "provenance": "unsourced", "sources": []}
        source = {"locator": "u", "access": "opened"}
        without = {k: v for k, v in base.items() if k not in ("provenance", "sources")}
        self.assert_rejected([without],
                             "draft[0]: a finding requires 'provenance' external, internal or unsourced",
                             "draft[0]: a finding requires 'sources' (use [] when there are none)")
        for field, shape in (("sources", "{locator, access}"), ("gaps", "{question, why_needed}")):
            self.assert_rejected([{**base, field: "x"}],
                                 f"draft[0]: '{field}' must be an array of {shape} objects")
        self.assert_rejected([{**base, "provenance": "external", "sources": ["x"]}],
                             "draft[0]: sources[0] must be a {locator, access} object")
        self.assert_rejected(
            [{**base, "provenance": "external", "sources": [{"locator": " ", "access": "read", "url": "u"}]}],
            "draft[0]: sources[0] has unknown field 'url'",
            "draft[0]: sources[0] requires a non-empty 'locator'",
            "draft[0]: sources[0] requires 'access' opened or snippet")
        self.assert_rejected([{**base, "provenance": "external"}],
                             "draft[0]: provenance 'external' requires at least one entry in 'sources'")
        self.assert_rejected([{**base, "sources": [source]}],
                             "draft[0]: provenance 'unsourced' requires 'sources' to be []")
        self.assert_rejected([{**base, "provenance": "internal"}],
                             "draft[0]: provenance 'internal' requires at least one id in 'refs'")
        self.assert_rejected([{**base, "gaps": []}], "draft[0]: 'gaps' must not be empty; omit it when there are none")
        self.assert_rejected([{**base, "gaps": [{"question": "", "why_needed": "  "}, 1]}],
                             "draft[0]: gaps[1] must be a {question, why_needed} object",
                             "draft[0]: gaps[0] requires a non-empty 'question'",
                             "draft[0]: gaps[0] requires a non-empty 'why_needed'")

    def test_messages_for_critiques_verdicts_and_ops_logs(self):
        self.init("standard", "--max-iterations", "0", "--roster", self.LILITH, self.SHAKA, self.YORK)
        c = draft(self.LILITH, "critique", blocking=False)
        self.assert_rejected([draft(self.LILITH, "critique")], "draft[0]: a critique requires boolean 'blocking'")
        self.assert_rejected([{**c, "blocking": "yes"}], "draft[0]: a critique requires boolean 'blocking'")
        self.assert_rejected([c, c], "CRITIQUE must contain exactly one 'critique' record")
        self.append(c)
        v = draft(self.SHAKA, "verdict", verdict="APPROVED")
        self.assert_rejected([{**v, "verdict": "NEEDS_REVISION"}],
                             "draft[0]: NEEDS_REVISION is invalid at iteration 0 (max_iterations 0); "
                             "choose APPROVED or REJECTED",
                             "draft[0]: NEEDS_REVISION is invalid because punk-03-edison is not in the roster")
        self.assert_rejected([v, v], "VERDICT must contain exactly one 'verdict' record")
        flag = draft(self.SHAKA, "flag", refs=["r-001"])
        self.assert_rejected([flag, v], "draft[0]: a flag written with a verdict must come after the verdict")
        self.assert_rejected([{**v, "flag_resolutions": []}],
                             "draft[0]: 'flag_resolutions' must not be empty; omit it when there is nothing "
                             "to resolve")
        code, out = self.run_cli("flag", "--text", "Doubtful.", "--refs", "r-001")
        self.assertEqual(code, 0, out)  # r-003
        self.assert_rejected([v], "draft[0]: a verdict must resolve every earlier flag in 'flag_resolutions'; "
                                  "missing: r-003")
        upheld = {"flag": "r-003", "decision": "upheld"}
        self.assert_rejected([{**v, "flag_resolutions": [upheld, upheld, {"flag": "r-001", "decision": "no"}]}],
                             "draft[0]: flag_resolutions[1]: flag 'r-003' is listed more than once",
                             "draft[0]: flag_resolutions[2]: 'flag' 'r-001' is not the id of an existing flag record",
                             "draft[0]: flag_resolutions[2] requires 'decision' upheld or dismissed")
        self.append({**v, "flag_resolutions": [upheld]})
        o = draft(self.YORK, "ops_log")
        self.assert_rejected([{**o, "ready_to_close": "yes"}],
                             "draft[0]: an ops_log requires boolean 'ready_to_close'")

    def test_a_flag_resolved_by_an_earlier_verdict(self):
        self.init("light")
        self.run_cli("flag", "--text", "Doubtful.", "--refs", "r-001")  # r-002
        self.append(draft(self.EDISON, "proposal"))
        upheld = [{"flag": "r-002", "decision": "upheld"}]
        self.append(draft(self.SHAKA, "verdict", verdict="NEEDS_REVISION", flag_resolutions=upheld))  # r-004
        self.append(draft(self.EDISON, "revision"))
        self.assert_rejected([draft(self.SHAKA, "verdict", verdict="APPROVED", flag_resolutions=upheld)],
                             "draft[0]: flag_resolutions[0]: flag 'r-002' was already resolved by verdict 'r-004'")

    def test_a_failed_save_is_reported_and_changes_nothing(self):
        self.prepare("active")
        before = self.snapshot()
        stdout = io.StringIO()
        with mock.patch.object(os, "replace", side_effect=OSError("boom")):
            with contextlib.redirect_stdout(stdout):
                code = punk_records.main(["append", "--draft-file", self.text_file(self.GOOD.encode()),
                                          "--mission-dir", str(self.dir)])
        self.assertEqual((code, json.loads(stdout.getvalue())),
                         (1, {"ok": False, "errors": ["write failed, nothing was changed: boom"]}))
        self.assertEqual(self.snapshot(), before)

    # -- response and effects --------------------------------------------
    def reach(self, where):
        """A mission stopped right before the delivery of the cell called `where`."""
        e, li, s, p, a, y = self.EDISON, self.LILITH, self.SHAKA, self.PYTHAGORAS, self.ATLAS, self.YORK
        proposal, approved = draft(e, "proposal"), draft(s, "verdict", verdict="APPROVED")
        calm, blocking = draft(li, "critique", blocking=False), draft(li, "critique", blocking=True)
        missions = {
            "research": ("standard", (), ()),
            "research, rounds left": ("standard", ("--research-rounds", "2"), ()),
            "ideation, with lilith": ("standard", (), (draft(p, "finding"),)),
            "ideation": ("light", (), ()),
            "critique": ("standard", (), (draft(p, "finding"), proposal)),
            "critique, no iterations": ("standard", ("--max-iterations", "0"), (draft(p, "finding"), proposal)),
            "critique, no edison": ("standard", ("--roster", li, s), ()),
            "revision, with lilith": ("standard", (), (draft(p, "finding"), proposal, blocking)),
            "revision": ("light", (), (proposal, draft(s, "verdict", verdict="NEEDS_REVISION"))),
            "verdict": ("light", (), (proposal,)),
            "verdict, hitl": ("light", ("--hitl-after-verdict",), (proposal,)),
            "verdict, atlas": ("light", ("--roster", e, s, a), (proposal,)),
            "verdict, york": ("light", ("--roster", e, s, y), (proposal,)),
            "execution": ("light", ("--roster", e, s, a), (proposal, approved)),
            "execution, york": ("light", ("--roster", e, s, a, y), (proposal, approved)),
            "operations": ("light", ("--roster", e, s, y), (proposal, approved)),
        }
        mode, extra, delivered = missions[where]
        self.dir = Path(tempfile.mkdtemp(dir=self._tmp.name)) / "mission"
        self.init(mode, *extra)
        for d in delivered:
            self.append(d)
            if d["type"] == "verdict" and where.startswith("execution"):
                code, out = self.run_cli("approve")
                self.assertEqual(code, 0, out)

    def assert_delivery(self, drafts, events, state, nxt):
        """Append the drafts and check everything that is answered and written.

        events: what follows the record_written and satellite_idle events, as (type, actor, payload);
        state: the fields of the mission state that change; nxt: `next` without the context.
        """
        doc, seen, files = self.doc(), self.events(), self.snapshot()
        phase, iteration = doc["state"]["phase"], doc["state"]["iteration"]
        sender = drafts[0]["author"]
        first = len(doc["records"]) + 1
        ids = [f"r-{first + i:03d}" for i in range(len(drafts))]
        code, out = self.run_cli("append", "--draft-file", "-", stdin=json.dumps(drafts))
        self.assertEqual(code, 0, out)
        after, appended = self.assert_valid()

        records = after["records"][len(doc["records"]):]
        self.assertEqual(after["records"][:len(doc["records"])], doc["records"])
        self.assertEqual([{k: v for k, v in r.items() if k != "created_at"} for r in records],
                         [{**d, "id": rid, "phase": phase, "iteration": iteration} for rid, d in zip(ids, drafts)])
        expected = [("record_written", sender, {"record_id": rid, "record_type": d["type"]})
                    for rid, d in zip(ids, drafts)]
        expected += [("satellite_idle", sender, {"phase": phase}), *events]
        self.assertEqual(appended[:len(seen)], seen)
        new = appended[len(seen):]
        self.assertEqual([(ev["type"], ev["actor"], list(ev["payload"].items())) for ev in new],
                         [(kind, actor, list(payload.items())) for kind, actor, payload in expected])
        for ev in new:
            self.assertEqual(list(ev), ["ts", "mission_id", "seq", "type", "actor", "payload"])
        self.assertEqual(after["mission"], doc["mission"])
        self.assertEqual({k: v for k, v in after["state"].items() if k != "updated_at"},
                         {**{k: v for k, v in doc["state"].items() if k != "updated_at"}, **state})

        self.assertEqual(list(out), ["ok", "records", "next"])
        self.assertEqual((out["ok"], out["records"]), (True, ids))
        self.assertEqual(without_context(out["next"]), nxt)
        keys, new_files = list(nxt), set()
        if nxt["action"] == "invoke_satellite":
            keys += ["context_file", "context_sha256"]
            context = Path(out["next"]["context_file"])
            self.assertTrue(context.name.endswith(f"-{nxt['actor']}.json"), context.name)
            self.assertEqual(hashlib.sha256(context.read_bytes()).hexdigest(), out["next"]["context_sha256"])
            self.assertEqual(ctx_of(out["next"])["state"]["phase"], nxt["phase"])
            new_files = {context.relative_to(self.dir).as_posix()}
        self.assertEqual(list(out["next"]), keys)
        now_there = self.snapshot()
        self.assertEqual(set(now_there) - set(files), new_files)
        self.assertEqual({k for k in files if files[k] != now_there[k]}, {"punk-records.json", "events.jsonl"})

    @staticmethod
    def moved(frm, to, **extra):
        return ("phase_changed", "system", {"from": frm, "to": to, **extra})

    @staticmethod
    def activated(satellite, phase):
        return ("satellite_activated", satellite, {"phase": phase})

    @staticmethod
    def invoke(satellite, phase):
        return {"phase": phase, "actor": satellite, "action": "invoke_satellite"}

    def entering(self, frm, to, satellite, **extra):
        """The events, state and next of an ordinary change to a satellite phase."""
        return [self.moved(frm, to, **extra), self.activated(satellite, to)], self.invoke(satellite, to)

    def completing(self, frm):
        return ([self.moved(frm, "COMPLETED"), ("mission_completed", "system", {})],
                {"phase": "COMPLETED", "status": "completed"},
                {"phase": "COMPLETED", "actor": None, "action": "completed"})

    def test_research_deliveries(self):
        p, e = self.PYTHAGORAS, self.EDISON
        gap = [{"question": "Which?", "why_needed": "To choose."}]
        plain, gaps = draft(p, "finding"), draft(p, "finding", gaps=gap)
        events, nxt = self.entering("RESEARCH", "IDEATION", e)
        for where, drafts in (("research", [plain]), ("research", [gaps]), ("research, rounds left", [plain])):
            with self.subTest(where, gaps="gaps" in drafts[0]):
                self.reach(where)
                self.assert_delivery(drafts, events, {"phase": "IDEATION"}, nxt)
        with self.subTest("a gap in any finding opens another round"):
            self.reach("research, rounds left")
            again, nxt_again = self.entering("RESEARCH", "RESEARCH", p, research_round=2)
            self.assert_delivery([gaps, plain], again, {"research_round": 2}, nxt_again)
        with self.subTest("the last round, with gaps of its own"):
            self.assert_delivery([gaps], events, {"phase": "IDEATION"}, nxt)

    def test_ideation_critique_and_revision_deliveries(self):
        li, e, s = self.LILITH, self.EDISON, self.SHAKA
        calm, blocking = draft(li, "critique", blocking=False), draft(li, "critique", blocking=True)
        for where, drafts, frm, to, satellite, iteration in (
            ("ideation, with lilith", [draft(e, "proposal")], "IDEATION", "CRITIQUE", li, None),
            ("ideation", [draft(e, "proposal"), draft(e, "proposal", "Other.")], "IDEATION", "VERDICT", s, None),
            ("critique", [calm], "CRITIQUE", "VERDICT", s, None),
            ("critique", [blocking], "CRITIQUE", "REVISION", e, 1),
            ("critique, no iterations", [blocking], "CRITIQUE", "VERDICT", s, None),
            ("critique, no edison", [blocking], "CRITIQUE", "VERDICT", s, None),
            ("revision, with lilith", [draft(e, "revision")], "REVISION", "CRITIQUE", li, None),
            ("revision", [draft(e, "revision")], "REVISION", "VERDICT", s, None),
        ):
            with self.subTest(where, to=to):
                self.reach(where)
                events, nxt = self.entering(frm, to, satellite)
                state = {"phase": to, **({"iteration": iteration} if iteration else {})}
                self.assert_delivery(drafts, events, state, nxt)

    def test_verdict_deliveries(self):
        s, e, y = self.SHAKA, self.EDISON, self.YORK
        approved = draft(s, "verdict", verdict="APPROVED")
        with self.subTest("approved, nothing left"):
            self.reach("verdict")
            self.assert_delivery([approved], *self.completing("VERDICT"))
        for where, reason in (
            ("verdict, hitl", "Approve the verdict before the mission continues."),
            ("verdict, atlas", "Approve the verdict before punk-05-atlas starts execution."),
        ):
            with self.subTest(where):
                self.reach(where)
                request = {"kind": "approval", "reason": reason, "record_id": "r-003"}
                self.assert_delivery(
                    [approved],
                    [self.moved("VERDICT", "HITL_APPROVAL"), ("hitl_requested", "system", request)],
                    {"phase": "HITL_APPROVAL"},
                    {**APPROVAL_PAUSE})
        with self.subTest("approved, york"):
            self.reach("verdict, york")
            events, nxt = self.entering("VERDICT", "OPERATIONS", y)
            self.assert_delivery([approved], events, {"phase": "OPERATIONS"}, nxt)
        with self.subTest("needs revision"):
            self.reach("verdict")
            events, nxt = self.entering("VERDICT", "REVISION", e)
            self.assert_delivery([draft(s, "verdict", verdict="NEEDS_REVISION"),
                                  draft(s, "flag", refs=["r-002"])],
                                 events, {"phase": "REVISION", "iteration": 1}, nxt)
        with self.subTest("rejected"):
            self.reach("verdict")
            self.assert_delivery(
                [draft(s, "verdict", verdict="REJECTED")],
                [self.moved("VERDICT", "FAILED"),
                 ("mission_failed", "system", {"reason": "Verdict REJECTED (r-003)", "record_id": "r-003"})],
                {"phase": "FAILED", "status": "failed"},
                {"phase": "FAILED", "actor": None, "action": "failed"})

    def test_execution_and_operations_deliveries(self):
        a, y = self.ATLAS, self.YORK
        with self.subTest("execution, york"):
            self.reach("execution, york")
            events, nxt = self.entering("EXECUTION", "OPERATIONS", y)
            self.assert_delivery([draft(a, "artifact")], events, {"phase": "OPERATIONS"}, nxt)
        with self.subTest("execution"):
            self.reach("execution")
            self.assert_delivery([draft(a, "artifact"), draft(a, "artifact", "Two.")], *self.completing("EXECUTION"))
        ready, missing = draft(y, "ops_log"), draft(y, "ops_log", ready_to_close=False)
        with self.subTest("ready"):
            self.reach("operations")
            self.assert_delivery([ready, ready], *self.completing("OPERATIONS"))
        for name, drafts, record_id in (
            ("not ready", [missing], "r-004"),
            ("not ready, then ready", [missing, ready], "r-004"),
            ("ready, then not ready twice", [ready, missing, missing], "r-006"),
        ):
            with self.subTest(name):
                self.reach("operations")
                request = {"kind": "ops_not_ready",
                           "reason": "punk-06-york reports that the mission is not ready to close.",
                           "record_id": record_id}
                self.assert_delivery(drafts, [("hitl_requested", "system", request)], {}, ops_pause(record_id))

    def refusal_delivery(self, drafts, record_id, phase, decisions=("reactivate", "incomplete", "abort")):
        refused = next(d for d in drafts if d["type"] == "refusal")
        request = {"kind": "refusal", "reason": refused["reason"], "record_id": record_id}
        self.assert_delivery(drafts, [("hitl_requested", "system", request)], {},
                             {"phase": phase, "actor": "stella", "action": "await_hitl", "kind": "refusal",
                              "decisions": list(decisions), "record_id": record_id})

    def test_refusal_deliveries_in_every_phase(self):
        for where, satellite, record_id in (
            ("research, rounds left", self.PYTHAGORAS, "r-002"),
            ("ideation", self.EDISON, "r-002"),
            ("critique", self.LILITH, "r-004"),
            ("revision", self.EDISON, "r-004"),
            ("verdict", self.SHAKA, "r-003"),
            ("execution", self.ATLAS, "r-005"),
            ("operations", self.YORK, "r-004"),
        ):
            with self.subTest(where):
                self.reach(where)
                self.refusal_delivery([refusal(satellite)], record_id, self.doc()["state"]["phase"])
        with self.subTest("with a note and a flag"):
            self.reach("ideation")
            self.refusal_delivery([draft(self.EDISON, "note"), refusal(self.EDISON),
                                   draft(self.EDISON, "flag", refs=["r-001"])], "r-003", "IDEATION")

    def test_the_retry_after_a_reactivation(self):
        with self.subTest("it refuses again"):
            self.reach("ideation")
            self.refuse()
            self.reactivate()
            self.refusal_delivery([refusal(self.EDISON, "capability_mismatch")], "r-004", "IDEATION",
                                  ("incomplete", "abort"))
        with self.subTest("it delivers"):
            self.reach("ideation")
            self.refuse()
            self.reactivate()
            events, nxt = self.entering("IDEATION", "VERDICT", self.SHAKA)
            self.assert_delivery([draft(self.EDISON, "proposal", refs=["r-002", "r-003"])],
                                 events, {"phase": "VERDICT"}, nxt)

    def test_the_stored_record_has_a_fixed_key_order(self):
        self.init("standard")
        finding = {"gaps": [{"question": "Q", "why_needed": "W"}], "sources": [], "provenance": "unsourced",
                   "confidence": 0.5, "refs": [], "content": "C", "type": "finding", "author": self.PYTHAGORAS}
        self.append(finding)
        self.assertEqual(list(self.doc()["records"][-1]),
                         ["id", "author", "type", "phase", "iteration", "content", "refs",
                          "confidence", "provenance", "sources", "gaps", "created_at"])


class AppendApiTests(OpsBase):
    """punk_core.actions.append_drafts called directly, without argparse, does what the CLI does."""

    prepare = AppendTests.prepare
    reach = AppendTests.reach
    text_file = DecideTests.text_file
    two_copies = ActionsApiTests.two_copies
    comparable_files = ActionsApiTests.comparable_files
    comparable_response = ActionsApiTests.comparable_response
    assert_same_effect = ActionsApiTests.assert_same_effect
    EDISON, LILITH, SHAKA = AppendTests.EDISON, AppendTests.LILITH, AppendTests.SHAKA
    PYTHAGORAS, ATLAS, YORK = AppendTests.PYTHAGORAS, AppendTests.ATLAS, AppendTests.YORK
    GOOD = AppendTests.GOOD

    def call(self, folder, drafts):
        return punk_actions.append_drafts(folder, runtime_dir=VEGAPUNK_DIR, drafts=drafts)

    def assert_same_delivery(self, drafts):
        """The text as a str and as a callable, each against the CLI reading it from a file."""
        mission = self.dir
        text = json.dumps(drafts)
        path = self.text_file(text.encode("utf-8"), "drafts.json")
        for source in (text, lambda: text):
            self.dir = mission
            try:
                self.assert_same_effect(("append", "--draft-file", path), lambda folder: self.call(folder, source))
            finally:
                for side in ("cli", "api"):
                    shutil.rmtree(Path(self._tmp.name).resolve() / f"append-{side}", ignore_errors=True)
        self.dir = mission

    def test_direct_append_equals_the_cli(self):
        e, li, s, p, a, y = self.EDISON, self.LILITH, self.SHAKA, self.PYTHAGORAS, self.ATLAS, self.YORK
        gaps = draft(p, "finding", gaps=[{"question": "Which?", "why_needed": "To choose."}])
        calm, blocking = draft(li, "critique", blocking=False), draft(li, "critique", blocking=True)
        approved = draft(s, "verdict", verdict="APPROVED")
        ready, missing = draft(y, "ops_log"), draft(y, "ops_log", ready_to_close=False)
        cells = (
            ("research", [draft(p, "finding")]),
            ("research", [gaps]),
            ("research, rounds left", [gaps]),
            ("ideation, with lilith", [draft(e, "proposal")]),
            ("ideation", [draft(e, "proposal", "Revisión — señal.")]),
            ("critique", [calm]),
            ("critique", [blocking]),
            ("critique, no iterations", [blocking]),
            ("critique, no edison", [blocking]),
            ("revision, with lilith", [draft(e, "revision")]),
            ("revision", [draft(e, "revision")]),
            ("verdict", [approved]),
            ("verdict, hitl", [approved]),
            ("verdict, atlas", [approved]),
            ("verdict, york", [approved]),
            ("verdict", [draft(s, "verdict", verdict="NEEDS_REVISION"), draft(s, "flag", refs=["r-002"])]),
            ("verdict", [draft(s, "verdict", verdict="REJECTED")]),
            ("execution", [draft(a, "artifact")]),
            ("execution, york", [draft(a, "artifact")]),
            ("operations", [ready]),
            ("operations", [missing, ready]),
            ("research, rounds left", [refusal(p)]),
            ("ideation", [draft(e, "note"), refusal(e), draft(e, "flag", refs=["r-001"])]),
            ("critique", [refusal(li)]),
            ("revision", [refusal(e)]),
            ("verdict", [refusal(s)]),
            ("execution", [refusal(a)]),
            ("operations", [refusal(y)]),
        )
        for number, (where, drafts) in enumerate(cells):
            with self.subTest(number, where=where):
                self.reach(where)
                self.assert_same_delivery(drafts)
        for number, drafts in enumerate(([refusal(e)], [draft(e, "proposal")])):
            with self.subTest("retry", drafts=drafts[0]["type"]):
                self.reach("ideation")
                self.refuse()
                self.reactivate()
                self.assert_same_delivery(drafts)

    def assert_same_rejection(self, text):
        before = self.snapshot() if self.dir.exists() else None
        code, out = self.run_cli("append", "--draft-file", "-", stdin=text)
        self.assertEqual(code, 1, out)
        for source in (text, lambda: text):
            with self.assertRaises(punk_actions.EngineError) as caught:
                self.call(self.dir, source)
            self.assertEqual(caught.exception.errors, out["errors"])
        self.assertEqual(self.snapshot() if self.dir.exists() else None, before)

    def test_direct_append_rejects_like_the_cli(self):
        texts = {
            "valid": self.GOOD,
            "empty": "",
            "blank": "  ",
            "garbage": "garbage",
            "empty array": "[]",
            "wrong author": json.dumps([draft(self.LILITH, "critique", blocking=False)]),
        }
        for state in ("no mission", "completed", "aborted", "incomplete", "failed", "approval pause",
                      "refusal pause", "reactivation used", "ops_not_ready pause", "no satellite"):
            self.prepare(state)
            for name, text in texts.items():
                with self.subTest(state, text=name):
                    self.assert_same_rejection(text)
        self.prepare("active")
        edison = draft(self.EDISON, "proposal")
        invalid = (
            ["x"],
            [{**edison, "id": "i", "zz": 1}],
            [{}],
            [{**edison, "author": 5}],
            [{**edison, "type": 5}],
            [draft(self.EDISON, "approval")],
            [{**edison, "content": 1}, {**edison, "refs": ["r-009"]}],
            [refusal(self.EDISON), edison],
            [{**edison, "confidence": 7}],  # only the schema rejects it
        )
        for name, text in [(n, t) for n, t in texts.items() if n != "valid"] + [
                (json.dumps(d), json.dumps(d)) for d in invalid]:
            with self.subTest("active", text=name):
                self.assert_same_rejection(text)

    def test_an_append_callable_runs_once_after_the_mission_loads(self):
        calls = []

        def source():
            calls.append(None)
            return self.GOOD

        def forbidden():
            calls.append(None)
            raise AssertionError("the drafts must not be read")

        def unreadable():
            calls.append(None)
            raise punk_actions.EngineError("cannot read drafts from x: boom")

        nowhere = Path(self._tmp.name) / "nowhere"
        with self.assertRaises(punk_actions.EngineError) as caught:
            self.call(nowhere, forbidden)
        self.assertTrue(caught.exception.errors[0].startswith("cannot load mission from "), caught.exception.errors)
        self.assertEqual(calls, [])
        self.assertFalse(nowhere.exists())
        # The text is taken before the state, the pause and the phase are checked, as the CLI does.
        for state, message in (
            ("completed", "mission is completed; nothing can be appended"),
            ("aborted", "mission is aborted; nothing can be appended"),
            ("approval pause", "mission paused: waiting for stella's decision (kind: approval)"),
            ("refusal pause", PAUSED),
            ("ops_not_ready pause", OPS_PAUSED),
            ("no satellite", "phase DEFINED takes no satellite drafts"),
        ):
            self.prepare(state)
            before = self.snapshot()
            for read, expected in ((source, message), (unreadable, "cannot read drafts from x: boom")):
                with self.subTest(state, read=read.__name__):
                    calls.clear()
                    with self.assertRaises(punk_actions.EngineError) as caught:
                        self.call(self.dir, read)
                    self.assertEqual(caught.exception.errors, [expected])
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(self.snapshot(), before)
        self.prepare("active")
        before = self.snapshot()
        with self.subTest("rejected drafts"):
            calls.clear()
            with self.assertRaises(punk_actions.EngineError):
                self.call(self.dir, lambda: calls.append(None) or "[]")
            self.assertEqual(len(calls), 1)
            self.assertEqual(self.snapshot(), before)
        with self.subTest("valid"):
            calls.clear()
            out = self.call(self.dir, source)
            self.assertEqual(len(calls), 1)
            self.assertEqual(out["records"], ["r-002"])
            self.assertEqual(self.doc()["records"][-1]["content"], "C")


class InitCommandTests(Base):
    """init: which error wins, how the goal is taken, and what every mission starts with and writes."""

    SATELLITES = ("punk-01-shaka", "punk-02-lilith", "punk-03-edison",
                  "punk-04-pythagoras", "punk-05-atlas", "punk-06-york")
    DEFAULT_ROSTERS = {
        "light": ["punk-03-edison", "punk-01-shaka"],
        "standard": ["punk-04-pythagoras", "punk-03-edison", "punk-02-lilith", "punk-01-shaka"],
        "full": list(SATELLITES),
    }
    STAMP = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"
    DEFAULT_ID = re.compile(r"mission-\d{8}-\d{6}")
    EMPTY = "the goal must not be empty"
    INVALID = "invalid arguments (see --help)"
    SHAKA_RULE = "roster must include punk-01-shaka (only Shaka issues verdicts)"
    OPTION_ERRORS = (  # the messages that name an option of the command line
        ("--draft-words", "0", "draft_words must be > 0"),
        ("--max-iterations", "-1", "max_iterations must be >= 0"),
        ("--search-limit", "-1", "search_limit must be >= 0"),
        ("--research-rounds", "0", "research_rounds must be >= 1"),
        ("--max-rework-cycles", "-1", "max_rework_cycles must be an integer >= 0"),
    )

    def setUp(self):
        super().setUp()
        self.root = Path(self._tmp.name).resolve()
        self.dir = self.root / "mission"
        self.work = self.root / "work"
        self.work.mkdir()

    # -- helpers ---------------------------------------------------------
    def init_cli(self, *args, cwd=None, script=None):
        """Run init in a working folder. Returns (exit code, parsed output, the finished process)."""
        proc = subprocess.run([sys.executable, str(script or SCRIPT), "init", *args],
                              capture_output=True, cwd=cwd or self.work)
        return proc.returncode, json.loads(proc.stdout.decode("utf-8")), proc

    def listing(self, folder=None):
        folder = folder or self.root
        return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}

    def folders(self):
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_dir())

    def write_file(self, name, data):
        path = self.work / name
        path.write_bytes(data)
        return str(path)

    def assert_rejected(self, args, errors, *, cwd=None, script=None):
        """Exit code 1, exactly these errors, and nothing created anywhere."""
        files, folders = self.listing(), self.folders()
        code, out, proc = self.init_cli(*args, cwd=cwd, script=script)
        self.assertEqual((code, out), (1, {"ok": False, "errors": errors}), proc.stderr)
        self.assertEqual(proc.stdout.decode("utf-8"), json.dumps(out, ensure_ascii=False, indent=2) + "\n")
        self.assertEqual(self.listing(), files)
        self.assertEqual(self.folders(), folders, "a rejected init must not create folders")

    @staticmethod
    def first_of(roster):
        for satellite, phase in (("punk-04-pythagoras", "RESEARCH"), ("punk-03-edison", "IDEATION"),
                                 ("punk-02-lilith", "CRITIQUE")):
            if satellite in roster:
                return phase, satellite
        return "VERDICT", "punk-01-shaka"

    def assert_started(self, result, folder, *, mission_id, goal, mode, roster=None, constraints=(), criteria=(),
                       max_iterations=2, research_rounds=1, hitl=False, search_limit=3, draft_words=250,
                       shown=None, extra=()):
        """The answer and every file of a mission that has just started, compared with what is expected."""
        code, out, proc = result
        self.assertEqual((code, proc.stderr), (0, b""), out)
        self.assertEqual(proc.stdout.decode("utf-8"), json.dumps(out, ensure_ascii=False, indent=2) + "\n")
        roster = list(roster or self.DEFAULT_ROSTERS[mode])
        phase, actor = self.first_of(roster)
        ts = "<TS>"
        content = (f"## Outcome\n{goal}\n\n## Constraints\n" + ("\n".join(f"- {c}" for c in constraints) or "None.")
                   + "\n\n## Done-criteria\n" + ("\n".join(f"- {c}" for c in criteria) or "None."))
        record = {"id": "r-001", "author": "stella", "type": "goal", "phase": "DEFINED", "iteration": 0,
                  "content": content, "refs": [], "created_at": ts}
        mission = {"id": mission_id, "goal": goal, "mode": mode, "roster": roster, "constraints": list(constraints),
                   "max_iterations": max_iterations, "research_rounds": research_rounds,
                   "max_rework_cycles": 1, "final_correction": True, "created_at": ts}
        state = {"phase": phase, "iteration": 0, "research_round": 1 if phase == "RESEARCH" else 0,
                 "status": "active", "updated_at": ts}
        changed = {"from": "DEFINED", "to": phase, **({"research_round": 1} if phase == "RESEARCH" else {})}
        events = [("mission_started", "stella", {"mode": mode, "roster": roster}),
                  ("record_written", "stella", {"record_id": "r-001", "record_type": "goal"}),
                  ("phase_changed", "system", changed),
                  ("satellite_activated", actor, {"phase": phase})]
        context_name = f"contexts/01-{actor}.json"
        files = {k: v for k, v in self.listing(folder).items() if k not in extra}
        self.assertEqual(sorted(files), sorted([context_name, "engine.json", "events.jsonl", "punk-records.json"]))
        stamps = set()

        def plain(data):
            text = data.decode("utf-8")
            stamps.update(re.findall(rf'"(?:ts|created_at|updated_at)": ?"({self.STAMP})"', text))
            return re.sub(rf'("(?:ts|created_at|updated_at)": ?)"{self.STAMP}"', r'\1"<TS>"', text)

        doc = {"schema_version": "0.3.0", "mission": mission, "state": state, "records": [record]}
        self.assertEqual(plain(files["punk-records.json"]), json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        lines = [{"ts": ts, "mission_id": mission_id, "seq": n, "type": t, "actor": a, "payload": p}
                 for n, (t, a, p) in enumerate(events, 1)]
        self.assertEqual(plain(files["events.jsonl"]),
                         "".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n" for e in lines))
        engine = {"$comment": "Flavor-only settings, not part of the core specification.",
                  "hitl_after_verdict": hitl, "search_limit": search_limit, "draft_words": draft_words}
        self.assertEqual(files["engine.json"].decode("utf-8"), json.dumps(engine, ensure_ascii=False, indent=2) + "\n")
        context = json.loads(plain(files[context_name]))
        self.assertEqual(list(context), ["ok", "satellite", "mission", "state", "runtime_limits", "records",
                                         "records_not_passed", "selection"])
        self.assertEqual(context["records_not_passed"], [])
        self.assertEqual((context["ok"], context["satellite"]), (True, actor))
        self.assertEqual(context["mission"], {k: mission[k] for k in (
            "goal", "mode", "roster", "constraints", "max_iterations", "research_rounds")})
        self.assertEqual(context["state"], {"phase": phase, "iteration": 0, "research_round": state["research_round"]})
        self.assertEqual(context["runtime_limits"]["web_searches"], search_limit)
        self.assertEqual(context["runtime_limits"]["draft_words"], draft_words)
        self.assertEqual(context["runtime_limits"]["rules"][0],
                         f"Keep the content of each draft under about {draft_words} words.")
        self.assertEqual(context["records"], [record])
        self.assertEqual(context["selection"], {"mode": "selective", "records_passed": 1, "records_readable": 1,
                                                "content_chars": len(content)})
        self.assertEqual(len(stamps), 1, "every time stamp of a start is the same")
        self.assertEqual(list(out), ["ok", "mission_id", "mission_dir", "next"])
        self.assertEqual(list(out["next"]), ["phase", "actor", "action", "context_file", "context_sha256"])
        path = folder / context_name
        self.assertEqual(out, {"ok": True, "mission_id": mission_id, "mission_dir": shown or str(folder),
                               "next": {"phase": phase, "actor": actor, "action": "invoke_satellite",
                                        "context_file": str(path.resolve()),
                                        "context_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}})
        self.assertEqual([e.message for e in RECORDS_VALIDATOR.iter_errors(json.loads(files["punk-records.json"]))], [])

    def start(self, *args, **want):
        """init into the mission folder of the test, checking everything it answers and writes; then clean up."""
        result = self.init_cli("--mission-dir", str(self.dir), *args)
        want.setdefault("mode", "light")
        want.setdefault("goal", "G")
        want.setdefault("mission_id", result[1].get("mission_id"))
        self.assert_started(result, self.dir, **want)
        shutil.rmtree(self.dir)

    # -- what a mission starts with --------------------------------------
    def test_every_mode_and_roster_starts_the_mission(self):
        shaka, lilith, edison, pythagoras, atlas, york = self.SATELLITES
        cells = [("light", None), ("standard", None), ("full", None),
                 ("light", [shaka]),
                 ("standard", [shaka, york]),
                 ("full", [shaka, atlas]),
                 ("light", [shaka, lilith]),
                 ("light", [pythagoras, shaka]),
                 ("light", [edison, shaka]),
                 ("standard", list(reversed(self.SATELLITES))),
                 ("full", [edison, shaka])]
        for mode, roster in cells:
            with self.subTest(mode=mode, roster=roster):
                extra = ["--roster", *roster] if roster else []
                self.start("--goal", "G", "--mode", mode, "--mission-id", "m1", *extra,
                           mode=mode, roster=roster, mission_id="m1")

    def test_every_option_reaches_the_files(self):
        cells = (
            (("--max-iterations", "0"), {"max_iterations": 0}),
            (("--max-iterations", "1"), {"max_iterations": 1}),
            (("--max-iterations", "1000000000000000000000"), {"max_iterations": 10 ** 21}),
            (("--research-rounds", "1"), {"research_rounds": 1}),
            (("--research-rounds", "2"), {"research_rounds": 2}),
            (("--research-rounds", "50"), {"research_rounds": 50}),
            (("--search-limit", "0"), {"search_limit": 0}),
            (("--search-limit", "1"), {"search_limit": 1}),
            (("--search-limit", "100"), {"search_limit": 100}),
            (("--draft-words", "1"), {"draft_words": 1}),
            (("--draft-words", "9999"), {"draft_words": 9999}),
            (("--hitl-after-verdict",), {"hitl": True}),
            (("--constraint", "Short"), {"constraints": ["Short"]}),
            (("--constraint", "b", "--constraint", "a", "--constraint", "b"), {"constraints": ["b", "a", "b"]}),
            (("--done-criterion", "Done"), {"criteria": ["Done"]}),
            (("--done-criterion", "z", "--done-criterion", "a"), {"criteria": ["z", "a"]}),
            (("--constraint", "x\ny", "--done-criterion", "a\nb"), {"constraints": ["x\ny"], "criteria": ["a\nb"]}),
            (("--constraint", "Revisión — señal ✓", "--done-criterion", "ñ"),
             {"constraints": ["Revisión — señal ✓"], "criteria": ["ñ"]}),
            (("--constraint", "", "--done-criterion", ""), {"constraints": [""], "criteria": [""]}),
            (("--max-iterations", "3", "--research-rounds", "2", "--search-limit", "5", "--draft-words", "99",
              "--hitl-after-verdict", "--constraint", "c", "--done-criterion", "d"),
             {"max_iterations": 3, "research_rounds": 2, "search_limit": 5, "draft_words": 99, "hitl": True,
              "constraints": ["c"], "criteria": ["d"]}),
        )
        for mode in ("light", "full"):
            for args, want in cells:
                with self.subTest(mode, args=args):
                    self.start("--goal", "G", "--mode", mode, "--mission-id", "m1", *args,
                               mode=mode, mission_id="m1", **want)

    def test_the_defaults_are_the_documented_ones(self):
        # No option given: assert_started expects 2 iterations, 1 research round, no HITL, 3 searches, 250 words.
        self.start("--goal", "G", "--mode", "standard", "--mission-id", "m1", mode="standard", mission_id="m1")

    def test_the_last_value_given_wins(self):
        self.start("--goal", "G", "--mode", "light", "--mission-id", "m1", "--max-iterations", "-1",
                   "--max-iterations", "4", mission_id="m1", max_iterations=4)

    # -- the mission folder and the id -----------------------------------
    def test_the_default_folder_is_relative_to_the_working_folder(self):
        result = self.init_cli("--goal", "G", "--mode", "light", "--mission-id", "m1")
        shown = str(Path(".vegapunk") / "missions" / "m1")
        self.assert_started(result, self.work / ".vegapunk" / "missions" / "m1", mission_id="m1", goal="G",
                            mode="light", shown=shown)
        self.assertEqual(sorted(self.listing(self.work)),
                         [f".vegapunk/missions/m1/{n}" for n in (
                             "contexts/01-punk-03-edison.json", "engine.json", "events.jsonl", "punk-records.json")])

    def test_a_relative_mission_dir_is_shown_as_given(self):
        result = self.init_cli("--goal", "G", "--mode", "light", "--mission-id", "m1", "--mission-dir", "a/b")
        self.assert_started(result, self.work / "a" / "b", mission_id="m1", goal="G", mode="light",
                            shown=str(Path("a/b")))

    def test_mission_dir_wins_over_the_id_for_the_folder(self):
        result = self.init_cli("--goal", "G", "--mode", "light", "--mission-id", "m1", "--mission-dir", str(self.dir))
        self.assert_started(result, self.dir, mission_id="m1", goal="G", mode="light")
        self.assertFalse((self.work / ".vegapunk").exists())

    def test_a_missing_id_becomes_a_utc_time_stamp(self):
        for case, args in (("no id", ()), ("empty id", ("--mission-id", ""))):
            with self.subTest(f"explicit folder, {case}"):
                before = datetime.now(timezone.utc).strftime("mission-%Y%m%d-%H%M%S")
                result = self.init_cli("--goal", "G", "--mode", "light", "--mission-dir", str(self.dir), *args)
                after = datetime.now(timezone.utc).strftime("mission-%Y%m%d-%H%M%S")
                mission_id = result[1]["mission_id"]
                self.assertRegex(mission_id, self.DEFAULT_ID)
                self.assertTrue(before <= mission_id <= after, (before, mission_id, after))
                self.assert_started(result, self.dir, mission_id=mission_id, goal="G", mode="light")
                shutil.rmtree(self.dir)
            with self.subTest(f"default folder, {case}"):
                result = self.init_cli("--goal", "G", "--mode", "light", *args)
                mission_id = result[1]["mission_id"]
                self.assertRegex(mission_id, self.DEFAULT_ID)
                shown = str(Path(".vegapunk") / "missions" / mission_id)
                self.assert_started(result, self.work / ".vegapunk" / "missions" / mission_id,
                                    mission_id=mission_id, goal="G", mode="light", shown=shown)
                shutil.rmtree(self.work / ".vegapunk")

    def test_an_empty_mission_dir_falls_back_to_the_default_folder(self):
        result = self.init_cli("--goal", "G", "--mode", "light", "--mission-id", "m1", "--mission-dir", "")
        self.assert_started(result, self.work / ".vegapunk" / "missions" / "m1", mission_id="m1", goal="G",
                            mode="light", shown=str(Path(".vegapunk") / "missions" / "m1"))

    # -- which error wins ------------------------------------------------
    def test_15_a_missing_goal_file_a_negative_max_iterations_and_a_duplicate_roster_create_nothing(self):
        missing = str(self.root / "missing.txt")
        cells = (
            (("--goal-file", missing, "--mode", "light"), [unreadable_error("goal", missing)]),
            (("--goal", "G", "--mode", "light", "--max-iterations", "-1"), ["max_iterations must be >= 0"]),
            (("--goal", "G", "--mode", "light", "--roster", "punk-01-shaka", "punk-01-shaka"),
             ["roster has duplicate ids"]),
        )
        for args, errors in cells:
            with self.subTest("explicit folder", args=args):
                self.assert_rejected((*args, "--mission-dir", str(self.dir)), errors)
                self.assertFalse(self.dir.exists())
            with self.subTest("default folder", args=args):
                self.assert_rejected((*args, "--mission-id", "m1"), errors)
                self.assertFalse((self.work / ".vegapunk").exists())
            with self.subTest("default folder and id", args=args):
                self.assert_rejected(args, errors)
                self.assertEqual(list(self.work.iterdir()), [])

    def test_every_message(self):
        d = ("--mission-dir", str(self.dir))
        cells = [
            (("--goal", "", "--mode", "light"), [self.EMPTY]),
            (("--goal", "G", "--mode", "light", "--draft-words", "-5"), ["draft_words must be > 0"]),
            (("--goal", "G", "--mode", "light", "--research-rounds", "-3"), ["research_rounds must be >= 1"]),
            (("--goal", "G", "--mode", "light", "--roster", "punk-01-shaka", "punk-07-nobody"),
             ["roster has non-canonical ids: ['punk-07-nobody']"]),
            (("--goal", "G", "--mode", "light", "--roster", "zeta", "punk-01-shaka", "alpha"),
             ["roster has non-canonical ids: ['zeta', 'alpha']"]),
            (("--goal", "G", "--mode", "light", "--roster", "Punk-01-Shaka", "punk-01-shaka"),
             ["roster has non-canonical ids: ['Punk-01-Shaka']"]),
            (("--goal", "G", "--mode", "light", "--roster", "punk-01-shaka", "punk-03-edison", "punk-01-shaka"),
             ["roster has duplicate ids"]),
            (("--goal", "G", "--mode", "light", "--roster", "punk-03-edison", "punk-02-lilith"), [self.SHAKA_RULE]),
            (("--goal", "G", "--mode", "light", "--roster", "punk-03-edison"), [self.SHAKA_RULE]),
        ]
        cells += [(("--goal", "G", "--mode", "light", option, value), [message])
                  for option, value, message in self.OPTION_ERRORS]
        for args, errors in cells:
            with self.subTest(args=args):
                self.assert_rejected((*args, *d), errors)
        with self.subTest("a mission already exists"):
            self.dir.mkdir()
            (self.dir / "punk-records.json").write_text("{}", encoding="utf-8")
            self.assert_rejected(("--goal", "G", "--mode", "light", *d), [f"a mission already exists in {self.dir}"])

    def test_the_checks_do_not_stop_at_the_first_error(self):
        d = ("--mission-dir", str(self.dir))
        everything = ("--goal", " ", "--mode", "light", "--draft-words", "0", "--max-iterations", "-1",
                      "--search-limit", "-1", "--research-rounds", "0", "--roster", "x", "x")
        errors = [self.EMPTY, "draft_words must be > 0", "max_iterations must be >= 0",
                  "search_limit must be >= 0", "research_rounds must be >= 1",
                  "roster has non-canonical ids: ['x', 'x']", "roster has duplicate ids", self.SHAKA_RULE]
        self.assert_rejected((*everything, *d), errors)
        pieces = [("--goal", " "), ("--draft-words", "0"), ("--max-iterations", "-1"), ("--search-limit", "-1"),
                  ("--research-rounds", "0")]
        for drop in range(len(pieces)):  # each check keeps its place when the others fail
            args = ["--mode", "light"] + (["--goal", "G"] if drop == 0 else [])
            for i, piece in enumerate(pieces):
                if i != drop:
                    args += piece
            with self.subTest(without=errors[drop]):
                self.assert_rejected((*args, *d), [e for i, e in enumerate(errors[:5]) if i != drop])
        with self.subTest("roster errors together"):
            self.assert_rejected(("--goal", "G", "--mode", "light", "--roster", "punk-05-atlas", "nobody", "nobody", *d),
                                 ["roster has non-canonical ids: ['nobody', 'nobody']", "roster has duplicate ids",
                                  self.SHAKA_RULE])
        # The existing mission is reported last, after the option errors.
        self.dir.mkdir()
        (self.dir / "punk-records.json").write_text("{}", encoding="utf-8")
        self.assert_rejected((*everything, *d), [*errors, f"a mission already exists in {self.dir}"])
        self.assertEqual(self.listing(self.dir), {"punk-records.json": b"{}"})

    def test_an_unreadable_goal_file_wins_over_every_option_error(self):
        d = ("--mission-dir", str(self.dir))
        bad = ("--draft-words", "0", "--max-iterations", "-1", "--search-limit", "-1", "--research-rounds", "0",
               "--roster", "x", "x")
        for name, path in unreadable_paths(self.root).items():
            message = unreadable_error("goal", path)
            for case, options in (("plain", ()), ("options", bad)):
                with self.subTest(f"{name}, {case}"):
                    self.assert_rejected(("--goal-file", path, "--mode", "light", *options, *d), [message])
        self.dir.mkdir()
        (self.dir / "punk-records.json").write_text("{}", encoding="utf-8")
        missing = str(self.root / "missing.txt")
        self.assert_rejected(("--goal-file", missing, "--mode", "light", *d), [unreadable_error("goal", missing)])

    def test_an_empty_goal_file_is_reported_with_the_option_errors(self):
        empty = self.write_file("empty.txt", b"\n")
        self.assert_rejected(("--goal-file", empty, "--mode", "light", "--max-iterations", "-1",
                              "--mission-dir", str(self.dir)), [self.EMPTY, "max_iterations must be >= 0"])

    def test_argparse_decides_first_what_it_can(self):
        goal = self.write_file("goal.txt", b"G")
        missing = str(self.root / "missing.txt")
        d = ("--mission-dir", str(self.dir))
        cells = {
            "both goals": ("--goal", "G", "--goal-file", goal, "--mode", "light"),
            "both goals, one unreadable": ("--goal", "G", "--goal-file", missing, "--mode", "light"),
            "no goal": ("--mode", "light"),
            "no mode": ("--goal", "G"),
            "unknown mode": ("--goal", "G", "--mode", "huge"),
            "mode in capitals": ("--goal", "G", "--mode", "Light"),
            "unknown option": ("--goal", "G", "--mode", "light", "--nope"),
            "max-iterations not a number": ("--goal", "G", "--mode", "light", "--max-iterations", "two"),
            "research-rounds not a number": ("--goal", "G", "--mode", "light", "--research-rounds", "1.5"),
            "search-limit not a number": ("--goal", "G", "--mode", "light", "--search-limit", ""),
            "draft-words not a number": ("--goal", "G", "--mode", "light", "--draft-words", "x"),
            "roster without ids": ("--goal", "G", "--mode", "light", "--roster"),
            "empty goal and a bad mode": ("--goal", "", "--mode", "huge", "--max-iterations", "-1"),
        }
        for name, args in cells.items():
            with self.subTest(name):
                self.assert_rejected((*args, *d), [self.INVALID])
        code, out, proc = self.init_cli("--goal", "G", "--goal-file", goal, "--mode", "light", *d)
        self.assertIn(b"usage:", proc.stderr)

    # -- the runtime files -----------------------------------------------
    def broken_runtime(self, kind):
        copy = self.root / f"runtime-{kind.replace(' ', '-')}"
        if copy.exists():  # already broken this way
            return copy
        shutil.copytree(VEGAPUNK_DIR, copy, ignore=shutil.ignore_patterns("__pycache__"))
        target = {"missing roles": "roles.json", "corrupt roles": "roles.json", "roles not UTF-8": "roles.json",
                  "missing records schema": "punk-records.schema.json",
                  "corrupt event schema": "event.schema.json"}[kind]
        if kind.startswith("missing"):
            (copy / target).unlink()
        else:
            (copy / target).write_bytes(b"\xff\xfe" if "UTF-8" in kind else b"{ not json")
        return copy

    def test_a_broken_runtime_wins_over_the_goal_and_the_options(self):
        missing = str(self.root / "missing.txt")
        empty = self.write_file("empty.txt", b"")
        for kind in ("missing roles", "corrupt roles", "roles not UTF-8", "missing records schema",
                     "corrupt event schema"):
            copy = self.broken_runtime(kind)
            prefix = f"cannot load schemas/roles.json from {copy} (run generate_agents.py): "
            cases = {
                "valid": ("--goal", "G", "--mode", "light"),
                "goal file missing": ("--goal-file", missing, "--mode", "light"),
                "goal file empty": ("--goal-file", empty, "--mode", "light"),
                "empty goal": ("--goal", "", "--mode", "light"),
                "options and roster": ("--goal", "", "--mode", "light", "--max-iterations", "-1", "--roster", "x"),
            }
            for name, args in cases.items():
                with self.subTest(f"{kind}, {name}"):
                    before = self.listing()
                    code, out, proc = self.init_cli(*args, "--mission-dir", str(self.dir),
                                                    script=copy / "punk_records.py")
                    self.assertEqual((code, list(out), out["ok"], len(out["errors"])),
                                     (1, ["ok", "errors"], False, 1), out)
                    self.assertTrue(out["errors"][0].startswith(prefix), out)
                    self.assertFalse(self.dir.exists())
                    self.assertEqual(self.listing(), before)
        with self.subTest("the message of a missing file"):
            copy = self.broken_runtime("missing roles")
            with self.assertRaises(OSError) as caught:
                (copy / "roles.json").read_text(encoding="utf-8")
            code, out, proc = self.init_cli("--goal", "G", "--mode", "light", "--mission-dir", str(self.dir),
                                            script=copy / "punk_records.py")
            self.assertEqual((code, out), (1, {"ok": False, "errors": [
                f"cannot load schemas/roles.json from {copy} (run generate_agents.py): {caught.exception}"]}))
        with self.subTest("the message of a corrupt file"):
            copy = self.broken_runtime("corrupt roles")
            code, out, proc = self.init_cli("--goal", "G", "--mode", "light", "--mission-dir", str(self.dir),
                                            script=copy / "punk_records.py")
            self.assertEqual(out["errors"], [
                f"cannot load schemas/roles.json from {copy} (run generate_agents.py): "
                "Expecting property name enclosed in double quotes: line 1 column 3 (char 2)"])

    # -- the goal text ---------------------------------------------------
    def test_the_goal_text_of_a_file(self):
        def decode_error(data):
            with self.assertRaises(UnicodeDecodeError) as caught:
                data.decode("utf-8")
            return caught.exception

        cells = (
            ("empty", b"", None), ("blank", b" \t \n", None), ("a line break", b"\n", None),
            ("a CRLF", b"\r\n", None), ("only spaces", b"   ", None), ("a no-break space", "\u00a0".encode(), None),
            ("no final break", b"G", "G"), ("final LF", b"G\n", "G"), ("final CRLF", b"G\r\n", "G"),
            ("two LF", b"G\n\n", "G\n"), ("two CRLF", b"G\r\n\r\n", "G\r\n"), ("LF then CRLF", b"G\n\r\n", "G\n"),
            ("CRLF then LF", b"G\r\n\n", "G\r\n"), ("a lone CR", b"G\r", "G\r"),
            ("inner breaks kept", b"A\n\nB\r\nC\n", "A\n\nB\r\nC"),
            ("spaces around kept", b"  G  \n", "  G  "), ("leading break kept", b"\n  G", "\n  G"),
            ("UTF-8", "café — ñ ✓\n".encode("utf-8"), "café — ñ ✓"),
            ("quotes and backslashes", b'Say "hi" \\ there\n', 'Say "hi" \\ there'),
            ("a leading BOM is not text", b"\xef\xbb\xbfG\n", "G"),
            ("a BOM alone is an empty file", b"\xef\xbb\xbf", None),
            ("a BOM and a break is an empty file", b"\xef\xbb\xbf\n", None),
            ("only the first BOM goes", b"\xef\xbb\xbf\xef\xbb\xbfG", "\ufeffG"),
            ("a BOM inside stays", b"G\xef\xbb\xbfH", "G\ufeffH"),
            ("not UTF-8", b"caf\xe9", ValueError), ("UTF-16", "G".encode("utf-16"), ValueError),
        )
        for name, data, goal in cells:
            path = self.write_file("goal.txt", data)
            where = ("--mode", "light", "--mission-dir", str(self.dir))
            with self.subTest(name):
                if goal is None:
                    self.assert_rejected(("--goal-file", path, *where), [self.EMPTY])
                elif goal is ValueError:
                    self.assert_rejected(("--goal-file", path, *where),
                                         [f"cannot read goal from {path}: {decode_error(data)}"])
                else:
                    result = self.init_cli("--goal-file", path, "--mission-id", "m1", *where)
                    self.assert_started(result, self.dir, mission_id="m1", goal=goal, mode="light")
                    shutil.rmtree(self.dir)

    def test_the_goal_text_of_an_argument(self):
        cells = (
            ("", None), (" ", None), ("\n", None), ("\t\r\n ", None), ("\u00a0", None),
            ("G", "G"), ("G\n", "G\n"), ("G\r\n", "G\r\n"), ("  G  ", "  G  "), ("\nG", "\nG"),
            ("café — ñ ✓", "café — ñ ✓"), ("\ufeffG", "\ufeffG"), ("\ufeff", "\ufeff"),
            ('Say "hi" \\ there', 'Say "hi" \\ there'), ("## Constraints\n- sneaky", "## Constraints\n- sneaky"),
        )
        for text, goal in cells:
            where = ("--mode", "light", "--mission-dir", str(self.dir))
            with self.subTest(repr(text)):
                if goal is None:
                    self.assert_rejected(("--goal", text, *where), [self.EMPTY])
                else:
                    result = self.init_cli("--goal", text, "--mission-id", "m1", *where)
                    self.assert_started(result, self.dir, mission_id="m1", goal=goal, mode="light")
                    shutil.rmtree(self.dir)

    def test_a_goal_file_is_found_from_the_working_folder(self):
        self.write_file("goal.txt", b"From here\n")
        result = self.init_cli("--goal-file", "goal.txt", "--mode", "light", "--mission-id", "m1",
                               "--mission-dir", str(self.dir))
        self.assert_started(result, self.dir, mission_id="m1", goal="From here", mode="light")

    # -- an existing folder ----------------------------------------------
    def test_a_folder_that_exists(self):
        args = ("--goal", "G", "--mode", "light", "--mission-id", "m1", "--mission-dir", str(self.dir))
        message = f"a mission already exists in {self.dir}"
        with self.subTest("empty folder"):
            self.dir.mkdir()
            self.assert_started(self.init_cli(*args), self.dir, mission_id="m1", goal="G", mode="light")
            shutil.rmtree(self.dir)
        with self.subTest("another file in it"):
            self.dir.mkdir()
            (self.dir / "notes.txt").write_text("keep me", encoding="utf-8")
            self.assert_started(self.init_cli(*args), self.dir, mission_id="m1", goal="G", mode="light",
                                extra=("notes.txt",))
            self.assertEqual((self.dir / "notes.txt").read_text(encoding="utf-8"), "keep me")
            shutil.rmtree(self.dir)
        with self.subTest("left-over events and engine files"):
            self.dir.mkdir()
            (self.dir / "events.jsonl").write_text("old\n", encoding="utf-8")
            (self.dir / "engine.json").write_text("old", encoding="utf-8")
            self.assert_started(self.init_cli(*args), self.dir, mission_id="m1", goal="G", mode="light")
            shutil.rmtree(self.dir)
        with self.subTest("a left-over context file is not overwritten"):
            (self.dir / "contexts").mkdir(parents=True)
            (self.dir / "contexts" / "01-punk-03-edison.json").write_text("old", encoding="utf-8")
            code, out, proc = self.init_cli(*args)
            self.assertEqual(code, 0, out)
            self.assertEqual(Path(out["next"]["context_file"]).name, "02-punk-03-edison.json")
            self.assertEqual((self.dir / "contexts" / "01-punk-03-edison.json").read_text(encoding="utf-8"), "old")
            shutil.rmtree(self.dir)
        with self.subTest("a mission is there"):
            self.dir.mkdir()
            (self.dir / "punk-records.json").write_text("{}", encoding="utf-8")
            self.assert_rejected(args, [message])
            self.assertEqual(self.listing(self.dir), {"punk-records.json": b"{}"})
            shutil.rmtree(self.dir)
        with self.subTest("a folder named like the records file"):
            (self.dir / "punk-records.json").mkdir(parents=True)
            self.assert_rejected(args, [message])
            shutil.rmtree(self.dir)
        with self.subTest("a file where the contexts folder goes"):
            self.dir.mkdir()
            (self.dir / "contexts").write_text("x", encoding="utf-8")
            code, out, proc = self.init_cli(*args)
            self.assertEqual((code, list(out), out["ok"], len(out["errors"])), (1, ["ok", "errors"], False, 1))
            self.assertTrue(out["errors"][0].startswith("unexpected error: FileExistsError: "), out)
            # The records are already committed when the context file is written: the mission stays.
            self.assertEqual(sorted(self.listing(self.dir)),
                             ["contexts", "engine.json", "events.jsonl", "punk-records.json"])
            self.assert_rejected(args, [message])
            shutil.rmtree(self.dir)

    def test_the_second_init_in_the_default_folder_names_a_relative_path(self):
        args = ("--goal", "G", "--mode", "light", "--mission-id", "m1")
        self.assertEqual(self.init_cli(*args)[0], 0)
        shown = str(Path(".vegapunk") / "missions" / "m1")
        self.assert_rejected(args, [f"a mission already exists in {shown}"])

    def test_the_same_id_in_another_working_folder_is_another_mission(self):
        other = self.root / "other"
        other.mkdir()
        args = ("--goal", "G", "--mode", "light", "--mission-id", "m1")
        self.assertEqual(self.init_cli(*args)[0], 0)
        self.assert_started(self.init_cli(*args, cwd=other), other / ".vegapunk" / "missions" / "m1",
                            mission_id="m1", goal="G", mode="light", shown=str(Path(".vegapunk") / "missions" / "m1"))


class InitApiTests(Base):
    """punk_core.actions.init_mission called directly, without argparse, does what the CLI does."""

    SATELLITES = InitCommandTests.SATELLITES
    EMPTY = InitCommandTests.EMPTY
    SHAKA_RULE = InitCommandTests.SHAKA_RULE
    init_cli = InitCommandTests.init_cli
    listing = InitCommandTests.listing
    folders = InitCommandTests.folders
    write_file = InitCommandTests.write_file
    broken_runtime = InitCommandTests.broken_runtime
    STAMP = InitCommandTests.STAMP

    def setUp(self):
        super().setUp()
        self.root = Path(self._tmp.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        self.by_cli, self.by_api = (self.root / side / "mission" for side in ("cli", "api"))

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def cli_args(goal, mode, roster=None, constraints=(), done_criteria=(), max_iterations=None,
                 research_rounds=None, hitl_after_verdict=False, search_limit=None, draft_words=None):
        args = ["--goal", goal, "--mode", mode]
        if roster:
            args += ["--roster", *roster]
        for c in constraints:
            args += ["--constraint", c]
        for c in done_criteria:
            args += ["--done-criterion", c]
        for option, value in (("--max-iterations", max_iterations), ("--research-rounds", research_rounds),
                              ("--search-limit", search_limit), ("--draft-words", draft_words)):
            if value is not None:
                args += [option, str(value)]
        return args + (["--hitl-after-verdict"] if hitl_after_verdict else [])

    def call(self, folder, *, runtime_dir=VEGAPUNK_DIR, **kwargs):
        return punk_actions.init_mission(folder, runtime_dir=runtime_dir, **kwargs)

    def comparable_files(self, folder):
        """Every file of the mission, with only the time stamps replaced."""
        return {name: re.sub(rf'("(?:ts|created_at|updated_at)": ?)"{self.STAMP}"', r'\1"<TS>"', data.decode("utf-8"))
                for name, data in self.listing(folder).items()}

    def comparable_response(self, out, folder):
        """The folder and the context hash depend on the run: check them, then replace them."""
        nxt = dict(out["next"])
        path = Path(nxt["context_file"])
        self.assertEqual(path.parent, folder / "contexts")
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), nxt["context_sha256"])
        nxt.update(context_file=path.name, context_sha256="<SHA256>")
        self.assertEqual(out["mission_dir"], str(folder))
        return {**out, "mission_dir": "<DIR>", "next": nxt}

    def assert_same_start(self, cli, api, mission_id="m1"):
        """The CLI and the direct call, each in its own folder, answer and write the same."""
        code, out, proc = self.init_cli(*cli, "--mission-id", mission_id, "--mission-dir", str(self.by_cli))
        self.assertEqual(code, 0, out)
        direct = self.call(self.by_api, mission_id=mission_id, **api)
        self.assertIs(out["ok"], True)
        self.assertIs(direct["ok"], True)
        expected, actual = self.comparable_response(out, self.by_cli), self.comparable_response(direct, self.by_api)
        self.assertEqual(actual, expected)
        self.assertEqual((list(actual), list(actual["next"])), (list(expected), list(expected["next"])))
        self.assertEqual(self.comparable_files(self.by_api), self.comparable_files(self.by_cli))
        for folder in (self.by_cli, self.by_api):
            shutil.rmtree(folder)

    def assert_same_rejection(self, cli, api, *, script=None, runtime_dir=VEGAPUNK_DIR):
        """The direct call raises what the CLI answers, and writes nothing."""
        before = (self.listing(), self.folders())
        code, out, proc = self.init_cli(*cli, "--mission-dir", str(self.by_cli), script=script)
        self.assertEqual((code, out["ok"]), (1, False), out)
        with self.assertRaises(punk_actions.EngineError) as caught:
            self.call(self.by_api, runtime_dir=runtime_dir, mission_id="m1", **api)
        self.assertEqual(caught.exception.errors, out["errors"])
        self.assertEqual((self.listing(), self.folders()), before)
        self.assertFalse(self.by_api.exists())

    def cells(self):
        s = self.SATELLITES
        shaka, lilith, edison, pythagoras, atlas, york = s
        base = lambda **kw: {"goal": "G", "mode": "light", **kw}  # noqa: E731
        return (
            base(), base(mode="standard"), base(mode="full"),
            base(roster=[shaka]), base(mode="standard", roster=[shaka, york]), base(mode="full", roster=[shaka, atlas]),
            base(roster=[shaka, lilith]), base(roster=[pythagoras, shaka]), base(roster=[edison, shaka]),
            base(mode="standard", roster=list(reversed(s))),
            base(max_iterations=0), base(max_iterations=7), base(research_rounds=3), base(search_limit=0),
            base(search_limit=9), base(draft_words=1), base(draft_words=777), base(hitl_after_verdict=True),
            base(constraints=["b", "a"], done_criteria=["z", "a"]),
            base(constraints=["x\ny"], done_criteria=["a\nb"]),
            base(constraints=[""], done_criteria=[""]),
            base(goal="Revisión — señal ✓", constraints=["ñ"]),
            base(goal="G\n"), base(goal="  G  "), base(goal="﻿G"),
            base(mode="standard", max_iterations=3, research_rounds=2, search_limit=5, draft_words=99,
                 hitl_after_verdict=True, constraints=["c"], done_criteria=["d"],
                 roster=[pythagoras, edison, lilith, shaka, atlas]),
        )

    # -- same effects ----------------------------------------------------
    def test_direct_init_equals_the_cli(self):
        for number, cell in enumerate(self.cells()):
            with self.subTest(number, mode=cell["mode"]):
                api = dict(cell)
                self.assert_same_start(self.cli_args(**cell), api)

    def test_a_goal_callable_equals_a_goal_file(self):
        cells = ((b"G", "G"), (b"G\n", "G"), (b"G\r\n", "G"), (b"G\n\n", "G\n"), ("café — ñ\n".encode(), "café — ñ"),
                 (b"\xef\xbb\xbfG\n", "G"), (b"  G  ", "  G  "))
        for data, text in cells:
            path = self.write_file("goal.txt", data)
            with self.subTest(data):
                self.assert_same_start(["--goal-file", path, "--mode", "standard"], {"goal": lambda: text, "mode": "standard"})

    def test_the_default_id_and_folder_equal_the_cli(self):
        code, out, proc = self.init_cli("--goal", "G", "--mode", "full")
        self.assertEqual(code, 0, out)
        mission_id = out["mission_id"]
        direct = self.call(self.root / "api" / "mission", mission_id=mission_id, goal="G", mode="full")
        folder = self.work / ".vegapunk" / "missions" / mission_id
        expected = {**self.comparable_response({**out, "mission_dir": str(folder)}, folder), "mission_id": "<ID>"}
        actual = {**self.comparable_response(direct, self.root / "api" / "mission"), "mission_id": "<ID>"}
        self.assertEqual(actual, expected)
        files = lambda folder: {k: v.replace(mission_id, "<ID>") for k, v in self.comparable_files(folder).items()}  # noqa: E731
        self.assertEqual(files(self.root / "api" / "mission"), files(folder))

    def test_the_defaults_of_the_direct_call_are_the_ones_of_the_cli(self):
        parsed = punk_records.build_parser().parse_args(["init", "--goal", "G", "--mode", "light"])
        defaults = {name: p.default for name, p in inspect.signature(punk_actions.init_mission).parameters.items()}
        self.assertEqual(defaults["max_iterations"], parsed.max_iterations)
        self.assertEqual(defaults["research_rounds"], parsed.research_rounds)
        self.assertEqual(defaults["search_limit"], parsed.search_limit)
        self.assertEqual(defaults["draft_words"], parsed.draft_words)
        self.assertEqual(defaults["max_rework_cycles"], parsed.max_rework_cycles)
        self.assertEqual(defaults["hitl_after_verdict"], parsed.hitl_after_verdict)
        self.assertEqual(defaults["roster"], parsed.roster)
        self.assertEqual(list(defaults["constraints"] or []), list(parsed.constraint or []))
        self.assertEqual(list(defaults["done_criteria"] or []), list(parsed.done_criterion or []))
        self.assertEqual((defaults["max_iterations"], defaults["research_rounds"], defaults["search_limit"],
                          defaults["draft_words"], defaults["hitl_after_verdict"]), (2, 1, 3, 250, False))

    # -- same rejections -------------------------------------------------
    def test_direct_init_rejects_like_the_cli(self):
        shaka, lilith, edison = self.SATELLITES[:3]
        bad = {"draft_words": 0, "max_iterations": -1, "search_limit": -1, "research_rounds": 0}
        cells = (
            {"goal": "", "mode": "light"}, {"goal": " \n", "mode": "light"}, {"goal": " ", "mode": "light"},
            {"goal": "G", "mode": "light", "draft_words": 0}, {"goal": "G", "mode": "light", "draft_words": -5},
            {"goal": "G", "mode": "light", "max_iterations": -1}, {"goal": "G", "mode": "light", "search_limit": -1},
            {"goal": "G", "mode": "light", "research_rounds": 0}, {"goal": "G", "mode": "light", "research_rounds": -3},
            {"goal": "G", "mode": "light", "roster": [shaka, "punk-07-nobody"]},
            {"goal": "G", "mode": "light", "roster": ["zeta", shaka, "alpha"]},
            {"goal": "G", "mode": "light", "roster": [shaka, edison, shaka]},
            {"goal": "G", "mode": "light", "roster": [edison, lilith]},
            {"goal": "G", "mode": "light", "roster": [edison]},
            {"goal": "", "mode": "light", **bad, "roster": ["x", "x"]},
            {"goal": "G", "mode": "light", **bad, "roster": [edison, edison]},
        )
        for number, cell in enumerate(cells):
            with self.subTest(number):
                self.assert_same_rejection(self.cli_args(**cell), cell)
                if isinstance(cell["goal"], str):  # the same text as a callable
                    self.assert_same_rejection(self.cli_args(**cell), {**cell, "goal": lambda cell=cell: cell["goal"]})

    def test_direct_init_rejects_an_existing_mission_like_the_cli(self):
        for folder in (self.by_cli, self.by_api):
            folder.mkdir(parents=True)
            (folder / "punk-records.json").write_text("{}", encoding="utf-8")
        code, out, proc = self.init_cli(*self.cli_args("G", "light"), "--mission-dir", str(self.by_cli))
        self.assertEqual((code, out), (1, {"ok": False, "errors": [f"a mission already exists in {self.by_cli}"]}))
        for goal in ("G", lambda: "G"):
            with self.assertRaises(punk_actions.EngineError) as caught:
                self.call(self.by_api, mission_id="m1", goal=goal, mode="light")
            self.assertEqual(caught.exception.errors, [f"a mission already exists in {self.by_api}"])
            self.assertEqual(self.listing(self.by_api), {"punk-records.json": b"{}"})

    def test_direct_init_rejects_a_broken_runtime_like_the_cli(self):
        for kind in ("missing roles", "corrupt roles", "roles not UTF-8", "missing records schema",
                     "corrupt event schema"):
            copy = self.broken_runtime(kind)
            with self.subTest(kind):
                self.assert_same_rejection(self.cli_args("G", "light"), {"goal": "G", "mode": "light"},
                                           script=copy / "punk_records.py", runtime_dir=copy)

    # -- when the goal callable runs -------------------------------------
    def test_a_goal_callable_runs_once_after_the_runtime_loads(self):
        calls = []

        def source(text="G"):
            def read():
                calls.append(None)
                return text
            return read

        def unreadable():
            calls.append(None)
            raise punk_actions.EngineError("cannot read goal from x: boom")

        def forbidden():
            calls.append(None)
            raise AssertionError("the goal must not be read")

        def rejected(goal, expected, **kwargs):
            calls.clear()
            files, folders = self.listing(), self.folders()
            with self.assertRaises(punk_actions.EngineError) as caught:
                self.call(self.by_api, mission_id="m1", goal=goal, mode="light", **kwargs)
            self.assertEqual(caught.exception.errors, expected)
            self.assertEqual(len(calls), 1)
            self.assertEqual((self.listing(), self.folders()), (files, folders))

        with self.subTest("broken runtime"):
            copy = self.broken_runtime("missing roles")
            for goal in (forbidden, unreadable, source("")):
                calls.clear()
                with self.assertRaises(punk_actions.EngineError) as caught:
                    self.call(self.by_api, runtime_dir=copy, mission_id="m1", goal=goal, mode="light",
                              draft_words=0, roster=["x"])
                self.assertEqual(len(caught.exception.errors), 1)
                self.assertTrue(caught.exception.errors[0].startswith(
                    f"cannot load schemas/roles.json from {copy} (run generate_agents.py): "))
                self.assertEqual(calls, [])
            self.assertFalse(self.by_api.exists())
        with self.subTest("an unreadable goal wins over the option errors"):
            rejected(unreadable, ["cannot read goal from x: boom"], draft_words=0, max_iterations=-1, roster=["x", "x"])
        with self.subTest("an empty goal is listed with the option errors"):
            rejected(source(""), [self.EMPTY, "draft_words must be > 0"], draft_words=0)
            rejected(source(" \n"), [self.EMPTY])
        with self.subTest("invalid options"):
            rejected(source(), ["max_iterations must be >= 0"], max_iterations=-1)
            rejected(source(), ["roster has duplicate ids"], roster=[self.SATELLITES[0], self.SATELLITES[0]])
        with self.subTest("an existing mission"):
            self.by_api.mkdir(parents=True)
            (self.by_api / "punk-records.json").write_text("{}", encoding="utf-8")
            rejected(source(), [f"a mission already exists in {self.by_api}"])
            shutil.rmtree(self.by_api)
        with self.subTest("a valid start reads the goal exactly once"):
            calls.clear()
            out = self.call(self.by_api, mission_id="m1", goal=source("From the callable."), mode="light")
            self.assertEqual(len(calls), 1)
            self.assertEqual(out["mission_id"], "m1")
            doc = json.loads((self.by_api / "punk-records.json").read_text(encoding="utf-8"))
            self.assertEqual(doc["mission"]["goal"], "From the callable.")
            self.assertTrue(doc["records"][0]["content"].startswith("## Outcome\nFrom the callable.\n\n"))

    def test_a_goal_str_is_never_stripped_or_decoded(self):
        for text in ("G\n", "  G  ", "﻿G", "G\r\n"):
            with self.subTest(repr(text)):
                self.call(self.by_api, mission_id="m1", goal=text, mode="light")
                doc = json.loads((self.by_api / "punk-records.json").read_text(encoding="utf-8"))
                self.assertEqual(doc["mission"]["goal"], text)
                shutil.rmtree(self.by_api)


class CoreGuardBase(OpsBase):
    """Invalid arguments of the core (mode, decision, flag refs, pause kind) raise one clear EngineError."""

    prepare = DecideTests.prepare

    def tree(self, folder):
        """Every file (by hash) and every folder under `folder`; "absent" if it does not exist."""
        folder = Path(folder)
        if not folder.exists():
            return "absent"
        return {
            "files": {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in sorted(folder.rglob("*")) if p.is_file()},
            "dirs": [p.relative_to(folder).as_posix() for p in sorted(folder.rglob("*")) if p.is_dir()],
        }

    def assert_rejected(self, folder, call, errors):
        """`call()` raises EngineError(errors) and leaves the folder byte for byte as it was."""
        before = self.tree(folder)
        with self.assertRaises(punk_actions.EngineError) as caught:
            call()
        self.assertEqual(caught.exception.errors, errors)
        self.assertEqual(self.tree(folder), before)


class InitModeGuardTests(CoreGuardBase):
    UNKNOWN = "unknown mode 'bogus'; valid: light, standard, full"

    def call(self, folder, **kwargs):
        kwargs = {"mission_id": "m1", "goal": "A goal.", "mode": "bogus", **kwargs}
        return punk_actions.init_mission(folder, runtime_dir=VEGAPUNK_DIR, **kwargs)

    def test_an_unknown_mode_is_rejected_and_no_folder_is_created(self):
        fresh = Path(self._tmp.name) / "fresh"
        for roster in (None, ["punk-01-shaka"], ["punk-03-edison", "punk-01-shaka"]):
            with self.subTest(roster=roster):
                self.assert_rejected(fresh, lambda: self.call(fresh, roster=roster), [self.UNKNOWN])
                self.assertFalse(fresh.exists())

    def test_the_message_names_the_value_received(self):
        fresh = Path(self._tmp.name) / "fresh"
        for mode, shown in (("Light", "'Light'"), ("", "''"), (None, "None")):
            with self.subTest(mode=mode):
                self.assert_rejected(fresh, lambda: self.call(fresh, mode=mode),
                                     [f"unknown mode {shown}; valid: light, standard, full"])

    def test_an_existing_mission_is_left_as_it_was(self):
        self.init("light")
        self.assert_rejected(self.dir, lambda: self.call(self.dir),
                             [self.UNKNOWN, f"a mission already exists in {self.dir}"])

    def test_an_existing_empty_folder_stays_empty(self):
        empty = Path(self._tmp.name) / "empty"
        empty.mkdir()
        self.assert_rejected(empty, lambda: self.call(empty), [self.UNKNOWN])
        self.assertEqual(list(empty.iterdir()), [])

    def test_the_mode_error_joins_the_other_option_errors_in_order(self):
        fresh = Path(self._tmp.name) / "fresh"
        self.assert_rejected(
            fresh, lambda: self.call(fresh, goal=" ", draft_words=0, research_rounds=0),
            ["the goal must not be empty", "draft_words must be > 0", "research_rounds must be >= 1",
             self.UNKNOWN])

    def test_a_broken_runtime_and_an_unreadable_goal_still_win(self):
        fresh = Path(self._tmp.name) / "fresh"
        empty_runtime = Path(self._tmp.name) / "no-runtime"
        empty_runtime.mkdir()
        with self.assertRaises(punk_actions.EngineError) as caught:
            punk_actions.init_mission(fresh, runtime_dir=empty_runtime, mission_id="m1", goal="g", mode="bogus")
        self.assertTrue(caught.exception.errors[0].startswith("cannot load schemas/roles.json from "))

        def unreadable():
            raise punk_actions.EngineError("cannot read goal from x")

        self.assert_rejected(fresh, lambda: self.call(fresh, goal=unreadable), ["cannot read goal from x"])
        self.assertFalse(fresh.exists())

    def test_every_valid_mode_still_starts_with_its_default_roster(self):
        expected = {
            "light": ["punk-03-edison", "punk-01-shaka"],
            "standard": ["punk-04-pythagoras", "punk-03-edison", "punk-02-lilith", "punk-01-shaka"],
            "full": ["punk-01-shaka", "punk-02-lilith", "punk-03-edison", "punk-04-pythagoras",
                     "punk-05-atlas", "punk-06-york"],
        }
        for mode, roster in expected.items():
            with self.subTest(mode=mode):
                folder = Path(self._tmp.name) / mode
                out = self.call(folder, mode=mode)
                self.assertIs(out["ok"], True)
                doc = json.loads((folder / "punk-records.json").read_text(encoding="utf-8"))
                self.assertEqual((doc["mission"]["mode"], doc["mission"]["roster"]), (mode, roster))
                self.assertEqual((doc["state"]["status"], len(doc["records"])), ("active", 1))
                first = json.loads((folder / "events.jsonl").read_text(encoding="utf-8").split("\n")[0])
                self.assertEqual((first["type"], first["payload"]), ("mission_started", {"mode": mode, "roster": roster}))


class DecideDecisionGuardTests(CoreGuardBase):
    DECISIONS = "reactivate, incomplete, close, rework"
    PAUSED = ("refusal pause", "reactivation used", "ops_not_ready pause")

    def unknown(self, decision):
        return f"unknown decision {decision!r}; valid: {self.DECISIONS}"

    def call(self, folder, **kwargs):
        return punk_actions.decide(folder, runtime_dir=VEGAPUNK_DIR, **kwargs)

    def test_an_unknown_decision_is_rejected_at_every_pause_with_every_option(self):
        reason_file = {"reason": "r", "reason_from_file": True}
        for state in self.PAUSED:
            self.prepare(state)
            for decision in ("bogus", "Close", ""):
                for given in ({}, {"note": "n"}, {"reason": "r"}, reason_file, {"note": "n", "reason": "r"}):
                    with self.subTest(state, decision=decision, given=sorted(given)):
                        self.assert_rejected(self.dir, lambda: self.call(self.dir, decision=decision, **given),
                                             [self.unknown(decision)])

    def test_an_unknown_decision_with_a_reason_no_longer_ends_the_mission(self):
        self.prepare("refusal pause")
        self.assert_rejected(self.dir, lambda: self.call(self.dir, decision="bogus", reason="Enough."),
                             [self.unknown("bogus")])
        self.assertEqual(self.doc()["state"]["status"], "active")

    def test_an_unknown_decision_reads_no_file(self):
        def forbidden():
            raise AssertionError("the file must not be read")

        self.prepare("refusal pause")
        self.assert_rejected(self.dir, lambda: self.call(self.dir, decision="bogus", note=forbidden),
                             [self.unknown("bogus")])
        self.assert_rejected(
            self.dir, lambda: self.call(self.dir, decision="bogus", reason=forbidden, reason_from_file=True),
            [self.unknown("bogus")])

    def test_the_errors_that_won_before_still_win(self):
        self.prepare("no mission")
        with self.assertRaises(punk_actions.EngineError) as caught:
            self.call(self.dir, decision="bogus")
        self.assertTrue(caught.exception.errors[0].startswith(f"cannot load mission from {self.dir}"))
        for state, message in (("active", DecideTests.NOT_PAUSED), ("approval pause", DecideTests.NOT_PAUSED),
                               ("completed", "mission is already completed"),
                               ("aborted", "mission is already aborted")):
            with self.subTest(state):
                self.prepare(state)
                self.assert_rejected(self.dir, lambda: self.call(self.dir, decision="bogus", reason="r"), [message])

    def test_each_valid_decision_still_does_what_it_did(self):
        self.prepare("refusal pause", "reactivate")
        paused = self.doc()["state"]["phase"]
        out = self.call(self.dir, decision="reactivate", note="Go on.")
        self.assertIs(out["ok"], True)
        doc = self.doc()
        self.assertEqual((doc["state"]["status"], doc["state"]["phase"]), ("active", paused))
        note = doc["records"][-1]
        self.assertEqual((note["author"], note["type"], note["content"], note["refs"]),
                         ("stella", "note", "Go on.", ["r-002"]))
        self.assertEqual([(e["type"], e["actor"]) for e in self.events()[-3:]],
                         [("hitl_resolved", "stella"), ("record_written", "stella"),
                          ("satellite_activated", "punk-03-edison")])
        self.assertEqual(self.events()[-3]["payload"], {"decision": "reactivate"})

        self.prepare("refusal pause", "incomplete")
        self.assertIs(self.call(self.dir, decision="incomplete", reason="Enough.")["ok"], True)
        doc = self.doc()
        self.assertEqual((doc["state"]["status"], doc["state"]["phase"]), ("incomplete", "INCOMPLETE"))
        self.assertEqual([(e["type"], e["actor"], e["payload"]) for e in self.events()[-3:]],
                         [("hitl_resolved", "stella", {"decision": "incomplete"}),
                          ("phase_changed", "system", {"from": "IDEATION", "to": "INCOMPLETE"}),
                          ("mission_incomplete", "system", {"reason": "Enough."})])

        self.prepare("ops_not_ready pause", "close")
        self.assertIs(self.call(self.dir, decision="close")["ok"], True)
        doc = self.doc()
        self.assertEqual((doc["state"]["status"], doc["state"]["phase"]), ("completed", "COMPLETED"))
        self.assertEqual([(e["type"], e["actor"], e["payload"]) for e in self.events()[-3:]],
                         [("hitl_resolved", "stella", {"decision": "close"}),
                          ("phase_changed", "system", {"from": "OPERATIONS", "to": "COMPLETED"}),
                          ("mission_completed", "system", {})])

        self.prepare("ops_not_ready pause", "ops-incomplete")
        self.assertIs(self.call(self.dir, decision="incomplete", reason="Not ready.")["ok"], True)
        self.assertEqual(self.doc()["state"]["status"], "incomplete")
        self.assertEqual(self.events()[-1]["payload"]["reason"], "Not ready.")


class FlagRefsGuardTests(CoreGuardBase):
    EMPTY = "flag refs must not be empty"

    def call(self, folder, **kwargs):
        kwargs = {"text": "Suspect.", "refs": [], **kwargs}
        return punk_actions.record_flag(folder, runtime_dir=VEGAPUNK_DIR, **kwargs)

    def test_a_flag_without_refs_is_rejected_and_writes_nothing(self):
        for state in ("active", "refusal pause", "approval pause", "ops_not_ready pause"):
            self.prepare(state)
            for refs in ([], (), None):
                with self.subTest(state, refs=refs):
                    self.assert_rejected(self.dir, lambda: self.call(self.dir, refs=refs), [self.EMPTY])

    def test_the_errors_that_won_before_still_win(self):
        self.prepare("no mission")
        with self.assertRaises(punk_actions.EngineError) as caught:
            self.call(self.dir)
        self.assertTrue(caught.exception.errors[0].startswith(f"cannot load mission from {self.dir}"))
        for state in ("completed", "aborted"):
            self.prepare(state)
            self.assert_rejected(self.dir, lambda: self.call(self.dir),
                                 [f"mission is {state}; flags can no longer be recorded"])
        self.prepare("active")
        self.assert_rejected(self.dir, lambda: self.call(self.dir, text=" "), ["flag text must not be empty"])
        self.assert_rejected(self.dir, lambda: self.call(self.dir, refs=[], text=lambda: "  "),
                             ["flag text must not be empty"])
        self.assert_rejected(self.dir, lambda: self.call(self.dir, refs=["r-099"]), ["ref 'r-099' does not exist"])

    def test_a_flag_with_a_ref_and_a_note_without_refs_still_work(self):
        self.prepare("active")
        out = self.call(self.dir, refs=["r-001"])
        self.assertEqual(out["record_id"], "r-002")
        flag = self.doc()["records"][-1]
        self.assertEqual((flag["author"], flag["type"], flag["content"], flag["refs"]),
                         ("stella", "flag", "Suspect.", ["r-001"]))
        out = punk_actions.record_note(self.dir, runtime_dir=VEGAPUNK_DIR, text="Just a note.", refs=[])
        self.assertEqual(out["record_id"], "r-003")
        note = self.doc()["records"][-1]
        self.assertEqual((note["type"], note["content"], note["refs"]), ("note", "Just a note.", []))


class ReactivatePauseKindGuardTests(CoreGuardBase):
    UNKNOWN = "unknown pause kind 'weird'; valid: approval, refusal, ops_not_ready"

    def call(self, folder, **kwargs):
        kwargs = {"decision": "reactivate", "note": "Go on.", **kwargs}
        return punk_actions.decide(folder, runtime_dir=VEGAPUNK_DIR, **kwargs)

    def tamper(self, kind="weird", **payload):
        """Append a pause of the given kind to the events, as a hand edit of events.jsonl would."""
        path = self.dir / "events.jsonl"
        lines = [line for line in path.read_text(encoding="utf-8").split("\n") if line]
        last = json.loads(lines[-1])
        event = {"ts": last["ts"], "mission_id": last["mission_id"], "seq": last["seq"] + 1,
                 "type": "hitl_requested", "actor": "system", "payload": {"kind": kind, "reason": "r", **payload}}
        path.write_bytes(("\n".join(lines + [json.dumps(event, separators=(",", ":"))]) + "\n").encode("utf-8"))

    def test_reactivating_at_an_unknown_pause_kind_is_rejected_and_writes_nothing(self):
        for payload in ({}, {"record_id": "r-001"}):
            with self.subTest(payload):
                self.prepare("active", f"weird-{len(payload)}")
                self.tamper(**payload)
                self.assert_rejected(self.dir, lambda: self.call(self.dir), [self.UNKNOWN])

    def test_the_message_names_the_kind_received(self):
        self.prepare("active")
        self.tamper("Refusal")
        self.assert_rejected(self.dir, lambda: self.call(self.dir),
                             ["unknown pause kind 'Refusal'; valid: approval, refusal, ops_not_ready"])

    def test_the_errors_that_won_before_still_win(self):
        self.prepare("active")
        self.tamper()
        self.assert_rejected(self.dir, lambda: self.call(self.dir, note=" "), [DecideTests.EMPTY_NOTE])
        self.assert_rejected(self.dir, lambda: self.call(self.dir, note=None), [DecideTests.EMPTY_NOTE])
        self.assert_rejected(self.dir, lambda: self.call(self.dir, decision="close", note="n"),
                             [DecideTests.NOTE_ONLY])

    def test_the_known_pause_kinds_answer_as_before(self):
        self.prepare("approval pause")
        self.assert_rejected(self.dir, lambda: self.call(self.dir), [DecideTests.NOT_PAUSED])
        self.prepare("ops_not_ready pause")
        self.assert_rejected(self.dir, lambda: self.call(self.dir), [DecideTests.REACTIVATE_AT_OPS])
        self.prepare("reactivation used")
        self.assert_rejected(self.dir, lambda: self.call(self.dir), [DecideTests.USED])
        self.prepare("refusal pause")
        self.assertIs(self.call(self.dir)["ok"], True)
        self.assertEqual(self.doc()["records"][-1]["content"], "Go on.")


class MissionIdGuardTests(CoreGuardBase):
    """--mission-id must be one folder name under .vegapunk/missions, the same rule init applies to an id."""

    PATTERN = "^[A-Za-z0-9][A-Za-z0-9._-]*$"
    MISSION_ID = "mission-20261127-130136"
    # None: no mission can be put there (the empty id) or is safe to put there ("C:x" is relative to a drive).
    BAD = ("", "..", "../x", "a/b", "a\\b", None, "C:x")
    COMMANDS = {
        "append": (("--draft-file", "-"), "[]"),
        "note": (("--text", "t"), None),
        "flag": (("--text", "t", "--refs", "r-001"), None),
        "approve": ((), None),
        "decide": (("--decision", "close"), None),
        "abort": (("--reason", "x"), None),
        "fail": (("--reason", "x"), None),
        "status": ((), None),
        "show": (("r-001",), None),
        "report": ((), None),
        "timeline": ((), None),
        "sources": ((), None),
        "context": ((), None),
    }

    def message(self, mission_id):
        return f"invalid --mission-id {mission_id!r}: expected a single folder name matching {self.PATTERN}"

    def cli(self, cwd, *args, stdin=None):
        proc = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], cwd=cwd, input=stdin,
                              capture_output=True, text=True, encoding="utf-8")
        try:
            return proc.returncode, json.loads(proc.stdout)
        except ValueError:
            self.fail(f"stdout is not JSON: {proc.stdout!r} / stderr: {proc.stderr!r}")

    def bad_ids(self):
        absolute = str(Path(self._tmp.name) / "abs")
        return [mid if mid is not None else absolute for mid in self.BAD]

    def test_resolve_dir_rejects_what_is_not_a_single_folder_name(self):
        import argparse

        for mission_id in ("", "..", ".", "../x", "a/b", "a\\b", "C:x", "C:\\x", "/x", str(Path(self._tmp.name) / "abs"),
                           ".hidden", "-x", "a b", "a\nb"):
            with self.subTest(mission_id):
                with self.assertRaises(punk_actions.EngineError) as caught:
                    punk_records.resolve_dir(argparse.Namespace(mission_dir=None, mission_id=mission_id))
                self.assertEqual(caught.exception.errors, [self.message(mission_id)])

    def test_resolve_dir_accepts_the_ids_init_accepts(self):
        import argparse

        for mission_id in (self.MISSION_ID, "m1", "M-1", "m_1.0-x", "0", "a..b"):
            with self.subTest(mission_id):
                self.assertEqual(punk_records.resolve_dir(argparse.Namespace(mission_dir=None, mission_id=mission_id)),
                                 Path(".vegapunk") / "missions" / mission_id)
        with self.assertRaises(punk_actions.EngineError) as caught:  # no id at all: the old message
            punk_records.resolve_dir(argparse.Namespace(mission_dir=None, mission_id=None))
        self.assertEqual(caught.exception.errors, ["pass --mission-dir or --mission-id"])

    def test_resolve_dir_ignores_the_id_when_a_folder_is_given(self):
        import argparse

        self.assertEqual(punk_records.resolve_dir(argparse.Namespace(mission_dir="some/dir", mission_id="..")),
                         Path("some/dir"))

    def test_every_command_rejects_a_bad_id_before_touching_anything(self):
        cwd = Path(self._tmp.name)
        self.assertEqual(self.cli(cwd, "init", "--mission-id", self.MISSION_ID, "--goal", "g", "--mode", "light")[0], 0)
        before = self.tree(cwd)
        for command, (args, stdin) in self.COMMANDS.items():
            for mission_id in ("..", "a/b"):
                with self.subTest(command, mission_id=mission_id):
                    code, out = self.cli(cwd, command, *args, "--mission-id", mission_id, stdin=stdin)
                    self.assertEqual(code, 1, out)
                    self.assertEqual(out, {"ok": False, "errors": [self.message(mission_id)]})
        self.assertEqual(self.tree(cwd), before)

    def test_a_bad_id_never_reaches_a_mission_outside_the_missions_folder(self):
        """In HEAD each of these ids made `note` write into a mission found through the path."""
        cwd = Path(self._tmp.name)
        for number, (given, mission_id) in enumerate(zip(self.BAD, self.bad_ids())):
            with self.subTest(mission_id):
                where = cwd / f"case-{number}"
                where.mkdir()
                target = None  # where the old code looked for the mission
                if given is None:  # the absolute path
                    target = Path(mission_id)
                elif given not in ("", "C:x"):  # nothing can be planted for these two
                    target = where / ".vegapunk" / "missions" / mission_id
                if target is not None:
                    code, out = self.cli(where, "init", "--mission-dir", str(target), "--mission-id", "planted",
                                         "--goal", "g", "--mode", "light")
                    self.assertEqual(code, 0, out)
                before = {t: self.tree(t) for t in (target, where) if t is not None}
                code, out = self.cli(where, "note", "--text", "hello", "--mission-id", mission_id)
                self.assertEqual(code, 1, out)
                self.assertEqual(out, {"ok": False, "errors": [self.message(mission_id)]})
                self.assertEqual({t: self.tree(t) for t in before}, before)

    def test_a_valid_id_works_as_before(self):
        cwd = Path(self._tmp.name)
        code, out = self.cli(cwd, "init", "--mission-id", self.MISSION_ID, "--goal", "g", "--mode", "light")
        self.assertEqual((code, out["ok"], out["mission_id"]), (0, True, self.MISSION_ID))
        self.assertTrue((cwd / ".vegapunk" / "missions" / self.MISSION_ID / "punk-records.json").is_file())
        code, out = self.cli(cwd, "status", "--mission-id", self.MISSION_ID)
        self.assertEqual((code, out["ok"], out["mission_id"], out["phase"], out["status"]),
                         (0, True, self.MISSION_ID, "IDEATION", "active"))
        code, out = self.cli(cwd, "note", "--text", "hello", "--mission-id", self.MISSION_ID)
        self.assertEqual((code, out["ok"], out["record_id"]), (0, True, "r-002"))

    def test_a_valid_id_without_a_mission_gives_the_usual_error(self):
        cwd = Path(self._tmp.name)
        code, out = self.cli(cwd, "status", "--mission-id", "nope")
        self.assertEqual((code, out["ok"]), (1, False))
        self.assertEqual(len(out["errors"]), 1)
        self.assertTrue(out["errors"][0].startswith("cannot load mission from "), out)
        self.assertIn("nope", out["errors"][0])
        self.assertFalse((cwd / ".vegapunk").exists())

    def test_the_rule_is_the_one_init_applies(self):
        """An id init refuses is refused by every other command, and the other way round for these ids."""
        cwd = Path(self._tmp.name)
        for number, mission_id in enumerate(("m1", "a..b", "m_1.0-x", "..", "a/b", ".x", "a b", "-")):
            with self.subTest(mission_id):
                where = cwd / f"c{number}"
                where.mkdir()
                init_code, _ = self.cli(where, "init", "--mission-id", mission_id, "--goal", "g", "--mode", "light")
                code, out = self.cli(where, "status", "--mission-id", mission_id)
                if init_code == 0:
                    self.assertEqual((code, out["ok"]), (0, True))
                else:
                    self.assertEqual((code, out["ok"]), (1, False))


class NextLinearTests(unittest.TestCase):
    """Mission.next_linear skips inactive phases and stays on COMPLETED once there."""

    def mission(self, mode, hitl_after_verdict):
        roles = json.loads((VEGAPUNK_DIR / "roles.json").read_text(encoding="utf-8"))
        doc = {"mission": {"roster": list(punk_protocol.DEFAULT_ROSTERS[mode])}}
        engine = {"hitl_after_verdict": hitl_after_verdict}
        return punk_mission.Mission(Path("unused"), doc, [], engine, roles)

    def test_completed_is_its_own_successor(self):
        for mode in ("light", "standard", "full"):
            for hitl in (False, True):
                with self.subTest(mode=mode, hitl_after_verdict=hitl):
                    self.assertEqual(self.mission(mode, hitl).next_linear("COMPLETED"), "COMPLETED")

    def test_sequence_for_each_roster(self):
        light = ["DEFINED", "IDEATION", "VERDICT"]
        standard = ["DEFINED", "RESEARCH", "IDEATION", "CRITIQUE", "VERDICT"]
        full = ["DEFINED", "RESEARCH", "IDEATION", "CRITIQUE", "VERDICT", "HITL_APPROVAL",
                "EXECUTION", "OPERATIONS"]
        expected = {
            ("light", False): light + ["COMPLETED", "COMPLETED"],
            ("light", True): light + ["HITL_APPROVAL", "COMPLETED", "COMPLETED"],
            ("standard", False): standard + ["COMPLETED", "COMPLETED"],
            ("standard", True): standard + ["HITL_APPROVAL", "COMPLETED", "COMPLETED"],
            ("full", False): full + ["COMPLETED", "COMPLETED"],
            ("full", True): full + ["COMPLETED", "COMPLETED"],
        }
        for (mode, hitl), phases in expected.items():
            with self.subTest(mode=mode, hitl_after_verdict=hitl):
                m = self.mission(mode, hitl)
                walked = ["DEFINED"]
                for _ in range(len(phases) - 1):
                    walked.append(m.next_linear(walked[-1]))
                self.assertEqual(walked, phases)


class ChoiceSourceTests(unittest.TestCase):
    """The valid modes, decisions and pause kinds have one source: punk_core.protocol."""

    @staticmethod
    def schema_enum(name, *path):
        node = json.loads((VEGAPUNK_DIR / name).read_text(encoding="utf-8"))
        for key in path:
            node = node[key]
        return node["enum"]

    @staticmethod
    def cli_choices(command, option):
        parser = punk_records.build_parser()
        subparsers = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
        return next(a.choices for a in subparsers.choices[command]._actions if option in a.option_strings)

    def test_constants_match_the_schema_enums(self):
        records_mode = self.schema_enum("punk-records.schema.json", "properties", "mission", "properties", "mode")
        event_mode = self.schema_enum("event.schema.json", "allOf", 0, "then", "properties", "payload", "properties", "mode")
        self.assertEqual(list(punk_protocol.MODES), records_mode)
        self.assertEqual(list(punk_protocol.MODES), event_mode)
        pause_kinds = self.schema_enum(
            "event.schema.json", "allOf", 4, "then", "properties", "payload", "properties", "kind"
        )
        self.assertEqual(list(punk_protocol.PAUSE_KINDS), pause_kinds)
        # hitl_resolved also records the outcomes of approve and abort; decide takes the rest.
        resolved = self.schema_enum(
            "event.schema.json", "allOf", 5, "then", "properties", "payload", "properties", "decision"
        )
        self.assertEqual(["approved", "aborted"], [d for d in resolved if d not in punk_protocol.DECISIONS])
        self.assertEqual(list(punk_protocol.DECISIONS), [d for d in resolved if d in punk_protocol.DECISIONS])

    def test_values_and_order(self):
        self.assertEqual(punk_protocol.MODES, ("light", "standard", "full"))
        self.assertEqual(punk_protocol.DECISIONS, ("reactivate", "incomplete", "close", "rework"))
        self.assertEqual(punk_protocol.PAUSE_KINDS, ("approval", "refusal", "ops_not_ready"))

    def test_cli_choices_are_the_constants_in_the_same_order(self):
        self.assertEqual(list(self.cli_choices("init", "--mode")), ["light", "standard", "full"])
        self.assertEqual(list(self.cli_choices("init", "--mode")), list(punk_protocol.MODES))
        self.assertEqual(list(self.cli_choices("decide", "--decision")), ["reactivate", "incomplete", "close", "rework"])
        self.assertEqual(list(self.cli_choices("decide", "--decision")), list(punk_protocol.DECISIONS))


class NeutralMessageTests(unittest.TestCase):
    """punk_core words its errors without CLI option names and names the parameter of the function that raises."""

    PACKAGE = VEGAPUNK_DIR / "punk_core"
    # (module, function, parameter it names, text literals of the message)
    MESSAGES = (
        ("actions.py", "abort_mission", "reason", ["abort requires a non-empty reason read from file"]),
        ("actions.py", "decide", "note", ["note is only valid with decision reactivate or rework"]),
        ("actions.py", "decide", "reason", ["reason", " is only valid with decision incomplete"]),
        ("actions.py", "decide", "reason_from_file", ["reason read from file"]),
        ("actions.py", "decide", "note", ["reactivate requires a non-empty note"]),
        ("actions.py", "decide", "reason", ["incomplete requires a non-empty ", "reason"]),
        ("actions.py", "init_mission", "draft_words", ["draft_words must be > 0"]),
        ("actions.py", "init_mission", "max_iterations", ["max_iterations must be >= 0"]),
        ("actions.py", "init_mission", "search_limit", ["search_limit must be >= 0"]),
        ("actions.py", "init_mission", "research_rounds", ["research_rounds must be >= 1"]),
        ("context.py", "select_context", "include", ["include ", " does not exist"]),
        ("context.py", "select_context", "include", ["include ", " has type "]),
    )

    def function(self, module, name):
        tree = ast.parse((self.PACKAGE / module).read_text(encoding="utf-8"))
        return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)

    @staticmethod
    def literals(node):
        return {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}

    def test_each_message_names_a_parameter_of_its_function(self):
        for module, name, parameter, texts in self.MESSAGES:
            with self.subTest(function=name, parameter=parameter, texts=texts):
                node = self.function(module, name)
                arguments = {a.arg for a in node.args.args + node.args.kwonlyargs}
                self.assertIn(parameter, arguments)
                found = self.literals(node)
                for text in texts:
                    self.assertIn(text, found)
                self.assertTrue(any(parameter in text for text in texts) or parameter == "reason_from_file", texts)

    def test_no_text_literal_names_a_cli_option(self):
        for path in sorted(self.PACKAGE.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            docstrings = {
                id(n.body[0].value)
                for n in ast.walk(tree)
                if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body
                and isinstance(n.body[0], ast.Expr) and isinstance(getattr(n.body[0], "value", None), ast.Constant)
            }
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                    with self.subTest(file=path.name, line=node.lineno):
                        self.assertIsNone(re.search(r"--[A-Za-z]", node.value), node.value)


if __name__ == "__main__":
    unittest.main()
