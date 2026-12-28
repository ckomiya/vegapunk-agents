# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""The command line (offline: fake models, scripted input, captured output)."""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from _common import FLAVOR_DIR, RUNTIME_DIR
from test_graph import (
    ARTIFACT, ARTIFACT_2, ATLAS, CRITIQUE_OK, EDISON, FINDING, GOAL, LILITH, OPS_NOT_READY, OPS_NOT_READY_2, OPS_READY, PROPOSAL_D, PYTHAGORAS, SATELLITES,
    SHAKA, VERDICT, YORK, Base, drafts,
)
from vegapunk_langgraph.cli import main
from vegapunk_langgraph.model_api import FakeModel, ModelReply, ToolCall
from vegapunk_langgraph.satellite import _core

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

    # -- rework (spec 0.5.0) ----------------------------------------------------------------------
    def rework_scripts(self, *ops):
        return self.scripts(**{ATLAS: [ARTIFACT, ARTIFACT_2, ARTIFACT_2], YORK: list(ops)})

    def mission_doc(self) -> dict:
        return json.loads((self.mission_dir / "punk-records.json").read_bytes())

    def event_types(self) -> list[str]:
        lines = (self.mission_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(l)["type"] for l in lines]

    def test_rework_asks_an_optional_note_and_records_it(self):
        code, out, fn = self.run_cli(self.run_args(), ["approve", "", "rework", "Add the missing part."],
                                     scripts=self.rework_scripts(OPS_NOT_READY, OPS_READY))
        self.assertEqual(code, 0, out)
        self.assertIn("valid decisions: rework, close, incomplete, abort", out)
        self.assertIn("decision> note (optional)> ", out.split("Pause: ops_not_ready")[1])
        notes = [r for r in self.mission_doc()["records"] if r["type"] == "note"]
        self.assertEqual([n["content"] for n in notes], ["Add the missing part."])
        self.assertIn("Mission completed.", out)
        self.assertIn("rework cycles: 1/1", self.status_out())

    def test_rework_with_an_empty_note_is_allowed_and_writes_no_note(self):
        for blank in ("", "   "):
            with self.subTest(blank=blank):
                shutil.rmtree(self.ws / ".vegapunk", ignore_errors=True)
                code, out, fn = self.run_cli(self.run_args(), ["approve", "", "rework", blank],
                                             scripts=self.rework_scripts(OPS_NOT_READY, OPS_READY))
                self.assertEqual(code, 0, out)
                self.assertEqual(out.count("a note is required"), 0)
                self.assertEqual([r for r in self.mission_doc()["records"] if r["type"] == "note"], [])
                self.assertEqual(self.event_types().count("hitl_resolved"), 2)  # approval + rework

    def test_reactivate_still_requires_a_note(self):
        scripts = self.scripts(**{EDISON: [drafts(EDISON, "refusal", "I lack the input.", reason="missing_input"), PROPOSAL_D]})
        code, out, fn = self.run_cli(self.run_args(), ["reactivate", "", "  ", "Here is the input.", "approve", "", "close"],
                                     scripts=scripts)
        self.assertEqual(out.count("a note is required for this decision"), 2)
        self.assertEqual(out.count("note (required)> "), 3)
        self.assertNotIn("note (optional)> ", out.split("note (required)> ")[0])

    def test_rework_is_not_a_valid_decision_at_an_approval_or_with_cap_0(self):
        code, out, _ = self.run_cli(self.run_args("full", "--max-rework-cycles", "0"), ["rework"])
        self.assertEqual(code, 130)  # at the approval, then the input ends
        self.assertIn("'rework' is not valid; choose one of: approve, abort", out)
        code, out, _ = self.run_cli(self.resume_args(), ["approve", "", "rework", "x"],
                                    scripts=self.rework_scripts(OPS_NOT_READY))
        self.assertEqual(code, 130, out)
        self.assertIn("valid decisions: close, incomplete, abort", out)
        self.assertIn("'rework' is not valid; choose one of: close, incomplete, abort", out)
        self.assertNotIn("note (optional)> ", out.split("Pause: ops_not_ready")[1])
        self.assertEqual(self.event_types().count("hitl_resolved"), 1)  # only the approval: the request wrote nothing
        self.assertEqual(self.mission_doc()["mission"]["max_rework_cycles"], 0)

    def test_max_rework_cycles_flag_value_is_written_and_default_is_the_core_default(self):
        self.run_cli(self.run_args("light", "--max-rework-cycles", "3"), [])
        self.assertEqual(self.mission_doc()["mission"]["max_rework_cycles"], 3)
        shutil.rmtree(self.ws / ".vegapunk")
        self.run_cli(self.run_args("light"), [])
        self.assertEqual(self.mission_doc()["mission"]["max_rework_cycles"], _core(RUNTIME_DIR).protocol.DEFAULT_MAX_REWORK_CYCLES)

    def test_max_rework_cycles_flag_sets_the_cap_the_pause_enforces(self):
        scripts = self.rework_scripts(OPS_NOT_READY, OPS_NOT_READY_2, OPS_NOT_READY_2)
        code, out, _ = self.run_cli(self.run_args("full", "--max-rework-cycles", "2"),
                                    ["approve", "", "rework", "", "rework", "", "close"], scripts=scripts)
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("valid decisions: rework, close, incomplete, abort"), 2)
        self.assertEqual(out.count("valid decisions: close, incomplete, abort"), 1)
        self.assertIn("rework cycles: 2/2", self.status_out())

    def test_default_cap_allows_one_rework_through_the_runner(self):
        scripts = self.rework_scripts(OPS_NOT_READY, OPS_NOT_READY_2)
        code, out, _ = self.run_cli(self.run_args(), ["approve", "", "rework", "", "rework", "close"], scripts=scripts)
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("valid decisions: rework, close, incomplete, abort"), 1)
        self.assertIn("'rework' is not valid; choose one of: close, incomplete, abort", out)
        self.assertEqual(self.event_types().count("hitl_resolved"), 3)  # approve, rework, close

    def test_invalid_max_rework_cycles_is_a_usage_error_and_writes_nothing(self):
        for bad in ("-1", "x", "1.5"):
            with self.subTest(bad=bad):
                with contextlib.redirect_stderr(io.StringIO()):  # argparse prints its usage error there
                    code, out, _ = self.run_cli(self.run_args("full", "--max-rework-cycles", bad))
                self.assertEqual(code, 2, out)
                self.assertFalse((self.ws / ".vegapunk").exists())
                self.assertEqual(self.built, [])

    def status_out(self) -> str:
        code, out, _ = self.run_cli(["status", "--mission-dir", str(self.mission_dir)])
        self.assertEqual(code, 0, out)
        return out

    def test_status_shows_rework_cycles_used_and_cap(self):
        self.run_cli(self.run_args(), [])
        self.assertIn("rework cycles: 0/1", self.status_out().splitlines())
        shutil.rmtree(self.ws / ".vegapunk")
        self.run_cli(self.run_args("full", "--max-rework-cycles", "0"), [])
        self.assertIn("rework cycles: 0/0", self.status_out().splitlines())

    # -- final correction (spec 0.6.0), fake models only ---------------------------------------------
    POINTS = "Approved.\n\n## Apply at execution\n- Add the date format.\n- Name the owner."
    LOST = "Approved.\n\n**Apply at execution**\nAdd the date format and name the owner."
    CORRECTED = "Name each item by date and topic, in the format YYYY-MM-DD-topic. The owner is named."

    def fc_scripts(self, verdict_text, verdict_id, edison_after, mode="light"):
        verdict = drafts(SHAKA, "verdict", verdict_text, verdict="APPROVED", confidence=0.9)
        good = drafts(EDISON, "revision", self.CORRECTED, refs=(verdict_id,), confidence=0.8)
        first = {"light": [], "standard": [FINDING]}[mode]
        return self.scripts(**{
            PYTHAGORAS: first, EDISON: [PROPOSAL_D, *[good if x == "good" else x for x in edison_after]],
            SHAKA: [verdict],
        })

    def check_corrected(self, out: str) -> None:
        self.assertIn("deliverable: " + str(self.mission_dir / "deliverable.md"), out)
        self.assertIn("answer: " + str(self.mission_dir / "answer.md"), out)
        self.assertIn(self.CORRECTED, out)
        self.assertEqual((self.mission_dir / "answer.md").read_bytes(), self.CORRECTED.encode("utf-8"))
        self.assertIn(self.CORRECTED, (self.mission_dir / "deliverable.md").read_text(encoding="utf-8"))

    def test_light_final_correction_through_edison_and_report(self):
        scripts = self.fc_scripts(self.POINTS, "r-003", ["good"])
        code, out, _ = self.run_cli(self.run_args("light"), [], scripts=scripts)
        self.assertEqual(code, 0, out)
        self.assertIn("Mission completed.", out)
        self.check_corrected(out)
        self.assertNotIn(ATLAS, self.built)
        self.assertNotIn("Warning", out)

    def test_standard_final_correction_through_edison_and_report(self):
        scripts = self.fc_scripts(self.POINTS, "r-005", ["good"], mode="standard")
        scripts[LILITH] = [CRITIQUE_OK]
        code, out, _ = self.run_cli(self.run_args("standard"), [], scripts=scripts)
        self.assertEqual(code, 0, out)
        self.check_corrected(out)

    def test_approval_announces_the_final_correction_and_the_text_comes_at_the_end(self):
        scripts = self.fc_scripts(self.POINTS, "r-003", ["good"])
        code, out, _ = self.run_cli(self.run_args("light", "--hitl-after-verdict"), ["approve", ""], scripts=scripts)
        self.assertEqual(code, 0, out)
        pause = out.split("== Pause: approval")[1].split("valid decisions")[0]
        self.assertIn("Approving starts the final correction", pause)
        self.assertIn("covers the verdict", pause)
        self.assertIn("corrected text at the end", pause)
        self.assertNotIn(self.CORRECTED, pause)
        self.assertLess(out.index("valid decisions"), out.index(self.CORRECTED))
        self.check_corrected(out)

    def test_rejected_delivery_is_corrected_on_the_retry(self):
        no_ref = drafts(EDISON, "revision", self.CORRECTED, refs=("r-001",), confidence=0.8)
        scripts = self.fc_scripts(self.POINTS, "r-003", [no_ref, "good"])
        code, out, _ = self.run_cli(self.run_args("light"), [], scripts=scripts)
        self.assertEqual(code, 0, out)
        self.check_corrected(out)
        revisions = [r for r in self.mission_doc()["records"] if r["type"] == "revision"]
        self.assertEqual(len(revisions), 1)

    def test_lost_points_warning_before_approval_in_the_report_and_in_status(self):
        scripts = self.fc_scripts(self.LOST, "r-003", [])
        code, out, _ = self.run_cli(self.run_args("light", "--hitl-after-verdict"), ["approve", ""], scripts=scripts)
        self.assertEqual(code, 0, out)
        warning = "Warning: verdict r-003 has an \"Apply at execution\" section"
        self.assertEqual(out.count(warning), 2)  # at the pause and at the end
        self.assertLess(out.index(warning), out.index("valid decisions"))
        self.assertNotIn("Approving starts the final correction", out)
        self.assertNotIn("== Final revision", out)
        self.assertFalse((self.mission_dir / "answer.md").exists())
        self.assertIn("deliverable: ", out)
        self.assertIn("## Warning", (self.mission_dir / "deliverable.md").read_text(encoding="utf-8"))
        self.assertIn(warning, self.status_out())

    def test_full_mission_with_points_has_no_final_correction(self):
        verdict = drafts(SHAKA, "verdict", self.POINTS, verdict="APPROVED", confidence=0.9)
        scripts = self.scripts(**{SHAKA: [verdict], YORK: [OPS_READY]})
        code, out, _ = self.run_cli(self.run_args(), ["approve", ""], scripts=scripts)
        self.assertEqual(code, 0, out)
        self.assertIn("deliverable: " + str(self.mission_dir / "deliverable.md"), out)
        self.assertNotIn("Approving starts the final correction", out)
        self.assertNotIn("== Final revision", out)
        self.assertNotIn("answer:", out)
        self.assertNotIn("Warning", out)
        self.assertFalse((self.mission_dir / "answer.md").exists())

    def test_report_is_written_in_every_terminal_state(self):
        for run in (self.run_failed, self.run_incomplete):
            with self.subTest(run=run.__name__):
                shutil.rmtree(self.ws / ".vegapunk", ignore_errors=True)
                code, out, _ = run()
                self.assertEqual(code, 3, out)
                self.assertIn("deliverable: ", out)
                self.assertTrue((self.mission_dir / "deliverable.md").is_file())

    def test_help_lists_max_rework_cycles_with_the_default(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["run", "--help"])
        self.assertEqual(code, 0)
        text = " ".join(out.getvalue().split())
        self.assertIn("--max-rework-cycles N", text)
        self.assertIn(f"(default: {_core(RUNTIME_DIR).protocol.DEFAULT_MAX_REWORK_CYCLES})", text)


if __name__ == "__main__":
    unittest.main()
