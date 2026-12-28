<!--
SPDX-License-Identifier: Apache-2.0
Copyright 2026 Christian Gonzales Komiya
-->

# Flavor 02 — LangGraph

Implements the `core/` spec of vegapunk-agents (a **Multi-Agent Architecture Pattern (and Conceptual Framework)**) as a LangGraph state graph, with Punk Records as the shared memory. Self-contained: its own README and `pyproject.toml` live in this folder, and it has no imports from or references to `examples/`.

## Status

Released in 0.5.0. It runs end to end with real models and has measured runs, from short Standard missions to two full Startup Validator runs (L1 and L2, the second with a rework), plus a rework smoke test and a comparison with a single agent; see [Measured runs](#measured-runs). The comparison with flavor 01 is pending.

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

**Rework.** At the `ops_not_ready` pause (York set `ready_to_close` to false) the valid decisions are `rework`, `close`, `incomplete` and `abort`. Type `rework` at `decision>` to send the work back from OPERATIONS to Atlas for another pass; the prompt then asks for an optional note, and an empty one writes none. A note is saved as a record of Stella and reaches Atlas together with York's `ops_log`. The number of rework cycles is capped by `--max-rework-cycles N`; when it is not given, the default of `core/` applies (1). With `0` the decision is not offered and the pause only allows `close`, `incomplete` or `abort`. When the cap is used up, `rework` is no longer offered. `status` shows `rework cycles: <used>/<cap>`.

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
- **`punk-05-atlas`**: reads, lists and writes files inside the workspace (never in `.vegapunk/` or the mission folder); it can overwrite only files it wrote earlier in the same mission. `write_file` takes `/` as the separator and rejects any backslash, on all platforms: on Windows this includes absolute paths written with backslashes, so use relative paths. `read_file` reports `does not exist` for a missing file. It also has `delete_file(path)`, which Atlas alone is offered. It deletes a single file, only if Atlas wrote it earlier in this mission (it uses the same check as overwriting). It refuses folders, missing files, files that existed before, files written by another satellite or in another mission, and paths outside the workspace. Deletions are traced in `tools/` like writes, do not count in the limit of 50 files per mission, and a path Atlas deleted may be written again.
- **`punk-06-york`**: only reads and lists files, inside the workspace.

The other satellites have no tools.

## Files of a mission

`punk-records.json`, `events.jsonl`, `engine.json`, `contexts/`, `drafts/` and `search-ledger/` (the search budget), plus two folders that are not records: `tools/` (what the satellites' tools did) and `usage/` (the token usage logged per satellite call, which `status` totals). Each line of `usage/` also has `stop_reason`: why the model stopped, exactly as the provider reports it (Anthropic's `stop_reason` or the `finish_reason` of OpenAI-compatible providers), or `null` if it reports none. It is not normalized, not totaled and not shown by `status`; a value such as `max_tokens` or `length` marks a reply that was cut off. Lines written before this field existed are still read. As before, a call whose model reports no usage writes no line, so it has no `stop_reason` either. Stella's notes and reasons are kept inside the records.

When a satellite's reply stops with `max_tokens` or `length`, `run` and `resume` print one line on stderr (the mission goes on):

```
warning: <satellite> (invocation <number>) stopped with stop_reason=<max_tokens|length>; its reply may be truncated
```

## Final report and final correction

When a mission ends, in any final state, `run` and `resume` write `deliverable.md` in the mission folder and print its path.

Without Atlas (Light and Standard), nobody would apply the points that Shaka's `APPROVED` verdict lists under "Apply at execution". Since specification 0.6.0 Edison does it in a *final correction*: after the verdict (and after the approval, if there is one) it writes one `revision` with those points applied. No satellite reviews it again. If there is an approval pause, the CLI says that approving starts the correction, that the approval covers the verdict and not the corrected text, and that you will see the text at the end. At the end the CLI prints the corrected text as it is, and `answer.md` holds the same text and nothing else. If the verdict has that section but no points could be read from it, the CLI warns you (at the approval, at the end and in `status`) and the mission continues without a correction. Full missions are unchanged: Atlas applies the points.

**Test coverage.** The final correction is covered only by tests with fake models. It has not been run with any real model, so no measured run backs it.

## Deliberate differences from flavor 01

- The context of a satellite goes inside its message, not in a file it has to open.
- York is read-only.
- Atlas has no shell (no Bash).
- It does not open web pages yet: Pythagoras works from search results (title, URL and snippet).
- The search budget fails closed.
- `abort` requires a reason.
- The pause after a double satellite failure lives only in memory, as in flavor 01.

## Measured runs

Dates are local dates in Lima. Unless a row says otherwise, the models are the defaults (Claude Sonnet 5.5 for `punk-01-shaka` to `punk-04-pythagoras`, Claude Haiku 5.5 for `punk-05-atlas` and `punk-06-york`).

| Date | Mission | Models | Result | Tokens |
|---|---|---|---|---|
| 2026-12-04 | Short Standard mission | DeepSeek | completed | 44,480 |
| 2026-12-04 | Short Standard mission | Claude Haiku 5.5 for all satellites | completed; the search budget denied a third search | 75,421 |
| 2026-12-05 | Startup Validator, trimmed | defaults | first run: rejected by Shaka at the iteration limit (inconclusive) | 143,849 |
| 2026-12-05 | Startup Validator, trimmed | defaults | second run: completed, passed 9 of 9 criteria | 257,246 |
| 2026-12-07 | Startup Validator, unchanged (L1) | defaults | completed, but fails 1 of 8 criteria | 832,734 |
| 2026-12-08 | Rework smoke test, resumed from L1 | defaults | completed with `close` after one rework; passed 8 of 8 criteria | 224,609 (the cycle only) |
| 2026-12-09 | Startup Validator, unchanged (L2) | defaults | completed after one rework; passes 8 of 8 criteria | 941,128 |

**Short Standard mission (2026-12-04).** The goal was "Pick a naming scheme for the files in a shared team folder.", with 1 iteration, 1 research round and a search limit of 2. It ran twice. With DeepSeek the mission completed and used 44,480 tokens. With Claude Haiku 5.5 for all satellites it completed and used 75,421 tokens, and the search budget denied a third search: the first denial seen in a real run.

**Startup Validator, trimmed (2026-12-05).** The same goal as the Startup Validator demo, in full mode with `max_iterations` 2, `research_rounds` 1 and a search limit of 2. The criteria were fixed before running, and so was a repeat rule: a rejection at the iteration limit counts as inconclusive. The first run was rejected by Shaka at the iteration limit after a grounded critique by Lilith (a legitimate rejection, so it was repeated) and used 143,849 tokens. The second run completed and passed all 9 criteria: Atlas wrote exactly the two deliverables at the first attempt, York read them and set `ready_to_close` to true. It used 257,246 tokens.

**Startup Validator, unchanged (L1, 2026-12-07).** The demo as it is in the repository: full mode, 3 iterations, 2 research rounds and 6 searches per round. It was measured against the same 8 criteria as flavor 01's P13 run (see [Measured runs](../01-claude-code/README.md#measured-runs) in the flavor 01 README), fixed before running, with two independent measuring scripts written before the run (they are not in the repository). Both agree: the run fails 1 of 8 criteria, and 7 pass. The mission completed; both rounds used 6 of 6 searches and none was denied; the citation check (rules R1–R4) found no violations. The failed criterion is the one about the files: Atlas wrote a third file, a note it created by mistake and, with no delete tool at that time, could only relabel; it said so in its record. York read all the files, answered the 5 "Apply at execution" points and set `ready_to_close` to false, naming three real defects: the extra file, a threshold stated as 30 and as 40 requests, and four thresholds without a stated basis. The run used 832,734 tokens in 28 model calls, 42% of them by Atlas, mostly in rewrites, with no prompt caching. At that time the `ops_not_ready` pause only allowed `close`, `incomplete` or `abort`, so the mission was closed; flavor 01's P13 showed the same design limit. Sending work back to Atlas and a delete tool were added afterwards (see the rework smoke test below).

**Rework smoke test (2026-12-08).** One run with real models (Claude Haiku 5.5 for Atlas and York), rework with no note. It resumed the finished L1 mission cut back to its `ops_not_ready` pause, so it is not a new full run. Eight criteria were fixed before running; it passed 8 of 8, checked by a script (not in the repository) and by manual review. Atlas deleted its extra file with `delete_file` and rewrote `experiment-plan.md`. York still said `ready_to_close` false (3 reasons down to 2, one of them a defect it had not named before). The second pause offered `close`, `incomplete` and `abort`, and the mission closed with `close`. The cycle used 224,609 tokens (Atlas 145,666; York 78,943). The 30 vs 40 requests inconsistency stayed: it comes from the approved verdict. It ran on commit `1768c60`, so the missing-file message, the backslash rejection and the stderr warning have not been exercised with a real model.

**Startup Validator, unchanged, with rework (L2, 2026-12-09).** One run of the full demo, with the rework cycle available. The criterion was fixed before running: the same 8 points as L1, counted with rework in mind (each activation is counted separately, and "not measured" never counts as "passes"). Two independent measuring scripts agree on all 8 points: it passes 8 of 8 (L1 failed 1 of 8). There was one rework decision, with no note: York's first pass said `ready_to_close` false and the second said true. Before the rework, criterion C2 (the files) failed on the first pass, because Atlas had written an extra file; this is descriptive and outside the overall result. The run made 29 model calls and used 941,128 tokens. Atlas and York ran on Claude Haiku 5.5; Shaka, Lilith, Edison and Pythagoras on Claude Sonnet 5.5. The searches used 12 (6 + 6), none was denied, and all 16 cited URLs are backed by the searches of the run. Two replies ended with `max_tokens` (Atlas and York, the first call of an activation, at 8192 output tokens). The mission completed; it was not checked whether the truncation affected the text of any file.

**Comparison with a single agent (2026-12-09).** 3 runs against 1, different models and search budget layout, quality not measured, one task. The single agent had the same goal and the same three factual criteria as the team prompt except York's, no system prompt, Claude Sonnet 5.5 through the API, 12 searches and the same tool harness. The criterion was fixed before running: S1 only the two files; S2 eight sections in order; S3 three experiments with 5 fields each; S4 costs add up to at most 500; S5 every cited URL appears in the searches of that run. Two attempts with `max_tokens` 8192 were invalid because of truncation and left no output files. After seeing that, only `max_tokens` was amended, to 16384 (declared here), and 3 runs were made. Their results:

| Run | S1 | S2 | S3 | S4 | S5 | Tokens | Calls |
|---|---|---|---|---|---|---|---|
| Single agent, run 1 | passes | passes | passes | passes | passes | 82,577 | 7 |
| Single agent, run 2 | passes | passes | passes | passes | passes | 142,225 | 8 |
| Single agent, run 3 | passes | passes | passes | not measured | fails | 110,669 | 7 |

In run 3, S4 was not measured because the script could not read the costs (read by hand they add up to 400, within the cap), and S5 failed because 1 of 9 cited URLs had no backing in the searches (the root of a site). The team, measured with the same scripts: S1 and S2 pass; S5 passes (16 of 16); S3 fails because the script detected no experiment (the headings are E1, E2 and E3), and S4 is not measured for the same reason. Read by hand, the team plan has 3 experiments with 5 fields each and costs that add up to 390 (490 with the reserve). The measured result is the one above; the hand reading is given separately. Descriptive only: the team's report and plan have 1176 and 1074 words; the single agent's, 1686 to 1834 and 926 to 1080.

**Limits.**

- L1 is one run, and each of the other configurations was run once or twice. They show that the chain works, not how often, and not the quality of the content.
- L2 and the comparison cover one task and one run of the team. The team used about 8 times the tokens of the single agent. There is no winner and no general conclusion. That the rework passes does not show that it improves quality, and `completed` does not mean defect free.
- The token figure of L1 is not comparable with flavor 01's P13 (7,055,516 tokens). The gap comes mostly from Claude Code's base context and flavor 01's LLM engine, so it is not evidence that the pattern is cheaper.
- The search engine differs: flavor 02 uses `ddgs` and flavor 01 uses WebSearch.
- The single-agent comparison uses different models (the team's Atlas and York run on Claude Haiku 5.5) and a different layout of the search budget (6 + 6 in two rounds against 12 at once), but the same search engine (`ddgs`), so it is not like for like.
- The two measuring scripts of L1 are not in the repository, so the measurement cannot be repeated from it.

## Known limitations

- `ddgs` sometimes returns "no results" for a valid query. The search retries it at once, up to 3 attempts in total, without using more budget; if all fail, the result is empty.
- No prompt caching.
- Rework corrects execution defects, not defects of the approved plan; `completed` does not mean defect free. With the cap used up, Stella can only close, mark the mission incomplete or abort.
- In both rework smoke tests York's second check named defects its first had not, and it was not checked whether they were already there or came from the rewrite; the two verdicts (false in flavor 02, true in flavor 01) come from different missions and are not comparable.
- There is one rework run per flavor and no comparison with and without rework, so nothing is claimed about whether it improves quality.
- On Windows, `write_file` rejects any path with a backslash, including absolute paths; use relative paths with `/`.
- `delete_file` trusts the trace in `tools/`: a path Atlas wrote and deleted counts as written by Atlas for the rest of the mission.
- Measured results are in [Measured runs](#measured-runs); the comparison with flavor 01 is still pending.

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
