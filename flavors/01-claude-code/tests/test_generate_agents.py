# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Tests for the punk_core copy handled by tools/generate_agents.py."""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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


if __name__ == "__main__":
    unittest.main()
