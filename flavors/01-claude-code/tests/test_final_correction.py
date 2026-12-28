# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""The final correction (specification 0.6.0): EXECUTION by punk-03-edison when punk-05-atlas is not in the roster."""
from __future__ import annotations

import json
import sys
import unittest

import test_punk_records as base
from test_punk_records import Base, draft, VEGAPUNK_DIR, punk_protocol

sys.path.insert(0, str(VEGAPUNK_DIR))
try:
    from punk_core import context as punk_context
finally:
    sys.path.remove(str(VEGAPUNK_DIR))

POINTS = "Approved.\n\n## Apply at execution\n1. Add the date.\n2. Shorten the intro."
NO_POINTS = "Approved.\n\n## Apply at execution\nNone"
YORK = ("--roster", "punk-03-edison", "punk-01-shaka", "punk-06-york")
STANDARD = ("--roster", "punk-04-pythagoras", "punk-03-edison", "punk-02-lilith", "punk-01-shaka")


class FinalBase(Base):
    def sequence(self, start=0):
        keys = ("record_type", "decision", "kind", "to", "phase", "mode", "reason")
        return [(e["type"], e["actor"], next((e["payload"][k] for k in keys if k in e["payload"]), None))
                for e in self.events()[start:]]

    def set_field(self, value):
        path = self.dir / "punk-records.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        if value is None:
            doc["mission"].pop("final_correction", None)
        else:
            doc["mission"]["final_correction"] = value
        path.write_bytes((json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))

    def next_info(self):
        return self.run_cli("status")[1]["next"]

    def light_to_verdict(self, verdict_text, *extra, field="keep"):
        """Light mission: r-001 goal, r-002 proposal; stops before the verdict is appended."""
        self.init("light", *extra)
        if field != "keep":
            self.set_field(field)
        self.append(draft("punk-03-edison", "proposal", "The plan."))
        self.verdict_text = verdict_text

    def verdict(self, text=None, **extra):
        return self.append(draft("punk-01-shaka", "verdict", text or self.verdict_text,
                                 refs=["r-002"], verdict="APPROVED", **extra))

    def revision(self):
        return self.append(draft("punk-03-edison", "revision", "The clean plan.", refs=["r-003", "r-002"]))


class DefaultTests(FinalBase):
    def test_new_missions_have_final_correction_true(self):
        self.init("light")
        self.assertIs(self.doc()["mission"]["final_correction"], True)
        self.assertEqual(self.doc()["schema_version"], "0.3.0")
        self.assert_valid()

    def test_no_new_phase_or_record_type(self):
        self.assertEqual(punk_protocol.SCHEMA_VERSION, "0.3.0")
        self.assertEqual(punk_protocol.LINEAR.count("EXECUTION"), 1)
        self.assertEqual(punk_protocol.produced_type("EXECUTION"), "artifact")
        self.assertEqual(punk_protocol.produced_type("EXECUTION", "punk-05-atlas"), "artifact")
        self.assertEqual(punk_protocol.produced_type("EXECUTION", "punk-03-edison"), "revision")
        self.assertEqual(punk_protocol.produced_type("REVISION", "punk-03-edison"), "revision")


class LightFlowTests(FinalBase):
    def test_light_with_points_and_no_approval_goes_to_execution_with_edison(self):
        self.light_to_verdict(POINTS)
        start = len(self.events())
        out = self.verdict()
        self.assertEqual(self.sequence(start), [
            ("record_written", "punk-01-shaka", "verdict"),
            ("satellite_idle", "punk-01-shaka", "VERDICT"),
            ("phase_changed", "system", "EXECUTION"),
            ("satellite_activated", "punk-03-edison", "EXECUTION"),
        ])
        self.assertEqual((out["next"]["phase"], out["next"]["actor"], out["next"]["action"]),
                         ("EXECUTION", "punk-03-edison", "invoke_satellite"))
        self.assertNotIn("warning", out["next"])

        # the phase takes a revision, not an artifact
        errors = self.append_error(json.dumps([draft("punk-03-edison", "artifact")]))
        self.assertTrue(any("not allowed in EXECUTION" in e and "'revision'" in e for e in errors), errors)

        start = len(self.events())
        out = self.revision()
        self.assertEqual(self.sequence(start), [
            ("record_written", "punk-03-edison", "revision"),
            ("satellite_idle", "punk-03-edison", "EXECUTION"),
            ("phase_changed", "system", "COMPLETED"),
            ("mission_completed", "system", None),
        ])
        self.assertEqual(out["next"]["action"], "completed")
        doc, _ = self.assert_valid()
        self.assertEqual(doc["records"][-1]["phase"], "EXECUTION")
        self.assertEqual(doc["state"]["status"], "completed")
        self.assertEqual(doc["state"]["iteration"], 0)  # the REVISION counter is not touched

    def test_light_with_points_and_human_approval_runs_after_the_approval(self):
        self.light_to_verdict(POINTS, "--hitl-after-verdict")
        out = self.verdict()
        self.assertEqual(out["next"]["phase"], "HITL_APPROVAL")
        self.assertEqual(self.phases()[-1], "HITL_APPROVAL")
        start = len(self.events())
        code, out = self.run_cli("approve")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.sequence(start), [
            ("hitl_resolved", "stella", "approved"),
            ("record_written", "stella", "approval"),
            ("phase_changed", "system", "EXECUTION"),
            ("satellite_activated", "punk-03-edison", "EXECUTION"),
        ])
        self.assertEqual((out["next"]["actor"], out["next"]["phase"]), ("punk-03-edison", "EXECUTION"))
        self.revision()
        doc, _ = self.assert_valid()
        self.assertEqual(doc["state"]["status"], "completed")

    def test_with_york_the_mission_continues_to_operations(self):
        self.light_to_verdict(POINTS, *YORK)
        self.verdict()
        out = self.revision()
        self.assertEqual((out["next"]["phase"], out["next"]["actor"]), ("OPERATIONS", "punk-06-york"))
        self.append(draft("punk-06-york", "ops_log", "Checked."))
        doc, _ = self.assert_valid()
        self.assertEqual(self.phases()[-3:], ["EXECUTION", "OPERATIONS", "COMPLETED"])
        self.assertEqual(doc["state"]["status"], "completed")

    def test_edison_can_refuse_in_the_final_correction(self):
        self.light_to_verdict(POINTS)
        self.verdict()
        out = self.append(base.refusal("punk-03-edison", "constraint_conflict"))
        self.assertEqual(out["next"]["action"], "await_hitl")
        self.assertEqual(out["next"]["kind"], "refusal")
        self.assert_valid()


class StandardFlowTests(FinalBase):
    def test_standard_with_points_runs_the_final_correction(self):
        self.init("standard")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal", "The plan."))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        out = self.append(draft("punk-01-shaka", "verdict", POINTS, refs=["r-003"], verdict="APPROVED"))
        self.assertEqual((out["next"]["phase"], out["next"]["actor"]), ("EXECUTION", "punk-03-edison"))
        out = self.append(draft("punk-03-edison", "revision", "The clean plan.", refs=["r-005", "r-003"]))
        self.assertEqual(out["next"]["action"], "completed")
        doc, _ = self.assert_valid()
        self.assertEqual(doc["records"][-1]["type"], "revision")
        self.assertEqual(self.phases()[-2:], ["EXECUTION", "COMPLETED"])


class NoCorrectionTests(FinalBase):
    def test_none_means_no_points_and_no_execution(self):
        self.light_to_verdict(NO_POINTS)
        out = self.verdict()
        self.assertEqual(out["next"]["action"], "completed")
        self.assertNotIn("EXECUTION", self.phases())
        self.assertNotIn("warning", out["next"])
        self.assert_valid()

    def test_a_verdict_without_the_section_has_no_execution_and_no_warning(self):
        self.light_to_verdict("Approved.")
        out = self.verdict()
        self.assertEqual(out["next"]["action"], "completed")
        self.assertNotIn("EXECUTION", self.phases())
        self.assertNotIn("warning", out["next"])

    def test_a_mission_without_the_field_behaves_as_before(self):
        self.light_to_verdict(POINTS, field=None)
        self.assertNotIn("final_correction", self.doc()["mission"])
        out = self.verdict()
        self.assertEqual(out["next"]["action"], "completed")
        self.assertNotIn("EXECUTION", self.phases())
        self.assertNotIn("warning", out["next"])
        self.assert_valid()

    def test_a_mission_with_the_field_false_behaves_as_before(self):
        self.light_to_verdict(POINTS, field=False)
        out = self.verdict()
        self.assertEqual(out["next"]["action"], "completed")
        self.assertNotIn("EXECUTION", self.phases())

    def test_a_mission_without_edison_in_the_roster_has_no_correction(self):
        self.init("light", "--roster", "punk-01-shaka")
        out = self.append(draft("punk-01-shaka", "verdict", POINTS, verdict="APPROVED"))
        self.assertEqual(out["next"]["action"], "completed")
        self.assertNotIn("EXECUTION", self.phases())


class FullWithAtlasTests(FinalBase):
    def test_atlas_stays_the_executor_and_writes_an_artifact(self):
        self.init("full")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal"))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        out = self.append(draft("punk-01-shaka", "verdict", POINTS, verdict="APPROVED"))
        self.assertEqual(out["next"]["phase"], "HITL_APPROVAL")
        self.assertNotIn("warning", out["next"])
        code, out = self.run_cli("approve")
        self.assertEqual(code, 0, out)
        self.assertEqual((out["next"]["phase"], out["next"]["actor"]), ("EXECUTION", "punk-05-atlas"))
        errors = self.append_error(json.dumps([draft("punk-05-atlas", "revision")]))
        self.assertTrue(any("not allowed in EXECUTION" in e and "'artifact'" in e for e in errors), errors)
        errors = self.append_error(json.dumps([draft("punk-03-edison", "revision")]))
        self.assertTrue(any("is not the active satellite 'punk-05-atlas'" in e for e in errors), errors)
        out = self.append(draft("punk-05-atlas", "artifact"))
        self.assertEqual((out["next"]["phase"], out["next"]["actor"]), ("OPERATIONS", "punk-06-york"))
        self.assert_valid()


class LostPointsFunctionTests(unittest.TestCase):
    def test_titles_in_other_formats_are_found(self):
        body = "Reduce the intro and add the date.\n"
        for title in (
            "## Apply at execution", "# Apply at execution", "###### Apply at execution", "### Apply at execution:",
            "**Apply at execution**", "**Apply at execution:**", "**Apply at execution**:", "__Apply at execution__",
            "*Apply at execution*:", "_Apply at execution_", "Apply at execution", "Apply at execution:",
            "apply at execution:", "## **Apply at execution**", "  Apply at execution:  ", "## Apply at execution ##",
        ):
            with self.subTest(title=title):
                self.assertTrue(punk_context.lost_points(f"Approved.\n\n{title}\n{body}"))

    def test_a_mention_inside_a_sentence_does_not_count(self):
        for line in (
            "Apply at execution the points below.",
            "The points to apply at execution are few.",
            "Nothing to apply at execution",
            "- Apply at execution: the date",
            "**Apply at execution** the changes",
            "Apply at execution time",
        ):
            with self.subTest(line=line):
                self.assertFalse(punk_context.lost_points(f"Approved.\n\n{line}\nShorten the intro.\n"))

    def test_lines_that_say_there_are_none_do_not_warn(self):
        for after in ("None", "None.", "none", "N/A", "Not applicable.", "- None", "**None**", "No points.", "Nothing."):
            with self.subTest(after=after):
                self.assertFalse(punk_context.lost_points(f"Approved.\n\n**Apply at execution:**\n\n{after}\n"))

    def test_real_points_that_start_with_a_none_like_word_still_warn(self):
        for text in (
            "## Apply at execution\n1. None of the figures has a date: add it.",
            "**Apply at execution:**\nNothing in the plan names an owner; name one.",
            "Apply at execution:\nNo points of contact are listed, add them.",
        ):
            with self.subTest(text=text):
                self.assertTrue(punk_context.lost_points(f"Approved.\n\n{text}"))

    def test_the_extractor_finds_none_in_all_three_so_the_warning_is_the_only_signal(self):
        # verdict_points is deliberately untouched (strict, fails to empty); the warning makes that visible.
        for text in (
            "## Apply at execution\n1. None of the figures has a date: add it.",
            "**Apply at execution:**\nNothing in the plan names an owner; name one.",
            "Apply at execution:\nNo points of contact are listed, add them.",
        ):
            with self.subTest(text=text):
                self.assertEqual(punk_context.verdict_points(text), [])

    def test_a_none_line_with_a_note_or_a_stop_does_not_warn(self):
        for after in ("None (the plan is complete)", "- None.", "**None.**", "_Nothing to apply_", "Nothing to apply.",
                      "1. N/A", "No point (all covered)."):
            with self.subTest(after=after):
                self.assertFalse(punk_context.lost_points(f"Approved.\n\n## Apply at execution\n{after}\n"))

    def test_none_after_the_next_heading_does_not_count(self):
        self.assertTrue(punk_context.lost_points("## Apply at execution\nShorten.\n## Notes\nNone\n"))

    def test_a_missing_title_is_not_a_lost_point(self):
        self.assertFalse(punk_context.lost_points("Approved. Shorten the intro."))
        self.assertFalse(punk_context.lost_points(""))

    def test_the_extractor_is_not_relaxed(self):
        for title in ("**Apply at execution:**", "Apply at execution:", "Apply at execution"):
            self.assertEqual(punk_context.verdict_points(f"{title}\n1. Add the date."), [], title)
        self.assertEqual(punk_context.verdict_points("## Apply at execution\n1. Add the date."), ["Add the date."])


class LostPointsFlowTests(FinalBase):
    LOST = "Approved.\n\n**Apply at execution:**\nShorten the intro and add the date."

    def test_no_approval_the_warning_is_in_next_and_the_mission_completes(self):
        self.light_to_verdict(self.LOST)
        out = self.verdict()
        self.assertEqual(out["next"]["action"], "completed")
        self.assertIn("r-003", out["next"]["warning"])
        self.assertIn("nobody will apply", out["next"]["warning"])
        self.assertNotIn("EXECUTION", self.phases())
        self.assertEqual(self.next_info()["warning"], out["next"]["warning"])
        self.assert_valid()

    def test_with_approval_the_warning_is_in_the_request_and_in_next(self):
        self.light_to_verdict(self.LOST, "--hitl-after-verdict")
        out = self.verdict()
        request = [e for e in self.events() if e["type"] == "hitl_requested"][-1]["payload"]
        self.assertEqual(request["kind"], "approval")
        self.assertTrue(request["reason"].startswith("Approve the verdict before the mission continues."))
        self.assertIn("Warning:", request["reason"])
        self.assertEqual(out["next"]["action"], "await_hitl")
        self.assertIn("Warning:", out["next"]["warning"])
        code, out = self.run_cli("approve")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["next"]["action"], "completed")  # no final correction
        self.assertNotIn("EXECUTION", self.phases())
        self.assert_valid()

    def test_the_title_in_a_sentence_gives_no_warning(self):
        self.light_to_verdict("Approved.\n\nApply at execution the points that follow: shorten the intro.")
        out = self.verdict()
        self.assertNotIn("warning", out["next"])

    def test_none_gives_no_warning_in_any_format(self):
        self.light_to_verdict("Approved.\n\n**Apply at execution:**\nNone.", "--hitl-after-verdict")
        out = self.verdict()
        self.assertNotIn("warning", out["next"])
        request = [e for e in self.events() if e["type"] == "hitl_requested"][-1]["payload"]
        self.assertNotIn("Warning", request["reason"])

    def test_no_warning_when_the_correction_is_off_or_atlas_executes(self):
        self.light_to_verdict(self.LOST, field=False)
        self.assertNotIn("warning", self.verdict()["next"])

    def test_a_not_approved_verdict_gives_no_warning(self):
        self.light_to_verdict(self.LOST)
        out = self.append(draft("punk-01-shaka", "verdict", self.LOST, refs=["r-002"], verdict="REJECTED"))
        self.assertEqual(out["next"]["action"], "failed")
        self.assertNotIn("warning", out["next"])

    def test_the_mission_method_is_ready_for_the_report(self):
        self.light_to_verdict(self.LOST)
        self.verdict()
        sys.path.insert(0, str(VEGAPUNK_DIR))
        try:
            from punk_core.mission import load_mission
        finally:
            sys.path.remove(str(VEGAPUNK_DIR))
        m, _, _ = load_mission(self.dir, VEGAPUNK_DIR)
        self.assertIn("r-003", m.lost_points_warning())
        self.assertFalse(m.final_correction_due())


class DeliveryValidationTests(FinalBase):
    def setUp(self):
        super().setUp()
        self.light_to_verdict(POINTS)
        self.verdict()  # r-003, the APPROVED verdict; EXECUTION by punk-03-edison is next

    def rev(self, content="The clean plan.", refs=("r-003", "r-002"), **extra):
        return draft("punk-03-edison", "revision", content, refs=list(refs), **extra)

    def rejected(self, *drafts):
        return self.append_error(json.dumps(list(drafts)))

    def test_no_revision_is_rejected_and_nothing_is_written(self):
        errors = self.rejected(draft("punk-03-edison", "note", "Just a note."))
        self.assertTrue(any("revision" in e for e in errors), errors)

    def test_two_revisions_are_rejected(self):
        errors = self.rejected(self.rev(), self.rev("Another."))
        self.assertTrue(any("exactly one" in e for e in errors), errors)

    def test_refs_without_the_approved_verdict_are_rejected(self):
        errors = self.rejected(self.rev(refs=("r-002",)))
        self.assertTrue(any("r-003" in e and "refs" in e for e in errors), errors)
        self.rejected(self.rev(refs=()))

    def test_record_ids_in_the_content_are_rejected(self):
        for text in ("As in r-002, do it.", "Done (R-003).", "Plan\nsee r-410", "r-1234 too"):
            errors = self.rejected(self.rev(text))
            self.assertTrue(any("record ids" in e for e in errors), errors)

    def test_texts_that_are_not_ids_of_the_mission_are_accepted(self):
        out = self.append(self.rev("See R-22, R-410, r-12 and R-999 in the spec."))
        self.assertEqual(out["next"]["action"], "completed")

    def test_words_that_only_look_like_ids_are_accepted(self):
        out = self.append(self.rev("Use the bar-12 and r-ray settings; pre-r-1x is fine."))
        self.assertEqual(out["next"]["action"], "completed")

    def test_the_word_limit_of_the_goal_is_not_checked(self):
        out = self.append(self.rev("word " * 5000))
        self.assertEqual(out["next"]["action"], "completed")

    def test_valid_delivery_with_flag_or_note(self):
        out = self.append(self.rev(), draft("punk-03-edison", "note", "The limit was tight.", refs=["r-003"]),
                          draft("punk-03-edison", "flag", "Open question.", refs=["r-003"]))
        self.assertEqual(out["next"]["action"], "completed")
        doc, _ = self.assert_valid()
        self.assertEqual([r["type"] for r in doc["records"][-3:]], ["revision", "note", "flag"])

    def test_valid_delivery_with_a_note_only_alongside(self):
        self.append(self.rev(), draft("punk-03-edison", "note", "The limit was tight."))
        doc, _ = self.assert_valid()
        self.assertEqual([r["type"] for r in doc["records"][-2:]], ["revision", "note"])

    def test_a_refusal_instead_of_the_revision_is_unchanged(self):
        out = self.append(base.refusal("punk-03-edison", "missing_input"))
        self.assertEqual(out["next"]["kind"], "refusal")

    def test_a_refusal_together_with_a_revision_is_rejected(self):
        self.rejected(self.rev(), base.refusal("punk-03-edison"))

    def test_the_delivery_rules_do_not_apply_outside_execution(self):
        self.dir = self.dir.parent / "other"  # a fresh mission in IDEATION: an id in a proposal is fine
        self.init("light")
        out = self.append(draft("punk-03-edison", "proposal", "See r-001 for the goal.", refs=["r-001"]))
        self.assertEqual(out["next"]["phase"], "VERDICT")


class EdisonContextTests(FinalBase):
    WORD_RULE = "Keep the content of each draft under about"

    def context(self, *args):
        code, out = self.run_cli("context", *args)
        self.assertEqual(code, 0, out)
        return out

    @staticmethod
    def ids(out):
        return [r["id"] for r in out["records"]]

    def context_at_execution(self, *extra):
        self.light_to_verdict(POINTS, *extra)
        self.verdict()
        nxt = self.next_info()
        self.assertEqual((nxt["phase"], nxt["actor"]), ("EXECUTION", "punk-03-edison"))
        return self.context()

    def test_execution_context_has_the_length_rule_and_not_the_word_rule(self):
        out = self.context_at_execution()
        rules = out["runtime_limits"]["rules"]
        self.assertFalse(any(self.WORD_RULE in r for r in rules), rules)
        self.assertTrue(any("goal or the constraints" in r for r in rules), rules)
        self.assertNotIn("draft_words", out["runtime_limits"])

    def test_execution_context_has_apply_at_execution_with_the_points(self):
        out = self.context_at_execution()
        self.assertEqual(out["apply_at_execution"], {
            "verdict": "r-003",
            "points": [{"n": 1, "text": "Add the date."}, {"n": 2, "text": "Shorten the intro."}],
        })

    def test_execution_context_has_the_verdict_and_the_plan_it_evaluated(self):
        out = self.context_at_execution()
        ids = self.ids(out)
        self.assertIn("r-003", ids)
        self.assertIn("r-002", ids)

    def test_the_plan_is_the_revision_after_a_revision_round(self):
        self.init("standard")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal", "Plan v1."))  # r-003
        self.append(draft("punk-02-lilith", "critique", blocking=True))  # r-004
        nxt = self.next_info()
        self.assertEqual((nxt["phase"], nxt["actor"]), ("REVISION", "punk-03-edison"))
        self.append(draft("punk-03-edison", "revision", "Plan v2.", refs=["r-004", "r-003"]))  # r-005
        self.append(draft("punk-02-lilith", "critique", blocking=False))  # r-006
        self.append(draft("punk-01-shaka", "verdict", POINTS, refs=["r-005"], verdict="APPROVED"))  # r-007
        nxt = self.next_info()
        self.assertEqual((nxt["phase"], nxt["actor"]), ("EXECUTION", "punk-03-edison"))
        ids = self.ids(self.context())
        self.assertIn("r-007", ids)
        self.assertIn("r-005", ids)

    def test_the_plan_is_included_even_if_the_verdict_refs_omit_it(self):
        self.light_to_verdict(POINTS)
        self.append(draft("punk-01-shaka", "verdict", POINTS, refs=[], verdict="APPROVED"))
        ids = self.ids(self.context())
        self.assertIn("r-002", ids)
        self.assertIn("r-003", ids)

    def test_ideation_and_revision_contexts_are_unchanged(self):
        self.init("standard")
        out = self.context()  # IDEATION by edison? (Pythagoras first in standard)
        rules = out["runtime_limits"]["rules"]
        self.assertTrue(any(self.WORD_RULE in r for r in rules))
        self.assertEqual(out["runtime_limits"]["draft_words"], punk_protocol.DRAFT_WORDS)
        self.assertNotIn("apply_at_execution", out)
        self.append(draft("punk-04-pythagoras", "finding"))
        out = self.context()  # IDEATION, Edison
        self.assertEqual(out["satellite"], "punk-03-edison")
        self.assertTrue(any(self.WORD_RULE in r for r in out["runtime_limits"]["rules"]))
        self.assertNotIn("apply_at_execution", out)
        self.append(draft("punk-03-edison", "proposal", "Plan v1."))
        self.append(draft("punk-02-lilith", "critique", blocking=True))
        out = self.context()  # REVISION, Edison
        self.assertEqual((out["state"]["phase"], out["satellite"]), ("REVISION", "punk-03-edison"))
        self.assertTrue(any(self.WORD_RULE in r for r in out["runtime_limits"]["rules"]))
        self.assertEqual(out["runtime_limits"]["draft_words"], punk_protocol.DRAFT_WORDS)
        self.assertNotIn("apply_at_execution", out)


class ReportTests(FinalBase):
    def report(self):
        code, out = self.run_cli("report")
        self.assertEqual(code, 0, out)
        return out, (self.dir / "deliverable.md").read_text(encoding="utf-8")

    def test_completed_report_delivers_the_final_revision_and_answer_md(self):
        self.light_to_verdict(POINTS)
        self.verdict()
        self.revision()
        out, text = self.report()
        self.assertEqual(out["record_ids"], ["r-004", "r-003"])
        self.assertIn("## r-004 — punk-03-edison (revision)\n\nThe clean plan.\n", text)
        self.assertNotIn("The plan.", text)
        self.assertNotIn("NOT CORRECTED", text)
        self.assertEqual(out["answer_path"], str(self.dir / "answer.md"))
        self.assertEqual((self.dir / "answer.md").read_bytes(), b"The clean plan.")

    def test_answer_md_is_exact_content_and_utf8(self):
        self.light_to_verdict(POINTS)
        self.verdict()
        content = "Línea 1\n\n  - ñ — ✓\n"
        self.append(draft("punk-03-edison", "revision", content, refs=["r-003", "r-002"]))
        self.report()
        self.assertEqual((self.dir / "answer.md").read_bytes(), content.encode("utf-8"))

    def test_without_correction_the_report_is_as_before_and_has_no_answer_md(self):
        self.light_to_verdict(NO_POINTS)
        self.verdict()
        out, text = self.report()
        self.assertNotIn("answer_path", out)
        self.assertFalse((self.dir / "answer.md").exists())
        self.assertEqual(out["record_ids"], ["r-002", "r-003"])
        self.assertNotIn("NOT CORRECTED", text)
        self.assertNotIn("## Warning", text)
        self.assertIn("## r-002 — punk-03-edison (proposal)\n\nThe plan.\n", text)

    def test_refusal_pause_shows_the_approved_plan_as_not_corrected(self):
        self.light_to_verdict(POINTS)
        self.verdict()
        self.append(base.refusal("punk-03-edison", "missing_input"))
        out, text = self.report()
        self.assertNotIn("answer_path", out)
        self.assertFalse((self.dir / "answer.md").exists())
        self.assertEqual(out["record_ids"][:2], ["r-002", "r-003"])
        self.assertIn("## r-002 — punk-03-edison (proposal) — NOT CORRECTED", text)
        self.assertIn("NOT applied", text)
        self.assertIn("The plan.", text)

    def test_incomplete_shows_the_plan_as_not_corrected(self):
        self.light_to_verdict(POINTS)
        self.verdict()
        self.append(base.refusal("punk-03-edison", "missing_input"))
        code, out = self.run_cli("decide", "--decision", "incomplete", "--reason", "Stop here")
        self.assertEqual(code, 0, out)
        _, text = self.report()
        self.assertIn("— NOT CORRECTED", text)
        self.assertIn("Stop here", text)

    def test_aborted_at_the_approval_shows_the_plan_as_not_corrected(self):
        self.light_to_verdict(POINTS, "--hitl-after-verdict")
        self.verdict()
        code, out = self.run_cli("abort", "--reason", "No")
        self.assertEqual(code, 0, out)
        out, text = self.report()
        self.assertIn("## r-002 — punk-03-edison (proposal) — NOT CORRECTED", text)
        self.assertFalse((self.dir / "answer.md").exists())

    def test_the_final_revision_is_delivered_even_when_the_mission_is_paused_later(self):
        self.light_to_verdict(POINTS, *YORK)
        self.verdict()
        self.revision()
        self.append(draft("punk-06-york", "ops_log", "Not ok.\n\nReady to close: no."))
        out, text = self.report()
        self.assertEqual(out["record_ids"][0], "r-004")
        self.assertNotIn("NOT CORRECTED", text)
        self.assertEqual((self.dir / "answer.md").read_bytes(), b"The clean plan.")

    def test_lost_points_warning_is_in_the_report(self):
        self.light_to_verdict("Approved.\n\n**Apply at execution:**\nShorten the intro and add the date.")
        self.verdict()
        out, text = self.report()
        self.assertIn("## Warning", text)
        self.assertIn("nobody will apply", text)
        self.assertNotIn("answer_path", out)
        self.assertNotIn("NOT CORRECTED", text)


class EndToEndTests(FinalBase):
    """The whole journey through the CLI, init to report, in Standard mode with human approval and no Atlas."""

    def test_init_to_report_with_approval_and_final_correction(self):
        out = self.init("standard", "--hitl-after-verdict")
        self.assertEqual(out["next"]["actor"], "punk-04-pythagoras")
        self.append(draft("punk-04-pythagoras", "finding"))
        self.append(draft("punk-03-edison", "proposal", "The plan."))
        self.append(draft("punk-02-lilith", "critique", blocking=False))
        out = self.append(draft("punk-01-shaka", "verdict", POINTS, refs=["r-003"], verdict="APPROVED"))
        self.assertEqual((out["next"]["action"], out["next"]["kind"]), ("await_hitl", "approval"))
        self.assertNotIn("warning", out["next"])

        code, out = self.run_cli("approve")
        self.assertEqual(code, 0, out)
        self.assertEqual((out["next"]["phase"], out["next"]["actor"], out["next"]["action"]),
                         ("EXECUTION", "punk-03-edison", "invoke_satellite"))
        self.assertTrue(out["next"]["context_file"].endswith(".json"))

        out = self.append(draft("punk-03-edison", "revision", "The clean plan.", refs=["r-005", "r-003"]))
        self.assertEqual(out["next"]["action"], "completed")
        self.assert_valid()

        code, out = self.run_cli("report")
        self.assertEqual(code, 0, out)
        self.assertTrue(out["passed_hitl"])  # Stella saw the verdict, not the corrected text
        self.assertEqual(out["status"], "completed")
        self.assertEqual(out["answer_path"], str(self.dir / "answer.md"))
        self.assertEqual((self.dir / "answer.md").read_bytes(), b"The clean plan.")
        self.assertEqual(out["record_ids"][0], "r-007")
        self.assertEqual(self.run_cli("show", "r-007")[1]["records"][0]["content"], "The clean plan.")


if __name__ == "__main__":
    unittest.main()
