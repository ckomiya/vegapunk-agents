# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Prompt composition for one satellite invocation.

The system prompt is the body of the agent file that flavor 01 generates
(shared protocol + role body), built here from ``runtime/prompts`` with the
same rules as ``flavors/01-claude-code/tools/generate_agents.py``.
"""
from __future__ import annotations

from pathlib import Path

from vegapunk_langgraph.models import SATELLITES

# Flavor 01 SKILL.md, subagent prompt, with its first sentence ("Read the file <context_file> ...")
# replaced: this flavor puts the context in the message itself.
USER_INSTRUCTION = (
    "The mission context (JSON) follows. It holds your context: goal, records, runtime limits "
    "and rules. Then do your task, using your tools whenever it needs them. Finish with only the "
    "JSON array of record drafts, as your role prompt specifies: that array is the whole content "
    "of the result you return."
)

# Flavor 01 SKILL.md, retry instruction (appended after the script's errors).
RETRY_INSTRUCTION = (
    "Your previous reply was rejected only for the errors below. "
    "Only fix these errors; no new searches."
)


def _read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def _body_after_front_matter(text: str, label: str) -> str:
    lines = text.split("\n")
    if not lines or lines[0] != "---":
        raise ValueError(f"{label}: must start with '---' on line 1")
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise ValueError(f"{label}: front matter is not closed") from None
    return "\n".join(lines[end + 1:])


def _shared_body(prompts_dir: Path) -> str:
    lines = _read_text(prompts_dir / "_shared-protocol.md").split("\n")
    i = 0
    while i < len(lines) and (lines[i].startswith("<!--") or lines[i].strip() == ""):
        i += 1
    return "\n".join(lines[i:]).rstrip("\n")


def compose_system_prompt(runtime_dir: Path, actor: str) -> str:
    """Shared protocol + role body, exactly the body of flavor 01's ``.claude/agents/<actor>.md``."""
    if actor not in SATELLITES:
        raise ValueError(f"not a satellite: {actor!r}")
    prompts_dir = Path(runtime_dir) / "prompts"
    body = _body_after_front_matter(_read_text(prompts_dir / f"{actor}.md"), f"{actor}.md")
    return _shared_body(prompts_dir) + "\n\n" + body.strip("\n") + "\n"


def build_user_message(context_text: str) -> str:
    return USER_INSTRUCTION + "\n\n" + context_text


def build_retry_message(errors: list[str]) -> str:
    return "\n".join(f"- {e}" for e in errors) + "\n\n" + RETRY_INSTRUCTION
