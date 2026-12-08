# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Adapter from a LangChain chat model to the flavor's model interface (``model_api.ChatModel``).

LangChain is imported lazily, inside ``complete``, so importing this module needs no LangChain.
"""
from __future__ import annotations

from vegapunk_langgraph.model_api import ModelReply, ToolCall, ToolSpec


class LangChainChatModel:
    """Wraps a LangChain ``BaseChatModel`` as a ``ChatModel``."""

    def __init__(self, chat_model):
        self._chat_model = chat_model

    def complete(self, system: str, messages: list[dict], tools: list[ToolSpec] | None = None) -> ModelReply:
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

        lc_messages: list = [SystemMessage(content=system)]
        for m in messages:
            role = m["role"]
            if role == "user":
                lc_messages.append(HumanMessage(content=m["content"]))
            elif role == "assistant":
                calls = [
                    {"name": c["name"], "args": c["args"], "id": c["id"], "type": "tool_call"}
                    for c in m.get("tool_calls", ())
                ]
                lc_messages.append(AIMessage(content=m["content"], tool_calls=calls))
            elif role == "tool":
                lc_messages.append(ToolMessage(
                    content=m["content"],
                    tool_call_id=m["tool_call_id"],
                    status="error" if m.get("is_error") else "success",
                ))
            else:
                raise ValueError(f"unknown message role {role!r}")

        chat = self._chat_model
        if tools:
            chat = chat.bind_tools([
                {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
                for t in tools
            ])
        response = chat.invoke(lc_messages)

        content = response.content
        if isinstance(content, str):
            text = content
        else:
            text = "".join(
                b if isinstance(b, str) else b.get("text", "")
                for b in content
                if isinstance(b, str) or (isinstance(b, dict) and b.get("type") == "text")
            )

        calls: list[ToolCall] = []
        for n, c in enumerate(response.tool_calls):
            calls.append(ToolCall(c.get("id") or f"call_{n}", c["name"], c["args"]))
        for c in getattr(response, "invalid_tool_calls", None) or ():
            n = len(calls)
            calls.append(ToolCall(c.get("id") or f"call_{n}", c.get("name") or "", {"__invalid__": c.get("args")}))

        usage = None
        if response.usage_metadata is not None:
            model = (response.response_metadata or {}).get("model_name") or (response.response_metadata or {}).get("model")
            usage = {"model": model, "usage": response.usage_metadata}
        metadata = response.response_metadata if isinstance(response.response_metadata, dict) else {}
        # Anthropic reports ``stop_reason``; OpenAI-compatible providers report ``finish_reason``
        stop_reason = metadata.get("stop_reason") or metadata.get("finish_reason") or None
        return ModelReply(text, tuple(calls), usage, stop_reason if isinstance(stop_reason, str) else None)
