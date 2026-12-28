# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
#
# SOURCE: this package lives in flavors/_shared/punk_core/. The copies under
# flavors/*/... are generated with generate_agents.py: do not edit them by hand.
from __future__ import annotations

import json
from pathlib import Path

from punk_core.protocol import (
    RECORDS_FILE,
    EVENTS_FILE,
    ENGINE_FILE,
    SATELLITES,
    LINEAR,
    TERMINATED_STATUS,
    TERMINAL_EVENTS,
    DEFAULT_SEARCH_LIMIT,
    DRAFT_WORDS,
    RECORD_EXTRAS,
    EngineError,
)
from punk_core.storage import (
    now,
    dump_json,
    schema_errors,
    atomic_write_all,
    check_schema_version,
    load_runtime_files,
)
from punk_core.context import write_context_file, build_context, verdict_points, lost_points

ATLAS = "punk-05-atlas"
EDISON = "punk-03-edison"


class Mission:
    """In-memory mission: document + events + engine config, with a pending event list."""

    def __init__(self, directory: Path, doc: dict, events: list[dict], engine: dict, roles: dict):
        self.dir = directory
        self.doc = doc
        self.events = events
        self.engine = engine
        self.roles = roles
        self.ts = now()

    # -- accessors -------------------------------------------------------
    @property
    def draft_words(self) -> int:
        value = self.engine.get("draft_words", DRAFT_WORDS)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            return DRAFT_WORDS
        return value

    @property
    def search_limit(self) -> int:
        value = self.engine.get("search_limit", DEFAULT_SEARCH_LIMIT)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return DEFAULT_SEARCH_LIMIT
        return value

    @property
    def roster(self) -> list[str]:
        return self.doc["mission"]["roster"]

    @property
    def phase(self) -> str:
        return self.doc["state"]["phase"]

    @property
    def iteration(self) -> int:
        return self.doc["state"]["iteration"]

    @property
    def max_iterations(self) -> int:
        return self.doc["mission"]["max_iterations"]

    @property
    def max_rework_cycles(self) -> int:
        """The cap on rework cycles; a mission without the field (written before 0.5.0) has none."""
        value = self.doc["mission"].get("max_rework_cycles", 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return 0
        return value

    @property
    def rework_cycles_used(self) -> int:
        """Derived from the events: the hitl_resolved events whose decision is rework."""
        return sum(1 for e in self.events if e["type"] == "hitl_resolved" and e["payload"]["decision"] == "rework")

    def rework_available(self) -> bool:
        return (self.rework_cycles_used < self.max_rework_cycles
                and "punk-05-atlas" in self.roster)

    @property
    def final_correction(self) -> bool:
        """mission.final_correction; absent (a mission written before 0.6.0) or not a boolean means false."""
        return self.doc["mission"].get("final_correction", False) is True

    def _final_correction_base(self) -> dict | None:
        """The last verdict if the final-correction conditions hold except the points; None otherwise."""
        if not self.final_correction or ATLAS in self.roster or EDISON not in self.roster:
            return None
        verdict = self.last_record("verdict")
        if verdict is None or verdict.get("verdict") != "APPROVED":
            return None
        return verdict

    def final_correction_due(self) -> bool:
        verdict = self._final_correction_base()
        return verdict is not None and bool(verdict_points(verdict["content"]))

    def lost_points_warning(self) -> str | None:
        """A warning for stella if the final-correction conditions hold but the strict extractor found no points
        while the verdict has the "Apply at execution" title (see lost_points); otherwise None."""
        verdict = self._final_correction_base()
        if verdict is None or verdict_points(verdict["content"]) or not lost_points(verdict["content"]):
            return None
        return (
            f"Warning: verdict {verdict['id']} has an \"Apply at execution\" section, but no points could be read "
            "from it. If it lists points, nobody will apply them: no final correction will run. "
            "Read that section of the verdict yourself."
        )

    @property
    def hitl_after_verdict(self) -> bool:
        return bool(self.engine.get("hitl_after_verdict", False))

    def actor_for(self, phase: str) -> str | None:
        """The satellite active in a phase (None for stella/system/terminal phases)."""
        if phase == "EXECUTION":  # without punk-05-atlas, punk-03-edison makes the final correction
            return ATLAS if ATLAS in self.roster else EDISON
        for sid in SATELLITES:
            if phase in self.roles.get(sid, {}).get("active_phases", []):
                return sid
        return None

    def active(self, phase: str) -> bool:
        if phase in ("DEFINED", "VERDICT", "COMPLETED"):
            return True
        if phase == "HITL_APPROVAL":
            return "punk-05-atlas" in self.roster or self.hitl_after_verdict
        if phase == "EXECUTION":
            return ATLAS in self.roster or self.final_correction_due()
        actor = self.actor_for(phase)
        return actor in self.roster

    def next_linear(self, phase: str) -> str:
        for cand in LINEAR[LINEAR.index(phase) + 1:]:
            if self.active(cand):
                return cand
        return "COMPLETED"

    # -- pause (derived from the events, never stored) -------------------
    def pending_pause(self) -> dict | None:
        """Payload of the hitl_requested event that has no later hitl_resolved."""
        pause = None
        for event in self.events:
            if event["type"] == "hitl_requested":
                pause = event["payload"]
            elif event["type"] == "hitl_resolved":
                pause = None
        return pause

    def require_no_pause(self) -> None:
        pause = self.pending_pause()
        if pause:
            raise EngineError(f"mission paused: waiting for stella's decision (kind: {pause['kind']})")

    def reactivation_used(self) -> bool:
        """True if the active satellite was already reactivated in this entry into the phase."""
        for event in reversed(self.events):
            if event["type"] == "phase_changed":
                break
            if event["type"] == "hitl_resolved" and event["payload"]["decision"] == "reactivate":
                return True
        return False

    def pause_decisions(self, kind: str) -> list[str]:
        """The commands or `decide` values stella may use at a pause right now."""
        if kind == "approval":
            return ["approve", "abort"]
        if kind == "refusal":
            return ([] if self.reactivation_used() else ["reactivate"]) + ["incomplete", "abort"]
        if kind == "ops_not_ready":
            return (["rework"] if self.rework_available() else []) + ["close", "incomplete", "abort"]
        return ["abort"]

    # -- mutation (in memory) -------------------------------------------
    def add_event(self, etype: str, actor: str, payload: dict) -> None:
        self.events.append(
            {
                "ts": self.ts,
                "mission_id": self.doc["mission"]["id"],
                "seq": len(self.events) + 1,
                "type": etype,
                "actor": actor,
                "payload": payload,
            }
        )

    def add_record(self, author: str, rtype: str, content: str, refs: list[str], extra: dict) -> dict:
        rec = {
            "id": f"r-{len(self.doc['records']) + 1:03d}",
            "author": author,
            "type": rtype,
            "phase": self.phase,
            "iteration": self.iteration,
            "content": content,
            "refs": refs,
        }
        for key in RECORD_EXTRAS:
            if key in extra:
                rec[key] = extra[key]
        rec["created_at"] = self.ts
        self.doc["records"].append(rec)
        self.add_event("record_written", author, {"record_id": rec["id"], "record_type": rtype})
        return rec

    def go(self, to: str) -> None:
        """Change phase and apply the entry effects."""
        frm = self.phase
        state = self.doc["state"]
        state["phase"] = to
        state["updated_at"] = self.ts
        if to == "REVISION":
            state["iteration"] += 1
        payload = {"from": frm, "to": to}
        if to == "RESEARCH":
            state["research_round"] += 1
            payload["research_round"] = state["research_round"]
        self.add_event("phase_changed", "system", payload)
        satellite = self.actor_for(to)
        if satellite:
            self.add_event("satellite_activated", satellite, {"phase": to})
        if to == "HITL_APPROVAL":
            verdict = self.last_record("verdict")
            reason = (
                "Approve the verdict before punk-05-atlas starts execution."
                if "punk-05-atlas" in self.roster
                else "Approve the verdict before the mission continues."
            )
            warning = self.lost_points_warning()
            payload = {"kind": "approval", "reason": f"{reason} {warning}" if warning else reason}
            if verdict:
                payload["record_id"] = verdict["id"]
            self.add_event("hitl_requested", "system", payload)
        elif to == "COMPLETED":
            state["status"] = "completed"
            self.add_event("mission_completed", "system", {})

    def terminate(self, to: str, event: str, reason: str, extra: dict | None = None) -> None:
        self.doc["state"]["status"] = TERMINATED_STATUS[to]
        self.go(to)
        self.add_event(event, "system", {"reason": reason, **(extra or {})})

    def last_record(self, rtype: str) -> dict | None:
        for rec in reversed(self.doc["records"]):
            if rec["type"] == rtype:
                return rec
        return None

    # -- next-step report ------------------------------------------------
    def next_info(self, with_context: bool = False) -> dict:
        info = self._next_info()
        if self.doc["state"]["status"] in ("active", "completed"):
            warning = self.lost_points_warning()
            if warning:
                info["warning"] = warning
        if with_context and info["action"] == "invoke_satellite":
            path, digest = write_context_file(self, info["actor"], build_context(self, info["actor"], False, []))
            info["context_file"] = str(path)
            info["context_sha256"] = digest
        return info

    def _next_info(self) -> dict:
        phase = self.phase
        status = self.doc["state"]["status"]
        if status != "active":  # a terminal status is also the action
            return {"phase": phase, "actor": None, "action": status}
        pause = self.pending_pause()
        if pause:
            info = {
                "phase": phase,
                "actor": "stella",
                "action": "await_hitl",
                "kind": pause["kind"],
                "decisions": self.pause_decisions(pause["kind"]),
            }
            if "record_id" in pause:  # the record that raised the pause
                info["record_id"] = pause["record_id"]
            return info
        return {"phase": phase, "actor": self.actor_for(phase), "action": "invoke_satellite"}

    # -- persistence -----------------------------------------------------
    def validate(self, records_schema: dict, event_schema: dict) -> list[str]:
        errors = schema_errors(records_schema, self.doc, "punk-records")
        for ev in self.events:
            errors += schema_errors(event_schema, ev, f"event seq {ev.get('seq')}")
        seqs = [e["seq"] for e in self.events]
        if seqs != list(range(1, len(seqs) + 1)):
            errors.append("events seq is not consecutive from 1")
        terminal = [e for e in self.events if e["type"] in TERMINAL_EVENTS]
        if len(terminal) > 1:
            errors.append("more than one terminal event")
        return errors

    def save(self, extra: dict[Path, bytes] | None = None) -> None:
        events_bytes = b"".join(
            (json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            for e in self.events
        )
        atomic_write_all(
            {
                self.dir / RECORDS_FILE: dump_json(self.doc),
                self.dir / EVENTS_FILE: events_bytes,
                **(extra or {}),
            }
        )


def load_mission(directory: Path, runtime_dir: Path) -> tuple[Mission, dict, dict]:
    records_schema, event_schema, roles = load_runtime_files(runtime_dir)
    try:
        doc = json.loads((directory / RECORDS_FILE).read_text(encoding="utf-8"))
        check_schema_version(doc)
        events = [
            json.loads(line)
            for line in (directory / EVENTS_FILE).read_text(encoding="utf-8").split("\n")
            if line.strip()
        ]
        engine = json.loads((directory / ENGINE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise EngineError(f"cannot load mission from {directory}: {exc}") from None
    return Mission(directory, doc, events, engine, roles), records_schema, event_schema


def commit(mission: Mission, records_schema: dict, event_schema: dict, extra=None) -> None:
    errors = mission.validate(records_schema, event_schema)
    if errors:
        raise EngineError(errors)
    try:
        mission.save(extra)
    except OSError as exc:
        raise EngineError(f"write failed, nothing was changed: {exc}") from None
