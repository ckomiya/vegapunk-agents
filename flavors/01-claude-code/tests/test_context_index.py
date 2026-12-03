# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""The context index (`records_not_passed`) and York's list (`apply_at_execution`).

The data below is the shape (ids, authors, types, iterations, phases, refs) of the recorded missions P12 and
P10, plus the literal "Apply at execution" sections of their verdicts; record contents are placeholders.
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
    from punk_core.context import build_context, sources_index, verdict_points, write_context_file
    from punk_core.mission import load_mission
    from punk_core.storage import dump_json
finally:
    sys.path.remove(str(VEGAPUNK_DIR))

SATELLITES = ["punk-01-shaka", "punk-02-lilith", "punk-03-edison", "punk-04-pythagoras", "punk-05-atlas",
              "punk-06-york"]
ENTRY_KEYS = {"id", "author", "type", "iteration", "phase", "refs"}
TOP_KEYS = ["ok", "satellite", "mission", "state", "runtime_limits", "records", "records_not_passed"]
NOT_PASSED_RULE = (
    "`records_not_passed` lists records you may read that were not passed to you "
    "(id, author, type, iteration, phase, number of refs). They exist, but you were not given them: "
    "do not cite them in `refs`; if you need one, ask for it in a `note`."
)
ATLAS_KEYS = TOP_KEYS + ["sources"]
SEARCH_RULE = (
    "Web searches: at most 6 per research round, counted across all your invocations in the round. "
    "If a search is refused because the budget is used, do not look for another way around it: "
    "structure what you have and declare what is still open in `gaps`."
)
SOURCES_RULE = (
    "`sources` lists the external sources behind the findings you were given, each with an id (S1…), "
    "its URL and how it was read (opened or snippet). When the mission's constraints require citing sources, "
    "cite them in the deliverables with their URL; a record id is not a source a reader can open."
)
R008 = {"id": "r-008", "author": "punk-04-pythagoras", "type": "note", "iteration": 0, "phase": "RESEARCH", "refs": 1}
VERDICT_PREFIX = (
    "## Required changes\nNone.\n\n## Non-blocking improvements\n"
    "- State a headline label for the recommendation.\n\n"
)
P9_LAST_POINT = "This is a technical verdict only. The human gate is separate."

P12_SECTION = "\n".join(
    [
    '## Apply at execution',
    'Atlas must apply these in the two files:',
    '1. State the peer-price assumption (a stated discount to the shop rate) and the expected rental length. Ask for rental length in the Experiment 1 survey. Report the share of rentals of 2 days or longer in Experiment 3 (r-021 issue 1).',
    '2. Write the half-scale Experiment 3 thresholds as numbers. Fix the Experiment 2 scaling rule and a minimum floor before the ads run (r-021 issue 2).',
    '3. Specify how the 15% commission is collected in each payment mode, including cash on delivery. Say what the repair fund covers, or remove it. Record direct owner-renter dealings (r-021 issue 3).',
    '4. Say that a repeat rate measured within 6 weeks is a weak signal, or count a booked second rental as a repeat (r-021 issue 4).',
    "5. Mark every snippet-level finding as an estimate or as unverified in the report. Use the r-011 drill price (about S/ 100), not the r-005 S/ 499.90 figure. Say Alquilab's 2026 status is unknown. Do not give an apartment-share number (r-006, r-014). Treat the 2012 neighbor-trust figure as dated (r-012).",
    ]
)

P11_SECTION = "\n".join(
    [
    '## Apply at execution',
    '- Write explicit "Hypothesis" and "Method" lines for each experiment in experiment-plan.md, along with cost, duration and success threshold.',
    '- State the order and week windows of the three experiments. Say that experiment 2 lends do not count toward the 10 paid rentals in experiment 3. Name the survey recruitment channel, and avoid recruiting only from the same building groups used for outreach (r-015, issue 2).',
    '- Measure owner lend conversion only among owners whose tool type received at least one request. Route a demand shortfall to the "improve acquisition, retest once" branch before the NO-GO rule (r-015, issue 1).',
    '- In the report, use r-009 over r-005 for Sodimac: rental is unconfirmed and no rental rate was found. Use r-008 over r-002 for Lumoid: the stated cause was funding. Mark Peerby, the Fat Llama brand retirement and SnapGoods as unverified. Mark the 89.3% figure as not tied to a specific PDF. Mark all snippet-level figures as such.',
    '- Label every estimate (S/20 example, reach and request counts, apartment density) with what it rests on.',
    ]
)

SMOKE_SECTION = "\n".join(
    [
    '## Apply at execution',
    '- Fix the collision rule: an unrelated same-name file is distinguished by changing the description, not by bumping vNN.',
    '- Name the location of the code list, with the check-then-append instruction.',
    '- State a 60-character maximum name length as a rule.',
    '- Keep the final text to one page.',
    ]
)

P10_SECTION = "\n".join(
    [
    '## Apply at execution',
    "- In experiment-plan.md, define 'accept' as a real paid subscription month or a pre-payment, and give the basis for the S/25 threshold as an estimate. Say that economics are logged separately for any tool above the typical drill value, for example a pressure washer, if one is listed.",
    '- State that Exp 2 sign-ups form the renter pool for Exp 3.',
    '- Give approximate line amounts for Exp 3 and name the source of the Exp 2 refund float within the US$425 total.',
    '- In validation-report.md, label the r-002 to r-006 and r-008 sources as excerpt-level, foreign and not Lima-specific. Cite only records that exist in Punk Records. Do not cite r-010 unless it can be confirmed.',
    '- Mark every estimate (S/15 rental, S/2.25 commission, S/25, 60%, US$2-4 per sign-up) as an estimate and say what it rests on.',
    ]
)

P9_SECTION = "\n".join(
    [
    '## Apply at execution',
    '- Mark every price and rental rate (Sodimac, Mercado Libre, S/ 20-25 per day) as an unverified estimate. List the rate checks and the second failure source under "What would change the recommendation" (r-016 issue 3).',
    '- State in the report that a GO is essentially unreachable from this test, and that the realistic outcomes are pivot or one larger test. Exclude or flag promotion-driven rentals in the projection (r-016 issue 1).',
    '- Run high-value rentals one at a time, or draw on the unallocated US$100 to raise the deposit float. Add a fallback to the personal-data gate (for example no ID record and a higher deposit), because a 50% deposit on a S/ 600 tool is about US$81 against an US$80 float (r-016 issue 2).',
    '- Keep the budget statement at one total: US$300 of line items plus US$100 reserve is US$400, with US$100 unallocated and under the US$500 limit.',
    "- Keep r-002 and r-003 flagged as one founder's self-report from Berlin. Keep r-004, r-006 and r-007 labelled Unverified. Give each of the 3 experiments an explicit hypothesis line, and write no file other than validation-report.md and experiment-plan.md.",
    '- This is a technical verdict only. The human gate is separate.',
    ]
)

REJECTED_SECTION = "\n".join(
    [
    '## Apply at execution',
    'Not applicable. The verdict is not APPROVED.',
    ]
)

P12_POINTS = [
    'State the peer-price assumption (a stated discount to the shop rate) and the expected rental length. Ask for rental length in the Experiment 1 survey. Report the share of rentals of 2 days or longer in Experiment 3 (r-021 issue 1).',
    'Write the half-scale Experiment 3 thresholds as numbers. Fix the Experiment 2 scaling rule and a minimum floor before the ads run (r-021 issue 2).',
    'Specify how the 15% commission is collected in each payment mode, including cash on delivery. Say what the repair fund covers, or remove it. Record direct owner-renter dealings (r-021 issue 3).',
    'Say that a repeat rate measured within 6 weeks is a weak signal, or count a booked second rental as a repeat (r-021 issue 4).',
    "Mark every snippet-level finding as an estimate or as unverified in the report. Use the r-011 drill price (about S/ 100), not the r-005 S/ 499.90 figure. Say Alquilab's 2026 status is unknown. Do not give an apartment-share number (r-006, r-014). Treat the 2012 neighbor-trust figure as dated (r-012).",
]

P11_POINTS = [
    'Write explicit "Hypothesis" and "Method" lines for each experiment in experiment-plan.md, along with cost, duration and success threshold.',
    'State the order and week windows of the three experiments. Say that experiment 2 lends do not count toward the 10 paid rentals in experiment 3. Name the survey recruitment channel, and avoid recruiting only from the same building groups used for outreach (r-015, issue 2).',
    'Measure owner lend conversion only among owners whose tool type received at least one request. Route a demand shortfall to the "improve acquisition, retest once" branch before the NO-GO rule (r-015, issue 1).',
    'In the report, use r-009 over r-005 for Sodimac: rental is unconfirmed and no rental rate was found. Use r-008 over r-002 for Lumoid: the stated cause was funding. Mark Peerby, the Fat Llama brand retirement and SnapGoods as unverified. Mark the 89.3% figure as not tied to a specific PDF. Mark all snippet-level figures as such.',
    'Label every estimate (S/20 example, reach and request counts, apartment density) with what it rests on.',
]

SMOKE_POINTS = [
    'Fix the collision rule: an unrelated same-name file is distinguished by changing the description, not by bumping vNN.',
    'Name the location of the code list, with the check-then-append instruction.',
    'State a 60-character maximum name length as a rule.',
    'Keep the final text to one page.',
]

P12_ROWS = [
    ["r-001", "stella", "goal", 0, "DEFINED", [], None, None, None],
    ["r-002", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001"], None, None, None],
    ["r-003", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001"], None, None, None],
    ["r-004", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001"], None, None, None],
    ["r-005", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001"], None, None, None],
    ["r-006", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001"], None, None, None],
    ["r-007", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001"], None, None, None],
    ["r-008", "punk-04-pythagoras", "note", 0, "RESEARCH", ["r-001"], None, None, None],
    ["r-009", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001", "r-005"], None, None, None],
    ["r-010", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001", "r-005"], None, None, None],
    ["r-011", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-005"], None, None, None],
    ["r-012", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-007"], None, None, None],
    ["r-013", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-007"], None, None, None],
    ["r-014", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-006"], None, None, None],
    ["r-015", "punk-04-pythagoras", "note", 0, "RESEARCH", ["r-008"], None, None, None],
    ["r-016", "punk-03-edison", "proposal", 0, "IDEATION", ["r-001", "r-002", "r-003", "r-005", "r-006", "r-009", "r-011", "r-012", "r-013", "r-014", "r-015"], None, None, None],
    ["r-017", "punk-02-lilith", "critique", 0, "CRITIQUE", ["r-016"], True, None, None],
    ["r-018", "punk-03-edison", "revision", 1, "REVISION", ["r-016", "r-017", "r-002", "r-003", "r-009", "r-011", "r-013", "r-014", "r-015"], None, None, None],
    ["r-019", "punk-02-lilith", "critique", 1, "CRITIQUE", ["r-018", "r-017"], True, None, None],
    ["r-020", "punk-03-edison", "revision", 2, "REVISION", ["r-018", "r-019", "r-017", "r-009", "r-011", "r-013", "r-014"], None, None, None],
    ["r-021", "punk-02-lilith", "critique", 2, "CRITIQUE", ["r-020", "r-019"], False, None, None],
    ["r-022", "punk-01-shaka", "verdict", 2, "VERDICT", ["r-020", "r-017", "r-019", "r-021"], None, None, "APPROVED"],
    ["r-023", "stella", "approval", 2, "HITL_APPROVAL", ["r-022"], None, None, None],
    ["r-024", "punk-05-atlas", "artifact", 2, "EXECUTION", ["r-020", "r-022", "r-023"], None, None, None],
    ["r-025", "punk-06-york", "ops_log", 2, "OPERATIONS", ["r-001", "r-015", "r-020", "r-022", "r-023", "r-024"], None, None, None],
    ["r-026", "punk-06-york", "note", 2, "OPERATIONS", ["r-015"], None, None, None],
]
P12_INVOCATIONS = [  # satellite, records existing, phase, iteration, research_round, passed, readable
    ["punk-04-pythagoras", 1, "RESEARCH", 0, 1, 1, 1],
    ["punk-04-pythagoras", 8, "RESEARCH", 0, 2, 8, 8],
    ["punk-03-edison", 15, "IDEATION", 0, 2, 15, 15],
    ["punk-02-lilith", 16, "CRITIQUE", 0, 2, 16, 16],
    ["punk-03-edison", 17, "REVISION", 1, 2, 17, 17],
    ["punk-02-lilith", 18, "CRITIQUE", 1, 2, 18, 18],
    ["punk-03-edison", 19, "REVISION", 2, 2, 18, 19],
    ["punk-02-lilith", 20, "CRITIQUE", 2, 2, 19, 20],
    ["punk-01-shaka", 21, "VERDICT", 2, 2, 20, 21],
    ["punk-05-atlas", 23, "EXECUTION", 2, 2, 19, 20],
    ["punk-06-york", 24, "OPERATIONS", 2, 2, 23, 24],
]

P10_ROWS = [
    ["r-001", "stella", "goal", 0, "DEFINED", [], None, None, None],
    ["r-002", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001"], None, None, None],
    ["r-003", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001"], None, None, None],
    ["r-004", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001"], None, None, None],
    ["r-005", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001"], None, None, None],
    ["r-006", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001"], None, None, None],
    ["r-007", "punk-04-pythagoras", "note", 0, "RESEARCH", ["r-001"], None, None, None],
    ["r-008", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-001", "r-005"], None, None, None],
    ["r-009", "punk-04-pythagoras", "finding", 0, "RESEARCH", ["r-006"], None, None, None],
    ["r-010", "punk-04-pythagoras", "note", 0, "RESEARCH", ["r-007"], None, None, None],
    ["r-011", "punk-03-edison", "proposal", 0, "IDEATION", ["r-001", "r-002", "r-003", "r-004", "r-005", "r-006", "r-008", "r-009", "r-010"], None, None, None],
    ["r-012", "punk-02-lilith", "critique", 0, "CRITIQUE", ["r-011"], True, None, None],
    ["r-013", "punk-03-edison", "revision", 1, "REVISION", ["r-011", "r-012", "r-003", "r-005", "r-006", "r-009"], None, None, None],
    ["r-014", "punk-02-lilith", "critique", 1, "CRITIQUE", ["r-013", "r-012"], True, None, None],
    ["r-015", "punk-03-edison", "revision", 2, "REVISION", ["r-011", "r-013", "r-014", "r-012"], None, None, None],
    ["r-016", "punk-02-lilith", "critique", 2, "CRITIQUE", ["r-015", "r-014"], False, None, None],
    ["r-017", "punk-01-shaka", "verdict", 2, "VERDICT", ["r-015", "r-012", "r-014", "r-016"], None, None, "APPROVED"],
    ["r-018", "stella", "approval", 2, "HITL_APPROVAL", ["r-017"], None, None, None],
    ["r-019", "punk-05-atlas", "refusal", 2, "EXECUTION", ["r-017", "r-018", "r-015"], None, None, None],
    ["r-020", "stella", "note", 2, "EXECUTION", ["r-019"], None, None, None],
    ["r-021", "punk-05-atlas", "refusal", 2, "EXECUTION", ["r-015", "r-017", "r-018", "r-020"], None, None, None],
]
P10_INVOCATIONS = [  # satellite, records existing, phase, iteration, research_round, passed, readable
    ["punk-04-pythagoras", 1, "RESEARCH", 0, 1, 1, 1],
    ["punk-04-pythagoras", 7, "RESEARCH", 0, 2, 7, 7],
    ["punk-03-edison", 10, "IDEATION", 0, 2, 10, 10],
    ["punk-02-lilith", 11, "CRITIQUE", 0, 2, 11, 11],
    ["punk-03-edison", 12, "REVISION", 1, 2, 12, 12],
    ["punk-02-lilith", 13, "CRITIQUE", 1, 2, 13, 13],
    ["punk-03-edison", 14, "REVISION", 2, 2, 12, 14],
    ["punk-02-lilith", 15, "CRITIQUE", 2, 2, 13, 15],
    ["punk-01-shaka", 16, "VERDICT", 2, 2, 14, 16],
    ["punk-05-atlas", 18, "EXECUTION", 2, 2, 13, 15],
    ["punk-05-atlas", 20, "EXECUTION", 2, 2, 14, 16],
]



def run_cli(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = punk_records.main(argv)
    assert code == 0, out.getvalue()


def record(row, content=None):
    rid, author, rtype, iteration, phase, refs, blocking, resolutions, verdict = row
    rec = {"id": rid, "author": author, "type": rtype, "phase": phase, "iteration": iteration,
           "content": content or f"Content of {rid}.", "refs": list(refs), "created_at": "2026-01-01T00:00:00Z"}
    if blocking is not None:
        rec["blocking"] = blocking
    if resolutions is not None:
        rec["flag_resolutions"] = resolutions
    if verdict is not None:
        rec["verdict"] = verdict
    return rec


class Fixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name) / "mission"

    def mission(self, rows, phase, iteration, research_round=2, contents=None):
        """A mission whose records are `rows` (full roster), in the given state."""
        run_cli(["init", "--mission-dir", str(self.dir), "--goal", "g", "--mode", "full"])
        path = self.dir / "punk-records.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["records"] = [record(r, (contents or {}).get(r[0])) for r in rows]
        doc["state"].update(phase=phase, iteration=iteration, research_round=research_round)
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        return load_mission(self.dir, punk_records.HERE)[0]

    def p12_york(self, **kwargs):
        """The York mission of P12: 24 records, r-022 is the verdict with the literal section."""
        contents = {"r-022": VERDICT_PREFIX + P12_SECTION}
        return self.mission(P12_ROWS[:24], "OPERATIONS", 2, contents=contents, **kwargs)


class VerdictPointsRules(unittest.TestCase):
    H = "## Apply at execution\n"

    def check(self, content, expected):
        self.assertEqual(verdict_points(content), expected)

    def test_dash_and_star_bullets(self):
        self.check(self.H + "- a\n- b", ["a", "b"])
        self.check(self.H + "* a\n* b", ["a", "b"])

    def test_numbered_points_with_dot_and_parenthesis(self):
        self.check(self.H + "1. a\n2) b", ["a", "b"])

    def test_crlf_and_lone_cr(self):
        self.check("## Apply at execution\r\n- a\r\n- b\r\n", ["a", "b"])
        self.check("## Apply at execution\r- a\r- b", ["a", "b"])

    def test_heading_level_colon_and_case(self):
        self.check("### Apply at execution:\n- a", ["a"])
        self.check("###### Apply at execution :  \n- a", ["a"])
        self.check("## APPLY AT EXECUTION\n- a", ["a"])
        self.check("   ## apply at Execution\n- a", ["a"])

    def test_four_spaces_is_not_a_heading(self):
        self.check("    ## Apply at execution\n- a", [])

    def test_the_text_is_stripped(self):
        self.check(self.H + "-   a  b   ", ["a  b"])

    def test_an_intro_sentence_before_the_first_point_is_ignored(self):
        self.check(self.H + "Atlas must apply these:\n- a\n- b", ["a", "b"])
        self.check(self.H + "-a\n- b", ["b"])

    def test_a_stray_indented_line_before_the_first_point_is_ignored(self):
        self.check(self.H + "  stray\n- a", ["a"])

    def test_a_continuation_line_joins_its_point(self):
        self.check(self.H + "- a long\n  continued line\n- b", ["a long continued line", "b"])
        self.check(self.H + "- a\n\tmore\n- b", ["a more", "b"])

    def test_sub_bullets_are_not_new_points(self):
        self.check(self.H + "- a\n  - sub\n- b", ["a - sub", "b"])
        self.check(self.H + "1. a\n   1. sub\n2. b", ["a 1. sub", "b"])

    def test_a_blank_line_does_not_end_the_list(self):
        self.check(self.H + "- a\n\n- b\n\n\n- c", ["a", "b", "c"])

    def test_unindented_prose_after_the_list_ends_it(self):
        self.check(self.H + "- a\nThis is a note.\n- b", ["a"])

    def test_the_next_heading_ends_the_list(self):
        self.check(self.H + "- a\n## Other\n- b", ["a"])
        self.check(self.H + "- a\n   ### Other\n- b", ["a"])
        self.check(self.H + "## Other\n- b", [])

    def test_the_section_stops_at_a_heading_and_ignores_what_came_before(self):
        self.check("## Non-blocking improvements\n- x\n" + self.H + "- a\n", ["a"])

    def test_only_the_first_heading_counts(self):
        self.check(self.H + "- a\n" + self.H + "- b", ["a"])
        self.check(self.H + self.H + "- b", [])

    def test_a_bold_heading_is_not_recognized_known_limit(self):
        self.check("**Apply at execution**\n- a", [])
        self.check("## **Apply at execution**\n- a", [])

    def test_no_heading_or_no_content_gives_no_points(self):
        self.check("", [])
        self.check("- a\n- b", [])
        self.check("## Required changes\nNone.\n", [])

    def test_a_single_none_point_means_no_points(self):
        self.check(self.H + "- None", [])
        self.check(self.H + "- None.", [])
        self.check(self.H + "- N/A", [])
        self.check(self.H + "* n/a, nothing to apply", [])
        self.check(self.H + "1. Not applicable here", [])
        self.check(self.H + "None.", [])
        self.check(self.H + "Not applicable. The verdict is not APPROVED.", [])

    def test_none_is_a_point_when_there_is_more_than_one_or_it_is_another_word(self):
        self.check(self.H + "- None\n- b", ["None", "b"])
        self.check(self.H + "- Nonexistent file", ["Nonexistent file"])
        self.check(self.H + "- Not applicable\n  but see r-001", [])


class VerdictPointsCorpus(unittest.TestCase):
    def test_p12_five_literal_points(self):
        got = verdict_points(VERDICT_PREFIX + P12_SECTION)
        self.assertEqual(len(got), 5)
        self.assertTrue(got[0].startswith("State the peer-price assumption (a stated discount to the shop rate)"))
        self.assertTrue(got[4].endswith("Treat the 2012 neighbor-trust figure as dated (r-012)."))
        self.assertEqual(got, P12_POINTS)

    def test_p11_five_points(self):
        self.assertEqual(verdict_points(P11_SECTION), P11_POINTS)
        self.assertEqual(len(P11_POINTS), 5)

    def test_smoke_four_points(self):
        self.assertEqual(verdict_points(SMOKE_SECTION), SMOKE_POINTS)
        self.assertEqual(len(SMOKE_POINTS), 4)

    def test_p10_five_points(self):
        got = verdict_points(P10_SECTION)
        self.assertEqual(len(got), 5)
        self.assertTrue(got[0].startswith("In experiment-plan.md, define 'accept'"))
        self.assertTrue(got[4].startswith("Mark every estimate (S/15 rental"))

    def test_a_rejected_verdict_and_one_without_the_section_give_none(self):
        self.assertEqual(verdict_points(REJECTED_SECTION), [])
        self.assertEqual(verdict_points("## Decision\nAPPROVED.\n\n## Required changes\nNone.\n"), [])

    def test_p9_known_failure_the_closing_note_counts_as_a_point(self):
        """DOCUMENTED KNOWN FAILURE (not fixed on purpose): by hand there are 5 improvements, the rule gives 6."""
        got = verdict_points(P9_SECTION)
        self.assertEqual(len(got), 6)
        self.assertEqual(got[5], P9_LAST_POINT)
        self.assertTrue(got[0].startswith("Mark every price and rental rate (Sodimac, Mercado Libre"))
        self.assertTrue(got[4].endswith("write no file other than validation-report.md and experiment-plan.md."))


class RecordsNotPassed(Fixture):
    def not_passed(self, mission, satellite, full=False, include=()):
        return build_context(mission, satellite, full, list(include))["records_not_passed"]

    def test_p12_york_lists_exactly_r008(self):
        m = self.p12_york()
        ctx = build_context(m, "punk-06-york", False, [])
        self.assertEqual(ctx["records_not_passed"], [R008])
        self.assertEqual(len(ctx["records"]), 23)
        self.assertEqual(ctx["selection"]["records_passed"], 23)
        self.assertEqual(ctx["selection"]["records_readable"], 24)
        self.assertEqual(ctx["selection"]["records_passed"] + len(ctx["records_not_passed"]),
                         ctx["selection"]["records_readable"])
        self.assertNotIn("r-008", [r["id"] for r in ctx["records"]])

    def test_every_entry_has_exactly_the_metadata_keys_and_never_content(self):
        m = self.p12_york()
        for satellite in SATELLITES:
            for entry in self.not_passed(m, satellite):
                self.assertEqual(set(entry), ENTRY_KEYS)
                self.assertNotIn("content", entry)
        self.assertEqual(list(self.not_passed(m, "punk-06-york")[0]), ["id", "author", "type", "iteration", "phase", "refs"])

    def test_refs_is_the_number_of_refs(self):
        m = self.mission(P12_ROWS[:24], "OPERATIONS", 2)
        for satellite in ("punk-04-pythagoras", "punk-02-lilith"):
            for entry in self.not_passed(m, satellite):
                row = next(r for r in P12_ROWS if r[0] == entry["id"])
                self.assertEqual(entry["refs"], len(row[5]))
        m.doc["records"][14]["refs"] = ["r-008", "r-001", "r-002"]  # r-015
        self.assertEqual(next(e for e in self.not_passed(m, "punk-04-pythagoras") if e["id"] == "r-015")["refs"], 3)
        m.doc["records"][7]["refs"] = []  # r-008
        self.assertEqual(self.not_passed(m, "punk-04-pythagoras")[0]["refs"], 0)
        m.doc["records"][7]["refs"] = ["r-001", "r-001"]
        self.assertEqual(self.not_passed(m, "punk-04-pythagoras")[0]["refs"], 2)

    def test_the_list_is_in_id_order(self):
        m = self.mission(P12_ROWS[:24], "OPERATIONS", 2)
        ids = [e["id"] for e in self.not_passed(m, "punk-04-pythagoras")]
        self.assertEqual(ids, ["r-008", "r-015"])

    def test_only_readable_types_appear(self):
        m = self.mission(P12_ROWS[:24], "OPERATIONS", 2)
        pythagoras = build_context(m, "punk-04-pythagoras", False, [])
        self.assertEqual([e["id"] for e in pythagoras["records_not_passed"]], ["r-008", "r-015"])
        self.assertEqual({e["type"] for e in pythagoras["records_not_passed"]}, {"note"})
        passed = {r["id"] for r in pythagoras["records"]}
        self.assertEqual(
            passed | {"r-008", "r-015"},
            {r[0] for r in P12_ROWS[:24] if r[2] in ("goal", "finding", "critique", "flag", "note")})
        lilith = self.not_passed(m, "punk-02-lilith")
        self.assertEqual([e["id"] for e in lilith], ["r-008"])
        for satellite, ids in (("punk-04-pythagoras", {"r-016", "r-018", "r-020", "r-022", "r-023", "r-024"}),
                               ("punk-02-lilith", {"r-022", "r-023", "r-024"})):
            self.assertFalse(ids & {e["id"] for e in self.not_passed(m, satellite)})

    def test_the_list_is_empty_when_nothing_is_missing_and_always_present(self):
        m = self.mission(P12_ROWS[:6], "RESEARCH", 0)
        for satellite in SATELLITES:
            ctx = build_context(m, satellite, False, [])
            self.assertIn("records_not_passed", ctx)
            self.assertEqual(ctx["records_not_passed"], [])

    def test_full_passes_everything_so_the_list_is_empty(self):
        m = self.p12_york()
        ctx = build_context(m, "punk-06-york", True, [])
        self.assertEqual(ctx["records_not_passed"], [])
        self.assertEqual(len(ctx["records"]), 24)
        self.assertEqual(ctx["selection"]["mode"], "full")

    def test_include_moves_a_record_from_the_list_to_records(self):
        m = self.p12_york()
        ctx = build_context(m, "punk-06-york", False, ["r-008"])
        self.assertEqual(ctx["records_not_passed"], [])
        self.assertIn("r-008", [r["id"] for r in ctx["records"]])
        self.assertEqual(ctx["selection"]["records_passed"], 24)
        pythagoras = build_context(m, "punk-04-pythagoras", False, ["r-008"])
        self.assertEqual([e["id"] for e in pythagoras["records_not_passed"]], ["r-015"])
        self.assertIn("r-008", [r["id"] for r in pythagoras["records"]])

    def test_p12_recorded_invocations(self):
        self.assert_invocations(P12_ROWS, P12_INVOCATIONS, {6, 7, 8, 9, 10}, ["r-008"])

    def test_p10_recorded_invocations(self):
        self.assert_invocations(P10_ROWS, P10_INVOCATIONS, {6, 7, 8, 9, 10}, ["r-007", "r-010"])

    def assert_invocations(self, rows, invocations, with_missing, missing):
        for number, (satellite, upto, phase, iteration, rnd, passed, readable) in enumerate(invocations):
            with self.subTest(invocation=number + 1, satellite=satellite):
                self.dir = Path(self._tmp.name) / f"mission-{number}"
                m = self.mission(rows[:upto], phase, iteration, research_round=rnd)
                ctx = build_context(m, satellite, False, [])
                self.assertEqual((ctx["selection"]["records_passed"], ctx["selection"]["records_readable"]),
                                 (passed, readable))
                self.assertEqual([e["id"] for e in ctx["records_not_passed"]],
                                 missing if number in with_missing else [])
                self.assertEqual(len(ctx["records"]) + len(ctx["records_not_passed"]), readable)


class ApplyAtExecution(Fixture):
    def york_points(self, content):
        m = self.mission(P12_ROWS[:24], "OPERATIONS", 2, contents={"r-022": content})
        return build_context(m, "punk-06-york", False, [])["apply_at_execution"]

    def test_p12_york_has_the_five_literal_points_numbered_from_1(self):
        ctx = build_context(self.p12_york(), "punk-06-york", False, [])
        self.assertEqual(ctx["apply_at_execution"], {
            "verdict": "r-022", "points": [{"n": n, "text": t} for n, t in enumerate(P12_POINTS, 1)]})
        self.assertEqual([p["n"] for p in ctx["apply_at_execution"]["points"]], [1, 2, 3, 4, 5])
        self.assertTrue(ctx["apply_at_execution"]["points"][0]["text"].startswith("State the peer-price assumption"))
        self.assertTrue(ctx["apply_at_execution"]["points"][4]["text"].endswith("as dated (r-012)."))

    def test_p11_and_smoke_york_lists(self):
        for section, points in ((P11_SECTION, P11_POINTS), (SMOKE_SECTION, SMOKE_POINTS)):
            got = self.york_points(section)
            self.assertEqual(got["points"], [{"n": n, "text": t} for n, t in enumerate(points, 1)])
            self.assertEqual(got["verdict"], "r-022")
            self.dir = self.dir.parent / (self.dir.name + "x")

    def test_numbers_follow_the_position_not_the_source_numbering(self):
        got = self.york_points("## Apply at execution\n3. a\n4. b")
        self.assertEqual(got, {"verdict": "r-022", "points": [{"n": 1, "text": "a"}, {"n": 2, "text": "b"}]})

    def test_no_section_none_or_not_applicable_give_an_empty_list(self):
        for content in ("## Decision\nAPPROVED.\n", "## Apply at execution\n- None", REJECTED_SECTION):
            with self.subTest(content=content):
                self.assertEqual(self.york_points(content), {"verdict": "r-022", "points": []})
                self.dir = self.dir.parent / (self.dir.name + "x")

    def test_no_verdict_gives_null_and_an_empty_list(self):
        m = self.mission(P12_ROWS[:20], "OPERATIONS", 2)
        self.assertEqual(build_context(m, "punk-06-york", False, [])["apply_at_execution"],
                         {"verdict": None, "points": []})

    def test_several_verdicts_use_the_last_one(self):
        rows = [list(r) for r in P12_ROWS[:24]]
        earlier = list(rows[10])
        earlier[0], earlier[2], earlier[8] = "r-011", "verdict", "NEEDS_REVISION"  # a verdict before r-022
        rows[10] = earlier
        m = self.mission(rows, "OPERATIONS", 2, contents={
            "r-011": "## Apply at execution\n- old point", "r-022": "## Apply at execution\n- new point"})
        got = build_context(m, "punk-06-york", False, [])["apply_at_execution"]
        self.assertEqual(got, {"verdict": "r-022", "points": [{"n": 1, "text": "new point"}]})

    def test_only_york_receives_the_key(self):
        m = self.p12_york()
        for satellite in SATELLITES:
            ctx = build_context(m, satellite, False, [])
            self.assertEqual("apply_at_execution" in ctx, satellite == "punk-06-york", satellite)


class ShapeAndDeterminism(Fixture):
    def test_key_order(self):
        m = self.p12_york()
        for satellite in SATELLITES:
            extra = {"punk-05-atlas": ["sources"], "punk-06-york": ["apply_at_execution"]}.get(satellite, [])
            expected = TOP_KEYS + extra + ["selection"]
            self.assertEqual(list(build_context(m, satellite, False, [])), expected, satellite)

    def test_selection_is_unchanged(self):
        ctx = build_context(self.p12_york(), "punk-06-york", False, [])
        chars = sum(len(r["content"]) for r in ctx["records"])
        self.assertEqual(ctx["selection"], {"mode": "selective", "records_passed": 23, "records_readable": 24,
                                            "content_chars": chars})
        self.assertEqual(list(ctx["selection"]), ["mode", "records_passed", "records_readable", "content_chars"])

    def test_the_not_passed_rule_is_the_last_rule_for_five_satellites_and_before_the_sources_rule_for_atlas(self):
        m = self.p12_york()
        m.engine["search_limit"] = 6
        for satellite in SATELLITES:
            rules = build_context(m, satellite, False, [])["runtime_limits"]["rules"]
            self.assertEqual(rules.count(NOT_PASSED_RULE), 1)
            if satellite == "punk-05-atlas":
                self.assertEqual(rules[-2:], [NOT_PASSED_RULE, SOURCES_RULE])
                self.assertEqual(len(rules), 6)
            elif satellite == "punk-04-pythagoras":
                self.assertEqual(rules[-2:], [NOT_PASSED_RULE, SEARCH_RULE])
                self.assertEqual(len(rules), 6)
            else:
                self.assertEqual(len(rules), 5, satellite)
                self.assertEqual(rules[-1], NOT_PASSED_RULE, satellite)
        self.assertEqual(punk_records.runtime_rules(m)[-1], NOT_PASSED_RULE)

    def test_two_calls_give_identical_bytes_and_the_hash_matches_the_file(self):
        m = self.p12_york()
        for satellite in SATELLITES:
            first = dump_json(build_context(m, satellite, False, []))
            self.assertEqual(first, dump_json(build_context(m, satellite, False, [])))
        context = build_context(m, "punk-06-york", False, [])
        path, digest = write_context_file(m, "punk-06-york", context)
        self.assertEqual(path.read_bytes(), dump_json(context))
        self.assertEqual(digest, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_the_cli_prints_the_new_keys(self):
        m = self.p12_york()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(punk_records.main(["context", "--mission-dir", str(self.dir)]), 0)
        printed = json.loads(out.getvalue())
        self.assertEqual(printed, build_context(m, "punk-06-york", False, []))
        self.assertEqual(printed["records_not_passed"], [R008])
        self.assertEqual(len(printed["apply_at_execution"]["points"]), 5)


class SearchRule(Fixture):
    def p12_york(self, **kwargs):
        m = super().p12_york(**kwargs)
        m.engine["search_limit"] = 6  # the limit of P12
        return m

    def rules(self, m, satellite):
        return build_context(m, satellite, False, [])["runtime_limits"]["rules"]

    def test_the_rule_is_the_last_one_and_only_in_pythagoras(self):
        m = self.p12_york()
        for satellite in SATELLITES:
            rules = self.rules(m, satellite)
            self.assertEqual(rules.count(SEARCH_RULE), 1 if satellite == "punk-04-pythagoras" else 0, satellite)
        self.assertEqual(self.rules(m, "punk-04-pythagoras")[-1], SEARCH_RULE)

    def test_the_other_five_contexts_equal_the_shared_rules_plus_their_own(self):
        m = self.p12_york()
        shared = punk_records.runtime_rules(m)
        for satellite in SATELLITES:
            if satellite == "punk-04-pythagoras":
                self.assertEqual(self.rules(m, satellite), shared + [SEARCH_RULE])
            elif satellite == "punk-05-atlas":
                self.assertEqual(self.rules(m, satellite), shared + [SOURCES_RULE])
            else:
                self.assertEqual(self.rules(m, satellite), shared, satellite)

    def test_the_shared_search_line_stays_for_all_six(self):
        m = self.p12_york()
        for satellite in SATELLITES:
            self.assertIn("punk-04-pythagoras only: use at most 6 web searches.", self.rules(m, satellite))

    def test_the_text_follows_the_limit_of_the_mission(self):
        m = self.p12_york()
        m.engine["search_limit"] = 4
        rule = self.rules(m, "punk-04-pythagoras")[-1]
        self.assertEqual(rule, SEARCH_RULE.replace("at most 6", "at most 4"))
        m.engine["search_limit"] = 0
        self.assertIn("at most 0 per research round", self.rules(m, "punk-04-pythagoras")[-1])
        m.engine.pop("search_limit")
        self.assertIn("at most 3 per research round", self.rules(m, "punk-04-pythagoras")[-1])

    def test_determinism_and_the_hash_matches_the_file(self):
        m = self.p12_york()
        first = dump_json(build_context(m, "punk-04-pythagoras", False, []))
        self.assertEqual(first, dump_json(build_context(m, "punk-04-pythagoras", False, [])))
        context = build_context(m, "punk-04-pythagoras", False, [])
        path, digest = write_context_file(m, "punk-04-pythagoras", context)
        self.assertEqual(path.read_bytes(), first)
        self.assertEqual(digest, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_no_other_key_changes(self):
        m = self.p12_york()
        ctx = build_context(m, "punk-04-pythagoras", False, [])
        self.assertEqual(list(ctx), TOP_KEYS + ["selection"])
        self.assertEqual(ctx["runtime_limits"]["web_searches"], 6)


A = "https://a.example/x"
B = "https://b.example/y"
C = "https://c.example/z"


def src(*pairs):
    return [{"locator": loc, "access": access} for loc, access in pairs]


class SourcesIndex(Fixture):
    """`sources`: the URLs behind the findings of an Atlas context, deduplicated and numbered S1.. (Atlas only)."""

    def atlas(self, by_id=None, rows=None, **kwargs):
        self.dir = self.dir.parent / f"atlas-{len(list(self.dir.parent.iterdir()))}"  # a new mission folder each time
        m = self.mission(rows or P12_ROWS[:23], "EXECUTION", 2, **kwargs)
        for r in m.doc["records"]:
            if r["id"] in (by_id or {}):
                r["sources"] = by_id[r["id"]]
        return m

    def sources(self, by_id, **kwargs):
        return build_context(self.atlas(by_id), "punk-05-atlas", False, [], **kwargs)["sources"]

    def test_exact_shape_numbering_dedupe_and_access(self):
        got = self.sources({
            "r-002": src((A, "snippet"), (B, "snippet")),
            "r-003": src(("https://B.example/y/#top", "opened"), (C, "snippet")),
            "r-004": src((B + "?utm_source=n", "snippet"), (A, "snippet")),
        })
        self.assertEqual(got, [
            {"id": "S1", "url": A, "access": "snippet", "records": ["r-002", "r-004"]},
            {"id": "S2", "url": B, "access": "opened", "records": ["r-002", "r-003", "r-004"]},
            {"id": "S3", "url": C, "access": "snippet", "records": ["r-003"]},
        ])

    def test_numbers_follow_the_first_appearance_not_the_alphabet(self):
        got = self.sources({"r-002": src((C, "opened")), "r-003": src((A, "opened"), (B, "opened"))})
        self.assertEqual([(e["id"], e["url"]) for e in got], [("S1", C), ("S2", A), ("S3", B)])
        for entry in got:
            self.assertEqual(list(entry), ["id", "url", "access", "records"])

    def test_the_dedupe_uses_the_normalized_url_and_keeps_the_first_form(self):
        got = self.sources({"r-002": src(("https://B.example/y/", "snippet")),
                            "r-003": src(("https://b.example/y", "snippet")),
                            "r-004": src(("https://b.example/y?utm_campaign=q#f", "snippet")),
                            "r-005": src(("https://b.example/y", "snippet"), ("https://b.example/y/", "snippet"))})
        self.assertEqual(got, [{"id": "S1", "url": "https://B.example/y/", "access": "snippet",
                                "records": ["r-002", "r-003", "r-004", "r-005"]}])

    def test_the_scheme_is_not_case_sensitive(self):
        got = self.sources({"r-002": src(("HTTPS://A.com/x", "snippet")), "r-003": src(("https://a.com/x", "opened")),
                            "r-004": src(("Http://b.example/y", "opened"))})
        self.assertEqual(got, [
            {"id": "S1", "url": "HTTPS://A.com/x", "access": "opened", "records": ["r-002", "r-003"]},
            {"id": "S2", "url": "Http://b.example/y", "access": "opened", "records": ["r-004"]}])
        self.dir = self.dir.parent / "reverse"
        got = self.sources({"r-002": src(("https://a.com/x", "opened")), "r-003": src(("HTTPS://A.com/x", "opened"))})
        self.assertEqual(got, [{"id": "S1", "url": "https://a.com/x", "access": "opened", "records": ["r-002", "r-003"]}])

    def test_opened_beats_snippet_in_both_orders(self):
        for first, second in (("opened", "snippet"), ("snippet", "opened")):
            with self.subTest(first=first):
                self.dir = self.dir.parent / (self.dir.name + first)
                got = self.sources({"r-002": src((A, first)), "r-003": src((A, second))})
                self.assertEqual(got, [{"id": "S1", "url": A, "access": "opened", "records": ["r-002", "r-003"]}])
        self.dir = self.dir.parent / "same"
        got = self.sources({"r-002": src((A, "snippet"), (A, "snippet"))})
        self.assertEqual(got[0]["access"], "snippet")

    def test_locators_that_are_not_urls_are_ignored(self):
        got = self.sources({"r-002": src(("docs/report.md", "opened"), ("file:///c/x.md", "opened"), ("ftp://a.example/x", "opened"),
                                         ("https://a.example/a b", "opened"), ("https://a.example/a\nb", "opened"),
                                         ("https://a.example/" + "q" * 2040, "opened"), (" " + A, "opened"), (B, "opened"))})
        self.assertEqual(got, [{"id": "S1", "url": B, "access": "opened", "records": ["r-002"]}])
        exact = "https://a.example/" + "q" * (2048 - len("https://a.example/"))
        self.assertEqual(len(exact), 2048)
        self.assertEqual([e["url"] for e in self.sources({"r-002": src((exact, "opened"))})], [exact])
        self.assertEqual(self.sources({"r-002": src((exact + "q", "opened"))}), [])

    def test_no_findings_or_no_sources_give_an_empty_list(self):
        for rows in (P12_ROWS[:1], P12_ROWS[:23]):
            self.dir = self.dir.parent / f"m{len(rows)}"
            ctx = build_context(self.atlas(rows=rows), "punk-05-atlas", False, [])
            self.assertEqual(ctx["sources"], [])
            self.assertIn("sources", ctx)

    def test_only_findings_count(self):
        m = self.atlas({"r-002": src((A, "opened"))})
        for r in m.doc["records"]:
            if r["id"] in ("r-016", "r-024", "r-001"):
                r["sources"] = src((C, "opened"))
        self.assertEqual([e["url"] for e in build_context(m, "punk-05-atlas", False, [])["sources"]], [A])

    def test_a_finding_not_passed_adds_nothing_and_with_include_it_does(self):
        m = self.atlas({"r-002": src((A, "opened")), "r-003": src((B, "opened"))})
        records = m.doc["records"]
        real = sys.modules["punk_core.context"].select_context

        def select(mission, satellite, full, include):
            passed, readable = real(mission, satellite, full, include)
            if "r-003" not in include:
                passed = [r for r in passed if r["id"] != "r-003"]
            return passed, readable

        with mock.patch("punk_core.context.select_context", select):
            ctx = build_context(m, "punk-05-atlas", False, [])
            self.assertEqual([e["url"] for e in ctx["sources"]], [A])
            self.assertIn("r-003", [e["id"] for e in ctx["records_not_passed"]])
            ctx = build_context(m, "punk-05-atlas", False, ["r-003"])
            self.assertEqual([(e["id"], e["url"]) for e in ctx["sources"]], [("S1", A), ("S2", B)])
            self.assertNotIn("r-003", [e["id"] for e in ctx["records_not_passed"]])
        self.assertEqual(len(records), 23)

    def test_sources_index_reads_only_the_records_it_is_given(self):
        a = {"id": "r-002", "type": "finding", "sources": src((A, "opened"))}
        b = {"id": "r-003", "type": "finding", "sources": src((B, "opened"))}
        self.assertEqual([e["id"] for e in sources_index([a])], ["S1"])
        self.assertEqual([e["url"] for e in sources_index([b, a])], [B, A])
        self.assertEqual(sources_index([]), [])

    def test_full_uses_every_record_of_the_context(self):
        m = self.atlas({"r-002": src((A, "snippet")), "r-009": src((B, "opened"), (A, "opened"))})
        ctx = build_context(m, "punk-05-atlas", True, [])
        self.assertEqual(ctx["selection"]["mode"], "full")
        self.assertEqual(ctx["sources"], [
            {"id": "S1", "url": A, "access": "opened", "records": ["r-002", "r-009"]},
            {"id": "S2", "url": B, "access": "opened", "records": ["r-009"]}])

    def test_the_key_is_only_in_atlas_and_the_other_contexts_are_unchanged(self):
        m = self.atlas({"r-002": src((A, "opened"))})
        for satellite in SATELLITES:
            ctx = build_context(m, satellite, False, [])
            self.assertEqual("sources" in ctx, satellite == "punk-05-atlas", satellite)
            if satellite not in ("punk-05-atlas", "punk-04-pythagoras"):
                self.assertEqual(ctx["runtime_limits"]["rules"], [
                    f"Keep the content of each draft under about {m.draft_words} words.",
                    f"punk-04-pythagoras only: use at most {m.search_limit} web searches.",
                    "Your final response is only the JSON array of record drafts; before it, use your tools whenever your task needs them.",
                    "Output must be valid JSON: escape backslashes and double quotes inside strings.",
                    NOT_PASSED_RULE])
            if satellite != "punk-05-atlas":
                self.assertNotIn("S1", dump_json(ctx).decode("utf-8").replace("S/ ", ""))

    def test_atlas_without_sources_and_the_new_rule_has_the_shape_of_the_others(self):
        m = self.atlas({"r-002": src((A, "opened"))})
        atlas = build_context(m, "punk-05-atlas", False, [])
        atlas.pop("sources")
        atlas["runtime_limits"]["rules"].pop()
        self.assertEqual(list(atlas), TOP_KEYS + ["selection"])
        self.assertEqual(atlas["runtime_limits"]["rules"][-1], NOT_PASSED_RULE)

    def test_key_order_of_atlas(self):
        ctx = build_context(self.atlas(), "punk-05-atlas", False, [])
        self.assertEqual(list(ctx), ["ok", "satellite", "mission", "state", "runtime_limits", "records",
                                     "records_not_passed", "sources", "selection"])

    def test_deterministic_and_the_hash_matches_the_file(self):
        m = self.atlas({"r-002": src((A, "opened"), (B, "snippet")), "r-003": src((B, "opened"))})
        first = dump_json(build_context(m, "punk-05-atlas", False, []))
        self.assertEqual(first, dump_json(build_context(m, "punk-05-atlas", False, [])))
        context = build_context(m, "punk-05-atlas", False, [])
        path, digest = write_context_file(m, "punk-05-atlas", context)
        self.assertEqual(path.read_bytes(), first)
        self.assertEqual(digest, hashlib.sha256(first).hexdigest())
        self.assertEqual(json.loads(first)["sources"][1]["records"], ["r-002", "r-003"])

    def test_the_cli_prints_sources_for_atlas(self):
        m = self.atlas({"r-002": src((A, "opened"))})
        path = self.dir / "punk-records.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["records"] = m.doc["records"]
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(punk_records.main(["context", "--mission-dir", str(self.dir)]), 0)
        self.assertEqual(json.loads(out.getvalue())["sources"],
                         [{"id": "S1", "url": A, "access": "opened", "records": ["r-002"]}])


if __name__ == "__main__":
    unittest.main()
