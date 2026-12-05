# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Tests of run_flavor_02.py: the split of the mission file, the guards and the vegapunk-lg command."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
DEMO = HERE.parent
sys.path.insert(0, str(DEMO))

import run_flavor_02 as demo  # noqa: E402

SAMPLE = DEMO / "sample-mission.md"
TEMPLATE = DEMO / "mission-template.md"
FIXTURE = json.loads((HERE / "fixtures" / "p13-mission.json").read_text(encoding="utf-8"))
STAMP = "20261205-010203"


class FakeRun:
    def __init__(self, returncode: int = 0):
        self.calls: list[list[str]] = []
        self.returncode = returncode

    def __call__(self, cmd, *args, **kwargs):
        self.calls.append(list(cmd))
        assert not kwargs.get("shell"), "no shell"
        assert "stdin" not in kwargs and "stdout" not in kwargs, "stdin/stdout are inherited"
        return subprocess.CompletedProcess(cmd, self.returncode)


@pytest.fixture
def fake_run(monkeypatch):
    fake = FakeRun()
    monkeypatch.setattr(demo.subprocess, "run", fake)
    monkeypatch.setattr(demo, "_utc_stamp", lambda: STAMP)
    return fake


def write_mission(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "mission.md"
    path.write_bytes(text.encode("utf-8"))
    return path


def sample_text() -> str:
    return SAMPLE.read_text(encoding="utf-8")


def run_main(workspace: Path, mission: Path = SAMPLE, *extra: str) -> int:
    return demo.main(["--workspace", str(workspace), "--mission", str(mission), *extra])


def test_t1_split_matches_p13_in_a_real_mission(tmp_path):
    from vegapunk_langgraph.runner import create_mission

    m = demo.parse_mission(sample_text())
    mission_dir = create_mission(
        tmp_path / "missions", goal=m.goal, mode=m.mode, max_iterations=m.max_iterations,
        research_rounds=m.research_rounds, search_limit=m.search_limit, draft_words=m.draft_words,
        constraints=m.constraints, done_criteria=m.done_criteria, mission_id="t1",
    )
    doc = json.loads((mission_dir / "punk-records.json").read_text(encoding="utf-8"))
    engine = json.loads((mission_dir / "engine.json").read_text(encoding="utf-8"))
    first = doc["records"][0]
    assert first["id"] == "r-001"
    assert first["content"].encode("utf-8") == FIXTURE["r001_content"].encode("utf-8")
    for key, expected in FIXTURE["mission"].items():
        assert doc["mission"][key] == expected, key
    for key, expected in FIXTURE["engine"].items():
        assert engine[key] == expected, key


def test_t2_unfilled_template_exits_2(tmp_path, fake_run, capsys):
    assert run_main(tmp_path / "ws", TEMPLATE) == 2
    assert "placeholder" in capsys.readouterr().err
    assert run_main(tmp_path / "ws", TEMPLATE, "--dry-run") == 2
    assert fake_run.calls == []
    assert not (tmp_path / "ws").exists()


def _without(text: str, line: str) -> str:
    assert line in text.splitlines()
    return "\n".join(x for x in text.splitlines() if x != line) + "\n"


def _empty_section(text: str, heading: str, next_heading: str | None) -> str:
    out, skipping = [], False
    for line in text.splitlines():
        if line == heading:
            out.append(line)
            skipping = True
            continue
        if skipping and (line == next_heading or line.startswith("```")):
            skipping = False
        if not skipping:
            out.append(line)
    return "\n".join(out) + "\n"


def _cases():
    text = sample_text()
    first_bullet = next(x for x in text.splitlines() if x.startswith("- Use only public sources"))
    return {
        "no Constraints": _without(text, "Constraints:"),
        "no Done-criteria": _without(text, "Done-criteria:"),
        "no Outcome": text.replace("Outcome: a go", "Result: a go"),
        "empty Constraints": _empty_section(text, "Constraints:", "Done-criteria:"),
        "empty Done-criteria": _empty_section(text, "Done-criteria:", None),
        "no settings line": _without(text, next(x for x in text.splitlines() if x.startswith("- Mode "))),
        "missing one setting": text.replace("; draft limit 500 words", ""),
        "no fenced block": text.replace("```", ""),
        "not a bullet": text.replace(first_bullet, first_bullet[2:]),
    }


@pytest.mark.parametrize("name", list(_cases()))
@pytest.mark.parametrize("dry", [False, True])
def test_t3_bad_mission_exits_2(tmp_path, fake_run, capsys, name, dry):
    mission = write_mission(tmp_path, _cases()[name])
    ws = tmp_path / "ws"
    assert run_main(ws, mission, *(["--dry-run"] if dry else [])) == 2, name
    assert capsys.readouterr().err.startswith("error:")
    assert fake_run.calls == []
    assert not ws.exists()


def test_t4_non_empty_output_folder_is_refused(tmp_path, fake_run, capsys):
    ws = tmp_path / "ws"
    out = ws / demo.OUTPUT_FOLDER
    out.mkdir(parents=True)
    (out / "old.md").write_text("x", encoding="utf-8")
    assert run_main(ws) == 2
    assert "not empty" in capsys.readouterr().err
    assert fake_run.calls == []
    assert not (ws / ".vegapunk").exists()


def test_t4_empty_or_missing_output_folder_runs(tmp_path, fake_run):
    ws = tmp_path / "ws"
    assert run_main(ws) == 0  # folder missing
    assert len(fake_run.calls) == 1
    (ws / demo.OUTPUT_FOLDER).mkdir()
    assert run_main(ws) == 0  # folder empty
    assert len(fake_run.calls) == 2


def test_t5_dry_run_writes_nothing(tmp_path, fake_run, capsys):
    ws = tmp_path / "ws"
    assert run_main(ws, SAMPLE, "--dry-run") == 0
    out = capsys.readouterr().out
    assert "goal:" in out and "command:" in out and "--mode full" in out
    assert not ws.exists()
    assert fake_run.calls == []
    ws.mkdir()
    assert run_main(ws, SAMPLE, "--dry-run") == 0
    assert list(ws.iterdir()) == []


def test_t6_exact_command_and_goal_file(tmp_path, fake_run):
    ws = tmp_path / "ws"
    goal_file = ws / ".vegapunk" / f"goal-{STAMP}.txt"
    code = run_main(ws, SAMPLE, "--models", "m.toml", "--mission-id", "demo-1", "--vegapunk-lg", "lg")
    assert code == 0
    expected = [
        "lg", "run", "--workspace", str(ws), "--goal-file", str(goal_file), "--mode", "full",
        "--max-iterations", "3", "--research-rounds", "2", "--search-limit", "6", "--draft-words", "500",
        "--models", "m.toml", "--mission-id", "demo-1",
    ]
    for item in FIXTURE["mission"]["constraints"]:
        expected += ["--constraint", item]
    r001 = FIXTURE["r001_content"]
    done = r001.split("## Done-criteria\n", 1)[1].splitlines()
    expected += [x for item in done for x in ("--done-criterion", item[2:])]
    assert fake_run.calls == [expected]
    assert "--roster" not in expected and "--hitl-after-verdict" not in expected
    raw = goal_file.read_bytes()
    assert raw == (FIXTURE["mission"]["goal"] + "\n").encode("utf-8")
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw


def test_exit_code_of_vegapunk_lg_is_returned(tmp_path, monkeypatch):
    monkeypatch.setattr(demo.subprocess, "run", FakeRun(130))
    assert run_main(tmp_path / "ws") == 130
