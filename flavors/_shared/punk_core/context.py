# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
#
# SOURCE: this package lives in flavors/_shared/punk_core/. The copies under
# flavors/*/... are generated with generate_agents.py: do not edit them by hand.
# Mission is used only in annotations; it will be imported under TYPE_CHECKING once its module exists.
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from punk_core.protocol import EngineError
from punk_core.storage import dump_json
from punk_core.drafts import flag_resolvers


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
            errors.append(f"--include {rid!r} does not exist")
        elif rid not in readable:
            errors.append(f"--include {rid!r} has type {by_id[rid]['type']!r}, which {satellite} may not read")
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


def runtime_rules(m: Mission) -> list[str]:
    """The Runtime limits lines every satellite receives inside its context."""
    return [
        f"Keep the content of each draft under about {m.draft_words} words.",
        f"punk-04-pythagoras only: use at most {m.search_limit} web searches.",
        "Your final response is only the JSON array of record drafts; before it, use your tools whenever your task needs them.",
        "Output must be valid JSON: escape backslashes and double quotes inside strings.",
    ]


def build_context(m: Mission, satellite: str, full: bool, include: list[str]) -> dict:
    """The exact output of the `context` command for the given satellite."""
    passed, readable = select_context(m, satellite, full, include)
    mission = m.doc["mission"]
    return {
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
        "selection": {
            "mode": "full" if full else "selective",
            "records_passed": len(passed),
            "records_readable": readable,
            "content_chars": sum(len(r["content"]) for r in passed),
        },
    }
