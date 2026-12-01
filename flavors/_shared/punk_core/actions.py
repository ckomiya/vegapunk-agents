# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
#
# SOURCE: this package lives in flavors/_shared/punk_core/. The copies under
# flavors/*/... are generated with generate_agents.py: do not edit them by hand.
from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from punk_core.protocol import EngineError
from punk_core.mission import load_mission, commit

# A text, or a callable returning it. A callable runs only once the mission can take the record.
TextSource = str | Callable[[], str]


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
    commit(m, records_schema, event_schema)
    return {"ok": True, "next": m.next_info(with_context=True)}


def fail_mission(directory: Path, *, runtime_dir: Path, reason: str) -> dict:
    m, records_schema, event_schema = load_mission(directory, runtime_dir)
    if m.doc["state"]["status"] != "active":
        raise EngineError(f"mission is already {m.doc['state']['status']}")
    m.require_no_pause()  # a pause is closed only by stella's recorded decision
    m.terminate("FAILED", "mission_failed", reason)
    commit(m, records_schema, event_schema)
    return {"ok": True, "next": m.next_info()}


def abort_mission(directory: Path, *, runtime_dir: Path, reason: TextSource, reject_blank: bool = False) -> dict:
    m, records_schema, event_schema = load_mission(directory, runtime_dir)
    if m.doc["state"]["status"] != "active":
        raise EngineError(f"mission is already {m.doc['state']['status']}")
    reason = reason() if callable(reason) else reason
    if reject_blank and not reason.strip():
        raise EngineError("abort requires a non-empty --reason-file")
    if m.pending_pause():
        m.add_event("hitl_resolved", "stella", {"decision": "aborted"})
    m.terminate("ABORTED", "mission_aborted", reason)
    commit(m, records_schema, event_schema)
    return {"ok": True, "next": m.next_info()}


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
    ids = {r["id"] for r in m.doc["records"]}
    missing = [rid for rid in refs if rid not in ids]
    if missing:
        raise EngineError([f"ref {rid!r} does not exist" for rid in missing])
    m.add_record("stella", rtype, text, refs, {})
    commit(m, records_schema, event_schema)
    return {"ok": True, "record_id": m.doc["records"][-1]["id"], "next": m.next_info(with_context=True)}


def record_note(
    directory: Path, *, runtime_dir: Path, text: TextSource, refs: Sequence[str] | None = None
) -> dict:
    return _write_stella_record(directory, runtime_dir=runtime_dir, rtype="note", text=text, refs=refs)


def record_flag(directory: Path, *, runtime_dir: Path, text: TextSource, refs: Sequence[str]) -> dict:
    return _write_stella_record(directory, runtime_dir=runtime_dir, rtype="flag", text=text, refs=refs)
