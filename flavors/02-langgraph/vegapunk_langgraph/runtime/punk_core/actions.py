# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
#
# SOURCE: this package lives in flavors/_shared/punk_core/. The copies under
# flavors/*/... are generated with generate_agents.py: do not edit them by hand.
from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from punk_core.protocol import (
    produced_type,
    RECORDS_FILE,
    ENGINE_FILE,
    SCHEMA_VERSION,
    SATELLITES,
    DEFAULT_ROSTERS,
    PAUSE_KINDS,
    DECISIONS,
    DEFAULT_SEARCH_LIMIT,
    DEFAULT_RESEARCH_ROUNDS,
    DEFAULT_MAX_REWORK_CYCLES,
    DRAFT_WORDS,
    EngineError,
)
from punk_core.storage import now, dump_json, load_runtime_files
from punk_core.drafts import validate_drafts
from punk_core.mission import Mission, load_mission, commit
from punk_core.context import build_context, write_context_file
from punk_core.budget import ledger_round_dir, read_slots, usage

# A text, or a callable returning it: reading is lazy, so the error precedence is kept.
# - abort, note, flag, decide: a callable runs only once the mission can take the record.
# - append_drafts reads the drafts right after loading the mission, BEFORE checking status, pause and
#   actor: an unreadable file beats "mission finished" and "pause".
# - init_mission: a broken runtime beats an unreadable goal, and an unreadable goal beats option errors.
# - decide never reads two files in one call.
TextSource = str | Callable[[], str]


# The commit is the last operation of a command that can fail and does not write. What the answer needs is
# computed BEFORE it, from the in-memory state the commit saves (the next step and, for a satellite, its
# context); after it, only the context file is written. A failure while computing leaves every file as it was.
# Left out of this order: the context file itself is a write, so if it fails after the commit the state has
# changed (`context --write` makes the file again); and the commit writes several files, see `atomic_write_all`.
def _prepare_next(m: Mission, with_context: bool = False) -> tuple[dict, dict | None]:
    info = m.next_info()
    context = build_context(m, info["actor"], False, []) if with_context and info["action"] == "invoke_satellite" else None
    return info, context


def _finish_next(m: Mission, prepared: tuple[dict, dict | None]) -> dict:
    info, context = prepared
    if context is not None:
        path, digest = write_context_file(m, info["actor"], context)
        info["context_file"] = str(path)
        info["context_sha256"] = digest
    return info


def approve(directory: Path, *, runtime_dir: Path, note: str | None = None) -> dict:
    m, records_schema, event_schema = load_mission(directory, runtime_dir)
    pause = m.pending_pause() if m.doc["state"]["status"] == "active" else None
    if pause and pause["kind"] != "approval":
        m.require_no_pause()
    if not pause:
        raise EngineError(f"approve is only valid in HITL_APPROVAL (current phase: {m.phase})")
    m.add_event("hitl_resolved", "stella", {"decision": "approved"})
    verdict = m.last_record("verdict")
    content = "Approved." + (f"\n\n{note}" if note else "")
    m.add_record("stella", "approval", content, [verdict["id"]] if verdict else [], {})
    m.go(m.next_linear("HITL_APPROVAL"))
    prepared = _prepare_next(m, with_context=True)
    commit(m, records_schema, event_schema)
    return {"ok": True, "next": _finish_next(m, prepared)}


def fail_mission(directory: Path, *, runtime_dir: Path, reason: str) -> dict:
    m, records_schema, event_schema = load_mission(directory, runtime_dir)
    if m.doc["state"]["status"] != "active":
        raise EngineError(f"mission is already {m.doc['state']['status']}")
    m.require_no_pause()  # a pause is closed only by stella's recorded decision
    m.terminate("FAILED", "mission_failed", reason)
    prepared = _prepare_next(m)
    commit(m, records_schema, event_schema)
    return {"ok": True, "next": _finish_next(m, prepared)}


def abort_mission(directory: Path, *, runtime_dir: Path, reason: TextSource, reject_blank: bool = False) -> dict:
    m, records_schema, event_schema = load_mission(directory, runtime_dir)
    if m.doc["state"]["status"] != "active":
        raise EngineError(f"mission is already {m.doc['state']['status']}")
    reason = reason() if callable(reason) else reason
    if reject_blank and not reason.strip():
        raise EngineError("abort requires a non-empty reason read from file")
    if m.pending_pause():
        m.add_event("hitl_resolved", "stella", {"decision": "aborted"})
    m.terminate("ABORTED", "mission_aborted", reason)
    prepared = _prepare_next(m)
    commit(m, records_schema, event_schema)
    return {"ok": True, "next": _finish_next(m, prepared)}


def _write_stella_record(
    directory: Path, *, runtime_dir: Path, rtype: str, text: TextSource, refs: Sequence[str] | None
) -> dict:
    """Record a standalone note or flag of stella (no phase change)."""
    m, records_schema, event_schema = load_mission(directory, runtime_dir)
    status = m.doc["state"]["status"]
    if status != "active":
        raise EngineError(f"mission is {status}; {rtype}s can no longer be recorded")
    pause = m.pending_pause()
    # A flag decides and advances nothing, so it is valid at any pause. At a refusal or
    # ops_not_ready pause a standalone note is not: there stella's note travels with the decision.
    if rtype == "note" and pause and pause["kind"] != "approval":
        m.require_no_pause()
    text = text() if callable(text) else text
    if not text.strip():
        raise EngineError(f"{rtype} text must not be empty")
    refs = list(refs or [])
    if rtype == "flag" and not refs:  # a note may have no refs; a flag points at the suspect records
        raise EngineError("flag refs must not be empty")
    ids = {r["id"] for r in m.doc["records"]}
    missing = [rid for rid in refs if rid not in ids]
    if missing:
        raise EngineError([f"ref {rid!r} does not exist" for rid in missing])
    m.add_record("stella", rtype, text, refs, {})
    record_id = m.doc["records"][-1]["id"]
    prepared = _prepare_next(m, with_context=True)
    commit(m, records_schema, event_schema)
    return {"ok": True, "record_id": record_id, "next": _finish_next(m, prepared)}


def record_note(
    directory: Path, *, runtime_dir: Path, text: TextSource, refs: Sequence[str] | None = None
) -> dict:
    return _write_stella_record(directory, runtime_dir=runtime_dir, rtype="note", text=text, refs=refs)


def record_flag(directory: Path, *, runtime_dir: Path, text: TextSource, refs: Sequence[str]) -> dict:
    return _write_stella_record(directory, runtime_dir=runtime_dir, rtype="flag", text=text, refs=refs)


def decide(
    directory: Path, *, runtime_dir: Path, decision: str, note: TextSource | None = None,
    reason: TextSource | None = None, reason_from_file: bool = False,
) -> dict:
    m, records_schema, event_schema = load_mission(directory, runtime_dir)
    status = m.doc["state"]["status"]
    if status != "active":
        raise EngineError(f"mission is already {status}")
    pause = m.pending_pause()
    if not pause or pause["kind"] == "approval":
        raise EngineError("decide is only valid while a refusal or ops_not_ready pause is pending")
    kind = pause["kind"]
    if decision not in DECISIONS:
        raise EngineError(f"unknown decision {decision!r}; valid: {', '.join(DECISIONS)}")
    if (kind, decision) in (
        ("refusal", "close"), ("refusal", "rework"), ("ops_not_ready", "reactivate"),
    ) or (decision == "rework" and not m.rework_available()):
        raise EngineError(
            f"{decision} is not valid at this pause (kind: {kind}); "
            f"valid: {', '.join(m.pause_decisions(kind))}"
        )
    if decision not in ("reactivate", "rework") and note is not None:
        raise EngineError("note is only valid with decision reactivate or rework")
    for option, value in (
        ("reason", None if reason_from_file else reason),
        ("reason read from file", reason if reason_from_file else None),
    ):
        if decision != "incomplete" and value is not None:
            raise EngineError(f"{option} is only valid with decision incomplete")

    if decision == "reactivate":
        satellite = m.actor_for(m.phase)
        if m.reactivation_used():
            raise EngineError(
                f"{satellite} was already reactivated in this entry into {m.phase}; "
                "only incomplete or abort are valid"
            )
        note = note() if callable(note) else note
        if note is None or not note.strip():
            raise EngineError("reactivate requires a non-empty note")
        if kind not in PAUSE_KINDS:  # approval and ops_not_ready are refused above
            raise EngineError(f"unknown pause kind {kind!r}; valid: {', '.join(PAUSE_KINDS)}")
        m.add_event("hitl_resolved", "stella", {"decision": "reactivate"})
        m.add_record("stella", "note", note, [pause["record_id"]], {})
        m.add_event("satellite_activated", satellite, {"phase": m.phase})
    elif decision == "rework":
        note = note() if callable(note) else note
        if note is not None and not note.strip():
            note = None  # an empty note is the same as none
        m.add_event("hitl_resolved", "stella", {"decision": "rework"})
        if note is not None:
            m.add_record("stella", "note", note, [pause["record_id"]], {})
        m.go("EXECUTION")  # the edge OPERATIONS -> EXECUTION; iteration and research_round stay as they are
    elif decision == "close":
        m.add_event("hitl_resolved", "stella", {"decision": "close"})
        m.go("COMPLETED")
    else:
        reason = reason() if callable(reason) else reason
        if reason is None or not reason.strip():
            option = "reason" if not reason_from_file else "reason read from file"
            raise EngineError(f"incomplete requires a non-empty {option}")
        m.add_event("hitl_resolved", "stella", {"decision": "incomplete"})
        m.terminate("INCOMPLETE", "mission_incomplete", reason)

    prepared = _prepare_next(m, with_context=True)
    commit(m, records_schema, event_schema)
    return {"ok": True, "next": _finish_next(m, prepared)}


PYTHAGORAS = "punk-04-pythagoras"


def _searches(m: Mission) -> dict | None:
    """Search budget usage of the current research round, or None if the ledger cannot be read."""
    try:
        slots = read_slots(ledger_round_dir(m.dir, m.doc["state"]["research_round"]))
        return usage(slots, m.search_limit)
    except Exception:
        return None


# Unlike the others, the drafts callable runs as soon as the mission loads, before its state is checked.
def append_drafts(directory: Path, *, runtime_dir: Path, drafts: TextSource) -> dict:
    m, records_schema, event_schema = load_mission(directory, runtime_dir)
    drafts, delivery = validate_drafts(m, drafts() if callable(drafts) else drafts)

    phase, actor = m.phase, m.actor_for(m.phase)
    written = []
    for d in drafts:
        written.append(m.add_record(d["author"], d["type"], d["content"], d["refs"], d))
    searches = _searches(m) if actor == PYTHAGORAS else None  # read before the commit; no data means no key
    idle = {"phase": phase, **({"delivery": delivery} if delivery else {}), **({"searches": searches} if searches else {})}
    m.add_event("satellite_idle", actor, idle)

    refusal = next((r for r in written if r["type"] == "refusal"), None)
    # Any ops_log that says "not ready" holds the mission, whatever the others say.
    not_ready = next((r for r in reversed(written) if r["type"] == "ops_log" and not r["ready_to_close"]), None)
    main_rec = next((r for r in written if r["type"] == produced_type(phase, actor)), None)
    if refusal:  # the phase is not completed: stop and wait for stella
        m.add_event(
            "hitl_requested",
            "system",
            {"kind": "refusal", "reason": refusal["reason"], "record_id": refusal["id"]},
        )
    elif not_ready:  # only stella may close a mission that is not ready
        m.add_event(
            "hitl_requested",
            "system",
            {
                "kind": "ops_not_ready",
                "reason": "punk-06-york reports that the mission is not ready to close.",
                "record_id": not_ready["id"],
            },
        )
    elif (
        phase == "RESEARCH"
        and m.doc["state"]["research_round"] < m.doc["mission"]["research_rounds"]
        and any(r.get("gaps") for r in written)  # only the findings of this append
    ):
        m.go("RESEARCH")  # a new entry; state.iteration is not touched
    elif phase == "CRITIQUE":
        revise = (
            main_rec["blocking"]
            and m.iteration < m.max_iterations
            and "punk-03-edison" in m.roster  # REVISION is skipped without its satellite
        )
        m.go("REVISION" if revise else "VERDICT")
    elif phase == "REVISION":
        m.go("CRITIQUE" if "punk-02-lilith" in m.roster else "VERDICT")
    elif phase == "VERDICT":
        value = main_rec["verdict"]
        if value == "REJECTED":
            m.terminate("FAILED", "mission_failed", f"Verdict REJECTED ({main_rec['id']})",
                        {"record_id": main_rec["id"]})
        elif value == "NEEDS_REVISION":
            m.go("REVISION")
        else:
            m.go(m.next_linear("VERDICT"))
    else:
        m.go(m.next_linear(phase))

    result = {"ok": True, "records": [r["id"] for r in written]}
    if delivery:
        result["delivery"] = delivery
    if searches:
        result["searches"] = searches
    prepared = _prepare_next(m, with_context=True)
    commit(m, records_schema, event_schema)
    result["next"] = _finish_next(m, prepared)
    return result


# The goal callable runs once, after the runtime files load and before any option is checked.
def init_mission(
    directory: Path,
    *,
    runtime_dir: Path,
    mission_id: str,
    goal: TextSource,
    mode: str,
    roster: Sequence[str] | None = None,
    constraints: Sequence[str] | None = (),
    done_criteria: Sequence[str] | None = (),
    max_iterations: int = 2,
    research_rounds: int = DEFAULT_RESEARCH_ROUNDS,
    hitl_after_verdict: bool = False,
    search_limit: int = DEFAULT_SEARCH_LIMIT,
    draft_words: int = DRAFT_WORDS,
    max_rework_cycles: int = DEFAULT_MAX_REWORK_CYCLES,
    final_correction: bool = True,
) -> dict:
    records_schema, event_schema, roles = load_runtime_files(runtime_dir)
    errors = []
    goal = goal() if callable(goal) else goal
    if not goal.strip():
        errors.append("the goal must not be empty")
    if draft_words <= 0:
        errors.append("draft_words must be > 0")
    if max_iterations < 0:
        errors.append("max_iterations must be >= 0")
    if search_limit < 0:
        errors.append("search_limit must be >= 0")
    if research_rounds < 1:
        errors.append("research_rounds must be >= 1")
    if isinstance(max_rework_cycles, bool) or not isinstance(max_rework_cycles, int) or max_rework_cycles < 0:
        errors.append("max_rework_cycles must be an integer >= 0")
    if not isinstance(final_correction, bool):
        errors.append("final_correction must be a boolean")
    if mode not in DEFAULT_ROSTERS:
        errors.append(f"unknown mode {mode!r}; valid: {', '.join(DEFAULT_ROSTERS)}")
    roster = list(roster) if roster else list(DEFAULT_ROSTERS.get(mode, ()))
    if roster:  # empty only for an unknown mode without a roster: that error is already listed
        bad = [r for r in roster if r not in SATELLITES]
        if bad:
            errors.append(f"roster has non-canonical ids: {bad}")
        if len(set(roster)) != len(roster):
            errors.append("roster has duplicate ids")
        if "punk-01-shaka" not in roster:
            errors.append("roster must include punk-01-shaka (only Shaka issues verdicts)")
    if (directory / RECORDS_FILE).exists():
        errors.append(f"a mission already exists in {directory}")
    if errors:
        raise EngineError(errors)

    ts = now()
    doc = {
        "schema_version": SCHEMA_VERSION,
        "mission": {
            "id": mission_id,
            "goal": goal,
            "mode": mode,
            "roster": roster,
            "constraints": list(constraints or []),
            "max_iterations": max_iterations,
            "research_rounds": research_rounds,
            "max_rework_cycles": max_rework_cycles,
            "final_correction": final_correction,
            "created_at": ts,
        },
        "state": {"phase": "DEFINED", "iteration": 0, "research_round": 0, "status": "active", "updated_at": ts},
        "records": [],
    }
    engine = {
        "$comment": "Flavor-only settings, not part of the core specification.",
        "hitl_after_verdict": bool(hitl_after_verdict),
        "search_limit": search_limit,
        "draft_words": draft_words,
    }
    m = Mission(directory, doc, [], engine, roles)
    m.ts = ts
    m.add_event("mission_started", "stella", {"mode": mode, "roster": roster})
    constraints = "\n".join(f"- {c}" for c in doc["mission"]["constraints"]) or "None."
    criteria = "\n".join(f"- {c}" for c in (done_criteria or [])) or "None."
    m.add_record(
        "stella",
        "goal",
        f"## Outcome\n{goal}\n\n## Constraints\n{constraints}\n\n## Done-criteria\n{criteria}",
        [],
        {},
    )
    m.go(m.next_linear("DEFINED"))
    prepared = _prepare_next(m, with_context=True)
    commit(m, records_schema, event_schema, {directory / ENGINE_FILE: dump_json(engine)})
    return {
        "ok": True,
        "mission_id": mission_id,
        "mission_dir": str(directory),
        "next": _finish_next(m, prepared),
    }
