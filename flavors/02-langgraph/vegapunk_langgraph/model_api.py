# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Model interface of the LangGraph flavor, and a scripted fake for tests.

No LangChain here: a model is anything with ``complete(system, messages) -> str``.
``messages`` is a list of ``{"role": "user" | "assistant", "content": str}``.
"""
from __future__ import annotations

import copy
from collections.abc import Sequence
from typing import Protocol, runtime_checkable


@runtime_checkable
class ChatModel(Protocol):
    def complete(self, system: str, messages: list[dict]) -> str:
        """Return the model's reply (text) to ``messages`` under the ``system`` prompt."""
        ...


class FakeModelExhausted(RuntimeError):
    """FakeModel was called more times than it has scripted responses."""


class FakeModel:
    """Returns the given responses in order and records every call as (system, messages)."""

    def __init__(self, responses: Sequence[str]):
        self._responses = list(responses)
        self.calls: list[tuple[str, list[dict]]] = []

    def complete(self, system: str, messages: list[dict]) -> str:
        self.calls.append((system, copy.deepcopy(messages)))
        index = len(self.calls) - 1
        if index >= len(self._responses):
            raise FakeModelExhausted(
                f"FakeModel has {len(self._responses)} scripted response(s) "
                f"but was called {len(self.calls)} time(s)"
            )
        return self._responses[index]
