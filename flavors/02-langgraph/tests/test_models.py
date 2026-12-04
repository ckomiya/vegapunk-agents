# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Per-satellite model configuration: defaults, precedence, errors, TOML."""
from __future__ import annotations

import codecs
import json
import tempfile
import unittest
from pathlib import Path

from _common import RUNTIME_DIR
from vegapunk_langgraph import models
from vegapunk_langgraph.models import (
    DEFAULT_MODELS,
    SATELLITES,
    load_models_file,
    resolve_models,
)

SONNET = "anthropic:claude-sonnet-5-5"
HAIKU = "anthropic:claude-haiku-5-5"


class Defaults(unittest.TestCase):
    def test_default_values_literal(self):
        self.assertEqual(
            resolve_models(),
            {
                "punk-01-shaka": "anthropic:claude-sonnet-5-5",
                "punk-02-lilith": "anthropic:claude-sonnet-5-5",
                "punk-03-edison": "anthropic:claude-sonnet-5-5",
                "punk-04-pythagoras": "anthropic:claude-sonnet-5-5",
                "punk-05-atlas": "anthropic:claude-haiku-5-5",
                "punk-06-york": "anthropic:claude-haiku-5-5",
            },
        )

    def test_satellites_match_roles_json(self):
        roles = json.loads((RUNTIME_DIR / "roles.json").read_text("utf-8"))
        ids = [k for k in roles if k.startswith("punk-0")]
        self.assertEqual(sorted(ids), sorted(SATELLITES))
        self.assertEqual(set(DEFAULT_MODELS), set(SATELLITES))

    def test_result_is_a_copy(self):
        resolve_models()["punk-05-atlas"] = "x:y"
        self.assertEqual(DEFAULT_MODELS["punk-05-atlas"], HAIKU)


class Precedence(unittest.TestCase):
    def test_default_replaces_all(self):
        out = resolve_models(default="openai:gpt-x")
        self.assertEqual(set(out.values()), {"openai:gpt-x"})
        self.assertEqual(set(out), set(SATELLITES))

    def test_overrides_beat_default(self):
        out = resolve_models({"punk-02-lilith": "a:b"}, default="c:d")
        self.assertEqual(out["punk-02-lilith"], "a:b")
        self.assertEqual(out["punk-01-shaka"], "c:d")

    def test_overrides_beat_builtin(self):
        out = resolve_models({"punk-05-atlas": SONNET})
        self.assertEqual(out["punk-05-atlas"], SONNET)
        self.assertEqual(out["punk-06-york"], HAIKU)


class Errors(unittest.TestCase):
    def assertNeutral(self, ctx):
        msg = str(ctx.exception)
        self.assertNotIn("--", msg)
        return msg

    def test_unknown_satellite(self):
        with self.assertRaises(ValueError) as ctx:
            resolve_models({"punk-99-nobody": "a:b"})
        self.assertIn("unknown satellite 'punk-99-nobody'", self.assertNeutral(ctx))

    def test_empty_value(self):
        for bad in ("", "   "):
            with self.assertRaises(ValueError) as ctx:
                resolve_models({"punk-01-shaka": bad})
            self.assertIn("empty model value for 'punk-01-shaka'", self.assertNeutral(ctx))

    def test_non_text_value(self):
        for bad in (5, 1.5, ["anthropic:claude-sonnet-5-5"]):
            with self.assertRaises(ValueError) as ctx:
                resolve_models({"punk-01-shaka": bad})
            msg = self.assertNeutral(ctx)
            self.assertIn("'punk-01-shaka'", msg)
            self.assertIn("expected a text of the form 'provider:model'", msg)
            self.assertNotIn("empty", msg)

    def test_non_text_default(self):
        with self.assertRaises(ValueError) as ctx:
            resolve_models(default=7)
        msg = str(ctx.exception)
        self.assertIn("'default'", msg)
        self.assertIn("expected a text of the form 'provider:model'", msg)

    def test_empty_default(self):
        with self.assertRaises(ValueError) as ctx:
            resolve_models(default="")
        self.assertIn("empty model value for 'default'", self.assertNeutral(ctx))

    def test_missing_provider(self):
        for bad in (
            "claude-sonnet-5-5",
            ":x",
            "anthropic:",
            "anthropic: claude-sonnet-5-5",
            "anthropic:claude-sonnet-5-5 ",
            " anthropic:x",
            "any thing:x",
        ):
            with self.assertRaises(ValueError) as ctx:
                resolve_models({"punk-01-shaka": bad})
            msg = self.assertNeutral(ctx)
            self.assertIn("'punk-01-shaka'", msg)
            self.assertIn("expected the form 'provider:model'", msg)

    def test_model_may_contain_colon(self):
        for good in ("ollama:llama3.1:8b", "anthropic:claude-sonnet-5-5"):
            self.assertEqual(resolve_models({"punk-01-shaka": good})["punk-01-shaka"], good)
        self.assertEqual(
            set(resolve_models(default="ollama:llama3.1:8b").values()),
            {"ollama:llama3.1:8b"},
        )

    def test_invalid_default_shape(self):
        with self.assertRaises(ValueError) as ctx:
            resolve_models(default="no-provider")
        self.assertIn("expected the form 'provider:model'", str(ctx.exception))


class TomlFile(unittest.TestCase):
    def write(self, text: str) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "models.toml"
        path.write_text(text, encoding="utf-8")
        return path

    def test_valid(self):
        path = self.write(
            '[models]\ndefault = "openai:gpt-x"\n"punk-05-atlas" = "anthropic:claude-haiku-5-5"\n'
        )
        out = load_models_file(path)
        self.assertEqual(out["punk-05-atlas"], HAIKU)
        self.assertEqual(out["punk-01-shaka"], "openai:gpt-x")

    def test_utf8_bom_is_accepted(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "models.toml"
        path.write_bytes(codecs.BOM_UTF8 + b"[models]" + bytes([10]) + b'default = "openai:gpt-x"' + bytes([10]))
        self.assertEqual(load_models_file(path)["punk-01-shaka"], "openai:gpt-x")

    def test_empty_models_table_gives_defaults(self):
        self.assertEqual(load_models_file(self.write("[models]\n")), DEFAULT_MODELS)

    def test_colon_in_model_name(self):
        out = load_models_file(self.write('[models]\n"punk-01-shaka" = "ollama:llama3.1:8b"\n'))
        self.assertEqual(out["punk-01-shaka"], "ollama:llama3.1:8b")

    def test_missing_models_table(self):
        with self.assertRaises(ValueError) as ctx:
            load_models_file(self.write(""))
        self.assertIn("missing [models] table", str(ctx.exception))

    def test_top_level_default_is_unknown_key(self):
        with self.assertRaises(ValueError) as ctx:
            load_models_file(self.write('default = "a:b"\n'))
        self.assertIn("unknown top-level key 'default'", str(ctx.exception))

    def test_wrong_table_name(self):
        with self.assertRaises(ValueError) as ctx:
            load_models_file(self.write('[model]\n"punk-01-shaka" = "a:b"\n'))
        self.assertIn("unknown top-level key 'model'", str(ctx.exception))

    def test_extra_top_level_key(self):
        with self.assertRaises(ValueError) as ctx:
            load_models_file(self.write('[models]\ndefault = "a:b"\n[other]\nx = 1\n'))
        self.assertIn("unknown top-level key 'other'", str(ctx.exception))

    def test_unknown_key(self):
        with self.assertRaises(ValueError) as ctx:
            load_models_file(self.write('[models]\nbogus = "a:b"\n'))
        self.assertIn("unknown key 'bogus'", str(ctx.exception))

    def test_unknown_satellite_key_is_unknown_key(self):
        with self.assertRaises(ValueError):
            load_models_file(self.write('[models]\n"punk-07-x" = "a:b"\n'))

    def test_bad_value(self):
        with self.assertRaises(ValueError) as ctx:
            load_models_file(self.write('[models]\n"punk-01-shaka" = "claude-sonnet-5-5"\n'))
        self.assertIn("expected the form 'provider:model'", str(ctx.exception))

    def test_empty_value(self):
        with self.assertRaises(ValueError):
            load_models_file(self.write('[models]\n"punk-01-shaka" = ""\n'))

    def test_non_text_values(self):
        for line in ('"punk-01-shaka" = 5', '"punk-01-shaka" = ["a:b"]', "default = 3"):
            with self.assertRaises(ValueError) as ctx:
                load_models_file(self.write(f"[models]\n{line}\n"))
            msg = str(ctx.exception)
            self.assertIn("expected a text of the form 'provider:model'", msg)
            self.assertNotIn("empty", msg)

    def test_no_langchain_import(self):
        self.assertFalse(hasattr(models, "langchain"))


if __name__ == "__main__":
    unittest.main()
