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

from punk_core.citations import locator_url
from punk_core.protocol import EngineError
from punk_core.storage import dump_json
from punk_core.drafts import flag_resolvers

if TYPE_CHECKING:
    from punk_core.mission import Mission


ATLAS = "punk-05-atlas"
EDISON = "punk-03-edison"


def readable_types(m: Mission, satellite: str) -> set[str]:
    """The record types a satellite may read (the single source for context selection and checks)."""
    return set(m.roles[satellite]["reads"])


def select_context(m: Mission, satellite: str, full: bool, include: list[str]) -> tuple[list[dict], int]:
    """Pick the records to pass to the active satellite (read-only).

    Returns (records in original order, number of readable records).
    """
    records = m.doc["records"]
    by_id = {r["id"]: r for r in records}
    reads = readable_types(m, satellite)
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
    if final_correction_active(m, satellite):
        # Final correction: always the APPROVED verdict and the plan it evaluated (its refs, else the latest plan).
        verdict = m.last_record("verdict")
        if verdict is not None and verdict["id"] in readable:
            chosen.add(verdict["id"])
            plans = [ref for ref in verdict["refs"] if ref in readable and by_id[ref]["type"] in ("proposal", "revision")]
            if not plans:
                before = [r for r in records if r["type"] in ("proposal", "revision") and r["id"] in readable
                          and records.index(r) < records.index(verdict)]
                plans = [before[-1]["id"]] if before else []
            chosen.update(plans)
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

PYTHAGORAS = "punk-04-pythagoras"


def search_rule(limit: int) -> str:
    return (
        f"Web searches: at most {limit} per research round, counted across all your invocations in the round. "
        "If a search is refused because the budget is used, do not look for another way around it: "
        "structure what you have and declare what is still open in `gaps`."
    )


SOURCES_RULE = (
    "`sources` lists the external sources behind the findings you were given, each with an id (S1…), "
    "its URL and how it was read (opened or snippet). When the mission's constraints require citing sources, "
    "cite them in the deliverables with their URL; a record id is not a source a reader can open."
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


_TITLE = re.compile(
    r"^ {0,3}(?:#{1,6}\s+)?(?:(\*{1,3}|_{1,3})\s*)?apply at execution\s*:?\s*(?(1)\1\s*:?\s*)(?:#+\s*)?$",
    re.IGNORECASE,
)
# A line that says ONLY that there are no points (optional list mark, emphasis, final stop, parenthetical note).
_SAYS_NONE = re.compile(
    r"^(?:(?:\d+[.)]|[-*])\s+)?[*_]*(?:none|n/a|not applicable|no points?|nothing(?: to apply)?)"
    r"[*_]*\s*[.!]?\s*[*_]*(?:\([^()]*\))?\s*[.!]?\s*[*_]*$",
    re.IGNORECASE,
)


def lost_points(content: str) -> bool:
    """True if the verdict has a line that holds only the title "Apply at execution" (any heading level, emphasis
    or none, with or without a colon; never inside a sentence) and the lines after it do not say there are no
    points. The caller decides whether the extractor found none. Deliberately independent of verdict_points."""
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start = next((i for i, line in enumerate(lines) if _TITLE.match(line)), None)
    if start is None:
        return False
    for line in lines[start + 1:]:
        if _ANY_HEADING.match(line):
            break
        if _SAYS_NONE.match(line.strip()):
            return False
    return True


def not_passed_index(m: Mission, satellite: str, passed: list[dict]) -> list[dict]:
    """Metadata (never content) of the records the satellite may read that are not in `passed`."""
    reads = readable_types(m, satellite)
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


def sources_index(passed: list[dict]) -> list[dict]:
    """The external sources (URLs only) behind the findings in `passed`, deduplicated, numbered S1.. by first appearance."""
    found: dict[str, dict] = {}
    for r in passed:
        if r["type"] != "finding":
            continue
        for source in r.get("sources") or []:
            norm = locator_url(source.get("locator"))
            if norm is None:
                continue
            entry = found.get(norm)
            if entry is None:
                found[norm] = {
                    "id": f"S{len(found) + 1}", "url": source["locator"], "access": source.get("access"),
                    "records": [r["id"]],
                }
                continue
            if source.get("access") == "opened":
                entry["access"] = "opened"
            if r["id"] not in entry["records"]:
                entry["records"].append(r["id"])
    return list(found.values())


FINAL_CORRECTION_LENGTH_RULE = (
    "The length limit stated in the goal or the constraints applies to the content of your revision; "
    "there is no other word limit for this delivery."
)


def final_correction_active(m: Mission, satellite: str | None) -> bool:
    return satellite == EDISON and m.phase == "EXECUTION" and m.actor_for("EXECUTION") == EDISON


def runtime_rules(m: Mission, satellite: str | None = None) -> list[str]:
    """The Runtime limits lines a satellite receives inside its context (the same for all but one rule)."""
    return [
        FINAL_CORRECTION_LENGTH_RULE if final_correction_active(m, satellite)
        else f"Keep the content of each draft under about {m.draft_words} words.",
        f"punk-04-pythagoras only: use at most {m.search_limit} web searches.",
        "Your final response is only the JSON array of record drafts; before it, use your tools whenever your task needs them.",
        "Output must be valid JSON: escape backslashes and double quotes inside strings.",
        NOT_PASSED_RULE,
        *([SOURCES_RULE] if satellite == ATLAS else []),
        *([search_rule(m.search_limit)] if satellite == PYTHAGORAS else []),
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
            "rules": runtime_rules(m, satellite),
        },
        "records": passed,
        "records_not_passed": not_passed_index(m, satellite, passed),
    }
    if satellite == ATLAS:
        context["sources"] = sources_index(passed)
    if final_correction_active(m, satellite):
        del context["runtime_limits"]["draft_words"]  # the goal's own limit rules here, not the draft limit
    if satellite == "punk-06-york" or final_correction_active(m, satellite):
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
