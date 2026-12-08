<!--
SPDX-License-Identifier: Apache-2.0
Copyright 2026 Christian Gonzales Komiya
-->

# Flavor 02 — LangGraph

Implements the `core/` spec of vegapunk-agents (a **Multi-Agent Architecture Pattern (and Conceptual Framework)**) as a LangGraph state graph, with Punk Records as the shared memory. Self-contained: its own README and `pyproject.toml` live in this folder, and it has no imports from or references to `examples/`.

## Status

In development; runs end to end with real models — short Standard missions were run on DeepSeek and Claude Haiku; not released; the measured comparison with flavor 01 is pending.

## What it is

A LangGraph graph with one node per satellite (`punk-01-shaka` … `punk-06-york`) plus one node for Stella, the human orchestrator. A routing function reads Punk Records and sends the mission to the next node. The transitions themselves are decided by `punk_core` (the same deterministic layer flavor 01 uses), not by the graph or by a model. Each satellite can use a different model.

The `vegapunk_langgraph/runtime/` folder is GENERATED (the shared `punk_core`, the role table, the JSON schemas and the prompts, copied from `flavors/_shared/` and `core/`). Never edit it by hand.

## Install

Python 3.12 or newer. Use a virtual environment, then from the repository root:

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate         # Linux/macOS
pip install -e "flavors/02-langgraph[anthropic]"   # Claude models
pip install -e "flavors/02-langgraph[deepseek]"    # DeepSeek models
```

API keys are read only from environment variables, never from files: `ANTHROPIC_API_KEY` and `DEEPSEEK_API_KEY`.

## Run

`vegapunk-lg` has three commands.

```bash
# create a mission and run it
vegapunk-lg run --workspace ./ws --goal-file goal.md --mode standard --models models.toml

# continue a mission from its folder (also after a pause or Ctrl+C)
vegapunk-lg resume --workspace ./ws --mission-dir ./ws/.vegapunk/missions/<id> --models models.toml

# phase, state, next step and token usage
vegapunk-lg status --mission-dir ./ws/.vegapunk/missions/<id>
```

Missions live in `<workspace>/.vegapunk/missions/<id>` (add `.vegapunk/` to your `.gitignore`). `run` takes `--mode` (`light`, `standard` or `full`) and options such as `--constraint`, `--done-criterion`, `--roster`, `--max-iterations`, `--research-rounds`, `--search-limit`, `--draft-words` and `--hitl-after-verdict`; see `vegapunk-lg run --help`.

**Stella's pauses.** When the mission needs a human decision, the command prints the pause (for an approval, the record and its sources), lists the valid decisions and asks for one at `decision>`. Some decisions ask for a note or a reason (`abort` and `incomplete` require a reason). Pressing Ctrl+C, or the end of the input, pauses the mission and exits with code 130.

**Resuming.** The disk is the truth: `resume` starts a new process from the mission folder and nothing is kept in memory between processes. After Ctrl+C, run the `Resume with:` line the command printed. Exit codes of `run` and `resume`: 0 the mission completed, 3 it ended failed, aborted or incomplete (the line `Mission <state>.` says which), 1 error during the run, 2 bad usage or setup, 130 paused. `status` always returns 0, whatever the state of the mission.

## Models

One model per satellite, written as `provider:model`. Defaults: `anthropic:claude-sonnet-5-5` for `punk-01-shaka` to `punk-04-pythagoras`, and `anthropic:claude-haiku-5-5` for `punk-05-atlas` and `punk-06-york`.

A TOML file overrides them with `--models`. `default` replaces the model of all six satellites; a satellite key wins over `default`. Any other key is an error. A leading UTF-8 BOM is accepted.

```toml
[models]
default = "deepseek:deepseek-chat"
```

For Claude no file is needed: those are the default values.

A value is `provider:model`: the provider is what comes before the first `:`, and the model name is everything after it and may contain `:`. Both must be non-empty, with no spaces at the start or end. `anthropic` and `deepseek` have their own extras; other providers need the `providers` extra plus that provider's LangChain package.

## Tools

- **`punk-04-pythagoras`**: `web_search` (through `ddgs`). The budget is per research round, shared by all of Pythagoras's calls in that round (`--search-limit`); calls beyond it are denied.
- **`punk-05-atlas`**: reads, lists and writes files inside the workspace (never in `.vegapunk/` or the mission folder); it can overwrite only files it wrote earlier in the same mission.
- **`punk-06-york`**: only reads and lists files, inside the workspace.

The other satellites have no tools.

## Files of a mission

`punk-records.json`, `events.jsonl`, `engine.json`, `contexts/`, `drafts/` and `search-ledger/` (the search budget), plus two folders that are not records: `tools/` (what the satellites' tools did) and `usage/` (the token usage logged per satellite call, which `status` totals). Stella's notes and reasons are kept inside the records.

## Deliberate differences from flavor 01

- The context of a satellite goes inside its message, not in a file it has to open.
- York is read-only.
- Atlas has no shell (no Bash).
- There is no final report file (`deliverable.md`) yet; use `status`.
- It does not open web pages yet: Pythagoras works from search results (title, URL and snippet).
- The search budget fails closed.
- `abort` requires a reason.
- The pause after a double satellite failure lives only in memory, as in flavor 01.

## Known limitations

- `ddgs` sometimes returns "no results" for a valid query. The search retries it at once, up to 3 attempts in total, without using more budget; if all fail, the result is empty.
- No prompt caching.
- Measured results (cost, tokens, quality against flavor 01) are pending.

## Tests

From the repository root, with the package installed:

```bash
python -m unittest discover -s flavors/02-langgraph/tests -v
```

The tests need no network access and no API key. Check that the generated runtime is up to date:

```bash
python flavors/02-langgraph/tools/generate_runtime.py --check
```

Change `core/` or `flavors/_shared/punk_core/` first, then regenerate with `generate_runtime.py`.
