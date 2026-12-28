<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright 2026 Christian Gonzales Komiya -->

# Changelog

All notable changes to this project are recorded in this file. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

While the version is below 1.0, the repository and the specification (`core/`) share one version number. The Punk Records schema has its own number (`schema_version`); the current one is 0.3.0.

## [Unreleased]

## [0.6.0] - 2026-12-28

Specification 0.6.0; the schema stays at 0.3.0. A mission without `mission.final_correction` (written before 0.6.0) behaves as before.

### Added

- **Final correction (specification 0.6.0, both flavors).** Without `punk-05-atlas` in the roster, nobody applied the points that Shaka's `APPROVED` verdict lists under "Apply at execution". Now `punk-03-edison` applies them in the phase `EXECUTION` and writes one clean `revision`. `mission.final_correction` is an optional boolean (absent means `false`; new missions use `true`). No satellite reviews the corrected text again. The flavor rejects a delivery with no revision or more than one, without the `APPROVED` verdict in its `refs`, or with a record id in the text. If the verdict has an "Apply at execution" title but no point can be read from it, the engine warns Stella (before the approval and in the final report) instead of skipping the correction in silence. `rework` is not offered after a final correction. See [Final correction in the specification](core/architecture.md).
- **`answer.md`.** After a final correction, the report writes `answer.md` in the mission folder, holding only the text of the final revision.
- **Flavor 02: `deliverable.md`.** `run` and `resume` write it when a mission ends, in any final state, and print its path. At the approval pause the CLI says that approving starts the correction, and at the end it prints the corrected text.
- **Visualizer (Phase 4, in progress).** The input contract, modes and decisions of the Egghead Monitor in `visualizer/README.md`, an event log reader and a scene reducer in `visualizer/src`, with tests (`node --test`). It shows Edison in `EXECUTION` when there is no Atlas. It is not a finished tool.
- **`AGENTS.md`** with the repository rules for other coding agents, mentioned in the README together with which flavor needs Claude Code.

### Changed

- `core/tools/validate_core.py` checks the new `final_correction` field.
- Flavor 02: the line "There is no final report file (`deliverable.md`) yet" is gone from the README, since the file now exists.

### Verification

What was checked, and what it does not show:

- **Unit tests** cover the final correction in both flavors (fake models in flavor 02; no network and no model).
- **Flavor 01, one real smoke test** (2026-12-28, Light mode). The mission asked Shaka to leave points under "Apply at execution", so the case was forced. Shaka left 4, Edison applied all 4 after the approval, the mission ended `completed`, and `answer.md` had 72 words (limit 120) and no record ids. It is a single run: it says nothing about quality, nor about whether Shaka leaves points on its own.
- **Flavor 02:** no real run of the final correction yet.

## [0.5.0] - 2026-12-09

Specification 0.5.0; the schema stays at 0.3.0. A mission created before 0.5.0 has no max_rework_cycles and runs with no rework, so it remains readable.

### Added

- **Flavor 02 (LangGraph).** The package `vegapunk-langgraph` in `flavors/02-langgraph`: a LangGraph graph with one node per satellite and one for Stella, on the shared `punk_core`. Each satellite can use its own model (Anthropic or DeepSeek). Pythagoras searches through `ddgs` with a per-round budget that fails closed; Atlas writes files and York only reads them. The `runtime/` folder is generated and checked with `generate_runtime.py --check`.
- **CLI `vegapunk-lg`** with `run`, `resume` and `status`. Exit codes of `run` and `resume`: 0 completed; 3 failed, aborted or incomplete; 1 error during the run; 2 bad usage or setup; 130 paused. `status` always returns 0.
- **Demo runner.** `examples/startup-validator/run_flavor_02.py` runs the Startup Validator with flavor 02 and returns the exit code of the CLI.
- **Workflows** `validate-flavor-02` and `validate-examples`.
- **Rework cycle (specification 0.5.0, both flavors).** At the `ops_not_ready` pause, Stella can now decide `rework`: the mission goes back from `OPERATIONS` to `EXECUTION`, Atlas writes a new `artifact`, and York checks again. An optional note from Stella reaches Atlas. `mission.max_rework_cycles` caps the cycles (default 1 for new missions; absent means 0, so earlier missions behave as before). Atlas now reads `ops_log` and `artifact` records. Flavor 01: `init --max-rework-cycles N`. Flavor 02: `--max-rework-cycles N` and the decision at the `decision>` prompt. See [Rework in the specification](core/architecture.md).
- **Flavor 02: `delete_file`** for Atlas, limited to files Atlas wrote earlier in the same mission.
- **Flavor 02: `stop_reason`** in each line of `usage/`, and a warning on stderr when a reply stops with `max_tokens` or `length`.

### Changed

- Flavor 02: `read_file` reports `does not exist` for a missing file, and `write_file` rejects any backslash in a path on every platform (use `/`).

### Verification

What was checked, and what it does not show:

- **Unit tests:** 230 tests of flavor 02, 736 of flavor 01 and 25 of the demo runner. They need no network and no model.
- **Short Standard missions with real models** (2026-12-04, one run each): on DeepSeek the mission completed (44,480 tokens); on Claude Haiku 5.5 it completed (75,421 tokens) and the search budget denied a third search, the first denial seen in a real run.
- **Startup Validator, trimmed** (2026-12-05, criteria and a repeat rule fixed before running): the first run was rejected by Shaka at the iteration limit, a legitimate rejection treated as inconclusive; the second completed and passed all 9 criteria (257,246 tokens).
- **Startup Validator, unchanged** (2026-12-07, L1, one run): measured against the same 8 criteria as P13, fixed before running, with two independent measuring scripts that agree: it fails 1 of 8. Atlas wrote a third file, a note it created by mistake and could not delete. York flagged three real defects and the mission was closed by a human decision. It used 832,734 tokens in 28 model calls. Details are in the flavor 02 README, section "Measured runs".
- **Rework smoke tests** (2026-12-08, one run per flavor, real models, Claude Haiku 5.5 for Atlas and York, rework with no note): each run resumed an earlier finished mission cut back to its `ops_not_ready` pause, so it is not a new full run. Eight criteria were fixed before running; both runs passed 8 of 8, checked by a script (not in the repository) and by manual review. One criterion was adjusted before the flavor 01 run: a successful `SubagentHandback` counts as a natural subagent ending.
  - Flavor 02, resumed from L1: Atlas deleted its extra file with `delete_file` and rewrote `experiment-plan.md`; York still said `ready_to_close: false` (3 reasons down to 2, one a defect it had not named before); the second pause offered `close`, `incomplete` and `abort`, and the mission closed with `close`. The cycle used 224,609 tokens (Atlas 145,666; York 78,943). The 30 vs 40 requests inconsistency stayed: it comes from the approved verdict.
  - Flavor 01, resumed from P13 with Claude Code 2.1.329: Atlas corrected the three defects York had named; York said `ready_to_close: true` while naming four minor new ones; the mission completed with no second pause. No token total for this run.
  - Both ran on commit `1768c60`, so the last three flavor 02 fixes (missing-file message, backslash rejection, stderr warning) have not been exercised with a real model.
- **Startup Validator, unchanged, with rework** (2026-12-09, L2, one run, flavor 02): criterion fixed before running, the same 8 points as L1 with rework-aware counting (each activation counted separately; "not measured" never counts as "passes"). Two independent measuring scripts agree: it passes 8 of 8 (L1 failed 1 of 8). One rework decision with no note: York's first pass said `ready_to_close` false and the second true. Before the rework, C2 failed on the first pass (Atlas had written an extra file); this is descriptive and outside the overall result. 29 calls, 941,128 tokens. Atlas and York on Claude Haiku 5.5; Shaka, Lilith, Edison and Pythagoras on Claude Sonnet 5.5. 12 searches used (6 + 6), 0 denied, 16 cited URLs, all backed by the searches of the run. Two replies ended with `max_tokens` (Atlas and York, first call of an activation, 8192 output tokens); the mission completed, and it was not checked whether the truncation affected the text of any file.
- **Comparison with a single agent** (2026-12-09): 3 runs against 1, different models and search budget layout, quality not measured, one task. Same goal and the same three factual criteria as the team prompt except York's, no system prompt, Claude Sonnet 5.5 through the API, 12 searches, same tool harness; criterion fixed before running (S1 only the two files; S2 eight sections in order; S3 three experiments with 5 fields; S4 costs add up to at most 500; S5 every cited URL appears in the searches of that run). Two attempts with `max_tokens` 8192 were invalid because of truncation, with no output files; after seeing that, only `max_tokens` was amended to 16384 (declared) and 3 runs were made.
  - Run 1: S1 to S5 pass; 82,577 tokens; 7 calls. Run 2: S1 to S5 pass; 142,225 tokens; 8 calls. Run 3: S1 to S3 pass; S4 not measured (the script could not read the costs; by hand they add up to 400, within the cap); S5 fails (1 of 9 cited URLs unbacked, the root of a site); 110,669 tokens; 7 calls.
  - The team, measured with the same scripts: S1 and S2 pass; S5 passes (16 of 16); S3 fails because the script detected no experiment (the headings are E1, E2 and E3), and S4 is not measured for the same reason. Read by hand, the plan has 3 experiments with 5 fields each and costs of 390 (490 with the reserve). The measured result and the hand reading are kept apart.
  - Descriptive: the team's report and plan have 1176 and 1074 words; the single agent's, 1686 to 1834 and 926 to 1080.

Limits:

- Each configuration was run once or twice, so the results show that the chain works, not how often, and not the quality of the content.
- The 832,734 tokens of L1 are not comparable with the 7,055,516 of P13: the gap comes mostly from Claude Code's base context and flavor 01's LLM engine, so it is not evidence that the pattern is cheaper. The search engine also differs (`ddgs` against WebSearch).
- The two measuring scripts of L1 are not in the repository.
- When L1 ran, Atlas could not delete a file it wrote by mistake and the `ops_not_ready` pause could not send work back to Atlas. Both were added afterwards (see Added).
- L2 and the single-agent comparison: one task and one run of the team; different models and a different layout of the search budget, but the same search engine (`ddgs`); content quality was not measured; the team used about 8 times the tokens of the single agent. There is no winner and no general conclusion. That the rework passes does not show that it improves quality, and `completed` does not mean defect free.
- Rework limits: one run per flavor, on different missions, so York's two verdicts are not a like-for-like comparison, and there is no comparison with and without rework, so nothing is claimed about quality. Rework corrects execution defects, not defects of the approved plan; `completed` does not mean defect free.
- In flavor 01, Claude Code 2.1.329 ended subagents with `SubagentHandback`, not `end_turn` (engine on Sonnet, auto permission mode). Nothing is claimed about other versions.

## [0.4.0] - 2026-12-04

Specification 0.4.0; the schema stays at 0.3.0, so missions created with 0.3.0 and 0.3.1 remain readable.

### Added

- **Delivery extraction.** A satellite that wraps its final JSON in prose or a code fence is now accepted when the text contains exactly one JSON array of record drafts. The extraction is recorded in the `satellite_idle` event as `payload.delivery`. With no array, several arrays or an unparseable one, the draft is still rejected and the engine retries once. (`0221189`, docs `b4398f7`)
- **Records index and York's checklist.** Every context carries `records_not_passed`, an index of the records that were not passed to that satellite. York's context also carries `apply_at_execution`, the points taken from the verdict that it must answer. (`f60664c`, prompt update `a7e1d3c`)
- **Source list and citation check.** Atlas receives a `sources` list in its context, and a new `check-citations` command checks the deliverables against it with rules R1–R4. `--include-content-urls` also counts URLs written in a finding's `content`. (`3b44b06`, docs `43e3003`)
- **Per-round search budget.** A `PreToolUse` hook on `punk-04-pythagoras` refuses every WebSearch beyond the mission's `search_limit`. The guard claims one slot per search in a ledger kept for each research round, and `append` reads that ledger and records the usage in `satellite_idle` (`payload.searches`: `limit`, `used`, `denied`; an absent key means not measured). (`77fea4d`, `30eb93b`, docs `270f67f`)
  - The guard only acts if Claude Code runs hooks: the project folder must be trusted, and `disableAllHooks`, `--bare` and `allowManagedHooksOnly` switch it off. Then there is no limit and no warning; the signal is a missing `payload.searches`.
  - Requirements: the guard needs `python` on the PATH and `jsonschema` installed; on Windows Claude Code runs it in Git Bash.
  - It is a budget guard, not a security boundary: on an internal failure it allows the search and logs the failure.
  - WebFetch does not count against the budget and is not limited. (`963b859`)
- A "Try it" section in the README. (`7c55d0a`)

### Changed

- The specification is now at version 0.4.0 (`core/architecture.md` and the flavor 01 README). The Punk Records schema does not change and stays at 0.3.0. (`963b859`)
- The citation rules are named R1, R2, R3 and R4 everywhere: keys, command output, code and docs. (`598377d`)
- The reusable Punk Records code now lives in one shared package, `flavors/_shared/punk_core/`. The copy inside flavor 01 is generated from it and checked for drift by `generate_agents.py --check`; `punk_records.py` is only the CLI adapter. Behavior is unchanged; the move was done in small steps, each pinned by characterization tests. See `docs/refactoring-a3.md`. (`047048e` and the commits that follow it, `0d4c99b`)

### Fixed

- Drafts with non-finite numbers (`NaN`, `Infinity`) are refused, and note files with a leading byte-order mark (BOM) are read correctly. (`e443d99`)
- The next step and the context are computed before the mission is saved, so a failure leaves the mission untouched; the test of the normal path no longer depends on the system. (`cc631fd`, `09023d8`)
- Invalid modes, invalid decisions, empty flag references and unknown pause types are rejected. (`3e58cb0`)
- `--mission-id` must be a single folder name. Before, an absolute path or one with `..` could read and modify a mission in another folder. (`2be2aa6`)
- Punk Records errors no longer name CLI options. (`2c5dda4`)
- `punk_records.py` adds its own folder to `sys.path` when the interpreter has not, so it can import `punk_core` under `python -P` and with `PYTHONSAFEPATH`. (`1a7e508`)

### Verification

What was checked, and what it does not show:

- **Unit tests** cover each addition above, including the search guard, the budget ledger, the delivery extraction, the citation rules and the specification version.
- **A smoke test with a real model**, for the search budget only: the hook ran in the subagent, the ledger counted exactly the searches attempted, and `payload.searches` balanced. The refusal path was not exercised with a real model (the model kept to the limit).
- **One complete real run** (P13; Full mode, all roles) with the 0.4.0 additions and the hooks active. It met eight criteria fixed in advance: the mission completed; both deliverable files were written on the first attempt; York opened both and returned a valid ops log; the only human actions were the approval and the closing decision; no satellite failed after its retry; the search budget balanced (used plus denied equals attempted) in both rounds; citation rules R1–R4 passed; and every apply-at-execution item was answered. Details are in the flavor 01 README, section "Measured runs".

Limits:

- It is a single run.
- The effect of each addition, and of the hooks, cannot be separated.
- The guard's rejection of a search was not observed: no search was denied in the run.
- A `completed` mission does not mean deliverables without defects. In P13 York flagged the deliverables as not ready (mislabelled figures) and a human closed the mission.
- The criteria measure that the chain works, not the quality of the content.
- Flags, the flag gate, and an `ops_not_ready` pause that ends in `incomplete` have only unit tests, not a real run.

## [0.3.1] - 2026-11-27

Specification 0.3.1; `schema_version` stays `"0.3.0"`.

### Changed

- The JSON output contract now covers only the final response: satellites use their tools first and answer with the JSON array last. The change is in the shared protocol, the engine's fixed invocation text and the runtime rules. Before it, Atlas and York could read "answer with only the JSON array" as a ban on using tools.

### Fixed

- `EngineError` keeps a string message intact.
- Documentation fixes: demo README note, iteration cost wording, the P4 row, the spelling of `research_rounds`, and the prompts README.

### Verification

- An isolated test with frozen contexts from run P11, with criteria fixed in advance: York passed (0/5 before, 4/5 after); Atlas did not pass (2/5 before and after in the first 5 attempts) and its improvement over 15 attempts (9/15 to 12/15) is not demonstrated. After the change Atlas wrote both files in 15/15 attempts and York opened both deliverables in 5/5; these two points were looked at after the results and were not pre-set criteria. A smoke run in Standard mode completed with no retries. The samples are small, and the test judged whether files were written and drafts were valid, not the quality of the files.
- Known limitation: a satellite can still wrap its final JSON in prose or a code fence, and the engine then retries once (addressed in 0.4.0).

## [0.3.0] - 2026-11-26

Specification 0.3.0 and schema 0.3.0.

### Added

- **Refusals.** A satellite can decline a task with a `refusal` record (`capability_mismatch`, `missing_input` or `constraint_conflict`). The mission pauses and Stella decides: reactivate once per satellite per phase entry, close as `incomplete` with a reason, or abort.
- **Operations pause.** If York's `ops_log` says `ready_to_close: false`, the mission pauses with `ops_not_ready`.
- **Flags and flag gate.** Any author can flag suspect records, and a verdict that leaves an earlier flag undecided is rejected.
- **Provenance.** Every finding states `provenance` (`external`, `internal` or `unsourced`), its `sources` and its `gaps`. An `unsourced` finding is not evidence.
- **Research rounds.** `research_rounds` (default 1) is independent from `max_iterations`; a second round happens only if a finding declares `gaps`.
- **`incomplete`**, a terminal state reachable only by Stella's decision, recorded with her reason (`--reason-file`).

### Changed

- Breaking: missions created with 0.2.0 (`schema_version "0.1.0"`) are not read by 0.3.0. There is no migration; start a new mission.

### Verification

- Two real full-mode runs of the Startup Validator demo (P10 and P11) on 2026-11-26 showed the refusal pause and reactivation, a second refusal, `incomplete` with a reason, two research rounds, provenance with `opened` sources and the `ops_not_ready` pause. Flags, the flag gate, `ops_not_ready` ending in `incomplete` and `ready_to_close: true` were covered by unit tests only.
- Known limitation: Atlas and York read the "only the JSON array" instruction as a ban on writing or opening files (fixed in 0.3.1).

## [0.2.0] - 2026-11-24

First release of flavor 01 (Claude Code native). Specification 0.2.0; `schema_version` is `"0.1.0"`.

### Added

- A deterministic Punk Records engine script, the `/vegapunk` engine skill and subagents generated from the core prompts.
- Selective context for satellites, passed by file so the engine cannot alter it.
- Stella's notes during a mission, a timeline view, and York's `ops_log` in the deliverable.
- A `sources` command, with the external sources shown at the approval checkpoint (memory-poisoning defenses 1 and 5).
- `measure_mission.py` for per-call token and cost statistics, and the Startup Validator demo definition.

### Changed

- Plans must cover every deliverable, and "Apply at execution" items are explicit; Shaka does not approve an incomplete plan.

### Verification

- Measured runs P1 to P9, described in the flavor 01 README, section "Measured runs".

## [0.1.0] - 2026-11-19

First release: the core specification (`schema_version` `"0.1.0"`).

### Added

- The architecture and protocol (`core/architecture.md`), the Punk Records description and the JSON schemas for records and events, with examples.
- Canonical system prompts for Stella and the six satellites.
- A core validator (`core/tools/validate_core.py`) and a GitHub Actions workflow that runs it.
- Apache-2.0 license, `NOTICE` and `CITATION.cff`.
