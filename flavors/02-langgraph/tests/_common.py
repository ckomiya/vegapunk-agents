# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Shared helpers for the flavor 02 tests: paths and the generator module."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import vegapunk_langgraph

FLAVOR_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = FLAVOR_DIR.parent.parent
GENERATOR = FLAVOR_DIR / "tools" / "generate_runtime.py"
# The runtime/ of the IMPORTED package: what tests running punk_core in-process must use (the guard in
# satellite._core requires it). With an editable install it is the repo folder; in CI it is site-packages.
RUNTIME_DIR = Path(vegapunk_langgraph.__file__).resolve().parent / "runtime"
# The runtime/ in the repo: only for tests that compare the files with their sources.
REPO_RUNTIME_DIR = FLAVOR_DIR / "vegapunk_langgraph" / "runtime"
SHARED_CORE_DIR = REPO_ROOT / "flavors" / "_shared" / "punk_core"
FLAVOR_01_RUNTIME = REPO_ROOT / "flavors" / "01-claude-code" / ".claude" / "vegapunk"
PROMPTS_DIR = REPO_ROOT / "core" / "prompts"
SCHEMAS_DIR = REPO_ROOT / "core" / "schemas"


def load_generator():
    spec = importlib.util.spec_from_file_location("generate_runtime", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def names(directory: Path, pattern: str) -> set[str]:
    return {
        p.relative_to(directory).as_posix()
        for p in directory.rglob(pattern)
        if p.is_file() and "__pycache__" not in p.parts
    }
