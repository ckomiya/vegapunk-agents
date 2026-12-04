# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Sync tests: the generated runtime/ matches its sources byte for byte."""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _common import (
    FLAVOR_01_RUNTIME, FLAVOR_DIR, GENERATOR, PROMPTS_DIR, REPO_RUNTIME_DIR as RUNTIME_DIR, SCHEMAS_DIR,
    SHARED_CORE_DIR, load_generator, names,
)

ROLE_IDS = [
    "stella", "punk-01-shaka", "punk-02-lilith", "punk-03-edison",
    "punk-04-pythagoras", "punk-05-atlas", "punk-06-york",
]


class GeneratorCheck(unittest.TestCase):
    def test_t1_check_exits_zero(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(GENERATOR), "--check"],
            capture_output=True, text=True, cwd=str(FLAVOR_DIR),
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class PunkCoreCopy(unittest.TestCase):
    def test_t2_bytes_and_names(self):
        src_names = names(SHARED_CORE_DIR, "*.py")
        copy_names = names(RUNTIME_DIR / "punk_core", "*")
        self.assertTrue(src_names)
        self.assertEqual(copy_names, src_names)
        for name in sorted(src_names):
            self.assertEqual(
                (RUNTIME_DIR / "punk_core" / name).read_bytes(),
                (SHARED_CORE_DIR / name).read_bytes(),
                name,
            )


class FlavorParity(unittest.TestCase):
    def test_t3_schemas_and_roles_match_flavor_01(self):
        for name in ("punk-records.schema.json", "event.schema.json"):
            self.assertEqual(
                (RUNTIME_DIR / name).read_bytes(),
                (FLAVOR_01_RUNTIME / name).read_bytes(),
                name,
            )
            self.assertEqual((RUNTIME_DIR / name).read_bytes(), (SCHEMAS_DIR / name).read_bytes(), name)
        mine = json.loads((RUNTIME_DIR / "roles.json").read_text(encoding="utf-8"))
        theirs = json.loads((FLAVOR_01_RUNTIME / "roles.json").read_text(encoding="utf-8"))
        self.assertIn("generate_runtime.py", mine["_generated"])
        mine.pop("_generated")
        theirs.pop("_generated")
        self.assertEqual(mine, theirs)


class Prompts(unittest.TestCase):
    def test_t4_bytes_and_names(self):
        src_names = names(PROMPTS_DIR, "*.md") - {"README.md"}
        copy_names = names(RUNTIME_DIR / "prompts", "*")
        self.assertIn("punk-01-shaka.md", src_names)
        self.assertNotIn("README.md", copy_names)
        self.assertEqual(copy_names, src_names)
        for name in sorted(src_names):
            self.assertEqual(
                (RUNTIME_DIR / "prompts" / name).read_bytes(),
                (PROMPTS_DIR / name).read_bytes(),
                name,
            )


class UnexpectedFrontMatter(unittest.TestCase):
    """T7: a front matter format the parser does not support fails loudly, writing nothing."""

    def _run_with_stella_line(self, replacement_lines):
        gen = load_generator()
        with tempfile.TemporaryDirectory() as tmp:
            prompts = Path(tmp) / "prompts"
            runtime = Path(tmp) / "runtime"
            shutil.copytree(PROMPTS_DIR, prompts)
            stella = prompts / "stella.md"
            lines = stella.read_bytes().decode("utf-8").split("\n")
            idx = next(i for i, l in enumerate(lines) if l.startswith("reads:"))
            lines[idx:idx + 1] = replacement_lines
            stella.write_bytes("\n".join(lines).encode("utf-8"))
            gen.PROMPTS_DIR, gen.RUNTIME_DIR = prompts, runtime
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = gen.main([])
            self.assertEqual(code, 1)
            self.assertFalse((runtime / "roles.json").exists())
            self.assertFalse(runtime.exists() and any(runtime.rglob("*")))
            return err.getvalue()

    def test_t7_bullet_list_fails_clearly(self):
        msg = self._run_with_stella_line(["reads:", "  - goal", "  - note"])
        self.assertIn("stella.md", msg)
        self.assertIn("'reads'", msg)
        self.assertIn("unsupported format", msg)

    def test_t7_bare_scalar_list_fails_clearly(self):
        msg = self._run_with_stella_line(["reads: goal, note"])
        self.assertIn("unsupported format", msg)


class RuntimeDirLoads(unittest.TestCase):
    def test_t5_copied_punk_core_loads_runtime_dir(self):
        code = (
            "import sys, json\n"
            "from pathlib import Path\n"
            "runtime = Path(sys.argv[1])\n"
            "sys.path.insert(0, str(runtime))\n"
            "import punk_core\n"
            "from punk_core.storage import load_runtime_files\n"
            "records, event, roles = load_runtime_files(runtime)\n"
            "print(json.dumps({\n"
            "  'core_file': str(Path(punk_core.__file__).resolve()),\n"
            "  'records_id_pattern': records['$defs']['id']['pattern'],\n"
            "  'event_title': event.get('title'),\n"
            "  'roles': list(roles),\n"
            "  'pyth_phases': roles['punk-04-pythagoras']['active_phases'],\n"
            "  'stella_writes': roles['stella']['writes'],\n"
            "}))\n"
        )
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        env.pop("PYTHONPATH", None)
        proc = subprocess.run(
            [sys.executable, "-P", "-c", code, str(RUNTIME_DIR)],
            capture_output=True, text=True, env=env, cwd=str(FLAVOR_DIR),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        got = json.loads(proc.stdout)
        schema = json.loads((SCHEMAS_DIR / "punk-records.schema.json").read_text(encoding="utf-8"))
        event = json.loads((SCHEMAS_DIR / "event.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(got["core_file"], str((RUNTIME_DIR / "punk_core" / "__init__.py").resolve()))
        self.assertEqual(got["records_id_pattern"], schema["$defs"]["id"]["pattern"])
        self.assertEqual(got["event_title"], event.get("title"))
        self.assertEqual(got["roles"], ["$comment", "_generated", *ROLE_IDS])
        self.assertEqual(got["pyth_phases"], ["RESEARCH"])
        self.assertEqual(got["stella_writes"], ["goal", "approval", "flag", "note"])


if __name__ == "__main__":
    unittest.main()
