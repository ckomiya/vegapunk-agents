# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""The command line (offline: fake models, scripted input, captured output)."""
from __future__ import annotations

import io
import json
import subprocess
import sys
import unittest
from pathlib import Path

from _common import FLAVOR_DIR
from test_graph import (
    ARTIFACT, ATLAS, CRITIQUE_OK, EDISON, FINDING, GOAL, LILITH, OPS_NOT_READY, PROPOSAL_D, PYTHAGORAS, SATELLITES,
    SHAKA, VERDICT, YORK, Base, drafts,
)
from vegapunk_langgraph.cli import main
from vegapunk_langgraph.model_api import FakeModel, ModelReply, ToolCall

MISSION_ID = "mission-20260101-000000"
SEARCH = ModelReply("", (ToolCall("c1", "web_search", {"query": "naming"}),))


def fake_search(query: str, max_results: int) -> list[dict]:
    return [{"title": "T", "href": "https://example.org/", "body": "B"}]


def scripted(answers):
    """input_fn answering from a list; raises EOFError when it runs out."""
    items = list(answers)
    asked = []

    def fn(prompt: str = "") -> str:
        asked.append(prompt)
        if not items:
            raise EOFError
        return items.pop(0)

    fn.asked = asked
    return fn


class Cli(Base):
    def setUp(self):
        super().setUp()
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.goal = self.tmp / "goal.txt"
        self.goal.write_text(GOAL + "\n", encoding="utf-8")
        self.models_file = self.tmp / "models.toml"
        self.models_file.write_text(
            "[models]\n" + "".join(f'{sid} = "fake:{sid}"\n' for sid in SATELLITES), encoding="utf-8")
        self.built: list[str] = []
        self.mission_dir = self.ws / ".vegapunk" / "missions" / MISSION_ID

    def scripts(self, **override):
        base = {
            PYTHAGORAS: [SEARCH, FINDING], EDISON: [PROPOSAL_D], LILITH: [CRITIQUE_OK], SHAKA: [VERDICT],
            ATLAS: [ARTIFACT], YORK: [OPS_NOT_READY],
        }
        base.update(override)
        return base

    def factory(self, scripts=None, fail_for=None):
        scripts = self.scripts() if scripts is None else scripts

        def make(spec: str):
            sid = spec.split(":", 1)[1]
            self.built.append(sid)
            if sid == fail_for:
                raise ImportError("the extra is not installed")
            return FakeModel(scripts.get(sid, []))

        return make

    def run_cli(self, argv, answers=(), scripts=None, fail_for=None):
        out = io.StringIO()
        input_fn = scripted(answers)
        code = main(argv, input_fn=input_fn, output=out, model_factory=self.factory(scripts, fail_for),
                    search_fn=fake_search)
        return code, out.getvalue(), input_fn

    def run_args(self, mode="full", *extra):
        return ["run", "--workspace", str(self.ws), "--goal-file", str(self.goal), "--mode", mode,
                "--models", str(self.models_file), "--mission-id", MISSION_ID, *extra]

    def resume_args(self):
        return ["resume", "--workspace", str(self.ws), "--mission-dir", str(self.mission_dir),
                "--models", str(self.models_file)]

    def resume_line(self):
        return f"Paused. Resume with: vegapunk-lg resume --workspace {self.ws} --mission-dir {self.mission_dir}"

    def disk_status(self) -> str:
        code, out, _ = self.run_cli(["status", "--mission-dir", str(self.mission_dir)])
        self.assertEqual(code, 0, out)  # status always returns 0
        return next(l for l in out.splitlines() if l.startswith("status: "))[len("status: "):]

    def run_failed(self):
        rejected = drafts(SHAKA, "verdict", "Rejected.", verdict="REJECTED", confidence=0.9)
        return self.run_cli(self.run_args(), [], scripts=self.scripts(**{SHAKA: [rejected]}))

    def run_incomplete(self):
        return self.run_cli(self.run_args(), ["approve", "", "incomplete", "Out of scope."])

    def test_full_mission_to_completed(self):
        code, out, _ = self.run_cli(self.run_args(), ["approve", "Go ahead.", "close"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.disk_status(), "completed")
        self.assertIn("== Pause: approval", out)
        self.assertIn("== Pause: ops_not_ready", out)
        self.assertIn("valid decisions:", out)
        self.assertIn("Mission completed.", out)
        self.assertIn("usage: not measured", out)
        self.assertLess(out.index("Pause: approval"), out.index("Pause: ops_not_ready"))
        self.assertEqual(sorted(self.built), sorted(SATELLITES))

    def test_approval_shows_the_verdict_and_the_sources_header(self):
        code, out, _ = self.run_cli(self.run_args(), [])
        self.assertEqual(code, 130)
        self.assertIn("Approved.", out)  # the verdict text
        self.assertIn(f"# Sources — mission {MISSION_ID}", out)

    def test_eof_at_approval_then_resume_in_a_new_process(self):
        code, out, _ = self.run_cli(self.run_args(), [])
        self.assertEqual(code, 130)
        self.assertIn(self.resume_line(), out.splitlines())
        self.assertNotIn("Traceback", out)
        self.assertTrue(self.mission_dir.is_dir())
        self.built.clear()
        # new factory, new fake models: the disk is the truth
        code, out, _ = self.run_cli(self.resume_args(), ["approve", "", "close"],
                                    scripts={ATLAS: [ARTIFACT], YORK: [OPS_NOT_READY]})
        self.assertEqual(code, 0, out)
        self.assertIn("== Pause: approval", out)
        self.assertIn("Approved.", out)
        self.assertIn("Mission completed.", out)

    def test_invalid_decision_asks_again_without_calling_the_runner(self):
        from vegapunk_langgraph import cli
        calls = []
        original = cli.MissionRunner.resume
        cli.MissionRunner.resume = lambda self, decision: calls.append(decision) or original(self, decision)
        try:
            code, out, fn = self.run_cli(self.run_args(), ["bogus", "", "close"])
        finally:
            cli.MissionRunner.resume = original
        self.assertEqual(code, 130)  # "close" is invalid at an approval too; then the input ends
        self.assertEqual(calls, [])
        self.assertEqual(out.count("is not valid; choose one of:"), 3)
        self.assertEqual(out.count("decision> "), 4)

    def test_abort_without_reason_asks_again(self):
        code, out, _ = self.run_cli(self.run_args(), ["abort", "", "   ", "Not needed."])
        self.assertEqual(code, 3, out)
        self.assertEqual(self.disk_status(), "aborted")
        self.assertEqual(out.count("a reason is required"), 2)
        self.assertIn("Mission aborted.", out)
        events = (self.mission_dir / "events.jsonl").read_text(encoding="utf-8")
        self.assertIn("Not needed.", events)

    def test_rejected_verdict_is_failed_with_code_3(self):
        code, out, _ = self.run_failed()
        self.assertEqual(code, 3, out)
        self.assertIn("Mission failed.", out)
        self.assertEqual(self.disk_status(), "failed")

    def test_incomplete_decision_is_code_3(self):
        code, out, _ = self.run_incomplete()
        self.assertEqual(code, 3, out)
        self.assertIn("Mission incomplete.", out)
        self.assertEqual(self.disk_status(), "incomplete")

    def test_resume_on_a_completed_mission_is_code_0(self):
        code, out, _ = self.run_cli(self.run_args(), ["approve", "", "close"])
        self.assertEqual(code, 0, out)
        code, out, _ = self.run_cli(self.resume_args())
        self.assertEqual(code, 0, out)
        self.assertIn("Mission completed.", out)
        self.assertEqual(self.disk_status(), "completed")

    def test_resume_on_a_failed_mission_is_code_3(self):
        code, out, _ = self.run_failed()
        self.assertEqual(code, 3, out)
        code, out, _ = self.run_cli(self.resume_args())
        self.assertEqual(code, 3, out)
        self.assertIn("Mission failed.", out)
        self.assertEqual(self.disk_status(), "failed")

    def test_status_on_a_failed_mission_is_code_0(self):
        self.run_failed()
        code, out, _ = self.run_cli(["status", "--mission-dir", str(self.mission_dir)])
        self.assertEqual(code, 0, out)
        self.assertIn("status: failed", out)

    def test_standard_mission_builds_no_models_for_atlas_and_york(self):
        code, out, _ = self.run_cli(self.run_args("standard"), ["approve", ""])
        self.assertNotIn(ATLAS, self.built)
        self.assertNotIn(YORK, self.built)
        self.assertEqual(code, 0, out)
        self.assertIn("Mission completed.", out)

    def test_model_factory_error_is_code_2_and_the_mission_exists(self):
        code, out, _ = self.run_cli(self.run_args(), [], fail_for=EDISON)
        self.assertEqual(code, 2)
        self.assertIn("error:", out)
        self.assertIn(EDISON, out)
        self.assertIn("the extra is not installed", out)
        self.assertTrue((self.mission_dir / "punk-records.json").is_file())

    def test_status(self):
        self.run_cli(self.run_args(), [])
        code, out, _ = self.run_cli(["status", "--mission-dir", str(self.mission_dir)])
        self.assertEqual(code, 0, out)
        self.assertIn(f"mission: {MISSION_ID}", out)
        self.assertIn("status: active", out)
        self.assertIn("next: await_hitl (approval)", out)
        self.assertIn("phase:", out)
        self.assertIn("usage: not measured", out)

    def test_status_shows_measured_usage(self):
        self.run_cli(self.run_args(), [])
        usage = self.mission_dir / "usage"
        usage.mkdir()
        (usage / "01-punk-03-edison.jsonl").write_text(json.dumps(
            {"call": 0, "usage": {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}}) + "\n", encoding="utf-8")
        _, out, _ = self.run_cli(["status", "--mission-dir", str(self.mission_dir)])
        self.assertIn("total_tokens=10", out)
        self.assertNotIn("not measured", out)

    def test_missing_goal_file_is_code_2(self):
        argv = self.run_args()
        argv[argv.index("--goal-file") + 1] = str(self.tmp / "nope.txt")
        code, out, _ = self.run_cli(argv)
        self.assertEqual(code, 2)
        self.assertIn("cannot read goal", out)
        self.assertFalse(self.mission_dir.exists())

    def test_help_in_a_subprocess(self):
        run = subprocess.run([sys.executable, "-m", "vegapunk_langgraph", "--help"], cwd=FLAVOR_DIR,
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        for word in ("run", "resume", "status"):
            self.assertIn(word, run.stdout)

    def test_error_during_the_run_is_code_1_with_the_resume_line(self):
        scripts = self.scripts(**{PYTHAGORAS: []})  # exhausted model: raises
        code, out, _ = self.run_cli(self.run_args(), [], scripts=scripts)
        self.assertEqual(code, 1)
        self.assertIn("error:", out)
        self.assertIn(f"Resume with: vegapunk-lg resume --workspace {self.ws} --mission-dir {self.mission_dir}", out)


if __name__ == "__main__":
    unittest.main()
