# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Run a Startup Validator mission with flavor 02 (``vegapunk-lg``).

Reads a mission file (``sample-mission.md`` by default), splits it the way the flavor 01 engine did in the
P13 run, writes the goal to ``<workspace>/.vegapunk/goal-<UTC stamp>.txt`` and runs ``vegapunk-lg run``.

Split rule:
- the first fenced block of the mission file is the mission;
- goal = from the line that starts with ``Outcome:`` (included) up to the line before ``Constraints:``,
  without trailing blank lines;
- constraints = the bullets under ``Constraints:``; done-criteria = the bullets under ``Done-criteria:``
  (the leading ``- `` is removed from each);
- the Settings line (``Mode full; max_iterations 3; research_rounds 2; search limit 6; draft limit 500
  words.``) gives ``--mode``, ``--max-iterations``, ``--research-rounds``, ``--search-limit`` and
  ``--draft-words``. No ``--roster`` and no ``--hitl-after-verdict`` are passed.

Exit codes: the one of ``vegapunk-lg``, or 2 for a bad mission file, bad usage or a non-empty output folder.
Only the standard library is used.
"""
from __future__ import annotations

import argparse
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

OUTPUT_FOLDER = "startup-validator-output"
MODES = ("light", "standard", "full")
_PLACEHOLDER = re.compile(r"\{\{.*?\}\}")
_SETTINGS = {
    "mode": re.compile(r"\bMode\s+(light|standard|full)\b"),
    "max_iterations": re.compile(r"\bmax_iterations\s+(\d+)\b"),
    "research_rounds": re.compile(r"\bresearch_rounds\s+(\d+)\b"),
    "search_limit": re.compile(r"\bsearch limit\s+(\d+)\b"),
    "draft_words": re.compile(r"\bdraft limit\s+(\d+)\s+words\b"),
}


class MissionError(Exception):
    """The mission file cannot be split."""


@dataclass(frozen=True)
class Mission:
    goal: str
    constraints: list[str]
    done_criteria: list[str]
    mode: str
    max_iterations: int
    research_rounds: int
    search_limit: int
    draft_words: int


def _first_fenced_block(lines: list[str]) -> tuple[list[str], list[str]]:
    """Return (the lines of the first ``` block, all the other lines)."""
    start = next((i for i, line in enumerate(lines) if line.startswith("```")), None)
    if start is None:
        raise MissionError("no fenced block (```) found in the mission file")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("```")), None)
    if end is None:
        raise MissionError("the first fenced block is not closed")
    return lines[start + 1:end], lines[:start] + lines[end + 1:]


def _heading_index(block: list[str], heading: str, prefix: bool = False) -> int:
    for i, line in enumerate(block):
        if line.startswith(heading) if prefix else line.strip() == heading:
            return i
    raise MissionError(f"missing heading {heading!r} in the mission block")


def _bullets(lines: list[str], section: str) -> list[str]:
    items = []
    for line in lines:
        if not line.strip():
            continue
        if not line.startswith("- "):
            raise MissionError(f"{section}: expected a bullet starting with '- ', got {line!r}")
        items.append(line[2:])
    if not items:
        raise MissionError(f"section {section!r} is empty")
    return items


def _settings(lines: list[str]) -> dict:
    line = next((x for x in lines if re.match(r"\s*(-\s*)?Mode\b", x)), None)
    if line is None:
        raise MissionError("settings line not found (expected a line starting with 'Mode ...' outside the block)")
    found = {}
    for key, pattern in _SETTINGS.items():
        match = pattern.search(line)
        if match is None:
            raise MissionError(f"setting {key!r} not found in the settings line: {line.strip()!r}")
        found[key] = match.group(1) if key == "mode" else int(match.group(1))
    return found


def parse_mission(text: str) -> Mission:
    lines = text.lstrip("\ufeff").splitlines()
    block, rest = _first_fenced_block(lines)
    placeholder = _PLACEHOLDER.search("\n".join(block))
    if placeholder:
        raise MissionError(f"unfilled placeholder {placeholder.group(0)} in the mission block")
    outcome = _heading_index(block, "Outcome:", prefix=True)
    constraints_at = _heading_index(block, "Constraints:")
    done_at = _heading_index(block, "Done-criteria:")
    if not outcome < constraints_at < done_at:
        raise MissionError("the headings must come in this order: Outcome:, Constraints:, Done-criteria:")
    goal_lines = block[outcome:constraints_at]
    while goal_lines and not goal_lines[-1].strip():
        goal_lines.pop()
    constraints = _bullets(block[constraints_at + 1:done_at], "Constraints")
    done_criteria = _bullets(block[done_at + 1:], "Done-criteria")
    return Mission(
        goal="\n".join(goal_lines), constraints=constraints, done_criteria=done_criteria, **_settings(rest)
    )


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def build_command(args, mission: Mission, goal_file: Path) -> list[str]:
    cmd = [
        args.vegapunk_lg, "run", "--workspace", args.workspace, "--goal-file", str(goal_file),
        "--mode", mission.mode, "--max-iterations", str(mission.max_iterations),
        "--research-rounds", str(mission.research_rounds), "--search-limit", str(mission.search_limit),
        "--draft-words", str(mission.draft_words),
    ]
    if args.models:
        cmd += ["--models", args.models]
    if args.mission_id:
        cmd += ["--mission-id", args.mission_id]
    for item in mission.constraints:
        cmd += ["--constraint", item]
    for item in mission.done_criteria:
        cmd += ["--done-criterion", item]
    return cmd


def _output_folder_busy(workspace: Path) -> bool:
    folder = workspace / OUTPUT_FOLDER
    if not folder.exists():
        return False
    return not folder.is_dir() or any(folder.iterdir())


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="run_flavor_02.py", description="Run a Startup Validator mission with flavor 02 (vegapunk-lg)."
    )
    ap.add_argument("--workspace", required=True, help=f"workspace root; the files go in <W>/{OUTPUT_FOLDER}")
    ap.add_argument("--mission", default=str(Path(__file__).resolve().parent / "sample-mission.md"),
                    help="mission file (default: sample-mission.md next to this script)")
    ap.add_argument("--models", metavar="M.toml", help="passed as given to vegapunk-lg")
    ap.add_argument("--mission-id", help="passed as given to vegapunk-lg")
    ap.add_argument("--vegapunk-lg", default="vegapunk-lg", help="the vegapunk-lg executable (default: vegapunk-lg)")
    ap.add_argument("--dry-run", action="store_true", help="print the goal, the lists and the command; write nothing")
    return ap


def _fail(message: str) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 0
    try:
        text = Path(args.mission).read_bytes().decode("utf-8-sig")
        mission = parse_mission(text)
    except (OSError, UnicodeDecodeError) as exc:
        return _fail(f"cannot read the mission file {args.mission}: {exc}")
    except MissionError as exc:
        return _fail(f"{args.mission}: {exc}")

    workspace = Path(args.workspace)
    goal_file = workspace / ".vegapunk" / f"goal-{_utc_stamp()}.txt"
    cmd = build_command(args, mission, goal_file)

    if args.dry_run:
        print("goal:")
        print(mission.goal)
        print("\nconstraints:")
        for item in mission.constraints:
            print(f"  - {item}")
        print("\ndone-criteria:")
        for item in mission.done_criteria:
            print(f"  - {item}")
        print(f"\ngoal file (would be written): {goal_file}")
        if _output_folder_busy(workspace):
            print(f"warning: {workspace / OUTPUT_FOLDER} is not empty; a real run would refuse to start")
        print("\nnote: the command below uses POSIX shell quoting; on Windows, run this script instead of copying it.")
        print("command:")
        print(shlex.join(cmd))
        return 0

    if _output_folder_busy(workspace):
        return _fail(f"{workspace / OUTPUT_FOLDER} exists and is not empty; empty it or use another workspace")
    goal_file.parent.mkdir(parents=True, exist_ok=True)
    goal_file.write_bytes((mission.goal + "\n").encode("utf-8"))
    try:
        return subprocess.run(cmd).returncode
    except OSError as exc:
        return _fail(f"cannot run {args.vegapunk_lg}: {exc}")


if __name__ == "__main__":
    sys.exit(main())
