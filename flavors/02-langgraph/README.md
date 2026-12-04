<!--
SPDX-License-Identifier: Apache-2.0
Copyright 2026 Christian Gonzales Komiya
-->

# Flavor 02 — LangGraph

Will implement the `core/` spec of vegapunk-agents (a **Multi-Agent Architecture Pattern (and Conceptual Framework)**) as a LangGraph state graph, with Punk Records as the shared memory.

- **Status:** In development; not released and not usable yet. There is no graph, no CLI and no way to run a mission with this flavor today.
- **What it will be:** the six satellites (`punk-01-shaka` … `punk-06-york`) as graph nodes that load the prompts of `core/`, supervised by the human orchestrator (Stella), on top of the same deterministic Punk Records layer as flavor 01. Each satellite will be able to use a different model.
- Self-contained: its own README and `pyproject.toml` live in this folder. It must stay use-case agnostic: no imports from or references to `examples/`.

## What it contains today

- **Generated runtime** (`vegapunk_langgraph/runtime/`): the shared `punk_core` package, the role table (`roles.json`), the JSON schemas and the prompts, copied from `flavors/_shared/` and `core/`. Do not edit it by hand.
- **Model configuration** (`vegapunk_langgraph/models.py`): one model per satellite, written as `provider:model`. Built-in defaults, overrides and a TOML loader. It only validates and resolves names; it does not import LangChain or create any model yet.
- **Packaging** (`pyproject.toml`): the package `vegapunk-langgraph` (version `0.5.0.dev0`, Python 3.12 or newer), depending on `langgraph` and `jsonschema`, with the optional extra `anthropic` (`langchain-anthropic`). The whole `runtime/` folder is shipped as package data.
- **Tests** (`tests/`): runtime sync, headers, model configuration, and an offline LangGraph smoke test.

## Regenerate and check the runtime

From the repository root:

```bash
python flavors/02-langgraph/tools/generate_runtime.py          # regenerate
python flavors/02-langgraph/tools/generate_runtime.py --check  # verify it is up to date
```

Change `core/` or `flavors/_shared/punk_core/` first, then regenerate; never edit `vegapunk_langgraph/runtime/`.

## Run the tests

Use a virtual environment (for example `python -m venv .venv`), then from the repository root:

```bash
pip install -e flavors/02-langgraph
python -m unittest discover -s flavors/02-langgraph/tests -v
```

The tests need no network access and no API key.

## Model configuration

Defaults: `anthropic:claude-sonnet-5-5` for `punk-01-shaka` to `punk-04-pythagoras`, and `anthropic:claude-haiku-5-5` for `punk-05-atlas` and `punk-06-york`.

A TOML file overrides them. `default` replaces the model of all six satellites; a satellite key wins over `default`. Any other key is an error.

```toml
[models]
default = "anthropic:claude-sonnet-5-5"
"punk-05-atlas" = "anthropic:claude-haiku-5-5"
"punk-06-york" = "anthropic:claude-haiku-5-5"
```

```python
from vegapunk_langgraph.models import load_models_file

models = load_models_file("models.toml")  # {"punk-01-shaka": "anthropic:...", ...}
```

A value is `provider:model`: the provider is what comes before the first `:`, and the model name is everything after it and may contain `:` (for example `ollama:llama3.1:8b`). Both must be non-empty, with no spaces at the start or end; the provider has no spaces inside.
