# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Prompt composition, model interface and one satellite run (offline, synthetic missions)."""
from __future__ import annotations

import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _common import FLAVOR_DIR, RUNTIME_DIR, SHARED_CORE_DIR  # noqa: F401
from vegapunk_langgraph.model_api import ChatModel, FakeModel, FakeModelExhausted, ModelReply
from vegapunk_langgraph.models import SATELLITES
from vegapunk_langgraph.prompt import (
    RETRY_INSTRUCTION,
    USER_INSTRUCTION,
    compose_system_prompt,
)
from vegapunk_langgraph.satellite import _core, run_satellite

AGENTS_DIR = FLAVOR_DIR.parent / "01-claude-code" / ".claude" / "agents"
GOAL = "Choose a naming convention for the items in a shared folder."
VALID = json.dumps(
    [
        {
            "author": "punk-03-edison",
            "type": "proposal",
            "content": "## Summary\nName each item `YYYY-MM-DD_topic`.\n\n## Approach\n1. Date.\n2. Topic.\n\n"
            "## Alternatives considered\n1. Numbers only.\n\n## Assumptions\n- Dates exist.\n\n## Risks\n- Collisions.",
            "refs": ["r-001"],
            "confidence": 0.6,
        }
    ],
    indent=2,
)
INVALID = "I could not produce JSON, sorry."


def _no_network(*args, **kwargs):
    raise OSError("network access is not allowed in tests")


def agent_body(path: Path) -> str:
    lines = path.read_bytes().decode("utf-8").split("\n")
    end = lines.index("---", 1)
    return "\n".join(lines[end + 1:]).removeprefix("\n")


class Base(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(socket.socket, "connect", _no_network)
        patcher.start()
        self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "mission"
        self.dir.mkdir()
        core = _core(RUNTIME_DIR)
        self.init = core.actions.init_mission(
            self.dir, runtime_dir=RUNTIME_DIR, mission_id="mission-20260101-000000", goal=GOAL, mode="light"
        )

    def state_bytes(self):
        return (
            (self.dir / "punk-records.json").read_bytes(),
            (self.dir / "events.jsonl").read_bytes(),
        )


class Prompts(unittest.TestCase):
    def test_t1_system_prompt_equals_flavor01_agent_body(self):
        for sid in SATELLITES:
            expected = agent_body(AGENTS_DIR / f"{sid}.md").encode("utf-8")
            self.assertEqual(compose_system_prompt(RUNTIME_DIR, sid).encode("utf-8"), expected, sid)

    def test_not_a_satellite(self):
        with self.assertRaises(ValueError):
            compose_system_prompt(RUNTIME_DIR, "stella")


class Message(Base):
    def test_t2_user_message_has_fixed_text_and_exact_context(self):
        model = FakeModel([VALID])
        run_satellite(self.dir, model, RUNTIME_DIR)
        context = Path(self.init["next"]["context_file"]).read_bytes().decode("utf-8")
        (system, messages, tools), = model.calls
        self.assertIsNone(tools)
        self.assertEqual(system, compose_system_prompt(RUNTIME_DIR, "punk-03-edison"))
        self.assertEqual(messages, [{"role": "user", "content": USER_INSTRUCTION + "\n\n" + context}])
        self.assertTrue(messages[0]["content"].startswith("The mission context (JSON) follows."))
        self.assertTrue(json.loads(context))


class Run(Base):
    def test_t3_retry_history_record_added_and_draft_files(self):
        model = FakeModel([INVALID, VALID])
        result = run_satellite(self.dir, model, RUNTIME_DIR)
        self.assertTrue(result["ok"])
        self.assertEqual(result["records"], ["r-002"])
        self.assertEqual(result["next"]["actor"], "punk-01-shaka")
        context = Path(self.init["next"]["context_file"]).read_bytes().decode("utf-8")
        self.assertEqual(len(model.calls), 2)
        first = [{"role": "user", "content": USER_INSTRUCTION + "\n\n" + context}]
        self.assertEqual(model.calls[0][1], first)
        retry = model.calls[1][1]
        self.assertEqual(retry[:2], first + [{"role": "assistant", "content": INVALID}])
        self.assertEqual(len(retry), 3)
        self.assertEqual(retry[2]["role"], "user")
        self.assertTrue(retry[2]["content"].endswith("\n\n" + RETRY_INSTRUCTION))
        self.assertTrue(retry[2]["content"].startswith("- "))
        self.assertEqual(model.calls[0][0], model.calls[1][0])
        drafts = self.dir / "drafts"
        self.assertEqual(
            sorted(p.name for p in drafts.iterdir()),
            ["01-punk-03-edison-retry.json", "01-punk-03-edison.json"],
        )
        self.assertEqual((drafts / "01-punk-03-edison.json").read_bytes(), INVALID.encode())
        self.assertEqual((drafts / "01-punk-03-edison-retry.json").read_bytes(), VALID.encode())
        doc = json.loads((self.dir / "punk-records.json").read_bytes())
        self.assertEqual([r["id"] for r in doc["records"]], ["r-001", "r-002"])

    def test_second_invocation_uses_next_numbers(self):
        run_satellite(self.dir, FakeModel([VALID]), RUNTIME_DIR)
        self.assertEqual(
            sorted(p.name for p in (self.dir / "contexts").iterdir()),
            ["01-punk-03-edison.json", "02-punk-01-shaka.json"],
        )  # the context of Shaka was written by append, not by run_satellite
        model = FakeModel(["x", "y"])
        result = run_satellite(self.dir, model, RUNTIME_DIR)
        self.assertTrue(result["failed"])
        self.assertEqual(
            sorted(p.name for p in (self.dir / "drafts").iterdir()),
            ["01-punk-03-edison.json", "02-punk-01-shaka-retry.json", "02-punk-01-shaka.json"],
        )

    def test_t4_double_failure_leaves_punk_records_untouched(self):
        before = self.state_bytes()
        model = FakeModel([INVALID, "still not JSON"])
        result = run_satellite(self.dir, model, RUNTIME_DIR)
        self.assertIs(result["failed"], True)
        self.assertEqual(result["actor"], "punk-03-edison")
        self.assertTrue(result["errors"])
        self.assertTrue(all(isinstance(e, str) for e in result["errors"]))
        self.assertEqual(set(result), {"failed", "actor", "errors"})
        self.assertEqual(self.state_bytes(), before)
        self.assertEqual(len(model.calls), 2)

    def test_t5_await_hitl_does_not_call_the_model(self):
        core = _core(RUNTIME_DIR)
        refusal = json.dumps(
            [{"author": "punk-03-edison", "type": "refusal", "reason": "missing_input",
              "content": "No input.", "refs": ["r-001"], "confidence": 0.5}]
        )
        paused = run_satellite(self.dir, FakeModel([refusal]), RUNTIME_DIR)
        self.assertEqual(paused["next"]["action"], "await_hitl")
        model = FakeModel([VALID])
        before = self.state_bytes()
        result = run_satellite(self.dir, model, RUNTIME_DIR)
        self.assertEqual(result["action"], "await_hitl")
        self.assertEqual(result, core.views.mission_status(self.dir, runtime_dir=RUNTIME_DIR)["next"])
        self.assertEqual(model.calls, [])
        self.assertEqual(self.state_bytes(), before)


class Fake(unittest.TestCase):
    def test_t6_exhausted_fake_model_raises_clear_error(self):
        model = FakeModel(["a"])
        self.assertEqual(model.complete("s", [{"role": "user", "content": "q"}]), ModelReply("a", ()))
        with self.assertRaises(FakeModelExhausted) as ctx:
            model.complete("s2", [{"role": "user", "content": "q2"}])
        self.assertIn("1 scripted response", str(ctx.exception))
        self.assertIn("2 time", str(ctx.exception))
        self.assertEqual([c[0] for c in model.calls], ["s", "s2"])

    def test_fake_model_is_a_chat_model_and_copies_messages(self):
        model = FakeModel(["a"])
        self.assertIsInstance(model, ChatModel)
        messages = [{"role": "user", "content": "q"}]
        model.complete("s", messages)
        messages[0]["content"] = "changed"
        self.assertEqual(model.calls[0][1][0]["content"], "q")


if __name__ == "__main__":
    unittest.main()
