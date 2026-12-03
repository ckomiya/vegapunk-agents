# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Tests for the punk_core copy handled by tools/generate_agents.py."""
from __future__ import annotations

import contextlib
import copy
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"

sys.path.insert(0, str(TOOLS_DIR))
try:
    import generate_agents as gen
finally:
    sys.path.remove(str(TOOLS_DIR))


class ExpectedOutputsTest(unittest.TestCase):
    def test_includes_a_byte_copy_of_every_shared_source(self):
        out = gen.expected_outputs(gen.load_config())
        sources = [p for p in gen.SHARED_CORE_DIR.rglob("*.py") if "__pycache__" not in p.parts]
        self.assertTrue(sources)
        for source in sources:
            copy = gen.CORE_COPY_DIR / source.relative_to(gen.SHARED_CORE_DIR)
            self.assertEqual(out[copy], source.read_bytes())


class PunkCoreCheckTest(unittest.TestCase):
    """--check on a temporary tree whose only generated files are the punk_core copies."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        flavor = root / "flavors" / "01-claude-code" / ".claude"
        source = root / "flavors" / "_shared" / "punk_core"
        self.copy_dir = flavor / "vegapunk" / "punk_core"
        self.copy = self.copy_dir / "__init__.py"
        for path in (source / "__init__.py", self.copy):
            path.parent.mkdir(parents=True)
            path.write_bytes(b"VALUE = 1\n")
        patches = (
            mock.patch.multiple(
                gen,
                REPO_ROOT=root,
                OUT_DIR=flavor / "agents",
                RUNTIME_DIR=flavor / "vegapunk",
                SKILLS_DIR=flavor / "skills",
                SHARED_CORE_DIR=source,
                CORE_COPY_DIR=self.copy_dir,
                load_config=lambda: {},
                expected_outputs=lambda cfg: gen.punk_core_outputs(),
            ),
            mock.patch.object(sys, "argv", ["generate_agents.py", "--check"]),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def check(self) -> tuple[int, str]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = gen.main()
        return code, buffer.getvalue()

    def assert_reports(self, line: str):
        code, text = self.check()
        self.assertEqual(code, 1)
        self.assertEqual(text.splitlines()[1:], [line])

    def test_clean_tree_passes(self):
        self.assertEqual(self.check()[0], 0)

    def test_missing_copy_is_reported(self):
        self.copy.unlink()
        self.assert_reports("missing:    flavors/01-claude-code/.claude/vegapunk/punk_core/__init__.py")

    def test_different_copy_is_reported(self):
        self.copy.write_bytes(b"VALUE = 2\n")
        self.assert_reports("different:  flavors/01-claude-code/.claude/vegapunk/punk_core/__init__.py")

    def test_extra_file_is_reported_at_any_depth(self):
        extra = self.copy_dir / "sub" / "extra.txt"
        extra.parent.mkdir()
        extra.write_bytes(b"x\n")
        self.assert_reports("unexpected: flavors/01-claude-code/.claude/vegapunk/punk_core/sub/extra.txt")

    def test_pycache_is_ignored(self):
        cached = self.copy_dir / "__pycache__" / "__init__.cpython-312.pyc"
        cached.parent.mkdir()
        cached.write_bytes(b"x")
        self.assertEqual(self.check()[0], 0)

    def test_the_hand_written_runtime_files_are_not_reported(self):
        for name in ("punk_records.py", "search_guard.py"):
            (self.copy_dir.parent / name).write_bytes(b"x = 1\n")
        self.assertEqual(self.check()[0], 0)

    def test_any_other_runtime_file_is_reported(self):
        (self.copy_dir.parent / "other_guard.py").write_bytes(b"x = 1\n")
        self.assert_reports("unexpected: flavors/01-claude-code/.claude/vegapunk/other_guard.py")


GUARD_COMMAND = 'python -I -B "$CLAUDE_PROJECT_DIR/.claude/vegapunk/search_guard.py"'
PYTHAGORAS_HOOKS_BLOCK = (
    "hooks:\n"
    "  PreToolUse:\n"
    "    - matcher: WebSearch\n"
    "      hooks:\n"
    "        - type: command\n"
    f"          command: {GUARD_COMMAND}\n"
)
GUARD_HOOKS = {"PreToolUse": [{"matcher": "WebSearch", "hooks": [{"type": "command", "command": GUARD_COMMAND}]}]}


def front_matter_text(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").split("\n")
    return "\n".join(lines[1:lines.index("---", 1)]) + "\n"


class HooksFrontMatterTest(unittest.TestCase):
    def test_pythagoras_front_matter_has_exactly_the_probed_hooks_block(self):
        text = front_matter_text(gen.OUT_DIR / "punk-04-pythagoras.md")
        self.assertTrue(text.endswith("omitClaudeMd: true\n" + PYTHAGORAS_HOOKS_BLOCK), text)
        self.assertEqual(yaml.safe_load(text)["hooks"], GUARD_HOOKS)
        self.assertEqual(text.count("hooks:"), 2)  # the key and the nested list

    def test_the_other_satellites_have_no_hooks(self):
        for sid in gen.SATELLITE_IDS:
            if sid == "punk-04-pythagoras":
                continue
            with self.subTest(sid):
                text = front_matter_text(gen.OUT_DIR / f"{sid}.md")
                self.assertNotIn("hooks", text)
                self.assertNotIn("search_guard", text)
                self.assertNotIn("hooks", yaml.safe_load(text))

    def test_the_config_declares_the_hooks_of_pythagoras_only(self):
        sats = gen.load_config()["satellites"]
        self.assertEqual(sats["punk-04-pythagoras"]["hooks"], GUARD_HOOKS)
        self.assertEqual([sid for sid, c in sats.items() if "hooks" in c], ["punk-04-pythagoras"])

    def test_expected_outputs_match_the_files_on_disk(self):
        out = gen.expected_outputs(gen.load_config())
        for sid in gen.SATELLITE_IDS:
            self.assertEqual(out[gen.OUT_DIR / f"{sid}.md"], (gen.OUT_DIR / f"{sid}.md").read_bytes(), sid)

    def test_rendering_is_generic_not_tied_to_one_satellite(self):
        cfg = gen.load_config()
        conf = dict(cfg["satellites"]["punk-01-shaka"])
        self.assertNotIn("hooks", gen.render("punk-01-shaka", conf, gen.shared_body()))
        conf["hooks"] = GUARD_HOOKS
        text = gen.render("punk-01-shaka", conf, gen.shared_body())
        self.assertIn("omitClaudeMd: true\n" + PYTHAGORAS_HOOKS_BLOCK + "---\n", text)

    def test_several_events_groups_and_a_group_without_matcher(self):
        hooks = {
            "PreToolUse": [{"matcher": "WebSearch", "hooks": [{"type": "command", "command": "a"}]},
                           {"matcher": "Bash", "hooks": [{"type": "command", "command": "b c"},
                                                         {"type": "command", "command": "d: e"}]}],
            "Stop": [{"hooks": [{"type": "command", "command": "python -I -B \"$X/y.py\""}]}],
        }
        text = gen.render_hooks(hooks)
        self.assertEqual(yaml.safe_load(text), {"hooks": hooks})
        self.assertEqual(text.splitlines()[:4], ["hooks:", "  PreToolUse:", "    - matcher: WebSearch", "      hooks:"])
        self.assertIn("    - hooks:\n        - type: command\n          command: python -I -B", text)

    def test_a_command_that_is_not_a_plain_scalar_is_quoted(self):
        hooks = {"Stop": [{"hooks": [{"type": "command", "command": "echo #x"}]}]}
        self.assertEqual(yaml.safe_load(gen.render_hooks(hooks)), {"hooks": hooks})


class HooksConfigValidationTest(unittest.TestCase):
    def config_with(self, hooks) -> dict:
        cfg = copy.deepcopy(gen.load_config())
        cfg["satellites"]["punk-04-pythagoras"]["hooks"] = hooks
        return cfg

    def load(self, hooks):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "agents.config.yaml"
        path.write_text(yaml.safe_dump(self.config_with(hooks)), encoding="utf-8")
        with mock.patch.object(gen, "CONFIG_PATH", path):
            return gen.load_config()

    def group(self, **over):
        entry = {"type": "command", "command": "python x.py"}
        group = {"matcher": "WebSearch", "hooks": [entry]}
        group.update(over)
        return {"PreToolUse": [group]}

    def assert_error(self, hooks, fragment):
        with self.assertRaises(gen.GenError) as ctx:
            self.load(hooks)
        message = str(ctx.exception)
        self.assertTrue(message.startswith("punk-04-pythagoras: hooks"), message)
        self.assertIn(fragment, message)

    def test_the_real_config_and_a_hook_without_matcher_are_valid(self):
        self.assertEqual(self.load(GUARD_HOOKS)["satellites"]["punk-04-pythagoras"]["hooks"], GUARD_HOOKS)
        self.assertIn("hooks", self.load({"Stop": [{"hooks": [{"type": "command", "command": "x"}]}]})["satellites"]["punk-04-pythagoras"])

    def test_malformed_hooks_are_rejected_with_a_clear_message(self):
        entry = {"type": "command", "command": "python x.py"}
        cases = [
            ("not a mapping (list)", [GUARD_HOOKS], "must be a non-empty mapping"),
            ("not a mapping (string)", "python x.py", "must be a non-empty mapping"),
            ("empty mapping", {}, "must be a non-empty mapping"),
            ("event is not a list", {"PreToolUse": {"matcher": "WebSearch"}}, "hooks.PreToolUse must be a non-empty list"),
            ("event list is empty", {"PreToolUse": []}, "hooks.PreToolUse must be a non-empty list"),
            ("group is not a mapping", {"PreToolUse": ["x"]}, "hooks.PreToolUse[0] must be a mapping"),
            ("unknown group key", self.group(extra=1), "only 'matcher' and 'hooks'"),
            ("empty matcher", self.group(matcher=""), "matcher must be a non-empty string"),
            ("blank matcher", self.group(matcher="  "), "matcher must be a non-empty string"),
            ("matcher is not a string", self.group(matcher=3), "matcher must be a non-empty string"),
            ("no inner hooks", {"PreToolUse": [{"matcher": "WebSearch"}]}, "'hooks' must be a non-empty list"),
            ("empty inner hooks", self.group(hooks=[]), "'hooks' must be a non-empty list"),
            ("entry is not a mapping", self.group(hooks=["x"]), "must be a mapping with exactly 'type' and 'command'"),
            ("entry without command", self.group(hooks=[{"type": "command"}]), "exactly 'type' and 'command'"),
            ("entry with extra key", self.group(hooks=[{**entry, "timeout": 5}]), "exactly 'type' and 'command'"),
            ("type is not command", self.group(hooks=[{"type": "prompt", "command": "x"}]), "type must be 'command'"),
            ("empty command", self.group(hooks=[{"type": "command", "command": ""}]), "command must be a non-empty single-line string"),
            ("blank command", self.group(hooks=[{"type": "command", "command": "   "}]), "command must be a non-empty single-line string"),
            ("command is not a string", self.group(hooks=[{"type": "command", "command": ["x"]}]), "command must be a non-empty"),
            ("multi-line command", self.group(hooks=[{"type": "command", "command": "a\nb"}]), "single-line"),
            ("empty event name", {"": [{"hooks": [entry]}]}, "event names must be non-empty strings"),
        ]
        for name, hooks, fragment in cases:
            with self.subTest(name):
                self.assert_error(hooks, fragment)


if __name__ == "__main__":
    unittest.main()
