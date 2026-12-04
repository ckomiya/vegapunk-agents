# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Model selection per satellite.

Values are strings of the form ``provider:model``. This module only validates
and resolves them; it does not import LangChain or instantiate any model.
"""
from __future__ import annotations

import codecs
import tomllib
from collections.abc import Mapping
from pathlib import Path

SATELLITES = (
    "punk-01-shaka",
    "punk-02-lilith",
    "punk-03-edison",
    "punk-04-pythagoras",
    "punk-05-atlas",
    "punk-06-york",
)

DEFAULT_MODELS = {
    "punk-01-shaka": "anthropic:claude-sonnet-5-5",
    "punk-02-lilith": "anthropic:claude-sonnet-5-5",
    "punk-03-edison": "anthropic:claude-sonnet-5-5",
    "punk-04-pythagoras": "anthropic:claude-sonnet-5-5",
    "punk-05-atlas": "anthropic:claude-haiku-5-5",
    "punk-06-york": "anthropic:claude-haiku-5-5",
}

_DEFAULT_KEY = "default"


def _check_value(label: str, value: object) -> str:
    if not isinstance(value, str):
        raise ValueError(
            f"invalid model value for {label!r}: "
            "expected a text of the form 'provider:model'"
        )
    if not value.strip():
        raise ValueError(f"empty model value for {label!r}")
    provider, sep, model = value.partition(":")
    if (
        not sep
        or not provider
        or not model
        or value != value.strip()
        or model != model.strip()
        or provider != provider.strip()
        or any(ch.isspace() for ch in provider)
    ):
        raise ValueError(
            f"invalid model value {value!r} for {label!r}: "
            "expected the form 'provider:model' (provider before the first ':', "
            "no surrounding spaces)"
        )
    return value


def resolve_models(
    overrides: Mapping[str, str] | None = None,
    default: str | None = None,
) -> dict[str, str]:
    """Return the model of each of the six satellites.

    ``default`` replaces every built-in default; ``overrides`` wins over it.
    """
    models = dict(DEFAULT_MODELS)
    if default is not None:
        _check_value(_DEFAULT_KEY, default)
        models = {sat: default for sat in SATELLITES}
    for sat, value in (overrides or {}).items():
        if sat not in SATELLITES:
            raise ValueError(f"unknown satellite {sat!r}")
        models[sat] = _check_value(sat, value)
    return models


def load_models_file(path: str | Path) -> dict[str, str]:
    """Read a TOML file with a ``[models]`` table and resolve it.

    Keys: optional ``default`` plus one key per satellite id.
    """
    raw = Path(path).read_bytes()
    if raw.startswith(codecs.BOM_UTF8):  # a UTF-8 BOM (e.g. from Windows editors) is not valid TOML
        raw = raw[3:]
    data = tomllib.loads(raw.decode("utf-8"))
    for key in data:
        if key != "models":
            raise ValueError(f"unknown top-level key {key!r}")
    if "models" not in data:
        raise ValueError("missing [models] table")
    table = data["models"]
    if not isinstance(table, dict):
        raise ValueError("'models' must be a table")
    default = None
    overrides: dict[str, str] = {}
    for key, value in table.items():
        if key == _DEFAULT_KEY:
            default = value
        elif key in SATELLITES:
            overrides[key] = value
        else:
            raise ValueError(f"unknown key {key!r} in [models]")
    return resolve_models(overrides, default)


def make_model(spec: str, *, max_tokens: int = 8192, **kwargs):
    """Build the chat model for ``provider:model`` and wrap it as a ``ChatModel``.

    Imports are lazy. No key is read here: LangChain takes it from the environment
    (``ANTHROPIC_API_KEY``, ``DEEPSEEK_API_KEY``). Extra ``kwargs`` go to the LangChain class.
    """
    from vegapunk_langgraph.lc_adapter import LangChainChatModel

    _check_value("spec", spec)
    provider, _, name = spec.partition(":")
    if provider == "anthropic":
        try:
            from langchain_anthropic import ChatAnthropic
        except ImportError as exc:
            raise ImportError(
                "the 'anthropic' provider needs the optional extra: pip install 'vegapunk-langgraph[anthropic]'"
            ) from exc
        return LangChainChatModel(ChatAnthropic(model=name, max_tokens=max_tokens, **kwargs))
    if provider == "deepseek":
        try:
            from langchain_deepseek import ChatDeepSeek
        except ImportError as exc:
            raise ImportError(
                "the 'deepseek' provider needs the optional extra: pip install 'vegapunk-langgraph[deepseek]'"
            ) from exc
        return LangChainChatModel(ChatDeepSeek(model=name, max_tokens=max_tokens, **kwargs))
    try:
        from langchain.chat_models import init_chat_model
    except ImportError as exc:
        raise ImportError(
            f"provider {provider!r} needs the optional extra: pip install 'vegapunk-langgraph[providers]' "
            "plus that provider's own langchain package"
        ) from exc
    return LangChainChatModel(init_chat_model(spec, max_tokens=max_tokens, **kwargs))
