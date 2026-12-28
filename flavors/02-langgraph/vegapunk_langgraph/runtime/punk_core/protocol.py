# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
#
# SOURCE: this package lives in flavors/_shared/punk_core/. The copies under
# flavors/*/... are generated with generate_agents.py: do not edit them by hand.

RECORDS_FILE = "punk-records.json"
EVENTS_FILE = "events.jsonl"
ENGINE_FILE = "engine.json"

SCHEMA_VERSION = "0.3.0"
SATELLITES = [
    "punk-01-shaka",
    "punk-02-lilith",
    "punk-03-edison",
    "punk-04-pythagoras",
    "punk-05-atlas",
    "punk-06-york",
]
DEFAULT_ROSTERS = {
    "light": ["punk-03-edison", "punk-01-shaka"],
    "standard": ["punk-04-pythagoras", "punk-03-edison", "punk-02-lilith", "punk-01-shaka"],
    "full": list(SATELLITES),
}
MODES = tuple(DEFAULT_ROSTERS)
# Linear lifecycle (REVISION is never reached in linear order).
LINEAR = [
    "DEFINED",
    "RESEARCH",
    "IDEATION",
    "CRITIQUE",
    "VERDICT",
    "HITL_APPROVAL",
    "EXECUTION",
    "OPERATIONS",
    "COMPLETED",
]
# Record type each satellite phase produces.
PHASE_PRODUCES = {
    "RESEARCH": "finding",
    "IDEATION": "proposal",
    "CRITIQUE": "critique",
    "REVISION": "revision",
    "VERDICT": "verdict",
    "EXECUTION": "artifact",
    "OPERATIONS": "ops_log",
}


def produced_type(phase: str, actor: str | None = None) -> str:
    """The record type a phase produces; in EXECUTION it depends on who is active (final correction)."""
    if phase == "EXECUTION" and actor == "punk-03-edison":
        return "revision"
    return PHASE_PRODUCES[phase]


# What stella may be asked to decide on (the kind of a hitl_requested event) and what `decide` takes.
PAUSE_KINDS = ("approval", "refusal", "ops_not_ready")
DECISIONS = ("reactivate", "incomplete", "close", "rework")
TERMINAL = {"COMPLETED", "INCOMPLETE", "FAILED", "ABORTED"}
# State status of the terminal phases reached through Mission.terminate().
TERMINATED_STATUS = {"INCOMPLETE": "incomplete", "FAILED": "failed", "ABORTED": "aborted"}
TERMINAL_EVENTS = ("mission_completed", "mission_incomplete", "mission_failed", "mission_aborted")
DEFAULT_SEARCH_LIMIT = 3
DEFAULT_RESEARCH_ROUNDS = 1
DEFAULT_MAX_REWORK_CYCLES = 1
DRAFT_WORDS = 250
# Optional record fields a draft may set; the schema decides which record type takes which.
RECORD_EXTRAS = (
    "confidence", "verdict", "blocking", "provenance", "sources", "gaps", "reason",
    "flag_resolutions", "ready_to_close",
)
DRAFT_FIELDS = {"author", "type", "content", "refs", *RECORD_EXTRAS}
DRAFT_REQUIRED = {"author", "type", "content", "refs"}
RUNTIME_FIELDS = {"id", "phase", "iteration", "created_at"}
# Draft fields that belong to a single record type.
TYPE_ONLY_FIELDS = {
    "provenance": "finding",
    "sources": "finding",
    "gaps": "finding",
    "reason": "refusal",
    "flag_resolutions": "verdict",
    "ready_to_close": "ops_log",
}
PROVENANCES = ("external", "internal", "unsourced")
SOURCE_ACCESS = ("opened", "snippet")
FLAG_DECISIONS = ("upheld", "dismissed")
REFUSAL_REASONS = ("capability_mismatch", "missing_input", "constraint_conflict")


class EngineError(Exception):
    def __init__(self, errors):
        self.errors = [errors] if isinstance(errors, str) else list(errors)
        super().__init__("; ".join(self.errors))
