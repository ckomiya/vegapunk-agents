# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""LangGraph smoke test (offline) and packaging check of the installed package."""
from __future__ import annotations

import importlib.metadata
import importlib.resources
import socket
import unittest
from typing import TypedDict
from unittest import mock

from langgraph.graph import END, START, StateGraph

from _common import REPO_RUNTIME_DIR as RUNTIME_DIR, load_generator


class State(TypedDict):
    value: int


def _double(state: State) -> State:
    return {"value": state["value"] * 2}


def _no_network(*args, **kwargs):
    raise OSError("network access is not allowed in tests")


class Smoke(unittest.TestCase):
    def test_trivial_graph_runs_offline(self):
        with mock.patch.object(socket.socket, "connect", _no_network):
            builder = StateGraph(State)
            builder.add_node("double", _double)
            builder.add_edge(START, "double")
            builder.add_edge("double", END)
            result = builder.compile().invoke({"value": 21})
        self.assertEqual(result, {"value": 42})

    def test_patch_blocks_sockets(self):
        with mock.patch.object(socket.socket, "connect", _no_network):
            with socket.socket() as s:
                with self.assertRaises(OSError):
                    s.connect(("127.0.0.1", 9))

    def test_langgraph_version(self):
        version = importlib.metadata.version("langgraph")
        major, minor = (int(p) for p in version.split(".")[:2])
        self.assertGreaterEqual((major, minor), (1, 2))


def _walk(node, prefix=""):
    """Relative posix paths of every file under a Traversable, skipping __pycache__."""
    for child in node.iterdir():
        if child.name == "__pycache__":
            continue
        rel = prefix + child.name
        if child.is_dir():
            yield from _walk(child, rel + "/")
        else:
            yield rel


class PackagedRuntime(unittest.TestCase):
    def test_runtime_files_match_generator(self):
        expected = {
            p.relative_to(RUNTIME_DIR).as_posix()
            for p in load_generator().expected_outputs()
        }
        runtime = importlib.resources.files("vegapunk_langgraph").joinpath("runtime")
        found = set(_walk(runtime))
        self.assertEqual(len(expected), 22)
        self.assertEqual(
            found,
            expected,
            f"missing in package: {sorted(expected - found)}; "
            f"unexpected in package: {sorted(found - expected)}",
        )


if __name__ == "__main__":
    unittest.main()
