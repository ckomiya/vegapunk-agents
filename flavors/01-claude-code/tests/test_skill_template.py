# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""A net against drift between the /vegapunk skill and punk_records.py.

It reads the generated SKILL.md; it does not test how a model behaves.
"""
from __future__ import annotations

import argparse
import re
import sys
import unittest
from pathlib import Path

CLAUDE_DIR = Path(__file__).resolve().parent.parent / ".claude"
sys.path.insert(0, str(CLAUDE_DIR / "vegapunk"))
try:
    import punk_records
finally:
    sys.path.remove(str(CLAUDE_DIR / "vegapunk"))

# Subcommands neither Stella nor the engine uses (read-only ones could be listed here).
# check-citations: a post-hoc tool for people and evaluation scripts; the skill does not call it.
UNUSED_SUBCOMMANDS: set[str] = {"check-citations"}


def subcommands() -> dict[str, argparse.ArgumentParser]:
    parser = punk_records.build_parser()
    return next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices


class SkillTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = (CLAUDE_DIR / "skills" / "vegapunk" / "SKILL.md").read_text(encoding="utf-8")
        # Only the engine's own instructions: the coordinator section is copied from core/
        # and would satisfy these checks by itself.
        cls.engine, marker, _ = text.partition("# Coordinator conduct toward Stella")
        assert marker, "coordinator section not found"

    def test_mentions_the_0_3_cycle(self):
        for term in ("`decide", "`--research-rounds`", "`flag", "`ops_not_ready`", "`refusal`", "`incomplete`", "--reason-file"):
            with self.subTest(term=term):
                self.assertIn(term, self.engine)

    def test_every_subcommand_appears(self):
        for name in set(subcommands()) - UNUSED_SUBCOMMANDS:
            with self.subTest(subcommand=name):
                self.assertRegex(self.engine, rf"`{re.escape(name)}[` ]")

    def test_every_decision_appears(self):
        decide = subcommands()["decide"]
        choices = next(a.choices for a in decide._actions if a.dest == "decision")
        for choice in choices:
            with self.subTest(decision=choice):
                self.assertIn(f"decide --decision {choice}", self.engine)

    def test_fixed_invocation_text_matches_the_template(self):
        def fixed_lines(text):
            return [line for line in text.splitlines() if line.startswith("Read the file <context_file>")]

        template = fixed_lines((CLAUDE_DIR.parent / "templates" / "skill-vegapunk.md").read_text(encoding="utf-8"))
        self.assertEqual(len(template), 1)
        self.assertEqual(fixed_lines(self.engine), template)

    # -- final correction (specification 0.6.0) --------------------------------
    def flat(self):
        return " ".join(self.engine.split())

    def test_approval_pause_explains_the_final_correction(self):
        approval = self.flat().split("#### kind: approval", 1)[1].split("#### kind: refusal", 1)[0]
        for phrase in ("Atlas is not in the roster", "Apply at execution", "starts the final correction",
                       "covers the verdict, not the corrected text", "see the corrected text at the end"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, approval)

    def test_warnings_are_shown_verbatim(self):
        flat = self.flat()
        self.assertIn("If `next.warning` is present, show it to Stella verbatim", flat)
        approval = flat.split("#### kind: approval", 1)[1].split("#### kind: refusal", 1)[0]
        self.assertIn("`next.warning`", approval)
        self.assertIn('If `deliverable.md` has a "Warning" section', flat)

    def test_final_report_always_shows_the_final_revision(self):
        report = self.flat().split("### completed / incomplete / failed / aborted", 1)[1]
        self.assertIn("If `report` returned `answer_path`", report)
        sentence = report.split("If `report` returned `answer_path`", 1)[1].split("- If the status", 1)[0]
        for phrase in ("ALWAYS show", "with `show`", "even if `passed_hitl` is true", "Stella has not seen it",
                       "Give her the `answer_path`"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, sentence)

    def test_uncorrected_plan_is_shown_as_not_corrected(self):
        report = self.flat().split("### completed / incomplete / failed / aborted", 1)[1]
        self.assertIn("`incomplete` or `aborted` and the correction was due but not made", report)
        self.assertIn("NOT CORRECTED", report)
        self.assertIn("is NOT corrected", report)

    def test_execution_is_not_assumed_to_be_atlas_and_a_revision_is_not_only_revision(self):
        flat = self.flat()
        self.assertIn("In EXECUTION the actor is `punk-05-atlas`", flat)
        self.assertIn("`punk-03-edison` (it writes one `revision`)", flat)
        self.assertIn("a `revision` is not only a REVISION-phase record", flat)
        self.assertIn("Without punk-05-atlas, EXECUTION is not skipped", flat)
        # the roster summary no longer says Atlas is the only possible executor in a way that hides the correction
        self.assertIn("only `punk-03-edison` (final correction) or `punk-05-atlas` (execution)", flat)


if __name__ == "__main__":
    unittest.main()
