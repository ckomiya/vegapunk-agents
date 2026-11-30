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
