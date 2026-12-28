# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
#
# SOURCE: this package lives in flavors/_shared/punk_core/. The copies under
# flavors/*/... are generated with generate_agents.py: do not edit them by hand.
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

from punk_core.protocol import (
    PROVENANCES,
    EngineError,
)
from punk_core.storage import atomic_write_all
from punk_core.context import write_context_file, build_context
from punk_core.mission import load_mission


def mission_status(directory: Path, *, runtime_dir: Path) -> dict:
    m, _, _ = load_mission(directory, runtime_dir)
    listing = []
    for r in m.doc["records"]:
        item = {k: r[k] for k in ("id", "author", "type", "phase", "iteration")}
        for key in ("blocking", "verdict"):
            if key in r:
                item[key] = r[key]
        listing.append(item)
    return {
        "ok": True,
        "mission_id": m.doc["mission"]["id"],
        "phase": m.phase,
        "iteration": m.iteration,
        "max_iterations": m.max_iterations,
        "max_rework_cycles": m.max_rework_cycles,
        "rework_cycles_used": m.rework_cycles_used,
        "status": m.doc["state"]["status"],
        "roster": m.roster,
        "next": m.next_info(),
        "records": listing,
    }


def show_records(directory: Path, *, runtime_dir: Path, ids: Sequence[str]) -> dict:
    m, _, _ = load_mission(directory, runtime_dir)
    by_id = {r["id"]: r for r in m.doc["records"]}
    missing = [rid for rid in ids if rid not in by_id]
    if missing:
        raise EngineError([f"record {rid!r} does not exist" for rid in missing])
    return {"ok": True, "records": [by_id[rid] for rid in ids]}


TIMELINE_SNIPPET = 120


def _one_line(text: str, limit: int = TIMELINE_SNIPPET) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[:limit].rstrip() + "…"


def render_timeline(directory: Path, *, runtime_dir: Path) -> str:
    """Chronological Markdown history, one bullet per record (read-only, deterministic, writes nothing)."""
    m, _, _ = load_mission(directory, runtime_dir)
    mission = m.doc["mission"]
    state = m.doc["state"]
    lines = [
        f"# Timeline — mission {mission['id']}",
        "",
        f"Status: {state['status']} | Mode: {mission['mode']} | Final iteration: {m.iteration}",
        "",
    ]
    ordered = sorted(enumerate(m.doc["records"]), key=lambda t: (t[1]["created_at"], t[0]))
    for _, r in ordered:
        marks = []
        if r["type"] == "critique" and r.get("blocking"):
            marks.append("blocking")
        if r["type"] == "verdict" and r.get("verdict"):
            marks.append(str(r["verdict"]))
        marks += [r["phase"], f"iteration {r['iteration']}"]
        refs = f" · refs {', '.join(r['refs'])}" if r.get("refs") else ""
        hhmmss = _utc_time(r["created_at"])
        lines.append(
            f"- {hhmmss} · {r['id']} · {r['author']} · {r['type']} ({', '.join(marks)}){refs}: "
            f"{_one_line(r['content'])}"
        )
    return "\n".join(lines) + "\n"


def render_sources(directory: Path, *, runtime_dir: Path) -> str:
    """Markdown summary of the provenance and sources of every finding (read-only, writes nothing)."""
    m, _, _ = load_mission(directory, runtime_dir)
    findings = [r for r in m.doc["records"] if r["type"] == "finding"]
    if not findings:
        return "No findings recorded.\n"
    breakdown = ", ".join(f"{p}: {sum(r['provenance'] == p for r in findings)}" for p in PROVENANCES)
    out = [f"# Sources — mission {m.doc['mission']['id']}", "", f"Findings: {len(findings)} ({breakdown})", ""]
    for r in findings:
        out += [
            f"## {r['id']} — {r['author']}",
            "",
            f"- Provenance: {r['provenance']}",
            f"- Gaps declared: {len(r.get('gaps', []))}",
            "- Sources:" if r["sources"] else "- Sources: none",
        ]
        # A locator is untrusted text: keep it on one line so it cannot add lines to this block.
        out += [f"  - {src['access']}: {' '.join(src['locator'].split())}" for src in r["sources"]]
        out.append("")
    return "\n".join(out)


def _utc_time(stamp: str) -> str:
    try:
        dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc)
        return dt.strftime("%H:%M:%S")
    except ValueError:
        return stamp


def get_context(
    directory: Path, *, runtime_dir: Path, full: bool = False, include: Sequence[str] | None = (), write: bool = False
) -> dict:
    m, _, _ = load_mission(directory, runtime_dir)
    if m.doc["state"]["status"] == "active":
        m.require_no_pause()
    satellite = m.actor_for(m.phase)
    if m.doc["state"]["status"] != "active" or satellite is None:
        raise EngineError(
            f"context is only valid while a satellite is active (current phase: {m.phase}, "
            f"status: {m.doc['state']['status']})"
        )
    context = build_context(m, satellite, full, include or [])
    if not write:
        return context
    path, digest = write_context_file(m, satellite, context, "-include")
    return {"ok": True, "context_file": str(path), "context_sha256": digest}


DELIVERABLE_FILE = "deliverable.md"
ANSWER_FILE = "answer.md"
EDISON = "punk-03-edison"


def _final_revision(records: list[dict]) -> dict | None:
    """The revision of the final correction (EXECUTION by punk-03-edison), the latest one; None if there is none."""
    return next(
        (r for r in reversed(records)
         if r["type"] == "revision" and r["phase"] == "EXECUTION" and r["author"] == EDISON),
        None,
    )


def _approved_plan(records: list[dict], verdict: dict) -> dict | None:
    """The plan the verdict evaluated: the latest proposal or revision it refs, else the latest one before it."""
    by_id = {r["id"]: r for r in records}
    refd = [by_id[x] for x in verdict.get("refs", []) if x in by_id and by_id[x]["type"] in ("proposal", "revision")]
    if refd:
        return max(refd, key=records.index)
    before = [r for r in records[: records.index(verdict)] if r["type"] in ("proposal", "revision")]
    return before[-1] if before else None


def write_report(directory: Path, *, runtime_dir: Path) -> dict:
    m, _, _ = load_mission(directory, runtime_dir)
    status = m.doc["state"]["status"]
    pause = m.pending_pause()
    paused = status == "active" and pause is not None and pause["kind"] in ("refusal", "ops_not_ready")
    if status == "active" and not paused:
        raise EngineError(
            "report is only valid on a finished mission or a refusal or ops_not_ready pause (status: active)"
        )
    records = m.doc["records"]
    verdict = m.last_record("verdict")
    chosen: list[dict] = []
    if status == "completed":
        chosen = [r for r in records if r["type"] == "artifact"]
        if not chosen:
            before = records[: records.index(verdict)] if verdict else records
            for r in reversed(before):
                if r["type"] in ("proposal", "revision"):
                    chosen = [r]
                    break
    unfinished = paused or status == "incomplete"
    if unfinished:  # what was produced so far helps stella decide
        chosen = [r for r in records if r["type"] == "artifact"]
    final = _final_revision(records)
    uncorrected = None  # the approved plan, when a final correction was due and was not made
    if final is not None:  # the corrected text is the deliverable, in any state
        chosen = [final] + [r for r in chosen if r["type"] == "artifact"]
    elif verdict and m.final_correction_due() and (paused or status in ("aborted", "incomplete")):
        uncorrected = _approved_plan(records, verdict)
        if uncorrected is not None:
            chosen = [uncorrected] + [r for r in chosen if r is not uncorrected]
    if verdict:
        chosen.append(verdict)
    if unfinished:
        chosen += [r for r in records if r["type"] == "refusal"]
    # The latest ops_log is the current check; an earlier one (before a rework) is history. At an ops_not_ready
    # pause it is the one that raised the pause, which may not be the last of a draft with several.
    ops_log = m.last_record("ops_log")
    if paused and pause["kind"] == "ops_not_ready":
        ops_log = next((r for r in records if r["id"] == pause.get("record_id")), ops_log)
    # Flags no verdict decided: those after the last verdict (all of them if there is none).
    after = records.index(verdict) + 1 if verdict else 0
    late_flags = [r for r in records[after:] if r["type"] == "flag"]

    suffix = f" (paused: {pause['kind']})" if paused else ""
    parts = [
        f"# Mission {m.doc['mission']['id']}\n\n"
        f"- Status: {status}{suffix}\n- Iteration: {m.iteration}\n"
    ]
    warning = m.lost_points_warning()
    if warning:
        parts.append(f"## Warning\n\n{warning}\n")
    for r in chosen:
        if r is uncorrected:
            parts.append(
                f"## {r['id']} — {r['author']} ({r['type']}) — NOT CORRECTED\n\n"
                "**This is the approved plan as written. The final correction was due and was not made, "
                "so the points under \"Apply at execution\" are NOT applied.**\n\n"
                f"{r['content']}\n"
            )
        else:
            parts.append(f"## {r['id']} — {r['author']} ({r['type']})\n\n{r['content']}\n")
    if ops_log:
        parts.append(f"## Operations check (punk-06-york)\n\n{ops_log['content']}\n")
    if late_flags:
        parts.append("## Flags without a verdict decision\n")
        parts += [
            f"### {r['id']} — {r['author']} (flag)\n\n- Refs: {', '.join(r['refs'])}\n\n{r['content']}\n"
            for r in late_flags
        ]
    # None for a completed or paused mission: neither has one of these events.
    reason = next(
        (
            e["payload"].get("reason")
            for e in reversed(m.events)
            if e["type"] in ("mission_incomplete", "mission_failed", "mission_aborted")
        ),
        None,
    )
    if reason:
        parts.append(f"## Recorded reason\n\n{reason}\n")
    path = directory / DELIVERABLE_FILE
    files = {path: "\n".join(parts).encode("utf-8")}
    answer_path = directory / ANSWER_FILE if final is not None else None
    if answer_path is not None:  # the content of the final revision and nothing else
        files[answer_path] = final["content"].encode("utf-8")
    try:
        atomic_write_all(files)
    except OSError as exc:
        raise EngineError(f"cannot write {path}: {exc}") from None
    return {
        "ok": True,
        "path": str(path),
        **({"answer_path": str(answer_path)} if answer_path is not None else {}),
        "status": status,
        "reason": reason,
        "iteration": m.iteration,
        "record_ids": [r["id"] for r in chosen]
        + ([ops_log["id"]] if ops_log else [])
        + [r["id"] for r in late_flags],
        "passed_hitl": any(
            e["type"] == "phase_changed" and e["payload"]["to"] == "HITL_APPROVAL" for e in m.events
        ),
    }
