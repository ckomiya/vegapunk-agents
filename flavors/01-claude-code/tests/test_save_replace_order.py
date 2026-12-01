# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Characterizes the order in which Mission.save moves its files into place, and the failure halfway."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

VEGAPUNK_DIR = Path(__file__).resolve().parent.parent / ".claude" / "vegapunk"
sys.path.insert(0, str(VEGAPUNK_DIR))
try:
    import punk_records
    from punk_core import storage as punk_storage
finally:
    sys.path.remove(str(VEGAPUNK_DIR))

RECORDS, EVENTS, ENGINE = "punk-records.json", "events.jsonl", "engine.json"


def run(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = punk_records.main(argv)
    return code, json.loads(out.getvalue())


class SaveReplaceOrderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "mission"
        self.d = str(self.dir)

    def init(self):
        code, out = run(["init", "--mission-dir", self.d, "--goal", "g", "--mode", "light"])
        self.assertEqual(code, 0, out)

    def snapshot(self):
        return {p.relative_to(self.dir).as_posix(): p.read_bytes() for p in sorted(self.dir.rglob("*")) if p.is_file()}

    @contextlib.contextmanager
    def recording(self):
        """Wrap os.replace as storage.py calls it: record the destination, then do the real move."""
        real, seen = os.replace, []
        self.temps_at_first_replace = None

        def replace(src, dst):
            if not seen:  # how many temporaries exist when the first move happens
                self.temps_at_first_replace = len(list(Path(dst).parent.glob("*.tmp")))
            seen.append(Path(dst).name)
            return real(src, dst)

        with mock.patch.object(punk_storage.os, "replace", replace):
            yield seen

    @contextlib.contextmanager
    def failing_on(self, name, error):
        real = os.replace

        def replace(src, dst):
            if Path(dst).name == name:
                raise error
            return real(src, dst)

        with mock.patch.object(punk_storage.os, "replace", replace):
            yield

    def test_init_replaces_records_then_events_then_engine(self):
        with self.recording() as seen:
            self.init()
        self.assertEqual(seen, [RECORDS, EVENTS, ENGINE])
        self.assertEqual(self.temps_at_first_replace, 3)  # every temporary is written before the first move

    def test_note_replaces_records_then_events(self):
        self.init()
        with self.recording() as seen:
            code, out = run(["note", "--text", "A note.", "--mission-dir", self.d])
        self.assertEqual(code, 0, out)
        self.assertEqual(seen, [RECORDS, EVENTS])
        self.assertEqual(self.temps_at_first_replace, 2)  # every temporary is written before the first move

    def test_fail_replaces_records_then_events(self):
        self.init()
        with self.recording() as seen:
            code, out = run(["fail", "--reason", "stop", "--mission-dir", self.d])
        self.assertEqual(code, 0, out)
        self.assertEqual(seen, [RECORDS, EVENTS])
        self.assertEqual(self.temps_at_first_replace, 2)  # every temporary is written before the first move

    def test_failed_events_replace_rolls_back_records_and_reports_the_error(self):
        self.init()
        before = self.snapshot()
        with self.failing_on(EVENTS, OSError("boom")):
            code, out = run(["note", "--text", "A note.", "--mission-dir", self.d])
        self.assertEqual(code, 1)
        self.assertEqual(out, {"ok": False, "errors": ["write failed, nothing was changed: boom"]})
        self.assertEqual(self.snapshot(), before)  # records restored, events untouched, no .tmp left

    def test_failed_events_replace_during_init_leaves_no_files(self):
        with self.failing_on(EVENTS, OSError("boom")):
            code, out = run(["init", "--mission-dir", self.d, "--goal", "g", "--mode", "light"])
        self.assertEqual(code, 1)
        self.assertEqual(out, {"ok": False, "errors": ["write failed, nothing was changed: boom"]})
        self.assertEqual(self.snapshot(), {})  # records was replaced first, then unlinked; engine never moved


if __name__ == "__main__":
    unittest.main()
