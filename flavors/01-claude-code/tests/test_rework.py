# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""The `rework` decision of the ops_not_ready pause (specification 0.5.0): cap, cycle, events, contexts, report."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

import test_punk_records as base
from test_punk_records import OpsBase, draft, ctx_of, punk_actions, punk_protocol, VEGAPUNK_DIR

NOT_READY = "First check: the second page is missing."
READY = "Second check: everything is there."


def ops_pause_with_rework(record_id, rework=True):
    return {**base.OPS_PAUSE, "decisions": (["rework"] if rework else []) + ["close", "incomplete", "abort"],
            "record_id": record_id}


class ReworkBase(OpsBase):
    CAP = 1

    def init(self, mode, *extra):
        if "--max-rework-cycles" not in extra:
            extra = (*extra, "--max-rework-cycles", str(self.CAP))
        return super().init(mode, *extra)

    def set_rework_cap(self, cap):
        path = self.dir / "punk-records.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        if cap is None:
            doc["mission"].pop("max_rework_cycles", None)
        else:
            doc["mission"]["max_rework_cycles"] = cap
        path.write_bytes((json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))

    def to_first_pause(self, content=NOT_READY):
        """Full mission: r-001 goal ... r-005 verdict, r-006 approval, r-007 artifact, r-008 ops_log (not ready)."""
        self.init("full")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.assertEqual(self.run_cli("approve")[0], 0)
        self.append(draft("punk-05-atlas", "artifact", content="First artifact."))
        return self.not_ready(content)

    def rework(self, *extra):
        return self.decide("rework", *extra)

    def rework_ok(self, *extra):
        code, out = self.rework(*extra)
        self.assertEqual(code, 0, out)
        return out

    def second_pass(self, ready, content=READY):
        """Atlas writes the second artifact, York checks again."""
        self.append(draft("punk-05-atlas", "artifact", content="Second artifact."))
        return self.append(draft("punk-06-york", "ops_log", content, ready_to_close=ready))

    def status(self):
        return self.run_cli("status")[1]


class ReworkCycleTests(ReworkBase):
    def test_the_pause_offers_rework_while_the_cap_allows_it(self):
        out = self.to_first_pause()
        self.assertEqual(out["next"], ops_pause_with_rework("r-008"))
        status = self.status()
        self.assertEqual((status["max_rework_cycles"], status["rework_cycles_used"]), (1, 0))

    def test_cycle_with_a_note_and_york_ready_completes_without_a_pause(self):
        self.to_first_pause()
        start = len(self.events())
        out = self.rework_ok("--note", "Add the second page.")
        self.assertEqual(self.sequence(start), [
            ("hitl_resolved", "stella", "rework"),
            ("record_written", "stella", "note"),
            ("phase_changed", "system", "EXECUTION"),
            ("satellite_activated", "punk-05-atlas", "EXECUTION"),
        ])
        events = self.events()
        self.assertEqual(events[start + 2]["payload"], {"from": "OPERATIONS", "to": "EXECUTION"})
        note = self.doc()["records"][-1]
        self.assertEqual((note["id"], note["author"], note["type"], note["refs"], note["content"]),
                         ("r-009", "stella", "note", ["r-008"], "Add the second page."))
        self.assertEqual((out["next"]["actor"], out["next"]["action"], out["next"]["phase"]),
                         ("punk-05-atlas", "invoke_satellite", "EXECUTION"))
        state = self.doc()["state"]
        self.assertEqual((state["phase"], state["status"]), ("EXECUTION", "active"))
        self.assertEqual(self.status()["rework_cycles_used"], 1)
        self.assert_valid()

        start = len(self.events())
        out = self.second_pass(True)
        self.assertEqual(self.sequence(start), [
            ("record_written", "punk-05-atlas", "artifact"),
            ("satellite_idle", "punk-05-atlas", "EXECUTION"),
            ("phase_changed", "system", "OPERATIONS"),
            ("satellite_activated", "punk-06-york", "OPERATIONS"),
            ("record_written", "punk-06-york", "ops_log"),
            ("satellite_idle", "punk-06-york", "OPERATIONS"),
            ("phase_changed", "system", "COMPLETED"),
            ("mission_completed", "system", None),
        ])
        self.assertEqual(out["next"]["action"], "completed")
        doc, _ = self.assert_valid()
        self.assertEqual(doc["state"]["status"], "completed")

    def test_cycle_without_a_note_writes_no_record(self):
        self.to_first_pause()
        start, records = len(self.events()), len(self.doc()["records"])
        self.rework_ok()
        self.assertEqual(self.sequence(start), [
            ("hitl_resolved", "stella", "rework"),
            ("phase_changed", "system", "EXECUTION"),
            ("satellite_activated", "punk-05-atlas", "EXECUTION"),
        ])
        self.assertEqual(len(self.doc()["records"]), records)
        self.assert_valid()

    def test_iteration_and_research_round_do_not_change(self):
        self.to_first_pause()
        before = self.doc()["state"]
        self.rework_ok("--note", "Again.")
        after = self.doc()["state"]
        self.assertEqual((after["iteration"], after["research_round"]), (before["iteration"], before["research_round"]))

    def test_second_ops_log_not_ready_pauses_without_rework_at_cap_1(self):
        self.to_first_pause()
        self.rework_ok()
        out = self.second_pass(False, "Still missing.")
        self.assertEqual(out["next"], ops_pause_with_rework("r-010", rework=False))
        self.assertEqual(self.status()["rework_cycles_used"], 1)
        self.assert_cli_rejects(
            ("decide", "--decision", "rework"),
            "rework is not valid at this pause (kind: ops_not_ready); valid: close, incomplete, abort",
        )
        self.assertEqual(self.decide("close")[0], 0)
        self.assert_valid()


class ReworkCapTwoTests(ReworkBase):
    CAP = 2

    def test_second_not_ready_pause_offers_rework_again_and_the_third_does_not(self):
        self.to_first_pause()
        self.rework_ok("--note", "One.")
        out = self.second_pass(False, "Still missing.")
        self.assertEqual(out["next"], ops_pause_with_rework("r-011"))
        self.assertEqual(self.status()["rework_cycles_used"], 1)
        self.rework_ok()
        out = self.second_pass(False, "Still missing again.")
        self.assertEqual(out["next"], ops_pause_with_rework("r-013", rework=False))
        self.assertEqual(self.status()["rework_cycles_used"], 2)
        self.assert_valid()

    def test_an_earlier_reactivation_or_approval_is_not_a_rework_cycle(self):
        self.to_first_pause()
        self.assertEqual(self.status()["rework_cycles_used"], 0)  # the approval was resolved already
        self.rework_ok()
        self.refuse("punk-05-atlas")
        self.reactivate()
        self.assertEqual(self.status()["rework_cycles_used"], 1)
        out = self.append(draft("punk-05-atlas", "artifact", content="Second artifact."))
        self.assertEqual(out["next"]["actor"], "punk-06-york")


class ReworkRejectionTests(ReworkBase):
    def test_rework_is_not_valid_at_a_refusal_pause_even_with_cap(self):
        self.init("full")
        self.refuse("punk-04-pythagoras")
        self.assert_cli_rejects(
            ("decide", "--decision", "rework"),
            "rework is not valid at this pause (kind: refusal); valid: reactivate, incomplete, abort",
        )
        self.assertEqual(self.status()["next"]["decisions"], ["reactivate", "incomplete", "abort"])

    def test_rework_is_not_valid_at_an_approval_pause(self):
        self.init("full")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.assert_cli_rejects(("decide", "--decision", "rework"),
                                "decide is only valid while a refusal or ops_not_ready pause is pending")

    def test_rework_is_not_valid_without_cycles_left(self):
        self.to_first_pause()
        self.set_rework_cap(0)
        self.assertEqual(self.status()["next"]["decisions"], ["close", "incomplete", "abort"])
        self.assert_cli_rejects(
            ("decide", "--decision", "rework"),
            "rework is not valid at this pause (kind: ops_not_ready); valid: close, incomplete, abort",
        )

    def test_rework_takes_no_reason(self):
        self.to_first_pause()
        self.assert_cli_rejects(("decide", "--decision", "rework", "--reason", "x"),
                                "reason is only valid with decision incomplete")
        self.assert_cli_rejects(("decide", "--decision", "rework", "--reason-file", "-"),
                                "reason read from file is only valid with decision incomplete")

    def test_the_note_is_still_rejected_with_close_and_incomplete(self):
        self.to_first_pause()
        for decision in ("close", "incomplete"):
            with self.subTest(decision):
                self.assert_cli_rejects(("decide", "--decision", decision, "--note", "x"),
                                        "note is only valid with decision reactivate or rework")

    def test_a_mission_without_the_field_has_cap_0(self):
        self.to_first_pause()
        self.set_rework_cap(None)
        status = self.status()
        self.assertEqual((status["max_rework_cycles"], status["rework_cycles_used"]), (0, 0))
        self.assertEqual(status["next"]["decisions"], ["close", "incomplete", "abort"])
        self.assert_cli_rejects(
            ("decide", "--decision", "rework"),
            "rework is not valid at this pause (kind: ops_not_ready); valid: close, incomplete, abort",
        )
        self.assertEqual(self.decide("close")[0], 0)


class ReworkContextTests(ReworkBase):
    def ids(self, nxt):
        return [r["id"] for r in ctx_of(nxt)["records"]]

    def test_atlas_gets_the_previous_ops_log_artifact_and_note(self):
        self.to_first_pause()
        out = self.rework_ok("--note", "Add the second page.")
        ids = self.ids(out["next"])
        for rid in ("r-007", "r-008", "r-009"):
            self.assertIn(rid, ids)
        by_id = {r["id"]: r for r in ctx_of(out["next"])["records"]}
        self.assertEqual(by_id["r-008"]["type"], "ops_log")
        self.assertEqual(by_id["r-008"]["content"], NOT_READY)
        self.assertEqual(by_id["r-007"]["type"], "artifact")

    def test_atlas_gets_the_ops_log_and_artifact_also_without_a_note(self):
        self.to_first_pause()
        out = self.rework_ok()
        self.assertEqual([i for i in self.ids(out["next"]) if i in ("r-007", "r-008")], ["r-007", "r-008"])

    def test_york_gets_its_previous_ops_log_in_the_same_iteration(self):
        self.to_first_pause()
        self.rework_ok("--note", "Add the second page.")
        out = self.append(draft("punk-05-atlas", "artifact", content="Second artifact."))
        self.assertEqual(out["next"]["actor"], "punk-06-york")
        ids = self.ids(out["next"])
        for rid in ("r-007", "r-008", "r-010"):
            self.assertIn(rid, ids)
        self.assertEqual(self.doc()["records"][-1]["iteration"], self.doc()["records"][6]["iteration"])


class ReworkReportTests(ReworkBase):
    def test_report_uses_the_last_ops_log_and_lists_every_artifact(self):
        self.to_first_pause()
        self.rework_ok()
        self.second_pass(True)
        out, text = self.report_text()
        self.assertIn("## Operations check (punk-06-york)\n\n" + READY + "\n", text)
        self.assertNotIn(NOT_READY, text)
        self.assertIn("First artifact.", text)
        self.assertIn("Second artifact.", text)
        self.assertEqual([i for i in out["record_ids"] if i in ("r-007", "r-009")], ["r-007", "r-009"])
        self.assertEqual(out["record_ids"][-1], "r-010")

    def test_report_of_a_second_pause_shows_the_second_ops_log(self):
        self.to_first_pause()
        self.rework_ok()
        self.second_pass(False, "Still missing.")
        _, text = self.report_text()
        self.assertIn("## Operations check (punk-06-york)\n\nStill missing.\n", text)
        self.assertNotIn(NOT_READY, text)


class ReworkInitTests(base.Base):
    def call(self, **kwargs):
        return punk_actions.init_mission(self.dir, runtime_dir=VEGAPUNK_DIR, mission_id="m", goal="Goal.",
                                         mode="light", **kwargs)

    def mission(self):
        return self.doc()["mission"]

    def test_the_default_is_one_and_it_is_always_written(self):
        self.assertEqual(punk_protocol.DEFAULT_MAX_REWORK_CYCLES, 1)
        self.call()
        self.assertEqual(self.mission()["max_rework_cycles"], 1)
        self.assert_valid()

    def test_the_cli_init_also_writes_the_default(self):
        code, out = self.run_cli("init", "--goal", "G", "--mode", "light", "--mission-dir", str(self.dir))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.mission()["max_rework_cycles"], 1)

    def test_the_flag_default_is_the_constant(self):
        import punk_records
        parsed = punk_records.build_parser().parse_args(["init", "--goal", "G", "--mode", "light"])
        self.assertEqual(parsed.max_rework_cycles, punk_protocol.DEFAULT_MAX_REWORK_CYCLES)

    def test_the_cli_flag_writes_its_value(self):
        for cap in (0, 1, 3, 7):
            with self.subTest(cap=cap):
                self.dir = Path(self._tmp.name) / f"cli{cap}"
                code, out = self.run_cli("init", "--goal", "G", "--mode", "light", "--max-rework-cycles", str(cap),
                                         "--mission-dir", str(self.dir))
                self.assertEqual(code, 0, out)
                self.assertEqual(self.mission()["max_rework_cycles"], cap)
                self.assert_valid()

    def test_the_cli_flag_rejects_invalid_values_and_writes_nothing(self):
        for bad in ("-1", "x", "1.5", ""):
            with self.subTest(bad=bad):
                self.dir = Path(self._tmp.name) / "bad"
                code, out = self.run_cli("init", "--goal", "G", "--mode", "light", "--max-rework-cycles", bad,
                                         "--mission-dir", str(self.dir))
                self.assertEqual(code, 1)
                self.assertFalse(out["ok"])
                self.assertFalse(self.dir.exists())
        self.assertEqual(out["errors"], ["invalid arguments (see --help)"])

    def test_explicit_values(self):
        for cap in (0, 3):
            with self.subTest(cap=cap):
                self.dir = Path(self._tmp.name) / f"m{cap}"
                self.call(max_rework_cycles=cap)
                self.assertEqual(self.mission()["max_rework_cycles"], cap)
                self.assert_valid()

    def test_invalid_values_are_rejected_and_nothing_is_written(self):
        for bad in (-1, True, False, 1.5, "1", None):
            with self.subTest(bad=bad):
                with self.assertRaises(punk_protocol.EngineError) as caught:
                    self.call(max_rework_cycles=bad)
                self.assertEqual(caught.exception.errors, ["max_rework_cycles must be an integer >= 0"])
                self.assertFalse(self.dir.exists())


class ReworkRosterTests(ReworkBase):
    """`rework` needs punk-05-atlas in the roster; otherwise EXECUTION would have no satellite."""
    NO_ATLAS = ("--roster", "punk-04-pythagoras", "punk-03-edison", "punk-02-lilith", "punk-01-shaka", "punk-06-york")
    WITH_ATLAS = NO_ATLAS + ("punk-05-atlas",)
    CLOSE_ONLY = ["close", "incomplete", "abort"]
    MESSAGE = "rework is not valid at this pause (kind: ops_not_ready); valid: close, incomplete, abort"

    def to_pause(self, *roster):
        self.init("full", *roster)
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        self.append(draft("punk-01-shaka", "verdict", verdict="APPROVED"))
        if "punk-05-atlas" in roster:
            self.assertEqual(self.run_cli("approve")[0], 0)
            self.append(draft("punk-05-atlas", "artifact", content="First artifact."))
        return self.not_ready()

    def test_without_atlas_the_pause_offers_no_rework_and_rejects_it(self):
        out = self.to_pause(*self.NO_ATLAS)
        self.assertEqual(out["next"]["decisions"], self.CLOSE_ONLY)
        self.assertEqual(self.status()["next"]["decisions"], self.CLOSE_ONLY)
        self.assert_cli_rejects(("decide", "--decision", "rework"), self.MESSAGE)
        self.assertEqual(self.status()["rework_cycles_used"], 0)

    def test_without_atlas_close_still_works(self):
        self.to_pause(*self.NO_ATLAS)
        self.assertEqual(self.decide("close")[0], 0)
        self.assertEqual(self.doc()["state"]["phase"], "COMPLETED")

    def test_with_atlas_the_pause_still_offers_rework(self):
        out = self.to_pause(*self.WITH_ATLAS)
        self.assertEqual(out["next"]["decisions"], ["rework"] + self.CLOSE_ONLY)


class ReworkConstantsTests(unittest.TestCase):
    def test_decisions_and_default(self):
        self.assertEqual(punk_protocol.DECISIONS, ("reactivate", "incomplete", "close", "rework"))
        self.assertEqual(punk_protocol.DEFAULT_MAX_REWORK_CYCLES, 1)


if __name__ == "__main__":
    unittest.main()
