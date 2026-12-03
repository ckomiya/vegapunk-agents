# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""The search guard (.claude/vegapunk/search_guard.py): decide(), the real process, concurrency, the recorded corpus."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

VEGAPUNK_DIR = Path(__file__).resolve().parent.parent / ".claude" / "vegapunk"
GUARD = VEGAPUNK_DIR / "search_guard.py"
sys.path.insert(0, str(VEGAPUNK_DIR))
try:
    import search_guard
    from punk_core.budget import ledger_round_dir, read_slots
    from punk_core.protocol import DEFAULT_SEARCH_LIMIT
finally:
    sys.path.remove(str(VEGAPUNK_DIR))

PYTHAGORAS = "punk-04-pythagoras"
DENIED_6 = "search budget of this research round used: 6 of 6; structure what you have and declare open questions in gaps"


def hook(tool="WebSearch", agent=PYTHAGORAS, cwd=None, **extra) -> str:
    event = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"query": "q"}}
    if agent is not None:
        event["agent_type"] = agent
        event["agent_id"] = "a1"
    if cwd is not None:
        event["cwd"] = str(cwd)
    event.update(extra)
    return json.dumps(event)


class GuardBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name) / "my project"  # a space in the path on purpose
        self.project.mkdir()
        self.log = self.project / ".vegapunk" / "search-guard.log"

    def mission(self, mid="mission-1", *, status="active", phase="RESEARCH", round_n=1, limit=6, bom=False, engine=True):
        d = self.project / ".vegapunk" / "missions" / mid
        d.mkdir(parents=True, exist_ok=True)
        bom_bytes = b"\xef\xbb\xbf" if bom else b""
        doc = {"schema_version": "0.3.0", "state": {"status": status, "phase": phase, "research_round": round_n}}
        (d / "punk-records.json").write_bytes(bom_bytes + json.dumps(doc).encode("utf-8"))
        (d / "events.jsonl").write_bytes(b'{"seq": 1}\n')
        if engine:
            body = {} if limit is None else {"search_limit": limit}
            (d / "engine.json").write_bytes(bom_bytes + json.dumps(body).encode("utf-8"))
        return d

    def retire(self, d):
        path = d / "punk-records.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["state"]["status"] = "completed"
        path.write_text(json.dumps(doc), encoding="utf-8")

    def decide(self, text=None, *, via_env=False, **kw):
        if text is None:
            text = hook(cwd=None if via_env else self.project, **kw)
        env = {"CLAUDE_PROJECT_DIR": str(self.project)} if via_env else {}
        return search_guard.decide(text, env)

    def slots(self, d, round_n=1):
        return read_slots(ledger_round_dir(d, round_n))

    def tree(self):
        return sorted(p.relative_to(self.project).as_posix() for p in self.project.rglob("*"))

    def log_lines(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []


class NotApplicableTests(GuardBase):
    def test_nothing_is_claimed_and_nothing_is_written(self):
        d = self.mission()
        before = self.tree()
        cases = {
            "other tool": hook(tool="WebFetch", cwd=self.project),
            "bash": hook(tool="Bash", cwd=self.project),
            "main session (no agent_type)": hook(agent=None, cwd=self.project),
            "other satellite": hook(agent="punk-03-edison", cwd=self.project),
            "empty agent_type": hook(agent="", cwd=self.project),
            "no tool_name": json.dumps({"agent_type": PYTHAGORAS, "cwd": str(self.project)}),
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.assertEqual(search_guard.decide(text, {}), (0, ""))
        self.assertEqual(self.tree(), before)
        self.assertIsNone(self.slots(d))

    def test_not_applicable_even_without_any_mission(self):
        self.assertEqual(self.decide(agent=None), (0, ""))
        self.assertFalse(self.log.exists())


class BudgetTests(GuardBase):
    def test_limit_six_denies_the_seventh_only(self):
        d = self.mission(limit=6)
        self.assertEqual([self.decide() for _ in range(6)], [(0, "")] * 6)
        self.assertEqual(self.decide(), (2, DENIED_6))
        self.assertEqual(self.slots(d), [1, 2, 3, 4, 5, 6, 7])  # the denied slot is not released
        self.assertEqual(self.decide(), (2, DENIED_6))
        self.assertEqual(self.slots(d), list(range(1, 9)))

    def test_slots_are_empty_files_under_the_round_folder(self):
        d = self.mission()
        self.decide()
        self.assertEqual((d / "search-ledger" / "round-1" / "0001").read_bytes(), b"")

    def test_round_two_starts_over(self):
        d = self.mission(round_n=1)
        for _ in range(6):
            self.assertEqual(self.decide(), (0, ""))
        self.mission(round_n=2)  # same mission, next research round
        self.assertEqual([self.decide() for _ in range(6)], [(0, "")] * 6)
        self.assertEqual(self.decide(), (2, DENIED_6))
        self.assertEqual((self.slots(d, 1), self.slots(d, 2)), (list(range(1, 7)), list(range(1, 8))))

    def test_round_two_with_round_one_over_budget_is_not_denied_on_its_first_search(self):
        d = self.mission(round_n=1)
        for _ in range(7):
            self.decide()
        self.mission(round_n=2)
        self.assertEqual(self.decide(), (0, ""))
        self.assertEqual(self.slots(d, 2), [1])

    def test_engine_limit_two(self):
        d = self.mission(limit=2)
        msg = "search budget of this research round used: 2 of 2; structure what you have and declare open questions in gaps"
        self.assertEqual([self.decide() for _ in range(3)], [(0, ""), (0, ""), (2, msg)])
        self.assertEqual(self.slots(d), [1, 2, 3])

    def test_engine_limit_eight_allows_eight(self):
        self.mission(limit=8)
        self.assertEqual([self.decide()[0] for _ in range(9)], [0] * 8 + [2])

    def test_limit_zero_denies_the_first(self):
        self.mission(limit=0)
        self.assertEqual(self.decide(), (2, "search budget of this research round used: 0 of 0; structure what you have "
                                            "and declare open questions in gaps"))

    def test_no_search_limit_in_engine_json_uses_the_default(self):
        self.mission(limit=None)
        n = DEFAULT_SEARCH_LIMIT
        self.assertEqual([self.decide()[0] for _ in range(n + 1)], [0] * n + [2])
        self.assertIn(f"{n} of {n}", self.decide()[1])

    def test_invalid_search_limit_uses_the_default_like_the_mission_does(self):
        for i, bad in enumerate((-1, True, "6", 2.5, None)):
            with self.subTest(bad=bad):
                d = self.mission(f"m-{i}", limit=bad)
                (d / "engine.json").write_text(json.dumps({"search_limit": bad}), encoding="utf-8")
                self.assertEqual(search_guard.search_limit(d), DEFAULT_SEARCH_LIMIT)

    def test_project_from_claude_project_dir_when_cwd_is_missing(self):
        d = self.mission(limit=1)
        self.assertEqual(self.decide(via_env=True)[0], 0)
        self.assertEqual(self.decide(via_env=True)[0], 2)
        self.assertEqual(self.slots(d), [1, 2])

    def test_environment_wins_over_a_cwd_that_is_a_subfolder(self):
        d = self.mission(limit=1)
        sub = self.project / "src" / "deep"
        sub.mkdir(parents=True)
        env = {"CLAUDE_PROJECT_DIR": str(self.project)}
        self.assertEqual(search_guard.decide(hook(cwd=sub), env), (0, ""))
        self.assertEqual(search_guard.decide(hook(cwd=sub), env)[0], 2)
        self.assertEqual(self.slots(d), [1, 2])
        self.assertFalse((sub / ".vegapunk").exists())
        self.assertFalse(self.log.exists())

    def test_environment_wins_over_another_project_in_cwd(self):
        d = self.mission()
        other = self.project.parent / "other"
        other.mkdir()
        self.assertEqual(search_guard.decide(hook(cwd=other), {"CLAUDE_PROJECT_DIR": str(self.project)}), (0, ""))
        self.assertEqual(self.slots(d), [1])
        self.assertFalse((other / ".vegapunk").exists())

    def test_only_cwd(self):
        d = self.mission(limit=1)
        self.assertEqual([search_guard.decide(hook(cwd=self.project), {})[0] for _ in range(2)], [0, 2])
        self.assertEqual(self.slots(d), [1, 2])

    def test_empty_environment_value_falls_back_to_cwd(self):
        d = self.mission()
        self.assertEqual(search_guard.decide(hook(cwd=self.project), {"CLAUDE_PROJECT_DIR": ""}), (0, ""))
        self.assertEqual(self.slots(d), [1])

    def test_neither_is_an_internal_failure_without_slot_or_code_2(self):
        d = self.mission()
        cases = [
            ("no cwd, no env", hook(), {}),
            ("empty cwd, empty env", json.dumps({"tool_name": "WebSearch", "agent_type": PYTHAGORAS, "cwd": ""}),
             {"CLAUDE_PROJECT_DIR": ""}),
            ("non-string cwd", json.dumps({"tool_name": "WebSearch", "agent_type": PYTHAGORAS, "cwd": 7}), {}),
        ]
        for name, text, env in cases:
            with self.subTest(name):
                code, message = search_guard.decide(text, env)
                self.assertEqual(code, 1)
                self.assertEqual(message, "search-guard: internal failure, the search is allowed: no project folder: "
                                          "CLAUDE_PROJECT_DIR is not set and the hook input has no cwd")
        self.assertIsNone(self.slots(d))
        self.assertFalse(self.log.exists())

    def test_failure_log_goes_to_the_environment_project_when_both_are_set(self):
        sub = self.project / "sub"
        sub.mkdir()
        code, _ = search_guard.decide("{ not json", {"CLAUDE_PROJECT_DIR": str(self.project)})
        self.assertEqual(code, 1)
        self.mission(phase="IDEATION")  # valid JSON path: no mission in RESEARCH
        self.log.unlink()
        code, _ = search_guard.decide(hook(cwd=sub), {"CLAUDE_PROJECT_DIR": str(self.project)})
        self.assertEqual(code, 1)
        self.assertEqual(len(self.log_lines()), 1)
        self.assertFalse((sub / ".vegapunk").exists())

    def test_boms_are_tolerated(self):
        d = self.mission(bom=True, limit=2)
        self.assertEqual([self.decide()[0] for _ in range(3)], [0, 0, 2])
        self.assertEqual(self.slots(d), [1, 2, 3])
        self.assertFalse(self.log.exists())

    def test_other_missions_are_ignored(self):
        self.mission("old-completed", status="completed", phase="COMPLETED")
        self.mission("old-aborted", status="aborted", phase="CRITIQUE")
        self.mission("elsewhere", phase="IDEATION")
        (self.project / ".vegapunk" / "missions" / "contexts-only").mkdir()
        d = self.mission("current")
        self.assertEqual(self.decide(), (0, ""))
        self.assertEqual(self.slots(d), [1])


class WritesNothingElseTests(GuardBase):
    def test_only_a_slot_file_appears(self):
        d = self.mission()
        before = {p: p.read_bytes() for p in d.iterdir() if p.is_file()}
        tree = self.tree()
        self.decide()
        self.assertEqual({p: p.read_bytes() for p in d.iterdir() if p.is_file()}, before)
        new = [x for x in self.tree() if x not in tree]
        self.assertEqual(new, [
            ".vegapunk/missions/mission-1/search-ledger",
            ".vegapunk/missions/mission-1/search-ledger/round-1",
            ".vegapunk/missions/mission-1/search-ledger/round-1/0001",
        ])

    def test_a_denial_changes_no_record_or_event_bytes(self):
        d = self.mission(limit=1)
        self.decide()
        before = {p.name: p.read_bytes() for p in d.iterdir() if p.is_file()}
        self.assertEqual(self.decide()[0], 2)
        self.assertEqual({p.name: p.read_bytes() for p in d.iterdir() if p.is_file()}, before)
        self.assertFalse(self.log.exists())


class InternalFailureTests(GuardBase):
    def assert_fails_open(self, text):
        code, message = search_guard.decide(text, {"CLAUDE_PROJECT_DIR": str(self.project)})
        self.assertEqual(code, 1)
        self.assertNotEqual(code, 2)
        self.assertTrue(message.startswith("search-guard: internal failure"), message)
        lines = self.log_lines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(set(lines[0]), {"ts", "error"})
        self.assertRegex(lines[0]["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertTrue(lines[0]["error"])
        self.assertEqual([x for x in self.tree() if "search-ledger/" in x], [])

    def test_bad_inputs(self):
        self.mission()
        cases = {
            "invalid json": "{not json",
            "empty": "",
            "whitespace": "  \n",
            "NaN": '{"tool_name": "WebSearch", "agent_type": "punk-04-pythagoras", "x": NaN}',
            "Infinity": '{"tool_name": "WebSearch", "agent_type": "punk-04-pythagoras", "x": Infinity}',
            "-Infinity": '{"x": -Infinity}',
            "huge float": '{"x": 1e999}',
            "list": "[1, 2]",
            "string": '"WebSearch"',
            "number": "7",
            "null": "null",
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.assert_fails_open(text)

    def test_corrupt_punk_records(self):
        d = self.mission()
        cases = {"garbage": b"{{{", "empty": b"", "array": b"[]", "no state": b"{}", "state not object": b'{"state": 3}'}
        for name, data in cases.items():
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                (d / "punk-records.json").write_bytes(data)
                self.assert_fails_open(hook(cwd=self.project))

    def test_nan_in_punk_records(self):
        d = self.mission()
        (d / "punk-records.json").write_bytes(
            b'{"state": {"status": "active", "phase": "RESEARCH", "research_round": 1}, "x": NaN}')
        self.assert_fails_open(hook(cwd=self.project))

    def test_corrupt_or_missing_engine_json(self):
        d = self.mission()
        for name, data in {"garbage": b"{{{", "array": b"[1]", "missing": None}.items():
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                if data is None:
                    (d / "engine.json").unlink()
                else:
                    (d / "engine.json").write_bytes(data)
                self.assert_fails_open(hook(cwd=self.project))

    def test_invalid_research_round(self):
        for bad in ("2", True, -1, None, 1.5):
            with self.subTest(bad=bad):
                self.log.unlink(missing_ok=True)
                d = self.mission()
                doc = json.loads((d / "punk-records.json").read_text(encoding="utf-8"))
                doc["state"]["research_round"] = bad
                (d / "punk-records.json").write_text(json.dumps(doc), encoding="utf-8")
                self.assert_fails_open(hook(cwd=self.project))

    def test_no_mission_at_all(self):
        self.assert_fails_open(hook(cwd=self.project))

    def test_no_active_mission_in_research(self):
        cases = {
            "other phase": dict(phase="IDEATION"),
            "completed": dict(status="completed", phase="COMPLETED"),
            "aborted in research": dict(status="aborted", phase="RESEARCH"),
            "failed in research": dict(status="failed", phase="RESEARCH"),
        }
        for name, kw in cases.items():
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.mission(**kw)
                self.assert_fails_open(hook(cwd=self.project))

    def test_two_active_missions_in_research_are_ambiguous(self):
        a = self.mission("mission-a")
        b = self.mission("mission-b")
        self.assert_fails_open(hook(cwd=self.project))
        self.assertIn("2 active missions", self.log_lines()[0]["error"])
        self.assertEqual((self.slots(a), self.slots(b)), (None, None))

    def test_a_corrupt_record_file_in_any_mission_is_a_failure(self):
        self.mission("good")
        bad = self.mission("bad")
        (bad / "punk-records.json").write_bytes(b"{{")
        self.assert_fails_open(hook(cwd=self.project))

    def test_no_project_folder(self):
        code, message = search_guard.decide(hook(), {})
        self.assertEqual(code, 1)
        self.assertTrue(message.startswith("search-guard: internal failure"))
        self.assertFalse(self.log.exists())

    def test_claim_slot_failure(self):
        d = self.mission()
        (d / "search-ledger").write_bytes(b"a file where a folder should be")
        self.assert_fails_open(hook(cwd=self.project))
        self.assertIn("cannot claim a search slot", self.log_lines()[0]["error"])

    def test_every_failure_appends_one_more_line(self):
        env = {"CLAUDE_PROJECT_DIR": str(self.project)}
        self.assertEqual(search_guard.decide("{", env)[0], 1)
        self.assertEqual(search_guard.decide("[", env)[0], 1)
        self.assertEqual(len(self.log_lines()), 2)

    def test_an_unwritable_log_is_ignored(self):
        (self.project / ".vegapunk").write_bytes(b"a file where the log folder should be")
        code, message = search_guard.decide("{", {"CLAUDE_PROJECT_DIR": str(self.project)})
        self.assertEqual(code, 1)
        self.assertTrue(message)


def run_guard(text, *, env_project=None, cwd=None, raw=None):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    if env_project is not None:
        env["CLAUDE_PROJECT_DIR"] = str(env_project)
    data = raw if raw is not None else text.encode("utf-8")
    return subprocess.run([sys.executable, "-I", "-B", str(GUARD)], input=data, capture_output=True,
                          env=env, cwd=cwd, timeout=60)


class ProcessTests(GuardBase):
    def test_exit_codes_and_stderr(self):
        self.mission(limit=1)
        text = hook(cwd=self.project)
        first = run_guard(text)
        second = run_guard(text)
        self.assertEqual((first.returncode, first.stdout, first.stderr), (0, b"", b""))
        self.assertEqual((second.returncode, second.stdout), (2, b""))
        self.assertEqual(second.stderr.decode("utf-8"),
                         "search budget of this research round used: 1 of 1; structure what you have and declare "
                         "open questions in gaps\n")

    def test_not_applicable_process(self):
        d = self.mission()
        done = run_guard(hook(agent=None, cwd=self.project))
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.assertIsNone(self.slots(d))

    def test_internal_failure_process(self):
        done = run_guard("garbage", env_project=self.project)
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"internal failure", done.stderr)
        self.assertEqual(len(self.log_lines()), 1)

    def test_project_from_the_environment_variable_and_a_neutral_cwd(self):
        d = self.mission(limit=1)
        elsewhere = self.project.parent / "elsewhere"
        elsewhere.mkdir()
        text = hook()  # no cwd in the hook input
        codes = [run_guard(text, env_project=self.project, cwd=elsewhere).returncode for _ in range(2)]
        self.assertEqual(codes, [0, 2])
        self.assertEqual(self.slots(d), [1, 2])

    def test_cwd_is_a_subfolder_and_the_environment_is_the_root(self):
        self.assertIn(" ", str(self.project))
        d = self.mission(limit=1)
        sub = self.project / "src" / "my sub folder"
        sub.mkdir(parents=True)
        text = hook(cwd=sub)
        first = run_guard(text, env_project=self.project, cwd=sub)
        second = run_guard(text, env_project=self.project, cwd=sub)
        self.assertEqual((first.returncode, first.stderr), (0, b""))
        self.assertEqual(second.returncode, 2)
        self.assertEqual(self.slots(d), [1, 2])
        self.assertFalse(self.log.exists())
        self.assertFalse((sub / ".vegapunk").exists())

    def test_runs_from_the_project_with_a_space_in_the_path(self):
        self.assertIn(" ", str(self.project))
        d = self.mission(limit=1)
        done = run_guard(hook(cwd=self.project), cwd=self.project)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(self.slots(d), [1])

    def test_bom_on_stdin_is_tolerated(self):
        self.mission()
        done = run_guard("", raw=b"\xef\xbb\xbf" + hook(cwd=self.project).encode("utf-8"))
        self.assertEqual(done.returncode, 0)


class ConcurrencyTests(GuardBase):
    def run_batch(self, n):
        procs = [subprocess.Popen([sys.executable, "-I", "-B", str(GUARD)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(n)]
        text = hook(cwd=self.project).encode("utf-8")
        try:
            # Start barrier: every process is already spawned; they are released one after the other with no wait.
            for p in procs:
                p.stdin.write(text)
                p.stdin.flush()
            for p in procs:
                p.stdin.close()
            return [p.wait(timeout=120) for p in procs]
        finally:
            for p in procs:
                if p.poll() is None:
                    p.kill()
                    p.wait()
                p.stdout.close()
                p.stderr.close()

    def test_twelve_at_once_limit_six_ten_times(self):
        previous = None
        for attempt in range(10):
            with self.subTest(attempt=attempt):
                if previous:
                    self.retire(previous)  # only one mission may be active in RESEARCH
                d = previous = self.mission(f"mission-{attempt}", limit=6)
                codes = self.run_batch(12)
                self.assertEqual(sorted(codes), [0] * 6 + [2] * 6)
                self.assertEqual(self.slots(d), list(range(1, 13)))
        self.assertFalse(self.log.exists())


# (mission, round) -> (limit, searches attempted per invocation), from golden-a2/results/b4a/corpus.json.
CORPUS_ROUNDS = {
    ("mission-20261120-130508", 1): (3, [2]),
    ("mission-20261120-164607", 1): (3, [1, 0]),
    ("mission-20261120-175058", 1): (6, [4]),
    ("mission-20261124-194124", 1): (6, [6]),
    ("mission-20261124-204451", 1): (6, [6]),
    ("mission-20261124-210137", 1): (6, [4]),
    ("mission-20261126-023450", 1): (6, [4]),
    ("mission-20261126-023450", 2): (6, [2]),
    ("mission-20261126-140515", 1): (6, [4]),
    ("mission-20261126-140515", 2): (6, [2]),
    ("mission-20261127-105801", 1): (3, [2]),
    ("mission-20261127-130136", 1): (6, [6]),
    ("mission-20261127-130136", 2): (6, [7, 0]),
}


class CorpusShapeTests(GuardBase):
    def test_only_p12_round_two_is_denied_and_only_its_seventh_search(self):
        denials = []
        for (mid, round_n), (limit, per_invocation) in CORPUS_ROUNDS.items():
            d = self.mission(mid, round_n=round_n, limit=limit)
            codes = [self.decide()[0] for n in per_invocation for _ in range(n)]
            denials += [(mid, round_n, i + 1) for i, c in enumerate(codes) if c == 2]
            self.assertEqual(set(codes) - {0, 2}, set())
            self.retire(d)
        self.assertEqual(denials, [("mission-20261127-130136", 2, 7)])


if __name__ == "__main__":
    unittest.main()
