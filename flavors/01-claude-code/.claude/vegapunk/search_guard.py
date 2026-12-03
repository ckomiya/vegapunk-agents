# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""PreToolUse hook that enforces the per-round web search budget of punk-04-pythagoras.

Claude Code starts it (see the `hooks:` block of .claude/agents/punk-04-pythagoras.md) with the hook JSON on stdin:
    python -I -B "$CLAUDE_PROJECT_DIR/.claude/vegapunk/search_guard.py"
Every WebSearch of Pythagoras claims one slot of the round's ledger (punk_core.budget); the search that gets a
position above the mission's `search_limit` is refused (exit code 2, the stderr text reaches the model).

Exit codes: 0 = allowed or not applicable; 2 = refused (budget used); 1 = internal failure. A failure never blocks
the search (it fails open) and is logged as one JSON line in <project>/.vegapunk/search-guard.log.
Nothing else is written: not punk-records.json, not the events. Not a security boundary: without folder trust, with
`disableAllHooks` or with `--bare` Claude Code does not run it at all.

Standard library and punk_core only.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
# `python -I` keeps the script's folder off sys.path, so punk_core is made importable explicitly.
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from punk_core.budget import allowed, claim_slot, ledger_round_dir  # noqa: E402
from punk_core.mission import Mission  # noqa: E402
from punk_core.protocol import ENGINE_FILE, RECORDS_FILE  # noqa: E402

TOOL = "WebSearch"
AGENT = "punk-04-pythagoras"
PHASE = "RESEARCH"
LOG_NAME = "search-guard.log"


class GuardError(Exception):
    """An internal failure: the search is allowed and the failure is logged."""


def _reject_constant(name: str):
    raise ValueError(f"invalid JSON constant {name}")


def _reject_non_finite(text: str) -> float:
    value = float(text)
    if value in (float("inf"), float("-inf")):
        raise ValueError(f"non-finite number {text}")
    return value


def strict_loads(text: str):
    """json.loads that rejects NaN, Infinity, -Infinity and numbers that overflow to infinity."""
    return json.loads(text, parse_constant=_reject_constant, parse_float=_reject_non_finite)


def read_json_file(path: Path):
    try:
        return strict_loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise GuardError(f"cannot read {path.parent.name}/{path.name}: {exc}") from None


def find_mission(project: Path) -> tuple[Path, dict]:
    """The single active mission in the RESEARCH phase of the project (folder, state)."""
    missions_dir = project / ".vegapunk" / "missions"
    try:
        folders = sorted(p for p in missions_dir.iterdir() if (p / RECORDS_FILE).is_file())
    except OSError:
        folders = []
    found = []
    for folder in folders:
        doc = read_json_file(folder / RECORDS_FILE)
        state = doc.get("state") if isinstance(doc, dict) else None
        if not isinstance(state, dict):
            raise GuardError(f"{folder.name}/{RECORDS_FILE} has no state")
        if state.get("status") == "active" and state.get("phase") == PHASE:
            found.append((folder, state))
    if not found:
        raise GuardError(f"no active mission in the {PHASE} phase under {missions_dir}")
    if len(found) > 1:
        raise GuardError(f"{len(found)} active missions in the {PHASE} phase: " + ", ".join(f.name for f, _ in found))
    return found[0]


def search_limit(folder: Path) -> int:
    """The mission's limit, from the same property the rest of the Punk Records package uses."""
    engine = read_json_file(folder / ENGINE_FILE)
    if not isinstance(engine, dict):
        raise GuardError(f"{folder.name}/{ENGINE_FILE} is not a JSON object")
    return Mission(folder, {}, [], engine, {}).search_limit


def log_failure(project: str | None, message: str) -> None:
    """One JSON line, one write; any problem with the log itself is ignored."""
    if not project:
        return
    try:
        base = Path(project) / ".vegapunk"
        try:
            os.mkdir(base)
        except FileExistsError:
            pass
        line = json.dumps(
            {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "error": message}, ensure_ascii=False
        )
        fd = os.open(base / LOG_NAME, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
        try:
            os.write(fd, (line + "\n").encode("utf-8"))
        finally:
            os.close(fd)
    except Exception:
        pass


def decide(stdin_text: str, env: dict) -> tuple[int, str]:
    """(exit code, stderr text) for one hook call."""
    project = env.get("CLAUDE_PROJECT_DIR") or None  # also where a failure on unreadable input is logged
    try:
        try:
            event = strict_loads(stdin_text)
        except ValueError as exc:
            raise GuardError(f"hook input is not valid JSON: {exc}") from None
        if not isinstance(event, dict):
            raise GuardError("hook input is not a JSON object")
        # CLAUDE_PROJECT_DIR is the stable project root; the hook's cwd follows the session and may be a subfolder.
        cwd = event.get("cwd")
        project = env.get("CLAUDE_PROJECT_DIR") or (cwd if isinstance(cwd, str) and cwd else None)
        if event.get("tool_name") != TOOL or event.get("agent_type") != AGENT:
            return 0, ""
        if not project:
            raise GuardError("no project folder: CLAUDE_PROJECT_DIR is not set and the hook input has no cwd")
        folder, state = find_mission(Path(project))
        round_n = state.get("research_round")
        if isinstance(round_n, bool) or not isinstance(round_n, int) or round_n < 0:
            raise GuardError(f"{folder.name}/{RECORDS_FILE}: invalid research_round {round_n!r}")
        limit = search_limit(folder)
        try:
            position = claim_slot(ledger_round_dir(folder, round_n))
        except Exception as exc:
            raise GuardError(f"cannot claim a search slot: {exc}") from None
        if allowed(position, limit):
            return 0, ""
        return 2, (
            f"search budget of this research round used: {limit} of {limit}; "
            "structure what you have and declare open questions in gaps"
        )
    except Exception as exc:
        message = str(exc) if isinstance(exc, GuardError) else f"{type(exc).__name__}: {exc}"
        log_failure(project, message)
        return 1, f"search-guard: internal failure, the search is allowed: {message}"


def main() -> int:
    try:
        text = sys.stdin.buffer.read().decode("utf-8-sig")
    except Exception:
        text = ""
    code, message = decide(text, dict(os.environ))
    if message:
        try:
            sys.stderr.buffer.write((message + "\n").encode("utf-8"))  # bytes: no CRLF translation on Windows
            sys.stderr.buffer.flush()
        except Exception:
            pass
    return code


if __name__ == "__main__":
    sys.exit(main())
