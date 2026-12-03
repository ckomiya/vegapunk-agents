# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Pins the public surface of .claude/vegapunk/punk_records.py that tests, tools and external harnesses use."""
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
    from punk_core.context import select_context
    from punk_core.mission import load_mission
    from punk_core.protocol import EngineError
    from punk_core.storage import load_runtime_files
finally:
    sys.path.remove(str(VEGAPUNK_DIR))

CALLABLES = (
    "main",
    "build_parser",
    "atomic_write_all",
    "write_context_file",
    "build_context",
    "runtime_rules",
    "dump_json",
    "validate_drafts",
    "get_context",
)


def _run(argv: list[str]) -> dict:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = punk_records.main(argv)
    assert code == 0, out.getvalue()
    return json.loads(out.getvalue())


class SurfaceTests(unittest.TestCase):
    def test_names_in_use_outside_the_module_still_exist(self):
        for name in CALLABLES:
            with self.subTest(name=name):
                self.assertTrue(hasattr(punk_records, name))
                self.assertTrue(callable(getattr(punk_records, name)))
        self.assertTrue(issubclass(punk_records.EngineError, Exception))

    def test_core_loaders_read_the_adapter_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            _run(["init", "--mission-dir", tmp + "/m", "--goal", "g", "--mode", "light"])
            mission, records_schema, event_schema = load_mission(Path(tmp) / "m", punk_records.HERE)
            self.assertEqual(mission.doc["mission"]["goal"], "g")
            self.assertIsInstance(records_schema, dict)
            self.assertIsInstance(event_schema, dict)
        records, events, roles = load_runtime_files(punk_records.HERE)
        self.assertTrue(all(isinstance(x, dict) for x in (records, events, roles)))


class GetContextIncludeTests(unittest.TestCase):
    def test_include_none_empty_and_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "m"
            _run(["init", "--mission-dir", str(directory), "--goal", "g", "--mode", "light"])
            mission, _, _ = load_mission(directory, punk_records.HERE)
            satellite = mission.actor_for(mission.phase)
            record_id = mission.doc["records"][0]["id"]

            def get(include):
                return punk_records.get_context(directory, runtime_dir=punk_records.HERE, include=include)

            self.assertEqual(get(None), punk_records.build_context(mission, satellite, False, []))
            self.assertEqual(get(None), get([]))
            self.assertEqual(get(None), get(()))
            self.assertEqual(
                get([record_id]), punk_records.build_context(mission, satellite, False, [record_id])
            )
            self.assertEqual(
                punk_records.get_context(directory, runtime_dir=punk_records.HERE),
                get(None),
            )


class IncludeMessageTests(unittest.TestCase):
    """The include errors name the parameter, not a CLI option."""

    def test_unknown_id_and_unreadable_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "m"
            _run(["init", "--mission-dir", str(directory), "--goal", "g", "--mode", "light"])
            mission, _, _ = load_mission(directory, punk_records.HERE)
            satellite = mission.actor_for(mission.phase)
            goal_id = mission.doc["records"][0]["id"]
            self.assertEqual(mission.doc["records"][0]["type"], "goal")
            mission.roles[satellite]["reads"] = ["finding"]
            with self.assertRaises(EngineError) as raised:
                select_context(mission, satellite, False, ["r-999", goal_id])
            self.assertEqual(
                raised.exception.errors,
                [
                    "include 'r-999' does not exist",
                    f"include {goal_id!r} has type 'goal', which {satellite} may not read",
                ],
            )


if __name__ == "__main__":
    unittest.main()
