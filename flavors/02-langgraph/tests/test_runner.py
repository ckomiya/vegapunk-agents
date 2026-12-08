# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""MissionRunner, create_mission and usage_summary (offline: fake models, fake search, no network)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _common import FLAVOR_01_RUNTIME, RUNTIME_DIR
from test_graph import (
    ARTIFACT, ATLAS, CRITIQUE_OK, EDISON, FINDING, GOAL, LILITH, OPS_NOT_READY, PROPOSAL_D, PYTHAGORAS, SHAKA,
    VERDICT, YORK, Base,
)
from test_parity import normalize
from vegapunk_langgraph.model_api import FakeModel, ModelReply, ToolCall
from vegapunk_langgraph.runner import MissionRunner, create_mission, default_runtime_dir, usage_summary
from vegapunk_langgraph.satellite import _core

MISSION_ID = "mission-20260101-000000"


def fake_search(query: str, max_results: int) -> list[dict]:
    return [{"title": "T", "href": "https://example.org/", "body": "B"}]


def read(directory: Path, name: str):
    return json.loads((directory / name).read_bytes())


class Runner(Base):
    def test_full_mission_through_the_runner(self):
        d = create_mission(self.tmp / "missions", goal=GOAL, mode="full", mission_id=MISSION_ID, runtime_dir=RUNTIME_DIR)
        self.assertEqual(d, self.tmp / "missions" / MISSION_ID)
        ws = self.tmp / "ws"
        ws.mkdir()
        search = ModelReply("", (ToolCall("c1", "web_search", {"query": "naming"}),))
        models = {
            PYTHAGORAS: FakeModel([search, FINDING]), EDISON: FakeModel([PROPOSAL_D]), LILITH: FakeModel([CRITIQUE_OK]),
            SHAKA: FakeModel([VERDICT]), ATLAS: FakeModel([ARTIFACT]), YORK: FakeModel([OPS_NOT_READY]),
        }
        runner = MissionRunner(d, workspace_root=ws, models=models, search_fn=fake_search)
        first = runner.start()
        self.assertEqual(first["interrupt"]["kind"], "approval")
        self.assertEqual(runner.status()["next"]["action"], "await_hitl")
        second = runner.resume({"decision": "approve", "note": "Go ahead."})
        self.assertEqual(second["interrupt"]["kind"], "ops_not_ready")
        self.assertEqual(runner.resume({"decision": "close"}), {"terminal": "completed"})
        self.assertEqual(runner.status()["status"], "completed")
        idle = [e for e in map(json.loads, (d / "events.jsonl").read_text(encoding="utf-8").splitlines())
                if e["type"] == "satellite_idle" and e.get("actor") == PYTHAGORAS]
        self.assertEqual(len(idle), 1)
        self.assertIn("searches", idle[0]["payload"])
        self.assertEqual(idle[0]["payload"]["searches"]["used"], 1)

    def test_default_runtime_dir_is_the_package_runtime(self):
        import vegapunk_langgraph
        package_runtime = Path(vegapunk_langgraph.__file__).resolve().parent / "runtime"
        self.assertEqual(default_runtime_dir().resolve(), package_runtime)
        self.assertIn("roles.json", {p.name for p in default_runtime_dir().iterdir()})
        d = create_mission(self.tmp / "m", goal=GOAL, mode="light", mission_id=MISSION_ID)
        runner = MissionRunner(d, workspace_root=self.tmp, models={})
        self.assertEqual(runner.runtime_dir.resolve(), package_runtime)
        self.assertEqual(runner.status()["next"]["actor"], EDISON)

    def test_default_toolboxes_are_built(self):
        d = create_mission(self.tmp / "m", goal=GOAL, mode="light", mission_id=MISSION_ID)
        runner = MissionRunner(d, workspace_root=self.tmp, models={}, thread_id="x")
        self.assertEqual(runner.thread_id, "x")
        self.assertIsNotNone(runner.graph)
        from vegapunk_langgraph import runner as module
        seen = {}
        original = module.build_toolboxes
        module.build_toolboxes = lambda *a: seen.setdefault("args", a) and original(*a)
        try:
            MissionRunner(d, workspace_root=self.tmp, models={}, search_fn=fake_search)
        finally:
            module.build_toolboxes = original
        self.assertEqual(seen["args"][0], self.tmp)
        self.assertEqual(seen["args"][1], d)
        self.assertIs(seen["args"][3], fake_search)
        # the default toolbox of Pythagoras is the real search one: the mission uses it through the runner
        from vegapunk_langgraph.tools import FileToolbox, SearchToolbox
        boxes = module.build_toolboxes(self.tmp, d, RUNTIME_DIR)
        self.assertIsInstance(boxes[PYTHAGORAS], SearchToolbox)
        self.assertIsInstance(boxes[ATLAS], FileToolbox)


class CreateMission(Base):
    def test_equals_flavor_01_init(self):
        args = dict(goal="A goal with ünïcode.", mode="standard", max_iterations=3, research_rounds=2,
                    search_limit=4, draft_words=120, hitl_after_verdict=True)
        mine = create_mission(self.tmp / "mine", constraints=["c1", "c2"], done_criteria=["d1"],
                              mission_id=MISSION_ID, runtime_dir=RUNTIME_DIR, **args)
        theirs_root = self.tmp / "theirs"
        theirs_root.mkdir()
        cli = [sys.executable, str(FLAVOR_01_RUNTIME / "punk_records.py"), "init", "--mission-id", MISSION_ID,
               "--goal", args["goal"], "--mode", "standard", "--max-iterations", "3", "--research-rounds", "2",
               "--search-limit", "4", "--draft-words", "120", "--hitl-after-verdict",
               "--constraint", "c1", "--constraint", "c2", "--done-criterion", "d1"]
        run = subprocess.run(cli, cwd=theirs_root, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        theirs = theirs_root / ".vegapunk" / "missions" / MISSION_ID
        self.assertTrue(theirs.is_dir())
        for name in ("punk-records.json", "engine.json"):
            self.assertEqual(normalize(read(mine, name)), normalize(read(theirs, name)), name)

    def test_defaults_equal_flavor_01_defaults(self):
        mine = create_mission(self.tmp / "mine", goal=GOAL, mode="full", mission_id=MISSION_ID)
        theirs_root = self.tmp / "theirs"
        theirs_root.mkdir()
        cli = [sys.executable, str(FLAVOR_01_RUNTIME / "punk_records.py"), "init", "--mission-id", MISSION_ID,
               "--goal", GOAL, "--mode", "full"]
        run = subprocess.run(cli, cwd=theirs_root, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        theirs = theirs_root / ".vegapunk" / "missions" / MISSION_ID
        for name in ("punk-records.json", "engine.json"):
            self.assertEqual(normalize(read(mine, name)), normalize(read(theirs, name)), name)

    def test_max_rework_cycles_default_comes_from_the_core_and_is_passed_on(self):
        core = _core(RUNTIME_DIR)
        d = create_mission(self.tmp / "a", goal=GOAL, mode="full", mission_id=MISSION_ID)
        self.assertEqual(read(d, "punk-records.json")["mission"]["max_rework_cycles"], core.protocol.DEFAULT_MAX_REWORK_CYCLES)
        for value in (0, 3):
            d = create_mission(self.tmp / f"b{value}", goal=GOAL, mode="full", mission_id=MISSION_ID, max_rework_cycles=value)
            self.assertEqual(read(d, "punk-records.json")["mission"]["max_rework_cycles"], value)

    def test_generated_id_format(self):
        d = create_mission(self.tmp / "m", goal=GOAL, mode="light")
        self.assertRegex(d.name, r"^mission-\d{8}-\d{6}$")
        self.assertEqual(read(d, "punk-records.json")["mission"]["id"], d.name)


class Usage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def write(self, name: str, *usages):
        folder = self.dir / "usage"
        folder.mkdir(exist_ok=True)
        lines = [json.dumps({"call": i, "kind": "main", "model": "m", "usage": u}) for i, u in enumerate(usages)]
        (folder / name).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_exact_numbers(self):
        self.write("01-punk-04-pythagoras.jsonl",
                   {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120,
                    "input_token_details": {"cache_read": 60, "cache_creation": 10}},
                   {"input_tokens": 50, "output_tokens": 5, "total_tokens": 55})  # no details: 0
        self.write("02-punk-03-edison.jsonl",
                   {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10, "input_token_details": {"cache_read": 4}})
        self.write("05-punk-04-pythagoras.jsonl",
                   {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2, "input_token_details": {"cache_creation": 2}})
        self.assertEqual(usage_summary(self.dir), {
            "measured": True,
            "by_actor": {
                "punk-03-edison": {"calls": 1, "input_tokens": 7, "output_tokens": 3, "total_tokens": 10,
                                   "cache_read": 4, "cache_creation": 0},
                "punk-04-pythagoras": {"calls": 3, "input_tokens": 151, "output_tokens": 26, "total_tokens": 177,
                                       "cache_read": 60, "cache_creation": 12},
            },
            "total": {"calls": 4, "input_tokens": 158, "output_tokens": 29, "total_tokens": 187,
                      "cache_read": 64, "cache_creation": 12},
        })

    def test_no_files(self):
        self.assertEqual(usage_summary(self.dir), {
            "measured": False, "by_actor": {},
            "total": {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
                      "cache_read": 0, "cache_creation": 0},
        })


if __name__ == "__main__":
    unittest.main()
