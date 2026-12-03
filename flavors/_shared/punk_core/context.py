# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
#
# SOURCE: this package lives in flavors/_shared/punk_core/. The copies under
# flavors/*/... are generated with generate_agents.py: do not edit them by hand.
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

from punk_core.protocol import EngineError
from punk_core.storage import dump_json
from punk_core.drafts import flag_resolvers

if TYPE_CHECKING:
    from punk_core.mission import Mission


def select_context(m: Mission, satellite: str, full: bool, include: list[str]) -> tuple[list[dict], int]:
    """Pick the records to pass to the active satellite (read-only).

    Returns (records in original order, number of readable records).
    """
    records = m.doc["records"]
    by_id = {r["id"]: r for r in records}
    reads = set(m.roles[satellite]["reads"])
    readable = {r["id"] for r in records if r["type"] in reads}

    errors = []
    for rid in include:
        if rid not in by_id:
            errors.append(f"include {rid!r} does not exist")
        elif rid not in readable:
            errors.append(f"include {rid!r} has type {by_id[rid]['type']!r}, which {satellite} may not read")
    if errors:
        raise EngineError(errors)

    if full:
        chosen = set(readable)
    else:
        floor = m.iteration - 1  # current and previous iteration
        chosen = set(include)
        for r in records:
            if r["id"] not in readable:
                continue
            if (
                r["type"] in ("goal", "finding", "flag")
                or r["iteration"] >= floor
                or (satellite == "punk-01-shaka" and r["type"] == "critique" and r.get("blocking") is True)
            ):
                chosen.add(r["id"])
        # The verdicts that resolved flags, for the satellites that read verdicts.
        chosen.update(vid for vid in flag_resolvers(records).values() if vid in readable)
        for rid in list(chosen):  # one level of refs, from the records chosen above
            chosen.update(ref for ref in by_id[rid]["refs"] if ref in readable)
    return [r for r in records if r["id"] in chosen], len(readable)


CONTEXTS_DIR = "contexts"


def write_context_file(m: Mission, satellite: str, context: dict, suffix: str = "") -> tuple[Path, str]:
    """Write a satellite context to <mission-dir>/contexts/<NN>-<satellite>.json, never overwriting.

    Returns (absolute path, sha256 of the bytes written). NN counts invocations.
    """
    folder = m.dir / CONTEXTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    data = dump_json(context)
    taken = [int(p.name.split("-", 1)[0]) for p in folder.glob("*.json") if p.name.split("-", 1)[0].isdigit()]
    number = max(taken, default=0) + 1
    while True:
        path = folder / f"{number:02d}-{satellite}{suffix}.json"
        try:
            with open(path, "xb") as fh:  # exclusive: an existing file is never overwritten
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            break
        except FileExistsError:
            number += 1
        except OSError as exc:
            raise EngineError(f"cannot write context file {path}: {exc}") from None
    return path.resolve(), hashlib.sha256(data).hexdigest()


NOT_PASSED_RULE = (
    "`records_not_passed` lists records you may read that were not passed to you "
    "(id, author, type, iteration, phase, number of refs). They exist, but you were not given them: "
    "do not cite them in `refs`; if you need one, ask for it in a `note`."
)

_APPLY_HEADING = re.compile(r"^ {0,3}#{1,6}\s+Apply at execution\s*:?\s*$", re.IGNORECASE)
_ANY_HEADING = re.compile(r"^ {0,3}#{1,6}\s")
_POINT = re.compile(r"^(?:\d+[.)]|[-*])\s+(\S.*)$")
_NO_POINTS = re.compile(r"^(none|n/a|not applicable)\b", re.IGNORECASE)


def verdict_points(content: str) -> list[str]:
    """The points listed under the "Apply at execution" heading of a verdict, or [] (strict, fails to empty)."""
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start = next((i for i, line in enumerate(lines) if _APPLY_HEADING.match(line)), None)
    if start is None:
        return []
    points: list[str] = []
    for line in lines[start + 1:]:
        if _ANY_HEADING.match(line):
            break
        if not line.strip():
            continue
        if line[0] in " \t":
            if points:
                points[-1] = f"{points[-1]} {line.strip()}"
            continue
        match = _POINT.match(line)
        if match:
            points.append(match.group(1).strip())
        elif points:
            break
    if len(points) == 1 and _NO_POINTS.match(points[0]):
        return []
    return points


def not_passed_index(m: Mission, satellite: str, passed: list[dict]) -> list[dict]:
    """Metadata (never content) of the records the satellite may read that are not in `passed`."""
    reads = set(m.roles[satellite]["reads"])
    given = {r["id"] for r in passed}
    return [
        {
            "id": r["id"],
            "author": r["author"],
            "type": r["type"],
            "iteration": r["iteration"],
            "phase": r["phase"],
            "refs": len(r["refs"]),
        }
        for r in m.doc["records"]
        if r["type"] in reads and r["id"] not in given
    ]


def runtime_rules(m: Mission) -> list[str]:
    """The Runtime limits lines every satellite receives inside its context."""
    return [
        f"Keep the content of each draft under about {m.draft_words} words.",
        f"punk-04-pythagoras only: use at most {m.search_limit} web searches.",
        "Your final response is only the JSON array of record drafts; before it, use your tools whenever your task needs them.",
        "Output must be valid JSON: escape backslashes and double quotes inside strings.",
        NOT_PASSED_RULE,
    ]


def build_context(m: Mission, satellite: str, full: bool, include: list[str]) -> dict:
    """The exact output of the `context` command for the given satellite."""
    passed, readable = select_context(m, satellite, full, include)
    mission = m.doc["mission"]
    context = {
        "ok": True,
        "satellite": satellite,
        "mission": {
            k: mission[k]
            for k in ("goal", "mode", "roster", "constraints", "max_iterations", "research_rounds")
        },
        "state": {"phase": m.phase, "iteration": m.iteration, "research_round": m.doc["state"]["research_round"]},
        "runtime_limits": {
            "web_searches": m.search_limit,
            "draft_words": m.draft_words,
            "rules": runtime_rules(m),
        },
        "records": passed,
        "records_not_passed": not_passed_index(m, satellite, passed),
    }
    if satellite == "punk-06-york":
        verdict = m.last_record("verdict")
        points = verdict_points(verdict["content"]) if verdict else []
        context["apply_at_execution"] = {
            "verdict": verdict["id"] if verdict else None,
            "points": [{"n": n, "text": text} for n, text in enumerate(points, 1)],
        }
    context["selection"] = {
        "mode": "full" if full else "selective",
        "records_passed": len(passed),
        "records_readable": readable,
        "content_chars": sum(len(r["content"]) for r in passed),
    }
    return context
