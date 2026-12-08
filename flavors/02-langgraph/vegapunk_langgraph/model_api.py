# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Model and tool interface of the LangGraph flavor, and a scripted fake for tests.

No LangChain here: a model is anything with ``complete(system, messages, tools=None) -> ModelReply``.
``messages`` is a list of dicts of one of these shapes::

    {"role": "user", "content": str}
    {"role": "assistant", "content": str, "tool_calls": [{"id", "name", "args"}, ...]}  # tool_calls optional
    {"role": "tool", "tool_call_id": str, "content": str, "is_error": bool}

A ``Toolbox`` offers tools to a satellite: ``specs()`` describes them and ``run(call)`` executes one.
"""
from __future__ import annotations

import copy
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict  # JSON Schema of the arguments (an object schema)


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass(frozen=True)
class ToolResult:
    tool_call_id: str
    content: str
    is_error: bool


@dataclass(frozen=True)
class ModelReply:
    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    usage: dict | None = None  # token accounting reported by the model, if any
    stop_reason: str | None = None  # why generation stopped, as the provider reports it (not normalized)


@runtime_checkable
class ChatModel(Protocol):
    def complete(self, system: str, messages: list[dict], tools: list[ToolSpec] | None = None) -> ModelReply:
        """Return the model's reply to ``messages`` under the ``system`` prompt, with ``tools`` available."""
        ...


@runtime_checkable
class Toolbox(Protocol):
    def specs(self) -> list[ToolSpec]:
        """The tools this toolbox offers."""
        ...

    def run(self, call: ToolCall) -> ToolResult:
        """Execute ``call``. Must never raise: a failure is a ``ToolResult`` with ``is_error=True``."""
        ...


class FakeModelExhausted(RuntimeError):
    """FakeModel was called more times than it has scripted responses."""


class FakeModel:
    """Returns the given responses in order and records every call as (system, messages, tools).

    A response is a ``str`` (the same as ``ModelReply(text, ())``) or a ``ModelReply``.
    """

    def __init__(self, responses: Sequence[str | ModelReply]):
        self._responses = list(responses)
        self.calls: list[tuple[str, list[dict], list[ToolSpec] | None]] = []

    def complete(self, system: str, messages: list[dict], tools: list[ToolSpec] | None = None) -> ModelReply:
        self.calls.append((system, copy.deepcopy(messages), None if tools is None else list(tools)))
        index = len(self.calls) - 1
        if index >= len(self._responses):
            raise FakeModelExhausted(
                f"FakeModel has {len(self._responses)} scripted response(s) "
                f"but was called {len(self.calls)} time(s)"
            )
        reply = self._responses[index]
        return ModelReply(reply, ()) if isinstance(reply, str) else reply
