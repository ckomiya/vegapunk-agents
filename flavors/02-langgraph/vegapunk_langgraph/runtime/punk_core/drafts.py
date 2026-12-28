# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
#
# SOURCE: this package lives in flavors/_shared/punk_core/. The copies under
# flavors/*/... are generated with generate_agents.py: do not edit them by hand.
from __future__ import annotations

import json
import math
import re
from typing import TYPE_CHECKING

from punk_core.protocol import (
    produced_type,
    DRAFT_FIELDS,
    DRAFT_REQUIRED,
    RUNTIME_FIELDS,
    TYPE_ONLY_FIELDS,
    PROVENANCES,
    SOURCE_ACCESS,
    FLAG_DECISIONS,
    REFUSAL_REASONS,
    EngineError,
)

if TYPE_CHECKING:
    from punk_core.mission import Mission


def _blank(value) -> bool:
    return not isinstance(value, str) or not value.strip()


def _object_list_errors(tag: str, name: str, value, keys: tuple[str, ...]) -> tuple[list[str], list]:
    """Check that value is an array of objects with no other keys than these.

    Returns (errors, [(item label, item)] for the items that are objects).
    """
    shape = "{" + ", ".join(keys) + "}"
    if not isinstance(value, list):
        return [f"{tag}: '{name}' must be an array of {shape} objects"], []
    errors, items = [], []
    for j, item in enumerate(value):
        label = f"{tag}: {name}[{j}]"
        if not isinstance(item, dict):
            errors.append(f"{label} must be a {shape} object")
            continue
        for key in sorted(set(item) - set(keys)):
            errors.append(f"{label} has unknown field '{key}'")
        items.append((label, item))
    return errors, items


def finding_errors(tag: str, d: dict) -> list[str]:
    errors = []
    provenance = d.get("provenance")
    if provenance not in PROVENANCES:
        errors.append(f"{tag}: a finding requires 'provenance' external, internal or unsourced")
    if "sources" not in d:
        errors.append(f"{tag}: a finding requires 'sources' (use [] when there are none)")
    else:
        found, items = _object_list_errors(tag, "sources", d["sources"], ("locator", "access"))
        errors += found
        for label, item in items:
            if _blank(item.get("locator")):
                errors.append(f"{label} requires a non-empty 'locator'")
            if item.get("access") not in SOURCE_ACCESS:
                errors.append(f"{label} requires 'access' opened or snippet")
        if isinstance(d["sources"], list):
            if provenance == "external" and not d["sources"]:
                errors.append(f"{tag}: provenance 'external' requires at least one entry in 'sources'")
            if provenance == "unsourced" and d["sources"]:
                errors.append(f"{tag}: provenance 'unsourced' requires 'sources' to be []")
    if provenance == "internal" and d.get("refs") == []:
        errors.append(f"{tag}: provenance 'internal' requires at least one id in 'refs'")
    if "gaps" in d:
        found, items = _object_list_errors(tag, "gaps", d["gaps"], ("question", "why_needed"))
        errors += found
        if d["gaps"] == []:
            errors.append(f"{tag}: 'gaps' must not be empty; omit it when there are none")
        for label, item in items:
            for key in ("question", "why_needed"):
                if _blank(item.get(key)):
                    errors.append(f"{label} requires a non-empty '{key}'")
    return errors


def flag_resolvers(records: list[dict]) -> dict[str, str]:
    """{flag id: id of the verdict that resolved it}."""
    return {
        item["flag"]: r["id"]
        for r in records
        if r["type"] == "verdict"
        for item in r.get("flag_resolutions", [])
    }


def flag_resolution_errors(tag: str, value, flag_ids: set[str], resolvers: dict[str, str]) -> list[str]:
    errors, items = _object_list_errors(tag, "flag_resolutions", value, ("flag", "decision"))
    if value == []:
        errors.append(f"{tag}: 'flag_resolutions' must not be empty; omit it when there is nothing to resolve")
    listed = set()
    for label, item in items:
        flag = item.get("flag")
        if not isinstance(flag, str) or flag not in flag_ids:
            errors.append(f"{label}: 'flag' {flag!r} is not the id of an existing flag record")
        elif flag in listed:
            errors.append(f"{label}: flag {flag!r} is listed more than once")
        elif flag in resolvers:
            errors.append(f"{label}: flag {flag!r} was already resolved by verdict {resolvers[flag]!r}")
        else:
            listed.add(flag)
        if item.get("decision") not in FLAG_DECISIONS:
            errors.append(f"{label} requires 'decision' upheld or dismissed")
    return errors


def unresolved_flag_errors(tag: str, value, pending: list[str]) -> list[str]:
    """The verdict gate: every pending flag must be named in flag_resolutions."""
    items = value if isinstance(value, list) else []
    named = [item.get("flag") for item in items if isinstance(item, dict)]
    missing = [rid for rid in pending if rid not in named]
    if not missing:
        return []
    return [f"{tag}: a verdict must resolve every earlier flag in 'flag_resolutions'; missing: {', '.join(missing)}"]


# The only characters JSON allows around a value. str.strip and str.isspace also take
# \xa0, \x1c-\x1f and more, which JSON does not, so neither is used to read a delivery.
_JSON_BLANK = " \t\n\r"


def _is_object_list(value) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(item, dict) for item in value)


class _NotFinite(ValueError):
    """A NaN, an Infinity or a number too large for a float: JSON has no such value."""


def _reject_constant(name: str):
    raise _NotFinite(f"invalid JSON constant {name}")


def _reject_overflow(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise _NotFinite(f"invalid JSON number {text}: it does not fit a float")
    return value


# The one place that decodes a delivery: no value that is not finite gets into a record.
_STRICT = {"parse_constant": _reject_constant, "parse_float": _reject_overflow}


def parse_drafts(text: str) -> tuple[list, dict | None]:
    """Read the drafts out of the text a satellite returned.

    Returns (drafts, delivery). A text that is a JSON array on its own is taken as it is (delivery None).
    Otherwise the one JSON array of objects inside the text is extracted and delivery says how many
    characters came before and after it; zero or several such arrays are errors, none is ever picked.
    NaN, Infinity and numbers that overflow a float are refused wherever they stand.
    """
    not_finite = None
    try:
        whole = json.loads(text, **_STRICT)
    except _NotFinite as exc:
        not_finite = exc
    except ValueError:
        pass
    else:
        if not isinstance(whole, list) or not whole:
            raise EngineError("drafts must be a non-empty JSON array")
        return whole, None
    decoder = json.JSONDecoder(**_STRICT)
    found: list[tuple[int, int, list]] = []
    pos = text.find("[")
    while pos >= 0:
        try:
            value, end = decoder.raw_decode(text, pos)
        except ValueError as exc:
            after = pos + 1
            while after < len(text) and text[after] in _JSON_BLANK:
                after += 1
            if text[after:after + 1] == "{":
                raise EngineError(
                    f"unparseable JSON array of drafts at character {pos}: {getattr(exc, 'msg', exc)}"
                ) from None
            pos = text.find("[", pos + 1)
            continue
        if _is_object_list(value):
            found.append((pos, end, value))
            pos = text.find("[", end)
        else:
            pos = text.find("[", pos + 1)
    if not_finite is not None:  # no candidate to blame: the text as a whole is what holds the value
        raise EngineError(f"drafts are not valid JSON: {not_finite}")
    if not found:
        raise EngineError("no JSON array of drafts found")
    if len(found) > 1:
        raise EngineError(f"ambiguous delivery: found {len(found)} JSON arrays of drafts, expected exactly one")
    start, end, drafts = found[0]
    return drafts, {"extracted": True, "leading_chars": start, "trailing_chars": len(text) - end}


_RECORD_ID = re.compile(r"(?<![\w-])r-\d+(?![\w-])", re.IGNORECASE)
_ID_FORM = re.compile(r"r-\d{3,}")  # lower case on purpose: "R-410" in a text is not a record id


def final_correction_errors(m: Mission, drafts: list) -> list[str]:
    """The checks on the delivery of a final correction (EXECUTION by punk-03-edison, no refusal).

    The word limit of the goal is free text and is not checked here."""
    revisions = [(i, d) for i, d in enumerate(drafts) if isinstance(d, dict) and d.get("type") == "revision"]
    if len(revisions) != 1:
        return [f"a final correction must contain exactly one 'revision' (found {len(revisions)})"]
    i, rev = revisions[0]
    tag = f"draft[{i}]"
    errors = []
    verdict = m.last_record("verdict")
    refs = rev.get("refs")
    if verdict is not None and (not isinstance(refs, list) or verdict["id"] not in refs):
        errors.append(f"{tag}: the refs of a final correction must include the APPROVED verdict {verdict['id']}")
    content = rev.get("content")
    if isinstance(content, str):
        existing = {r["id"].lower() for r in m.doc["records"]}
        found = sorted({x.lower() for x in _RECORD_ID.findall(content)
                        if x.lower() in existing or _ID_FORM.fullmatch(x)})
        if found:
            errors.append(
                f"{tag}: the content of a final correction must not contain record ids (found {', '.join(found)})"
            )
    return errors


def validate_drafts(m: Mission, text: str) -> tuple[list[dict], dict | None]:
    """Check the drafts of the active phase; returns (drafts, delivery) as parse_drafts does."""
    if m.doc["state"]["status"] != "active":
        raise EngineError(f"mission is {m.doc['state']['status']}; nothing can be appended")
    m.require_no_pause()
    phase = m.phase
    actor = m.actor_for(phase)
    if actor is None:
        raise EngineError(f"phase {phase} takes no satellite drafts")
    drafts, delivery = parse_drafts(text)

    errors = []
    produced = produced_type(phase, actor)
    ids = {r["id"] for r in m.doc["records"]}
    flags = [r["id"] for r in m.doc["records"] if r["type"] == "flag"]
    flag_ids = set(flags)
    resolvers = flag_resolvers(m.doc["records"])
    pending_flags = [rid for rid in flags if rid not in resolvers]
    counts: dict[str, int] = {}
    for i, d in enumerate(drafts):
        tag = f"draft[{i}]"
        if not isinstance(d, dict):
            errors.append(f"{tag}: must be an object")
            continue
        for key in sorted(RUNTIME_FIELDS & set(d)):
            errors.append(f"{tag}: '{key}' is assigned by the runtime and must not be present")
        for key in sorted(set(d) - DRAFT_FIELDS - RUNTIME_FIELDS):
            errors.append(f"{tag}: unknown field '{key}'")
        for key in sorted(DRAFT_REQUIRED - set(d)):
            errors.append(f"{tag}: missing required field '{key}'")
        author, rtype = d.get("author"), d.get("type")
        if "author" in d:
            if not isinstance(author, str):
                errors.append(f"{tag}: 'author' must be a string")
            elif author != actor:
                errors.append(f"{tag}: author {author!r} is not the active satellite {actor!r} for {phase}")
        if "type" in d and not isinstance(rtype, str):
            errors.append(f"{tag}: 'type' must be a string")
            rtype = None
        elif "type" in d:
            if rtype not in (produced, "note", "flag", "refusal"):
                errors.append(
                    f"{tag}: type {rtype!r} is not allowed in {phase} "
                    f"(expected {produced!r}, 'refusal', 'note' or 'flag')"
                )
            elif rtype not in m.roles[actor]["writes"]:
                errors.append(f"{tag}: {actor} may not write {rtype!r}")
            counts[rtype] = counts.get(rtype, 0) + 1
        if rtype == "refusal":
            if d.get("reason") not in REFUSAL_REASONS:
                errors.append(
                    f"{tag}: a refusal requires 'reason' capability_mismatch, missing_input or constraint_conflict"
                )
            if isinstance(d.get("content"), str) and not d["content"].strip():
                errors.append(f"{tag}: a refusal requires a non-empty 'content'")
        if "content" in d and not isinstance(d["content"], str):
            errors.append(f"{tag}: content must be a string")
        refs = d.get("refs")
        if "refs" in d:
            if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
                errors.append(f"{tag}: refs must be an array of record ids")
            else:
                for r in refs:
                    if r not in ids:
                        errors.append(f"{tag}: ref {r!r} does not exist")
        if rtype == "critique" and not isinstance(d.get("blocking"), bool):
            errors.append(f"{tag}: a critique requires boolean 'blocking'")
        if rtype != "critique" and "blocking" in d:
            errors.append(f"{tag}: 'blocking' is only allowed on a critique")
        if rtype == "verdict":
            if d.get("verdict") not in ("APPROVED", "NEEDS_REVISION", "REJECTED"):
                errors.append(f"{tag}: a verdict requires 'verdict' APPROVED, NEEDS_REVISION or REJECTED")
            if d.get("verdict") == "NEEDS_REVISION":
                if m.iteration >= m.max_iterations:
                    errors.append(
                        f"{tag}: NEEDS_REVISION is invalid at iteration {m.iteration} "
                        f"(max_iterations {m.max_iterations}); choose APPROVED or REJECTED"
                    )
                if "punk-03-edison" not in m.roster:
                    errors.append(f"{tag}: NEEDS_REVISION is invalid because punk-03-edison is not in the roster")
        elif "verdict" in d:
            errors.append(f"{tag}: 'verdict' is only allowed on a verdict record")
        for key, owner in TYPE_ONLY_FIELDS.items():
            if key in d and rtype != owner:
                article = "an" if owner == "ops_log" else "a"
                errors.append(f"{tag}: '{key}' is only allowed on {article} {owner} record")
        if rtype == "finding":
            errors += finding_errors(tag, d)
        if rtype == "flag" and refs == []:
            errors.append(f"{tag}: a flag requires at least one id in 'refs'")
        if rtype == "ops_log" and not isinstance(d.get("ready_to_close"), bool):
            errors.append(f"{tag}: an ops_log requires boolean 'ready_to_close'")
        if rtype == "verdict":
            if "flag_resolutions" in d:
                errors += flag_resolution_errors(tag, d["flag_resolutions"], flag_ids, resolvers)
            errors += unresolved_flag_errors(tag, d.get("flag_resolutions"), pending_flags)

    # A flag placed before the verdict would be an earlier flag that the verdict cannot name.
    types = [d.get("type") if isinstance(d, dict) else None for d in drafts]
    if "verdict" in types:
        for i, rtype in enumerate(types[: types.index("verdict")]):
            if rtype == "flag":
                errors.append(f"draft[{i}]: a flag written with a verdict must come after the verdict")

    refusals = counts.get("refusal", 0)
    if refusals > 1:
        errors.append("only one 'refusal' record is allowed per append")
    if refusals and counts.get(produced, 0):
        errors.append(f"write the expected {produced} or a refusal, not both")
    if not refusals and counts.get(produced, 0) == 0:
        errors.append(f"{phase} must produce at least one {produced!r} record")
    if produced in ("critique", "verdict") and counts.get(produced, 0) > 1:
        errors.append(f"{phase} must contain exactly one {produced!r} record")
    if phase == "EXECUTION" and actor == "punk-03-edison" and not refusals:
        errors += final_correction_errors(m, drafts)
    if errors:
        raise EngineError(errors)
    return drafts, delivery
