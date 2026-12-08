# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Drafts refuse NaN, Infinity and numbers that overflow a float; note files may start with a BOM."""
from __future__ import annotations

import contextlib
import io
import json
import math
import re
import sys
import tempfile
import unittest
from pathlib import Path

VEGAPUNK_DIR = Path(__file__).resolve().parent.parent / ".claude" / "vegapunk"
sys.path.insert(0, str(VEGAPUNK_DIR))
try:
    import punk_records
    from punk_core.drafts import parse_drafts
    from punk_core.protocol import EngineError
finally:
    sys.path.remove(str(VEGAPUNK_DIR))

BOM = "\ufeff"
# "confidence" is the one number a draft can carry; the others stand for any field of a draft.
TEMPLATE = '{"author":"punk-03-edison","type":"proposal","content":"x","refs":[],"confidence":%s}'
NESTED = '{"author":"punk-03-edison","type":"proposal","content":"x","refs":[],"sources":[{"locator":"a","n":%s}]}'
VALID = TEMPLATE % "0.5"
VALID_DICT = json.loads(VALID)
NOT_FINITE = (
    ("NaN", "invalid JSON constant NaN"),
    ("Infinity", "invalid JSON constant Infinity"),
    ("-Infinity", "invalid JSON constant -Infinity"),
    ("1e999", "invalid JSON number 1e999: it does not fit a float"),
)
STAMP = re.compile(r'("(?:ts|created_at|updated_at)": ?)"[^"]*"')


def unparseable(pos, msg):
    return f"unparseable JSON array of drafts at character {pos}: {msg}"


def not_json(msg):
    return f"drafts are not valid JSON: {msg}"


class StrictDraftsTests(unittest.TestCase):
    def assert_refuses(self, text, message):
        with self.assertRaises(EngineError) as caught:
            parse_drafts(text)
        self.assertEqual(caught.exception.args, (message,))

    def test_a_complete_array_with_a_value_that_is_not_finite_is_refused_with_its_position(self):
        for value, reason in NOT_FINITE:
            for template in (TEMPLATE, NESTED):
                with self.subTest(value=value, template=template[-30:]):
                    self.assert_refuses("[" + template % value + "]", unparseable(0, reason))

    def test_an_array_wrapped_in_prose_or_a_code_block_is_refused_at_its_position(self):
        for value, reason in NOT_FINITE:
            for template in (TEMPLATE, NESTED):
                array = "[" + template % value + "]"
                with self.subTest(value=value, template=template[-30:]):
                    self.assert_refuses("Here it is:\n" + array + "\nBye.", unparseable(12, reason))
                    self.assert_refuses("```json\n" + array + "\n```", unparseable(8, reason))

    def test_the_same_drafts_without_the_value_are_accepted(self):
        self.assertEqual(parse_drafts("[" + VALID + "]"), ([VALID_DICT], None))
        self.assertEqual(parse_drafts("Here it is:\n[" + VALID + "]\nBye."),
                         ([VALID_DICT], {"extracted": True, "leading_chars": 12, "trailing_chars": 5}))
        self.assertEqual(parse_drafts("```json\n[" + VALID + "]\n```"),
                         ([VALID_DICT], {"extracted": True, "leading_chars": 8, "trailing_chars": 4}))

    def test_a_value_that_is_not_finite_next_to_a_valid_array_is_an_immediate_error(self):
        bad = "[" + TEMPLATE % "NaN" + "]"
        for text, pos in ((bad + " and [" + VALID + "]", 0), ("[" + VALID + "] and " + bad, len(VALID) + 7),
                          ("Two: " + bad + "\n" + "[" + VALID + "]", 5)):
            with self.subTest(text=text[:20]):
                self.assert_refuses(text, unparseable(pos, "invalid JSON constant NaN"))

    def test_a_text_that_is_not_an_array_of_objects_but_holds_such_a_value_says_why(self):
        nan, inf = "invalid JSON constant NaN", "invalid JSON constant Infinity"
        for text, reason in (("[NaN]", nan), ('{"confidence": NaN}', nan), ("NaN", nan), ("[Infinity, 1]", inf),
                             ("[1e999]", "invalid JSON number 1e999: it does not fit a float"),
                             ("[1, 2, 3.5e400]", "invalid JSON number 3.5e400: it does not fit a float")):
            with self.subTest(text=text):
                self.assert_refuses(text, not_json(reason))

    def test_an_inner_value_that_is_not_finite_never_lets_an_inner_array_through(self):
        inner = "[1, NaN, [" + VALID + "]]"
        self.assert_refuses(inner, not_json("invalid JSON constant NaN"))

    def test_numbers_that_look_alike_are_accepted_as_before(self):
        cases = (("1e3", 1000.0), ("-0.0", -0.0), ("1E+2", 100.0), ("12345678901234567890", 12345678901234567890),
                 ("1e-999", 0.0), ("-1.5e2", -150.0), ("0", 0), ("2.5", 2.5))
        for number, expected in cases:
            for text in ("[" + TEMPLATE % number + "]", "Here:\n[" + TEMPLATE % number + "]"):
                with self.subTest(number=number, prose=text[0] != "["):
                    drafts, delivery = parse_drafts(text)
                    value = drafts[0]["confidence"]
                    self.assertEqual(value, expected)
                    self.assertIs(type(value), type(expected))
                    self.assertEqual(math.copysign(1, value), math.copysign(1, expected))
                    self.assertEqual(delivery is None, text[0] == "[")


class StrictDraftsCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.dir = self.tmp / "mission"
        code, out = self.cli("init", "--goal", "g", "--mode", "light", "--mission-dir", str(self.dir))
        self.assertEqual(code, 0, out)

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = punk_records.main(list(argv))
        return code, json.loads(out.getvalue())

    def snapshot(self):
        return {p.relative_to(self.dir).as_posix(): p.read_bytes() for p in sorted(self.dir.rglob("*")) if p.is_file()}

    def append(self, text):
        path = self.tmp / "draft.json"
        path.write_bytes(text.encode("utf-8"))
        return self.cli("append", "--draft-file", str(path), "--mission-dir", str(self.dir))

    def test_a_refusal_writes_nothing_and_the_same_draft_without_the_value_is_accepted(self):
        for value, reason in NOT_FINITE:
            for text, pos in (("[" + TEMPLATE % value + "]", 0), ("Here:\n[" + TEMPLATE % value + "]\n", 6),
                              ("```json\n[" + TEMPLATE % value + "]\n```", 8)):
                with self.subTest(value=value, pos=pos):
                    before = self.snapshot()
                    code, out = self.append(text)
                    self.assertEqual((code, out), (1, {"ok": False, "errors": [unparseable(pos, reason)]}))
                    self.assertEqual(self.snapshot(), before)  # not a byte of the mission changed
        code, out = self.append("Here:\n[" + VALID + "]\n")
        self.assertEqual(code, 0, out)
        doc = json.loads((self.dir / "punk-records.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["records"][-1]["confidence"], 0.5)

    def test_what_is_written_is_valid_json_without_constants_that_json_lacks(self):
        self.append("[" + TEMPLATE % "NaN" + "]")
        text = (self.dir / "punk-records.json").read_text(encoding="utf-8")

        def refuse(name):
            raise AssertionError(name)

        json.loads(text, parse_constant=refuse)
        self.assertNotIn("NaN", text)


class NoteFileBomTests(unittest.TestCase):
    """A file written by a Windows editor may start with a BOM; it is not part of the text."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.runs = 0

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = punk_records.main(list(argv))
        return code, json.loads(out.getvalue())

    def mission(self):
        self.runs += 1
        folder = self.tmp / f"run{self.runs}"
        code, out = self.cli("init", "--goal", "g", "--mode", "light", "--mission-id", "m1",
                             "--mission-dir", str(folder / "m"))
        self.assertEqual(code, 0, out)
        return folder, folder / "m"

    def files(self, mission):
        return {p.relative_to(mission).as_posix(): STAMP.sub(r'\1"<TS>"', p.read_text(encoding="utf-8"))
                for p in sorted(mission.rglob("*")) if p.is_file()}

    def shown(self, out, folder):
        """The answer as text, without what differs between runs: the folder and the hash of a context
        (the context holds timestamps; the context file itself is compared in files())."""
        out = json.loads(json.dumps(out))
        if isinstance(out.get("next"), dict):
            out["next"].pop("context_sha256", None)
        return json.dumps(out, sort_keys=True).replace(json.dumps(str(folder))[1:-1], "<RUN>")

    def notefile(self, folder, data):
        path = folder / "note.txt"
        path.write_bytes(data)
        return str(path)

    def record(self, mission):
        return json.loads((mission / "punk-records.json").read_text(encoding="utf-8"))

    def events(self, mission):
        return [json.loads(line) for line in (mission / "events.jsonl").read_text(encoding="utf-8").split("\n") if line]

    def both(self, build, expected_text, check):
        """Run the same command with and without the BOM: same output, same files, same text."""
        results = []
        for data in (expected_text.encode("utf-8"), b"\xef\xbb\xbf" + expected_text.encode("utf-8")):
            folder, mission = self.mission()
            argv = build(self.notefile(folder, data), mission)
            code, out = self.cli(*argv)
            results.append((code, self.shown(out, folder), self.files(mission), mission))
        plain, with_bom = results
        self.assertEqual((plain[0], with_bom[0]), (0, 0), (plain[1], with_bom[1]))
        self.assertEqual(with_bom[1], plain[1])
        self.assertEqual(with_bom[2].keys(), plain[2].keys())
        for name in plain[2]:
            self.assertEqual(with_bom[2][name], plain[2][name], name)
            self.assertNotIn(BOM, with_bom[2][name], name)
        check(self.record(with_bom[3]), self.events(with_bom[3]))

    def test_the_goal_file(self):
        def check(doc, events):
            self.assertEqual(doc["mission"]["goal"], "Ship it")

        results = []
        for data in (b"Ship it\n", b"\xef\xbb\xbfShip it\n"):
            folder = self.tmp / f"goal{len(results)}"
            folder.mkdir()
            path = self.notefile(folder, data)
            code, out = self.cli("init", "--goal-file", path, "--mode", "light", "--mission-id", "m1",
                                 "--mission-dir", str(folder / "m"))
            self.assertEqual(code, 0, out)
            results.append((self.files(folder / "m"), self.record(folder / "m")))
        self.assertEqual(results[0][0], results[1][0])
        check(results[1][1], None)

    def test_the_note_file(self):
        def check(doc, events):
            note = doc["records"][-1]
            self.assertEqual((note["type"], note["author"], note["content"]), ("note", "stella", "Mind the gap"))

        self.both(lambda path, m: ("note", "--text-file", path, "--mission-dir", str(m)), "Mind the gap\n", check)

    def test_the_flag_file(self):
        def check(doc, events):
            flag = doc["records"][-1]
            self.assertEqual((flag["type"], flag["content"], flag["refs"]), ("flag", "Suspect", ["r-001"]))

        self.both(lambda path, m: ("flag", "--text-file", path, "--refs", "r-001", "--mission-dir", str(m)),
                  "Suspect\r\n", check)

    def test_the_reason_file_of_an_abort(self):
        def check(doc, events):
            self.assertEqual(doc["state"]["status"], "aborted")
            self.assertEqual(events[-1]["payload"]["reason"], "Out of budget")

        self.both(lambda path, m: ("abort", "--reason-file", path, "--mission-dir", str(m)),
                  "Out of budget\n", check)

    def pause(self, mission, folder):
        draft = folder / "refusal.json"
        draft.write_text('[{"author":"punk-03-edison","type":"refusal","content":"No input",'
                         '"refs":[],"reason":"missing_input"}]', encoding="utf-8")
        code, out = self.cli("append", "--draft-file", str(draft), "--mission-dir", str(mission))
        self.assertEqual(code, 0, out)

    def test_the_note_file_and_the_reason_file_of_a_decision(self):
        for argument, text, decision in (("--note-file", "Use the spec\n", "reactivate"),
                                         ("--reason-file", "Cannot proceed\n", "incomplete")):
            payloads = []
            for data in (text.encode("utf-8"), b"\xef\xbb\xbf" + text.encode("utf-8")):
                folder, mission = self.mission()
                self.pause(mission, folder)
                path = self.notefile(folder, data)
                code, out = self.cli("decide", "--decision", decision, argument, path, "--mission-dir", str(mission))
                self.assertEqual(code, 0, out)
                payloads.append((self.shown(out, folder), self.files(mission), self.record(mission), self.events(mission)))
            with self.subTest(argument):
                self.assertEqual(payloads[0][0], payloads[1][0])
                self.assertEqual(payloads[0][1], payloads[1][1])
                self.assertNotIn(BOM, json.dumps(payloads[1][1:], ensure_ascii=False))
                shown = json.dumps(payloads[1][2:], ensure_ascii=False)
                self.assertIn(text.rstrip("\n"), shown)

    def test_a_note_file_is_read_as_the_text_without_one_leading_bom(self):
        cells = (
            (b"\xef\xbb\xbfhello\n", "hello"),
            (b"\xef\xbb\xbfhello\r\n", "hello"),
            (b"hello\n", "hello"),
            (b"a\xef\xbb\xbfb\n", "a\ufeffb"),  # not at the start: it stays
            (b"\xef\xbb\xbf\xef\xbb\xbfhello", "\ufeffhello"),  # only the first one is dropped
            (b"\xef\xbb\xbf\n\nx", "\nx" if False else "\n\nx"),
            ("café — ñ\n".encode("utf-8"), "café — ñ"),
            (b"\xef\xbb\xbf" + "café".encode("utf-8"), "café"),
        )
        for data, expected in cells:
            path = self.tmp / "n.txt"
            path.write_bytes(data)
            with self.subTest(data=data):
                self.assertEqual(punk_records.read_note_file(str(path)), expected)

    def test_a_file_that_is_only_a_bom_is_treated_as_an_empty_file(self):
        for data in (b"", b"\xef\xbb\xbf", b"\xef\xbb\xbf\n", b"\xef\xbb\xbf\r\n"):
            path = self.tmp / "n.txt"
            path.write_bytes(data)
            with self.subTest(data=data):
                self.assertEqual(punk_records.read_note_file(str(path)), "")
        for data in (b"", b"\xef\xbb\xbf"):
            folder, mission = self.mission()
            path = self.notefile(folder, data)
            before = self.files(mission)
            code, out = self.cli("note", "--text-file", path, "--mission-dir", str(mission))
            with self.subTest(data=data):
                self.assertEqual(code, 1)
                self.assertEqual(self.files(mission), before)
            if data == b"":
                reference = out
            else:
                self.assertEqual(out, reference)  # the BOM-only file gets the answer of the empty file

    def test_a_bom_only_file_gets_the_answer_of_an_empty_file_in_every_command_that_reads_one(self):
        commands = (
            ("abort", ("abort", "--reason-file"), False),
            ("flag", ("flag", "--refs", "r-001", "--text-file"), False),
            ("reactivate", ("decide", "--decision", "reactivate", "--note-file"), True),
            ("incomplete", ("decide", "--decision", "incomplete", "--reason-file"), True),
        )
        for name, head, paused in commands:
            answers = []
            for data in (b"", b"\xef\xbb\xbf", b"\xef\xbb\xbf\r\n"):
                folder, mission = self.mission()
                if paused:
                    self.pause(mission, folder)
                before = self.files(mission)
                code, out = self.cli(*head, self.notefile(folder, data), "--mission-dir", str(mission))
                answers.append((code, self.shown(out, folder).replace(
                    json.dumps(self.notefile(folder, data))[1:-1], "<FILE>")))
                self.assertEqual(self.files(mission), before, (name, data))  # refused: nothing written
            with self.subTest(name):
                self.assertEqual(answers[0][0], 1)
                self.assertEqual(answers[1], answers[0])
                self.assertEqual(answers[2], answers[0])

    def test_a_file_that_is_not_utf8_is_still_an_error(self):
        path = self.tmp / "n.txt"
        path.write_bytes(b"\xef\xbb\xbfcaf\xe9")
        with self.assertRaises(EngineError) as caught:
            punk_records.read_note_file(str(path), "goal")
        self.assertTrue(caught.exception.args[0].startswith(f"cannot read goal from {path}: "))


class ReworkNoteFileTests(unittest.TestCase):
    """`decide --decision rework --note-file` reads the file like `reactivate` does."""

    ROSTER = ("punk-04-pythagoras", "punk-03-edison", "punk-02-lilith", "punk-01-shaka", "punk-05-atlas", "punk-06-york")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.runs = 0

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = punk_records.main(list(argv))
        return code, json.loads(out.getvalue())

    def append(self, mission, *drafts):
        path = self.tmp / "draft.json"
        path.write_text(json.dumps(list(drafts)), encoding="utf-8")
        code, out = self.cli("append", "--draft-file", str(path), "--mission-dir", str(mission))
        self.assertEqual(code, 0, out)

    def pause(self):
        """A full mission stopped at the ops_not_ready pause, with one rework cycle available."""
        self.runs += 1
        folder = self.tmp / f"run{self.runs}"
        mission = folder / "m"
        code, out = self.cli("init", "--goal", "g", "--mode", "full", "--mission-id", "m1", "--roster", *self.ROSTER,
                             "--max-rework-cycles", "1", "--mission-dir", str(mission))
        self.assertEqual(code, 0, out)

        def d(author, rtype, **extra):
            return {"author": author, "type": rtype, "content": "x", "refs": [], **extra}

        self.append(mission, d("punk-04-pythagoras", "finding", provenance="unsourced", sources=[]))
        self.append(mission, d("punk-03-edison", "proposal"))
        self.append(mission, d("punk-02-lilith", "critique", blocking=False))
        self.append(mission, d("punk-01-shaka", "verdict", verdict="APPROVED"))
        self.assertEqual(self.cli("approve", "--mission-dir", str(mission))[0], 0)
        self.append(mission, d("punk-05-atlas", "artifact"))
        self.append(mission, d("punk-06-york", "ops_log", ready_to_close=False))
        return folder, mission

    def files(self, mission):
        return {p.relative_to(mission).as_posix(): STAMP.sub(r'\1"<TS>"', p.read_text(encoding="utf-8"))
                for p in sorted(mission.rglob("*")) if p.is_file()}

    def note_of(self, mission):
        doc = json.loads((mission / "punk-records.json").read_text(encoding="utf-8"))
        return doc["records"][-1]

    def test_the_note_file_loses_one_leading_bom_and_the_final_line_break(self):
        for data, expected in ((b"Add the page\n", "Add the page"), (b"\xef\xbb\xbfAdd the page\r\n", "Add the page"),
                               (b"\xef\xbb\xbf\xef\xbb\xbfx", "\ufeffx")):
            folder, mission = self.pause()
            path = folder / "note.txt"
            path.write_bytes(data)
            code, out = self.cli("decide", "--decision", "rework", "--note-file", str(path), "--mission-dir", str(mission))
            with self.subTest(data=data):
                self.assertEqual(code, 0, out)
                note = self.note_of(mission)
                self.assertEqual((note["type"], note["author"], note["content"]), ("note", "stella", expected))

    def test_an_empty_or_bom_only_file_is_the_same_as_no_note(self):
        """For rework the note is optional: a file with no text records no note, whatever the BOM and line breaks."""
        for data in (b"", b"\xef\xbb\xbf", b"\xef\xbb\xbf\r\n", b"  \n"):
            folder, mission = self.pause()
            records = len(json.loads((mission / "punk-records.json").read_text(encoding="utf-8"))["records"])
            path = folder / "note.txt"
            path.write_bytes(data)
            code, out = self.cli("decide", "--decision", "rework", "--note-file", str(path), "--mission-dir", str(mission))
            with self.subTest(data=data):
                self.assertEqual(code, 0, out)
                doc = json.loads((mission / "punk-records.json").read_text(encoding="utf-8"))
                self.assertEqual(len(doc["records"]), records)
                self.assertEqual(doc["state"]["phase"], "EXECUTION")

    def test_an_unreadable_file_is_refused_and_nothing_is_written(self):
        folder, mission = self.pause()
        before = self.files(mission)
        code, out = self.cli("decide", "--decision", "rework", "--note-file", str(folder / "missing.txt"),
                             "--mission-dir", str(mission))
        self.assertEqual(code, 1)
        self.assertTrue(out["errors"][0].startswith("cannot read note from "), out)
        self.assertEqual(self.files(mission), before)


if __name__ == "__main__":
    unittest.main()
