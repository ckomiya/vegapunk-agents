# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
#
# SOURCE: this package lives in flavors/_shared/punk_core/. The copies under
# flavors/*/... are generated with generate_agents.py: do not edit them by hand.
from __future__ import annotations

from pathlib import Path

from punk_core.protocol import EngineError
from punk_core.mission import load_mission, commit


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
