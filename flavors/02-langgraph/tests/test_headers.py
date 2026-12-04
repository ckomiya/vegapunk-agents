# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Every hand-written .py of flavor 02 carries the SPDX + copyright header."""
from __future__ import annotations

import unittest

from _common import FLAVOR_DIR, REPO_RUNTIME_DIR as RUNTIME_DIR

SPDX = "# SPDX-License-Identifier: Apache-2.0"
COPYRIGHT = "# Copyright 2026 Christian Gonzales Komiya"


class Headers(unittest.TestCase):
    def test_t6_spdx_and_copyright(self):
        files = [
            p for p in FLAVOR_DIR.rglob("*.py")
            if "__pycache__" not in p.parts and RUNTIME_DIR not in p.parents
        ]
        self.assertTrue(files)
        for path in sorted(files):
            lines = path.read_bytes().decode("utf-8").split("\n")
            self.assertEqual(lines[0].rstrip("\r"), SPDX, path.as_posix())
            self.assertEqual(lines[1].rstrip("\r"), COPYRIGHT, path.as_posix())


if __name__ == "__main__":
    unittest.main()
