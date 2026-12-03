# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""The per-round search budget: the slot ledger (budget.py) and its record in `satellite_idle` (append).

The shapes follow the corpus: P12 round 2 made 7 searches against a limit of 6; P12 round 1 made exactly 6.
"""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

VEGAPUNK_DIR = Path(__file__).resolve().parent.parent / ".claude" / "vegapunk"
sys.path.insert(0, str(VEGAPUNK_DIR))
try:
    import punk_records
    from punk_core import actions as punk_actions
    from punk_core.budget import allowed, claim_slot, ledger_round_dir, read_slots, usage
    from punk_core.protocol import EngineError
finally:
    sys.path.remove(str(VEGAPUNK_DIR))

PYTHAGORAS = "punk-04-pythagoras"
FIXED_TS = "2026-01-01T00:00:00Z"


class BudgetBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)


class AllowedTests(unittest.TestCase):
    def test_values(self):
        self.assertIs(allowed(6, 6), True)
        self.assertIs(allowed(7, 6), False)
        self.assertIs(allowed(1, 6), True)
        self.assertIs(allowed(1, 0), False)
        self.assertIs(allowed(2, 0), False)

    def test_limit_zero_denies_every_claimed_slot(self):
        # A claimed slot is always position >= 1, so with limit 0 nothing is allowed.
        self.assertFalse(any(allowed(k, 0) for k in range(1, 50)))
        self.assertIs(allowed(0, 0), True)  # position 0 is never claimed; documents the formula


class UsageTests(unittest.TestCase):
    def test_no_ledger_gives_none(self):
        self.assertIsNone(usage(None, 6))

    def test_values(self):
        self.assertEqual(usage([], 6), {"limit": 6, "used": 0, "denied": 0})
        self.assertEqual(usage([1, 2, 3, 4, 5, 6], 6), {"limit": 6, "used": 6, "denied": 0})  # exactly at the limit
        self.assertEqual(usage(list(range(1, 8)), 6), {"limit": 6, "used": 6, "denied": 1})  # P12 round 2
        self.assertEqual(usage([1, 2, 3], 0), {"limit": 0, "used": 0, "denied": 3})
        self.assertEqual(usage([1, 2], 3), {"limit": 3, "used": 2, "denied": 0})

    def test_values_are_strict_integers(self):
        for value in usage(list(range(1, 8)), 6).values():
            self.assertIs(type(value), int)


class ReadSlotsTests(BudgetBase):
    def test_absent_directory_is_none(self):
        self.assertIsNone(read_slots(self.root / "nothing"))

    def test_empty_directory_is_an_empty_list(self):
        (self.root / "r").mkdir()
        self.assertEqual(read_slots(self.root / "r"), [])

    def test_ignores_other_names_and_folders_and_sorts(self):
        d = self.root / "r"
        d.mkdir()
        for name in ("0003", "0001", "x.tmp", "0001.json", "001", "00001", "abcd", "0002"):
            (d / name).write_bytes(b"")
        (d / "0004").mkdir()  # a folder with a slot name is not a slot
        (d / "sub").mkdir()
        self.assertEqual(read_slots(d), [1, 2, 3])

    def test_a_file_where_a_directory_should_be_is_none(self):
        (self.root / "r").write_bytes(b"")
        self.assertIsNone(read_slots(self.root / "r"))

    def test_an_oserror_is_none(self):
        (self.root / "r").mkdir()
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError("no")):
            self.assertIsNone(read_slots(self.root / "r"))


class ClaimSlotTests(BudgetBase):
    def test_round_dir_is_pure_and_named_by_the_round(self):
        mission = self.root / "m"
        self.assertEqual(ledger_round_dir(mission, 2), mission / "search-ledger" / "round-2")
        self.assertFalse(mission.exists())

    def test_sequential(self):
        d = self.root / "a" / "b"
        self.assertEqual([claim_slot(d) for _ in range(3)], [1, 2, 3])
        self.assertEqual(read_slots(d), [1, 2, 3])

    def test_fills_the_first_gap(self):
        d = self.root / "r"
        d.mkdir()
        (d / "0001").write_bytes(b"")
        (d / "0003").write_bytes(b"")
        self.assertEqual(claim_slot(d), 2)
        self.assertEqual(claim_slot(d), 4)

    def test_rounds_do_not_mix(self):
        m = self.root / "m"
        r1, r2 = ledger_round_dir(m, 1), ledger_round_dir(m, 2)
        self.assertEqual([claim_slot(r1), claim_slot(r1), claim_slot(r2)], [1, 2, 1])
        self.assertEqual((read_slots(r1), read_slots(r2)), ([1, 2], [1]))

    def test_the_slot_file_exists_and_is_empty(self):
        d = self.root / "r"
        k = claim_slot(d)
        self.assertEqual((d / f"{k:04d}").read_bytes(), b"")

    def test_an_existing_slot_is_never_overwritten(self):
        d = self.root / "r"
        d.mkdir()
        (d / "0001").write_bytes(b"keep")
        self.assertEqual(claim_slot(d), 2)
        self.assertEqual((d / "0001").read_bytes(), b"keep")

    def test_max_slots_exhausted_raises_engine_error(self):
        d = self.root / "r"
        self.assertEqual([claim_slot(d, max_slots=2), claim_slot(d, max_slots=2)], [1, 2])
        with self.assertRaises(EngineError) as ctx:
            claim_slot(d, max_slots=2)
        self.assertNotIn(str(self.root), str(ctx.exception))
        self.assertEqual(read_slots(d), [1, 2])


WORKER = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from punk_core.budget import claim_slot
ready, go, ledger = Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
ready.write_bytes(b"")
deadline = time.monotonic() + 30
while not go.exists():
    if time.monotonic() > deadline:
        sys.exit(3)
print(claim_slot(ledger))
"""


class ConcurrencyTests(BudgetBase):
    WORKERS = 12
    LIMIT = 6

    def one_round(self, n):
        ledger = self.root / f"ledger-{n}"
        go = self.root / f"go-{n}"
        procs = []
        for i in range(self.WORKERS):
            ready = self.root / f"ready-{n}-{i}"
            procs.append(subprocess.Popen(
                [sys.executable, "-I", "-B", "-c", WORKER, str(VEGAPUNK_DIR), str(ready), str(go), str(ledger)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        deadline = time.monotonic() + 30
        while not all((self.root / f"ready-{n}-{i}").exists() for i in range(self.WORKERS)):
            self.assertLess(time.monotonic(), deadline, "workers did not start")
            time.sleep(0.01)
        go.write_bytes(b"")  # the start barrier: every process is already waiting
        results = []
        for p in procs:
            out, err = p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0, err)
            results.append(int(out))
        return ledger, results

    def test_twelve_processes_claim_twelve_distinct_slots_ten_times(self):
        for n in range(10):
            with self.subTest(repetition=n):
                ledger, results = self.one_round(n)
                self.assertEqual(sorted(results), list(range(1, self.WORKERS + 1)))
                self.assertEqual(len(set(results)), self.WORKERS)
                self.assertEqual(read_slots(ledger), list(range(1, self.WORKERS + 1)))
                self.assertEqual(sum(allowed(k, self.LIMIT) for k in results), self.LIMIT)


class AppendBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name) / "mission"

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.ExitStack() as stack:
            for module in ("punk_core.mission", "punk_core.actions", "punk_core.storage"):  # a frozen clock
                stack.enter_context(mock.patch(f"{module}.now", return_value=FIXED_TS))
            code = punk_records.main(list(argv))
        return code, json.loads(out.getvalue())

    def start(self, research_round, limit=6, mode="standard"):
        code, out = self.cli("init", "--mission-dir", str(self.dir), "--goal", "g", "--mode", mode,
                             "--search-limit", str(limit), "--mission-id", "mission-20260101-000000")
        self.assertEqual(code, 0, out)
        path = self.dir / "punk-records.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["state"]["research_round"] = research_round
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    def slots(self, round_n, count):
        d = ledger_round_dir(self.dir, round_n)
        for _ in range(count):
            claim_slot(d)

    def append(self, author=PYTHAGORAS, rtype="finding", content="Content.", extra=None):
        d = {"author": author, "type": rtype, "content": content, "refs": []}
        if rtype == "finding":
            d.update(provenance="unsourced", sources=[])
        d.update(extra or {})
        draft_file = self.dir.parent / "draft.json"
        draft_file.write_text(json.dumps([d]), encoding="utf-8")
        code, out = self.cli("append", "--mission-dir", str(self.dir), "--draft-file", str(draft_file))
        self.assertEqual(code, 0, out)
        return out

    def idle_events(self, actor=None):
        text = (self.dir / "events.jsonl").read_text(encoding="utf-8")
        events = [json.loads(line) for line in text.split("\n") if line]
        return [e for e in events if e["type"] == "satellite_idle" and (actor is None or e["actor"] == actor)]


class AppendSearchesTests(AppendBase):
    def test_round_2_with_7_slots_and_limit_6(self):  # P12 round 2
        self.start(2)
        self.slots(2, 7)
        out = self.append()
        want = {"limit": 6, "used": 6, "denied": 1}
        self.assertEqual(out["searches"], want)
        self.assertEqual(self.idle_events()[-1]["payload"]["searches"], want)

    def test_round_1_with_6_slots_is_exactly_at_the_limit(self):  # P12 round 1
        self.start(1)
        self.slots(1, 6)
        out = self.append()
        self.assertEqual(out["searches"], {"limit": 6, "used": 6, "denied": 0})
        self.assertEqual(self.idle_events()[-1]["payload"]["searches"], {"limit": 6, "used": 6, "denied": 0})

    def test_the_limit_of_the_mission_is_used(self):
        self.start(1, limit=3)
        self.slots(1, 4)
        self.assertEqual(self.append()["searches"], {"limit": 3, "used": 3, "denied": 1})

    def test_no_ledger_means_no_key_in_event_or_output(self):
        self.start(1)
        out = self.append()
        self.assertNotIn("searches", out)
        self.assertNotIn("searches", self.idle_events()[-1]["payload"])

    def test_an_empty_round_folder_is_zero_used(self):
        self.start(1)
        ledger_round_dir(self.dir, 1).mkdir(parents=True)
        self.assertEqual(self.append()["searches"], {"limit": 6, "used": 0, "denied": 0})

    def test_slots_of_another_round_are_ignored(self):
        self.start(2)
        self.slots(1, 5)  # only round 1 has a folder
        out = self.append()
        self.assertNotIn("searches", out)
        self.assertNotIn("searches", self.idle_events()[-1]["payload"])

    def test_only_the_current_round_counts(self):
        self.start(2)
        self.slots(1, 6)
        self.slots(2, 2)
        self.assertEqual(self.append()["searches"], {"limit": 6, "used": 2, "denied": 0})

    def test_a_file_named_search_ledger_is_no_data_and_the_append_succeeds(self):
        self.start(1)
        (self.dir / "search-ledger").write_bytes(b"x")
        out = self.append()
        self.assertTrue(out["ok"])
        self.assertNotIn("searches", out)
        self.assertNotIn("searches", self.idle_events()[-1]["payload"])

    def test_an_error_reading_the_ledger_does_not_abort_the_append(self):
        self.start(1)
        self.slots(1, 2)
        with mock.patch.object(punk_actions, "read_slots", side_effect=RuntimeError("boom")):
            out = self.append()
        self.assertTrue(out["ok"])
        self.assertNotIn("searches", out)
        self.assertNotIn("searches", self.idle_events()[-1]["payload"])

    def test_other_satellites_never_carry_searches(self):
        self.start(1)
        self.slots(1, 7)
        self.append()  # pythagoras: moves to IDEATION
        out = self.append("punk-03-edison", "proposal")
        self.assertNotIn("searches", out)
        for event in self.idle_events("punk-03-edison"):
            self.assertNotIn("searches", event["payload"])
        self.assertIn("searches", self.idle_events(PYTHAGORAS)[0]["payload"])

    def test_a_second_append_in_the_same_round_reads_the_accumulated_ledger(self):
        self.start(2, limit=6)
        self.slots(2, 4)
        self.assertEqual(self.append()["searches"], {"limit": 6, "used": 4, "denied": 0})
        # a retry of the same entry: the phase is RESEARCH again and the round counter has not moved
        doc = json.loads((self.dir / "punk-records.json").read_text(encoding="utf-8"))
        doc["state"].update(phase="RESEARCH", research_round=2)
        (self.dir / "punk-records.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8", newline="\n")
        self.slots(2, 3)
        self.assertEqual(self.append()["searches"], {"limit": 6, "used": 6, "denied": 1})

    def test_the_ledger_is_read_before_the_commit(self):
        self.start(1)
        self.slots(1, 2)
        real_commit = punk_actions.commit

        def commit_then_search(*args, **kwargs):
            real_commit(*args, **kwargs)
            claim_slot(ledger_round_dir(self.dir, 1))  # a search that happens after the commit

        with mock.patch.object(punk_actions, "commit", side_effect=commit_then_search):
            out = self.append()
        self.assertEqual(out["searches"], {"limit": 6, "used": 2, "denied": 0})
        self.assertEqual(self.idle_events()[-1]["payload"]["searches"], {"limit": 6, "used": 2, "denied": 0})

    def test_the_output_key_order_puts_searches_after_records(self):
        self.start(1)
        self.slots(1, 1)
        self.assertEqual(list(self.append()), ["ok", "records", "searches", "next"])


class AppendNoRegressionTests(AppendBase):
    def run_mission(self, with_ledger):
        self.dir = Path(self._tmp.name) / f"m-{with_ledger}"
        self.start(2)
        if with_ledger:
            self.slots(2, 7)
        self.append()
        names = ("punk-records.json", "events.jsonl", "engine.json")
        return {n: (self.dir / n).read_bytes() for n in names}

    def test_state_and_records_are_identical_and_events_differ_only_by_searches(self):
        plain = self.run_mission(False)
        ledger = self.run_mission(True)
        self.assertEqual(plain["punk-records.json"], ledger["punk-records.json"])
        self.assertEqual(plain["engine.json"], ledger["engine.json"])

        def strip(raw):
            events = [json.loads(line) for line in raw.decode("utf-8").split("\n") if line]
            for e in events:
                e["payload"].pop("searches", None)
            return events

        self.assertEqual(strip(plain["events.jsonl"]), strip(ledger["events.jsonl"]))
        self.assertNotEqual(plain["events.jsonl"], ledger["events.jsonl"])


if __name__ == "__main__":
    unittest.main()
