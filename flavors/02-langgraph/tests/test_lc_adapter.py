# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""LangChain adapter, model factory and token-usage log (offline: no network, no real keys)."""
from __future__ import annotations

import importlib.util
import json
import sys
import types
import unittest
from unittest import mock

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from _common import RUNTIME_DIR
from test_satellite import INVALID, VALID, Base
from test_tools import ACTOR, EchoBox, asks, call
from vegapunk_langgraph import satellite
from vegapunk_langgraph.lc_adapter import LangChainChatModel
from vegapunk_langgraph.model_api import FakeModel, ModelReply, ToolSpec
from vegapunk_langgraph.models import make_model
from vegapunk_langgraph.satellite import run_satellite


class ScriptedChat(BaseChatModel):
    """Minimal LangChain model: records what it receives and returns scripted AIMessages."""

    script: list = []
    seen: list = []
    bound: list = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=self.script[len(self.seen) - 1])])

    def bind_tools(self, tools, **kwargs):
        self.bound.append(list(tools))
        return self


def chat(*replies) -> ScriptedChat:
    return ScriptedChat(script=list(replies), seen=[], bound=[])


SPEC = ToolSpec("echo", "Echo the text.", {"type": "object", "properties": {"text": {"type": "string"}}})


class Conversion(unittest.TestCase):
    def test_every_message_type(self):
        lc = chat(AIMessage(content="ok"))
        reply = LangChainChatModel(lc).complete("SYS", [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "thinking", "tool_calls": [{"id": "c1", "name": "echo", "args": {"text": "a"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "echo: a", "is_error": False},
            {"role": "assistant", "content": "plain"},
            {"role": "tool", "tool_call_id": "c2", "content": "bad", "is_error": True},
        ])
        (sent,) = lc.seen
        self.assertEqual(sent, [
            SystemMessage(content="SYS"),
            HumanMessage(content="hello"),
            AIMessage(content="thinking", tool_calls=[{"name": "echo", "args": {"text": "a"}, "id": "c1", "type": "tool_call"}]),
            ToolMessage(content="echo: a", tool_call_id="c1", status="success"),
            AIMessage(content="plain", tool_calls=[]),
            ToolMessage(content="bad", tool_call_id="c2", status="error"),
        ])
        self.assertEqual([m.status for m in sent if isinstance(m, ToolMessage)], ["success", "error"])
        self.assertEqual(sent[2].tool_calls[0]["id"], "c1")
        self.assertEqual(reply, ModelReply("ok", (), None))

    def test_no_tools_no_bind(self):
        for tools in (None, []):
            lc = chat(AIMessage(content="x"))
            LangChainChatModel(lc).complete("s", [{"role": "user", "content": "u"}], tools)
            self.assertEqual(lc.bound, [])

    def test_tools_are_bound_as_function_dicts(self):
        lc = chat(AIMessage(content="x"))
        LangChainChatModel(lc).complete("s", [{"role": "user", "content": "u"}], [SPEC])
        self.assertEqual(lc.bound, [[{"type": "function", "function": {
            "name": "echo", "description": "Echo the text.", "parameters": SPEC.parameters}}]])

    def test_tool_calls_with_and_without_id(self):
        lc = chat(AIMessage(content="", tool_calls=[
            {"name": "echo", "args": {"text": "a"}, "id": "abc", "type": "tool_call"},
            {"name": "echo", "args": {"text": "b"}, "id": None, "type": "tool_call"},
            {"name": "echo", "args": {"text": "c"}, "id": "", "type": "tool_call"},
        ]))
        reply = LangChainChatModel(lc).complete("s", [{"role": "user", "content": "u"}], [SPEC])
        self.assertEqual([(c.id, c.name, c.args) for c in reply.tool_calls], [
            ("abc", "echo", {"text": "a"}), ("call_1", "echo", {"text": "b"}), ("call_2", "echo", {"text": "c"})])

    def test_invalid_tool_calls(self):
        lc = chat(AIMessage(
            content="t",
            tool_calls=[{"name": "echo", "args": {"text": "a"}, "id": "ok", "type": "tool_call"}],
            invalid_tool_calls=[{"name": "echo", "args": "{not json", "id": "bad", "error": "x", "type": "invalid_tool_call"}],
        ))
        reply = LangChainChatModel(lc).complete("s", [{"role": "user", "content": "u"}], [SPEC])
        self.assertEqual([(c.id, c.name, c.args) for c in reply.tool_calls], [
            ("ok", "echo", {"text": "a"}), ("bad", "echo", {"__invalid__": "{not json"})])

    def test_content_as_list_of_blocks(self):
        lc = chat(AIMessage(content=[
            {"type": "text", "text": "one "}, {"type": "thinking", "thinking": "hidden"},
            {"type": "tool_use", "id": "x", "name": "echo", "input": {}}, "two", {"type": "text", "text": " three"}]))
        reply = LangChainChatModel(lc).complete("s", [{"role": "user", "content": "u"}])
        self.assertEqual(reply.text, "one two three")

    def test_usage_present_and_absent(self):
        meta = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
        lc = chat(AIMessage(content="a", usage_metadata=meta, response_metadata={"model_name": "m-1"}),
                  AIMessage(content="b", usage_metadata=meta),
                  AIMessage(content="c", response_metadata={"model_name": "m-1"}))
        model = LangChainChatModel(lc)
        msgs = [{"role": "user", "content": "u"}]
        self.assertEqual(model.complete("s", msgs).usage, {"model": "m-1", "usage": meta})
        self.assertEqual(model.complete("s", msgs).usage, {"model": None, "usage": meta})
        self.assertIsNone(model.complete("s", msgs).usage)


class Factory(unittest.TestCase):
    def fake_module(self, name, cls_name):
        made = []

        class Cls:
            def __init__(self, **kw):
                made.append(kw)

        module = types.ModuleType(name)
        setattr(module, cls_name, Cls)
        return module, Cls, made

    def test_anthropic_and_deepseek_with_injected_modules(self):
        for provider, module_name, cls_name in (
            ("anthropic", "langchain_anthropic", "ChatAnthropic"),
            ("deepseek", "langchain_deepseek", "ChatDeepSeek"),
        ):
            module, cls, made = self.fake_module(module_name, cls_name)
            with mock.patch.dict(sys.modules, {module_name: module}):
                model = make_model(f"{provider}:the-model", api_key="test")
                self.assertIsInstance(model, LangChainChatModel)
                self.assertIsInstance(model._chat_model, cls)
                self.assertEqual(made, [{"model": "the-model", "max_tokens": 8192, "api_key": "test"}])
                make_model(f"{provider}:the-model", max_tokens=100)
                self.assertEqual(made[1], {"model": "the-model", "max_tokens": 100})

    def test_deepseek_does_not_use_init_chat_model(self):
        module, _, _ = self.fake_module("langchain_deepseek", "ChatDeepSeek")
        boom = types.ModuleType("langchain.chat_models")
        boom.init_chat_model = mock.Mock(side_effect=AssertionError("init_chat_model used"))
        with mock.patch.dict(sys.modules, {"langchain_deepseek": module, "langchain": types.ModuleType("langchain"),
                                           "langchain.chat_models": boom}):
            make_model("deepseek:x")
        boom.init_chat_model.assert_not_called()

    def test_other_provider_uses_init_chat_model(self):
        init = mock.Mock(return_value="THE-MODEL")
        module = types.ModuleType("langchain.chat_models")
        module.init_chat_model = init
        with mock.patch.dict(sys.modules, {"langchain": types.ModuleType("langchain"), "langchain.chat_models": module}):
            model = make_model("openai:gpt-x", temperature=0)
        init.assert_called_once_with("openai:gpt-x", max_tokens=8192, temperature=0)
        self.assertEqual(model._chat_model, "THE-MODEL")

    def test_missing_packages_name_the_extra(self):
        cases = (
            ("anthropic:m", "langchain_anthropic", "vegapunk-langgraph[anthropic]"),
            ("deepseek:m", "langchain_deepseek", "vegapunk-langgraph[deepseek]"),
            ("openai:m", "langchain.chat_models", "vegapunk-langgraph[providers]"),
        )
        for spec, blocked, extra in cases:
            with mock.patch.dict(sys.modules, {blocked: None}):
                with self.assertRaises(ImportError) as ctx:
                    make_model(spec)
            self.assertIn(extra, str(ctx.exception), spec)

    def test_invalid_spec(self):
        with self.assertRaises(ValueError):
            make_model("no-colon")

    @unittest.skipUnless(importlib.util.find_spec("langchain_anthropic"), "langchain-anthropic not installed")
    def test_real_anthropic(self):
        from langchain_anthropic import ChatAnthropic

        inner = make_model("anthropic:claude-sonnet-5-5", api_key="test")._chat_model
        self.assertIsInstance(inner, ChatAnthropic)
        self.assertEqual((inner.model, inner.max_tokens), ("claude-sonnet-5-5", 8192))

    @unittest.skipUnless(importlib.util.find_spec("langchain_deepseek"), "langchain-deepseek not installed")
    def test_real_deepseek(self):
        from langchain_deepseek import ChatDeepSeek

        inner = make_model("deepseek:deepseek-chat", api_key="test")._chat_model
        self.assertIsInstance(inner, ChatDeepSeek)
        self.assertEqual((inner.model_name, inner.max_tokens), ("deepseek-chat", 8192))


def with_usage(reply: ModelReply, n: int) -> ModelReply:
    return ModelReply(reply.text, reply.tool_calls, {"model": "m-1", "usage": {"n": n}})


class UsageLog(Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(satellite.MAX_TOOL_ROUNDS, {ACTOR: 1})
        patcher.start()
        self.addCleanup(patcher.stop)

    def log(self):
        (path,) = (self.dir / "usage").glob("*.jsonl")
        self.assertEqual(path.name, "01-punk-03-edison.jsonl")
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def test_retry_kind_and_exact_lines(self):
        model = FakeModel([with_usage(asks(call("c1")), 1), with_usage(ModelReply(INVALID, ()), 2),
                           with_usage(ModelReply(VALID, ()), 3)])
        result = run_satellite(self.dir, model, RUNTIME_DIR, EchoBox())
        self.assertTrue(result["ok"])
        self.assertEqual(self.log(), [
            {"call": 0, "kind": "main", "model": "m-1", "usage": {"n": 1}, "stop_reason": None},
            {"call": 1, "kind": "tool_round", "model": "m-1", "usage": {"n": 2}, "stop_reason": None},
            {"call": 2, "kind": "retry", "model": "m-1", "usage": {"n": 3}, "stop_reason": None},
        ])

    def test_all_four_kinds_budget_exhausted_then_retry(self):
        # main -> tool_round (limit 1) -> tools still requested -> final_only; the final reply is text, retry follows
        model = FakeModel([with_usage(asks(call("c1")), 1), with_usage(asks(call("c2")), 2),
                           with_usage(ModelReply(INVALID, ()), 3), with_usage(ModelReply(VALID, ()), 4)])
        run_satellite(self.dir, model, RUNTIME_DIR, EchoBox())
        self.assertEqual([r["kind"] for r in self.log()], ["main", "tool_round", "final_only", "retry"])
        self.assertEqual([r["call"] for r in self.log()], [0, 1, 2, 3])

    def test_no_usage_no_file(self):
        run_satellite(self.dir, FakeModel([VALID]), RUNTIME_DIR)
        self.assertFalse((self.dir / "usage").exists())

    def test_gaps_keep_the_call_index(self):
        model = FakeModel([INVALID, with_usage(ModelReply(VALID, ()), 9)])
        run_satellite(self.dir, model, RUNTIME_DIR)
        self.assertEqual(self.log(), [{"call": 1, "kind": "retry", "model": "m-1", "usage": {"n": 9}, "stop_reason": None}])

    def test_usage_log_marks_the_context_as_used(self):
        from vegapunk_langgraph.satellite import _used

        (self.dir / "usage").mkdir()
        (self.dir / "usage" / "01-punk-03-edison.jsonl").write_bytes(b"")
        self.assertTrue(_used(self.dir, 1, "punk-03-edison"))
        self.assertFalse(_used(self.dir, 2, "punk-03-edison"))


if __name__ == "__main__":
    unittest.main()
