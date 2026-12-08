<!--
SPDX-License-Identifier: Apache-2.0
Copyright 2026 Christian Gonzales Komiya
-->
# Startup Validator

A demo that applies the Vegapunk pattern, a **Multi-Agent Architecture Pattern (and Conceptual Framework)**, to validating a startup idea: six biased specialists share one memory and a human decides.

**Status:** Tested end to end with flavor 01 (Claude Code) in full mode; see [What to expect](#what-to-expect). Flavor 02 (LangGraph) runs it through [run_flavor_02.py](run_flavor_02.py) and has one measured full run, which fails 1 of 8 criteria; see [Run with flavor 02](#run-with-flavor-02) and the flavor 02 [Measured runs](../../flavors/02-langgraph/README.md#measured-runs).

## The sample idea

A mobile app where neighbors rent each other household tools they rarely use, with pickup on foot, launching in one district of Lima, Peru.
The idea is fictional, chosen so that public evidence exists and the satellites have real trade-offs to argue about.

## Files

| File | Purpose |
|---|---|
| [mission-template.md](mission-template.md) | Template with `{{IDEA}}` and `{{FOUNDER_CONSTRAINTS}}` slots, for any flavor |
| [sample-mission.md](sample-mission.md) | The template filled in with the sample idea: goal block to paste, plus engine settings |
| [deliverables.md](deliverables.md) | What each satellite produces; exact sections of both output files; York's checklist |

## How to run it

| Flavor | How |
|---|---|
| `01-claude-code` | Copy `.claude/` as described in the [flavor README](../../flavors/01-claude-code/README.md), run `/vegapunk`, paste the goal block of `sample-mission.md` as written, say "search limit 6, draft limit 500", choose full mode, and answer 2 when the engine asks for `research_rounds`. |
| `02-langgraph` | Run `run_flavor_02.py` with a workspace folder; it reads the mission file and starts `vegapunk-lg`. See [Run with flavor 02](#run-with-flavor-02). |
| `03-crewai` | Coming in later phases. |
| `04-anthropic-sdk` | Coming in later phases. |

The default `research_rounds` is 1; the v0.3.0 run cited in [Cost](#cost) (P11) was made with 2.

Search differs per flavor: flavor 01 uses Claude Code's built-in web search; flavor 02 uses `ddgs` (no API key), retries a search that comes back empty, and does not open pages: Pythagoras works from the title, URL and snippet of each result. Results and costs can differ between flavors.

## Run with flavor 02

Requirements:

- Install flavor 02 as its [README](../../flavors/02-langgraph/README.md#install) describes, so that the `vegapunk-lg` command is on your path.
- Set `ANTHROPIC_API_KEY` in the environment. By default `punk-01-shaka` to `punk-04-pythagoras` use Claude Sonnet 5.5 and `punk-05-atlas` and `punk-06-york` use Claude Haiku 5.5. To use other models, write a TOML file as the [flavor README](../../flavors/02-langgraph/README.md#models) explains and pass it with `--models`.

What `run_flavor_02.py` does (Python 3.12 or newer, standard library only):

1. Reads the mission file and splits its first fenced block the way the flavor 01 engine does: the goal starts at the `Outcome:` line and stops before `Constraints:`; the bullets under `Constraints:` and `Done-criteria:` become the constraints and the done-criteria; the `- Mode ...` line gives the mode, `max_iterations`, `research_rounds`, search limit and draft limit. It stops with exit code 2 if a heading is missing, a section is empty, a `{{...}}` slot is still there or a setting is missing.
2. Refuses to start (exit code 2) if `<workspace>/startup-validator-output` exists and is not empty.
3. Writes the goal to `<workspace>/.vegapunk/goal-<UTC date and time>.txt` and runs `vegapunk-lg run` with it. The script returns the exit code of `vegapunk-lg`: 0 completed, 3 failed, aborted or incomplete, 130 paused (see [Run](../../flavors/02-langgraph/README.md#run)).

Try it first with `--dry-run`, which prints the goal, the lists and the command and writes nothing. The folder given to `--workspace` is created by the run if it does not exist.

PowerShell:

```powershell
python examples/startup-validator/run_flavor_02.py --workspace ./ws --dry-run
python examples/startup-validator/run_flavor_02.py --workspace ./ws
```

bash:

```bash
python examples/startup-validator/run_flavor_02.py --workspace ./ws --dry-run
python examples/startup-validator/run_flavor_02.py --workspace ./ws
```

Add `--models models.toml` to use your own models, `--mission-id NAME` to name the mission folder, or `--vegapunk-lg PATH` if the command is not on your path.

- **Where the files go:** Atlas writes `validation-report.md` and `experiment-plan.md` in `<workspace>/startup-validator-output/`. The mission itself lives in `<workspace>/.vegapunk/missions/<id>`; add `.vegapunk/` to your `.gitignore`.
- **Stella's pauses:** when the mission needs a decision (approval before execution, a refusal, a failed satellite, York reporting that the files are not ready to close), the terminal prints it and asks at `decision>`. When York reports that the mission is not ready to close, the terminal prints York's operations record and the valid decisions: `close`, `incomplete` or `abort`. `incomplete` and `abort` ask for a reason. Check the files yourself before choosing. Ctrl+C or the end of the input pauses the mission and exits with code 130.
- **Resuming:** `vegapunk-lg resume --workspace W --mission-dir <mission folder>`, where `W` is the same workspace and the mission folder is the one `vegapunk-lg` printed when it created the mission.
- **Progress:** `vegapunk-lg status --mission-dir <mission folder>` prints the phase, the state, the next step and the token usage. Flavor 02 does not write a `deliverable.md` report.
- **Your own idea:** copy [mission-template.md](mission-template.md), fill in the two slots and pass the copy with `--mission path/to/your-mission.md`.

## What success looks like

- `./startup-validator-output/validation-report.md` has the 8 required sections, and every factual claim has a source or is marked as an estimate.
- `./startup-validator-output/experiment-plan.md` has 3 experiments with hypothesis, method, cost, duration and success threshold, all within the founder's budget.
- York's operations record (type ops_log, in Punk Records, not a file) confirms that validation-report.md and experiment-plan.md exist and have every required section, and lists any other file left in ./startup-validator-output/ as extra.
- The verdict's reasoning cites findings and addresses every blocking critique.

## What to expect

This section describes runs with flavor 01. Flavor 02 has one measured full run of this demo, which completed but fails 1 of 8 criteria: Atlas wrote a third file by mistake and could not delete it, and York reported the mission as not ready, so a human closed it. See [Measured runs](../../flavors/02-langgraph/README.md#measured-runs). It is one run, so it does not say how often flavor 02 behaves like this.

- **Why 3 iterations:** in full mode Lilith often blocks the first revisions. In one of our three runs with 2 iterations, Shaka rejected the plan at the iteration limit because a blocking critique was still open; in a fourth run with 3 iterations the third critique was resolved and the run reached execution. Three iterations gives more headroom. An extra iteration adds critique and revision calls; its cost was not measured separately.
- **Atlas may stop and ask for a decision:** Atlas can still stop and ask for a decision when the approved plan defers verification checks (prices, legal rules) to the founder and Atlas has no web tools.
  - Before v0.3.1, Atlas and York could read the engine's "only the JSON array" instruction as a ban on using their tools; v0.3.1 fixes the wording.
- **The recommended note:** for the founder-checks pause, you can write: "The checks in the plan are founder steps, not preconditions for writing. Write both files now and mark every unverified figure as an estimate, saying what it rests on." In an isolated test, a note in English or in Spanish did not raise how often Atlas wrote the files (2 of 5 attempts each, the same as with no note; small sample), so treat the note as a way to resolve the founder-checks pause, not as a fix for the old JSON misreading.
- **York's verdict:** York verifies structure and consistency against the approved plan (sections present, exactly two files, additions not in the plan). It does not verify facts on the web.
- **York may say the mission is not ready:** York can report `Ready to close: No`; in P11 (v0.3.0) it did so without opening the files. The engine then pauses with `ops_not_ready` and you decide: close, incomplete or abort. Check the files yourself before choosing.
- **Empty output folder:** before each run, `./startup-validator-output/` must be empty. The engine will stop and ask if old files are there.
- **Deliverables:** in runs P5 and P9 the result was a validation report with a low-confidence recommendation and a 3-experiment plan. P10 ended without deliverables (Atlas refused). P11 wrote both files, with a 3-experiment plan and a total budget within the founder's limit; York's ops_log records that total from the approved plan, because York did not open the files. The facts the satellites could not verify are labelled "Unverified" or "Estimate" in the report.

## Running it on your own idea

Fill in the goal block of `mission-template.md`. With flavor 01, paste it into the engine as written and give the settings listed there; with flavor 02, pass the file to `run_flavor_02.py` (see [Run with flavor 02](#run-with-flavor-02)).
Mission folders (`.vegapunk/`) and `./startup-validator-output/` stay local if you add them to `.gitignore`; nothing is published unless you share it.

## Cost

The figures below are for flavor 01. Flavor 02 has one measured full run of this demo (L1, in its [Measured runs](../../flavors/02-langgraph/README.md#measured-runs)): 832,734 tokens in 28 model calls, with no prompt caching; Atlas used 42% of them, mostly in rewrites. This figure is not comparable with flavor 01's: P13 used 7,055,516 tokens, but the gap comes mostly from Claude Code's base context and flavor 01's LLM engine, so it is not evidence that the pattern is cheaper. The search engine also differs (`ddgs` against WebSearch). It is one run, and no cost in money is published for it.

A complete run with the flavor 01 engine used 5,699,992 tokens in a completed run (P11, v0.3.0: 1 of 3 iterations, no retries), and the engine accounted for 64.8% of its cost. An earlier one (P9, v0.2.0: 3 of 3 iterations) used 6,354,227 tokens; usage varies between runs. Costs in money depend on the price and model at the time and are not published; `tools/measure_mission.py` in flavor 01 computes them locally. The measurement method is in the [flavor 01 README](../../flavors/01-claude-code/README.md#usage-and-cost), and the runs are in its [Measured runs](../../flavors/01-claude-code/README.md#measured-runs) table.

## Relationship to the framework

This demo consumes the framework; the framework does not depend on it.
