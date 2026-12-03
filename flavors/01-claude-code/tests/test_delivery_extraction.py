# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""A satellite's delivery may carry text around its JSON array: parse_drafts extracts the one array, or refuses."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

VEGAPUNK_DIR = Path(__file__).resolve().parent.parent / ".claude" / "vegapunk"
sys.path.insert(0, str(VEGAPUNK_DIR))
try:
    import punk_records
    from punk_core import actions as punk_actions
    from punk_core.drafts import parse_drafts
    from punk_core.protocol import EngineError
finally:
    sys.path.remove(str(VEGAPUNK_DIR))

DRAFT = '{"author":"punk-03-edison","type":"proposal","content":"x","refs":[]}'
DICT = json.loads(DRAFT)
ARRAY = "[" + DRAFT + "]"
NESTED = json.dumps([{"author": "a", "type": "finding", "content": "c", "refs": [], "claims": [{"text": "t"}]}])
NESTED_DICT = json.loads(NESTED)[0]
NOT_A_LIST = "drafts must be a non-empty JSON array"
NO_ARRAY = "no JSON array of drafts found"


def ambiguous(n):
    return f"ambiguous delivery: found {n} JSON arrays of drafts, expected exactly one"


def unparseable(pos, msg):
    return f"unparseable JSON array of drafts at character {pos}: {msg}"


def extracted(leading, trailing):
    return {"extracted": True, "leading_chars": leading, "trailing_chars": trailing}


class ParseDraftsTests(unittest.TestCase):
    def assert_parses(self, text, drafts, delivery):
        result = parse_drafts(text)
        self.assertEqual(result, (drafts, delivery))
        self.assertIs(type(result), tuple)

    def assert_refuses(self, text, message):
        with self.assertRaises(EngineError) as caught:
            parse_drafts(text)
        self.assertEqual(caught.exception.args, (message,))

    # -- a text that is a JSON array on its own -------------------------
    def test_a_clean_array_is_taken_without_extraction(self):
        self.assert_parses(ARRAY, [DICT], None)
        self.assert_parses("[" + DRAFT + "," + DRAFT + "]", [DICT, DICT], None)

    def test_whitespace_and_crlf_around_a_clean_array_is_not_an_extraction(self):
        self.assert_parses("  \r\n" + ARRAY.replace(",", ",\r\n") + "\r\n  ", [DICT], None)

    def test_only_the_whitespace_of_json_around_an_array_is_not_an_extraction(self):
        self.assert_parses(" \t\r\n" + ARRAY + "\r\n ", [DICT], None)
        self.assert_parses("\t" + ARRAY, [DICT], None)
        self.assert_parses(ARRAY + "\n", [DICT], None)

    def test_blanks_that_str_strip_removes_but_json_does_not_make_an_extraction(self):
        # str.strip and str.isspace take these as blank; JSON does not, so the array is found inside other text.
        for blank in ("\xa0", "\x1c", "\x1d", "\x1e", "\x1f", "\x0b", "\x0c", "\x85", "\u2028", "\u3000"):
            with self.subTest(blank=repr(blank), where="before"):
                self.assert_parses(blank + ARRAY, [DICT], extracted(1, 0))
            with self.subTest(blank=repr(blank), where="after"):
                self.assert_parses(ARRAY + blank, [DICT], extracted(0, 1))
            with self.subTest(blank=repr(blank), where="both"):
                self.assert_parses(blank + ARRAY + blank, [DICT], extracted(1, 1))
        self.assert_parses(" \xa0 " + ARRAY + " \xa0 ", [DICT], extracted(3, 3))

    def test_a_bracket_followed_by_a_blank_that_is_not_json_does_not_open_an_object(self):
        # The text after "[" is not blanks of JSON then "{", so the unparseable rule does not fire.
        for blank in ("\xa0", "\x0b", "\x0c", "\x1c", "\u3000"):
            with self.subTest(blank=repr(blank)):
                self.assert_refuses("[" + blank + '{"a": 1}]', NO_ARRAY)
        self.assert_parses('[\xa0{"a": 1} ' + ARRAY, [DICT], extracted(11, 0))

    def test_a_blank_that_is_not_json_makes_other_valid_json_a_text_without_an_array(self):
        for text in ("\xa0[]", "[]\xa0", "\xa0[1,2]", "\xa0{}", "\xa00"):
            with self.subTest(text=repr(text)):
                self.assert_refuses(text, NO_ARRAY)
        for text in (" \t\r\n[]\r\n ", "\t{}", "\n0\n"):
            with self.subTest(text=repr(text)):
                self.assert_refuses(text, NOT_A_LIST)

    def test_a_clean_array_with_nested_arrays_of_objects_is_not_an_extraction(self):
        self.assert_parses(NESTED, [NESTED_DICT], None)

    def test_valid_json_that_is_not_an_array_of_objects_keeps_the_errors_of_before(self):
        for text in ("[]", "{}", "null", "0", '"[]"', json.dumps(ARRAY), DRAFT, "  []  "):
            with self.subTest(text=text):
                self.assert_refuses(text, NOT_A_LIST)
        # An array with items that are not objects goes on to the per-draft checks, as before.
        self.assert_parses("[1,2]", [1, 2], None)
        self.assert_parses("[" + DRAFT + ",3]", [DICT, 3], None)

    # -- one array inside other text ------------------------------------
    def test_prose_before_and_after(self):
        self.assert_parses("Here is my answer:\n" + ARRAY + "\nHope this helps.", [DICT], extracted(19, 17))

    def test_a_fence_with_and_without_language(self):
        self.assert_parses("```json\n" + ARRAY + "\n```", [DICT], extracted(8, 4))
        self.assert_parses("```\n" + ARRAY + "\n```", [DICT], extracted(4, 4))

    def test_the_counts_are_characters_of_the_text_received(self):
        self.assert_parses("é€" + ARRAY + "ñ", [DICT], extracted(2, 1))
        self.assert_parses("\ufeff" + ARRAY, [DICT], extracted(1, 0))
        self.assert_parses("\ufeff\ufeff" + ARRAY, [DICT], extracted(2, 0))
        self.assert_parses("a\r\n" + ARRAY + "\r\nb", [DICT], extracted(3, 3))
        self.assert_parses(ARRAY + " ]", [DICT], extracted(0, 2))
        self.assert_parses("Ok " + ARRAY, [DICT], extracted(3, 0))

    def test_brackets_that_are_not_arrays_of_drafts_are_skipped(self):
        self.assert_parses("See [1] and [nota] for details.\n" + ARRAY, [DICT], extracted(32, 0))
        self.assert_parses("[1, " + ARRAY, [DICT], extracted(4, 0))
        self.assert_parses("[ " + ARRAY, [DICT], extracted(2, 0))

    def test_an_empty_array_or_one_with_items_that_are_not_objects_is_not_a_candidate(self):
        self.assert_parses("Nothing: [] " + ARRAY, [DICT], extracted(12, 0))
        self.assert_parses("Numbers [1,2] " + ARRAY, [DICT], extracted(14, 0))
        self.assert_parses('Mixed [{"a":1}, 2] ' + ARRAY, [DICT], extracted(19, 0))

    def test_arrays_of_objects_inside_the_array_or_inside_a_string_are_not_candidates(self):
        self.assert_parses("Done.\n" + NESTED, [NESTED_DICT], extracted(6, 0))
        text = "Ok\n" + json.dumps([{"author": "a", "type": "draft", "content": 'ex: [{"a":1}] end', "refs": []}])
        self.assert_parses(text, [{"author": "a", "type": "draft", "content": 'ex: [{"a":1}] end', "refs": []}],
                           extracted(3, 0))

    def test_nan_in_an_extracted_array_is_accepted_as_in_a_clean_one(self):
        # Pins the behaviour of before: json takes NaN in both paths. A later change must change both on purpose.
        for text, delivery in (('[{"author":"a","confidence":NaN}]', None),
                               ('Here:\n[{"author":"a","confidence":NaN}]', extracted(6, 0))):
            with self.subTest(text=text):
                drafts, found = parse_drafts(text)
                self.assertEqual(found, delivery)
                self.assertEqual(len(drafts), 1)
                self.assertEqual(drafts[0]["author"], "a")
                self.assertNotEqual(drafts[0]["confidence"], drafts[0]["confidence"])  # NaN

    def test_text_without_an_array_of_drafts(self):
        for text in ("", "   ", "\n", "\ufeff", "I wrote a refusal instead.", "Nothing: []", "[1,2] and [3]",
                     "see [nota]", 'x {"a": [1]}'):
            with self.subTest(text=text):
                self.assert_refuses(text, NO_ARRAY)

    # -- several arrays: never picked -----------------------------------
    def test_two_arrays_are_ambiguous(self):
        self.assert_refuses("```json\n" + ARRAY + "\n```\nCorrected:\n```json\n" + ARRAY + "\n```", ambiguous(2))
        self.assert_refuses('Earlier I said [{"a":1}] but final:\n' + ARRAY, ambiguous(2))
        self.assert_refuses("First: " + ARRAY + "\nSecond: " + ARRAY.replace('"x"', '"y"'), ambiguous(2))

    def test_the_ambiguity_counts_every_candidate(self):
        self.assert_refuses(" ".join([ARRAY] * 3), ambiguous(3))
        self.assert_refuses(" ".join([ARRAY] * 5), ambiguous(5))

    def test_a_candidate_is_counted_once_with_its_inner_arrays(self):
        self.assert_refuses(NESTED + " " + NESTED, ambiguous(2))

    # -- an array that does not parse -----------------------------------
    def test_a_truncated_array_is_unparseable_even_with_an_inner_array_of_objects(self):
        text = '[{"author":"punk-03-edison","type":"proposal","sources":[{"url":"u"}],"conf'
        self.assert_refuses(text, unparseable(0, "Unterminated string starting at"))
        self.assert_refuses("Result:\n" + text, unparseable(8, "Unterminated string starting at"))

    def test_the_first_unparseable_array_wins_over_a_later_good_one(self):
        self.assert_refuses('Bad: [{"a" 1}]\n' + ARRAY, unparseable(5, "Expecting ':' delimiter"))
        self.assert_refuses('[ \n\t{"a" 1}]', unparseable(0, "Expecting ':' delimiter"))
        self.assert_refuses('[ \n\t\r{"a" 1}]', unparseable(0, "Expecting ':' delimiter"))
        self.assert_refuses('[\r\n{"a" 1}]', unparseable(0, "Expecting ':' delimiter"))

    def test_an_invalid_escape_is_unparseable_at_its_bracket(self):
        self.assert_refuses('[{"author":"a","content":"C:\\Users"}]', unparseable(0, "Invalid \\escape"))
        self.assert_refuses('Ok\n[{"author":"a","content":"bad \\q"}]', unparseable(3, "Invalid \\escape"))

    def test_an_unparseable_array_after_a_good_one_is_still_an_error(self):
        self.assert_refuses(ARRAY + ' then [{"a" 1}]', unparseable(len(ARRAY) + 6, "Expecting ':' delimiter"))

    def test_a_bracket_that_does_not_open_an_object_does_not_stop_the_search(self):
        self.assert_parses("[1, 2 then " + ARRAY, [DICT], extracted(11, 0))


class DeliveryRecordTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.dir = self.tmp / "mission"
        code, out = self.cli("init", "--goal", "g", "--mode", "light", "--mission-dir", str(self.dir))
        self.assertEqual(code, 0, out)
        self.phase = self.doc()["state"]["phase"]
        self.before = self.snapshot()

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = punk_records.main(list(argv))
        return code, json.loads(out.getvalue())

    def doc(self):
        return json.loads((self.dir / "punk-records.json").read_text(encoding="utf-8"))

    def events(self):
        text = (self.dir / "events.jsonl").read_text(encoding="utf-8")
        return [json.loads(line) for line in text.split("\n") if line]

    def snapshot(self):
        return {p.relative_to(self.dir).as_posix(): p.read_bytes() for p in sorted(self.dir.rglob("*")) if p.is_file()}

    def draft_file(self, text):
        path = self.tmp / "draft.json"
        path.write_bytes(text.encode("utf-8"))
        return path

    def idle(self):
        return [e for e in self.events() if e["type"] == "satellite_idle"]

    # -- the CLI --------------------------------------------------------
    def test_a_delivery_with_prose_is_accepted_and_registered(self):
        text = "Here is my proposal:\n" + ARRAY + "\nHope this helps."
        path = self.draft_file(text)
        sent = path.read_bytes()
        code, out = self.cli("append", "--draft-file", str(path), "--mission-dir", str(self.dir))
        self.assertEqual(code, 0, out)
        self.assertIs(out["ok"], True)
        self.assertEqual(out["records"], ["r-002"])
        self.assertEqual(out["delivery"], extracted(21, 17))
        self.assertEqual(path.read_bytes(), sent)  # the file received is never touched
        records = self.doc()["records"]
        self.assertEqual([(r["id"], r["author"], r["type"], r["content"]) for r in records][-1],
                         ("r-002", "punk-03-edison", "proposal", "x"))
        idle = self.idle()
        self.assertEqual(len(idle), 1)
        self.assertEqual(idle[0]["payload"], {"phase": self.phase, "delivery": extracted(21, 17)})

    def test_a_clean_delivery_has_no_delivery_key_in_the_answer_or_the_event(self):
        for text in (ARRAY, "  \r\n" + ARRAY + "\r\n", " \t\r\n" + ARRAY + "\r\n "):
            with self.subTest(text=text):
                self.setUp()
                code, out = self.cli("append", "--draft-file", str(self.draft_file(text)),
                                     "--mission-dir", str(self.dir))
                self.assertEqual(code, 0, out)
                self.assertNotIn("delivery", out)
                self.assertEqual(list(out), ["ok", "records", "next"])
                self.assertEqual(self.idle()[0]["payload"], {"phase": self.phase})

    def test_a_delivery_with_a_blank_that_is_not_json_is_registered_as_an_extraction(self):
        path = self.draft_file("\xa0" + ARRAY)
        code, out = self.cli("append", "--draft-file", str(path), "--mission-dir", str(self.dir))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["records"], ["r-002"])
        self.assertEqual(out["delivery"], extracted(1, 0))
        self.assertEqual(list(out), ["ok", "records", "delivery", "next"])
        self.assertEqual(self.idle()[0]["payload"], {"phase": self.phase, "delivery": extracted(1, 0)})

    def test_a_double_bom_is_an_extraction_because_the_reader_takes_off_one(self):
        path = self.draft_file("\ufeff\ufeff" + ARRAY)
        code, out = self.cli("append", "--draft-file", str(path), "--mission-dir", str(self.dir))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["delivery"], extracted(1, 0))
        self.assertEqual(self.idle()[0]["payload"], {"phase": self.phase, "delivery": extracted(1, 0)})

    def test_a_single_bom_is_taken_off_by_the_reader_and_the_delivery_is_clean(self):
        code, out = self.cli("append", "--draft-file", str(self.draft_file("\ufeff" + ARRAY)),
                             "--mission-dir", str(self.dir))
        self.assertEqual(code, 0, out)
        self.assertNotIn("delivery", out)

    def test_a_refused_delivery_writes_nothing(self):
        wrong_author = ARRAY.replace("punk-03-edison", "punk-01-shaka")
        for text, message in (
            ("Nothing to say.", NO_ARRAY),
            (ARRAY + "\n" + ARRAY, ambiguous(2)),
            ("[{" + '"a" 1}]', unparseable(0, "Expecting ':' delimiter")),
        ):
            with self.subTest(text=text):
                code, out = self.cli("append", "--draft-file", str(self.draft_file(text)),
                                     "--mission-dir", str(self.dir))
                self.assertEqual((code, out), (1, {"ok": False, "errors": [message]}))
                self.assertEqual(self.snapshot(), self.before)
        with self.subTest("extracted but invalid"):
            code, out = self.cli("append", "--draft-file", str(self.draft_file("Here:\n" + wrong_author)),
                                 "--mission-dir", str(self.dir))
            self.assertEqual(code, 1)
            self.assertFalse(out["ok"])
            self.assertTrue(out["errors"])
            self.assertEqual(self.snapshot(), self.before)

    def test_items_that_are_not_objects_keep_the_per_draft_errors(self):
        code, out = self.cli("append", "--draft-file", str(self.draft_file("[1,2]")), "--mission-dir", str(self.dir))
        self.assertEqual(code, 1)
        self.assertEqual(out["errors"][:2], ["draft[0]: must be an object", "draft[1]: must be an object"])
        self.assertEqual(self.snapshot(), self.before)

    # -- the same call without the CLI ----------------------------------
    def test_direct_call_with_prose(self):
        text = "```json\n" + ARRAY + "\n```"
        result = punk_actions.append_drafts(self.dir, runtime_dir=VEGAPUNK_DIR, drafts=text)
        self.assertIs(result["ok"], True)
        self.assertEqual(result["records"], ["r-002"])
        self.assertEqual(result["delivery"], extracted(8, 4))
        self.assertEqual(self.idle()[0]["payload"], {"phase": self.phase, "delivery": extracted(8, 4)})

    def test_direct_call_with_a_blank_that_is_not_json(self):
        result = punk_actions.append_drafts(self.dir, runtime_dir=VEGAPUNK_DIR, drafts=ARRAY + "\xa0")
        self.assertIs(result["ok"], True)
        self.assertEqual(result["delivery"], extracted(0, 1))
        self.assertEqual(self.idle()[0]["payload"], {"phase": self.phase, "delivery": extracted(0, 1)})

    def test_direct_call_with_a_clean_array_and_with_a_callable(self):
        result = punk_actions.append_drafts(self.dir, runtime_dir=VEGAPUNK_DIR, drafts=lambda: ARRAY)
        self.assertIs(result["ok"], True)
        self.assertNotIn("delivery", result)
        self.assertEqual(self.idle()[0]["payload"], {"phase": self.phase})

    def test_direct_call_with_a_refused_delivery_raises_and_writes_nothing(self):
        with self.assertRaises(EngineError) as caught:
            punk_actions.append_drafts(self.dir, runtime_dir=VEGAPUNK_DIR, drafts="x " + ARRAY + ARRAY)
        self.assertEqual(caught.exception.args, (ambiguous(2),))
        self.assertEqual(self.snapshot(), self.before)


if __name__ == "__main__":
    unittest.main()
