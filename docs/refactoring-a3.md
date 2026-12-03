<!--
SPDX-License-Identifier: Apache-2.0
Copyright 2026 Christian Gonzales Komiya
-->

# Refactoring Punk Records: from one script to a shared package

This report records the refactoring done in Phase 3 of vegapunk-agents (block A, 2026-11-27 to 2026-12-02): how the Punk Records script of the Claude Code flavor was split into a shared package, how we checked that its behavior did not change, and what it cost.

Terminology: the **engine** is the main Claude Code session plus the `/vegapunk` skill. `punk_core` is **the Punk Records package**, `punk_records.py` is **the CLI adapter**, and together they form the flavor's **deterministic Python layer**. Step labels (A1, A3-7d, ...) are the names used while planning the work; they are kept so each row can be matched to the commit history.

## 1. Summary

- **What changed:** `punk_records.py` in `flavors/01-claude-code/` (1,414 lines, 1,100 executable, 73 top-level symbols) was split into a shared package, `flavors/_shared/punk_core/` (7 modules), and a 338-line CLI adapter. The flavor ships a generated copy of the package, checked in CI with `generate_agents.py --check`. At run time the flavor reads neither `core/` nor `_shared/`.
- **Why:** so the LangGraph flavor, and the ones after it, can reuse draft validation, context building, mission state and the mission actions without copying code or going through the CLI.
- **Behavior unchanged:** at every step, four recorded real missions were replayed with identical output (timestamps normalized), direct before/after comparisons over thousands of cases showed no differences, and mutation tests were run.
- **Key figures:** CLI adapter 1,414 → 338 lines (−76.1%); total executable lines 1,100 → 1,215 (+10.5%); tests 249 → 362; final line coverage 99.5% (1,209 of 1,215, test suite plus recorded missions). Of the 34 mutants the recorded missions did not catch, the test suite caught 31; the other 3 exposed real gaps, now closed with new tests.
- **The gain is reuse, not less code.** The total grows by 10.5% because of explicit signatures, imports and the split into modules.

## 2. Resulting structure

| Module | Responsibility | Executable lines |
|---|---|---|
| `protocol` | protocol constants: phases, modes, defaults | 43 |
| `storage` | atomic multi-file writes with rollback | 69 |
| `drafts` | draft validation (schema, author-to-type permissions, references) | 195 |
| `context` | context building and selective reading | 84 |
| `mission` | the `Mission` model, loading, phase transitions | 212 |
| `views` | status, timeline, sources, context and report views | 170 |
| `actions` | the eight mission actions | 238 |
| `punk_records.py` (CLI adapter) | argument parsing, file and stdin input, JSON output | 204 |

The public actions are `approve`, `fail_mission`, `record_note`, `record_flag`, `abort_mission`, `decide`, `append_drafts` and `init_mission`. Text input is passed as `TextSource = str | Callable[[], str]`: a lazy reader keeps the CLI's original error precedence, and a plain string works for callers such as the LangGraph flavor.

## 3. Step by step

| Step | `punk_records.py` (lines / bytes) | `actions.py` (lines / bytes) | Tests |
|---|---|---|---|
| Base | 1,414 / 60,222 | — | 249 |
| A3-2 | 1,367 / 58,335 | — | 249 |
| A3-2b | 1,370 / 58,498 | — | 250 |
| A3-3 | 1,302 / 55,662 | — | 250 |
| A3-4 | 1,091 / 44,967 | — | 250 |
| A3-5 | 993 / 40,731 | — | 251 |
| A3-6 | 744 / 30,870 | — | 251 |
| A3-7b | 670 / 27,725 | — | 255 |
| A3-7c | 582 / 23,911 | — | 259 |
| A3-7d | 568 / 22,955 | 37 / 1,733 | 263 |
| A3-7e | 549 / 22,036 | 77 / 3,655 | 273 |
| A3-7f | 543 / 21,678 | 91 / 4,378 | 286 |
| A3-7g | 505 / 19,577 | 145 / 7,010 | 298 |
| A3-7h | 450 / 17,130 | 208 / 9,842 | 322 |
| A3-7i | 380 / 14,522 | 307 / 13,300 | 353 |
| A3-9a | 338 / 13,709 | 312 (comment only) | 356 |
| A3-9b | 338 / 13,709 | unchanged | 361 |
| A3-9f | 338 / 13,709 | unchanged | 362 |

Order of extraction: constants and storage (A3-2); draft validation, context, mission and views (A3-3 to A3-6); then the actions one at a time (A3-7d approve and fail, A3-7e note and flag, A3-7f abort, A3-7g decide, A3-7h append, A3-7i init). A3-9 closed the block: cleanup, a test for the write order, documentation, final measurement, mutation testing against the suite, and tests for the gaps it found.

The longest functions at the end are `build_parser` (95 lines, CLI adapter) and `init_mission` (84 lines, `actions`).

## 4. How we checked that behavior did not change

Every step followed the same protocol, with acceptance criteria fixed before running anything and never relaxed afterwards:

1. A read-only first step with explicit stop conditions.
2. Characterization tests, committed separately and before any code moved, pinning the current behavior, known bugs included.
3. Extraction "as is": the only allowed changes were loading through a `runtime_dir` parameter, CLI arguments turned into function parameters, the `TextSource` input and imports.
4. Replay of four recorded real missions (schema 0.3.0) with an external harness that is not part of the repository: no differences at any step.
5. Direct before/after comparison of the previous commit against the new one, with timestamps normalized: for example 4,860 cases at A3-7g, 3,987 at A3-7h and 239 at A3-7i, with no differences.
6. Mutation tests on copies outside the repository, against the full test file.
7. An isolation smoke test (the flavor still works when copied outside the repository) and a startup-time measurement.
8. At A3-9a, structural equality (`ast.dump`) of the 26 definitions touched.

Declared exceptions to "move as is": two compatibility wrappers kept in the CLI adapter (`load_runtime_files()`, `load_mission(directory)`); `from __future__ import annotations` with `TYPE_CHECKING`; the `TextSource`, `runtime_dir`, `reject_blank` and `reason_from_file` parameters; the rename `write_stella_record` → `_write_stella_record`; and, in `init`, the clock for the default mission id is now read before the runtime files are loaded (this only matters if a slow run crosses a second boundary).

## 5. Test quality

### Tests and run time

From 223 tests at the start of the phase to 243 after the characterization tests, 249 when the extraction began and 362 at the end. The local suite takes about 15–18 minutes (it was about 7); CI takes about 4–6.5 minutes. Most of the time goes to the CLI tests, which start real processes.

### Line coverage

- Before (single script): 95.1% (1,046 of 1,100 executable lines; 54 uncovered).
- After (eight files, suite plus recorded missions): **99.5%** (1,209 of 1,215 executable lines). The recorded missions do not cover any line the suite misses. Three of the six uncovered lines are module-level statements; the other three are in `read_reason`, `validate_drafts` and `Mission.next_linear`. Whether they are dead code or untested branches is still open.
- The two figures are not comparable: the denominators differ (one file of 1,100 lines against eight files with 1,215), and the original code cannot be separated from the new code. In absolute terms, uncovered lines went from 54 to 6.
- The new coverage tool traces every child process. Before measuring, it was validated by reproducing the old tool's numbers on both the original script and the new CLI adapter.

### Mutation testing

A mutant is a copy of the code with one small deliberate error, such as `==` turned into `!=` or `True` into `False`. If some test fails, the mutant is *killed*; if every test passes, it *survives*, which means either a gap in the tests or a change with no observable effect.

- **At each step:** every planned mutant was killed. At A3-9b one mutant survived the first version of a new test and forced us to strengthen it.
- **Against the recorded missions only (A3-9d):** 94 mutants by sample (fixed seed, up to 13 per file); 60 killed (13 of them by crashing with no output) and 34 survived. This measures how sensitive the recorded missions are, not how strong the test suite is, so the 64% is not a mutation score for the code.
- **Those 34 survivors against the test suite (A3-9e):** 31 were killed, all by behavioral tests, including the 5 in context selection, which the next block of work will change. The other 3 were real gaps, each confirmed with a concrete input that gives different output on the original and on the mutant:
  - `fail_mission` and the shared helper behind `record_note` and `record_flag` could return `"ok": false` with exit code 0 and no test noticed.
  - With `python -P` and a foreign `punk_core` on `PYTHONPATH`, a mutant of the CLI adapter's path guard imported the foreign package. Low severity: direct calls to the package never run that line.
- **Gaps closed (A3-9f):** we checked the same pattern in all 11 success responses of `actions` and `views`. Five had no check of `ok` through the CLI, and almost none through direct calls. We added assertions on `ok` in both paths, inside existing tests, plus one new test for the `-P` case. All 13 corresponding mutants are now killed.
- **Lesson:** a test that compares two paths with each other (CLI against a direct call) does not pin the value. If the bug is in the shared code, both paths agree on the wrong answer. Tests should also assert the expected value.

## 6. Performance

Startup of `status` stayed at about 300–400 ms, depending on the batch and machine, with no measurable difference before and after any step. Importing seven modules instead of one has no observable cost.

## 7. Benefits

Verified:

- Identical behavior (recorded missions and direct comparisons at every step).
- A CLI adapter 76% smaller: it only turns options and files into calls; the rules live in the package.
- Actions can be called as functions with explicit parameters, without the CLI; the new tests exercise this.
- 113 more tests, 99.5% line coverage, and every mutant that escaped the recorded missions is now caught by the suite.
- Uniform errors: every failure, from the package or from argument parsing, comes out as JSON `errors` with exit code 1.

Argued, not yet demonstrated:

- Reuse by the LangGraph flavor, which will be shown when it imports its own generated copy.
- More localized changes in the next block of work (draft parsing in `drafts`, context changes in `context`).

## 8. Costs and limits

> **Update (2026-12-02):** follow-up commits after this report removed the compatibility wrappers from the CLI adapter, added validation inside the package for invalid `mode` and `decision` values, empty flag references and unknown pause kinds, validated `--mission-id` in every command, and gave the package's error messages neutral wording. Sections 8 and 9 describe the state at the end of the refactoring.

- 115 more executable lines (+10.5%).
- A generated copy of the package in each flavor duplicates code in the repository; CI checks that the copies match.
- The local test suite takes about twice as long as before.
- The compatibility wrappers are still in the CLI adapter, and one of them is dead code.
- Some error messages from the package still name CLI options (`--note`, `--reason-file`, ...); they need neutral wording before the LangGraph flavor uses them.
- Mutation testing used a sample of 94 sites, not every possible mutation.

## 9. Side findings

None of these were fixed during the refactoring; the rule was to pin behavior, not change it. They remain open:

- No validation inside the package for an invalid `mode` or `decision` (today only argument parsing rejects them).
- `--mission-id` is not validated outside `init`.
- If writing the context file fails after the state was saved, the command reports an error although the state already changed.
- `confidence: NaN` is accepted and written as `NaN`, which is not valid JSON.
- The atomic write swallows a failure of its own rollback.
- `init` overwrites existing `events.jsonl` and `engine.json` files without warning, and readers do not strip a byte order mark.
- No direct-call test for writing a context file through `get_context(write=True)`.
- In a few tests, temporary folders are not cleaned up when an assertion fails, which causes cascading errors in later subtests.

## 10. Commit history

- Inventory and baseline: `1258be0`.
- Characterization tests: `3abbf49`, `467f11d`, `c888010`.
- Extraction: `95b37d0` (A3-2) to `348ae64` (A3-7i), interleaved with commits that added characterization tests.
- Cleanup: `9cb39d1` (surface test) and `32c9875`.
- Write-order and rollback test: `87b6f91`.
- Documentation of the package and the CLI adapter: `8d33371`.
- Assertions on `ok` and the `-P` guard test: `73f5cfb`.

All with CI passing. The measurements (A3-9d, A3-9e) were done outside the repository and produced no commits.
