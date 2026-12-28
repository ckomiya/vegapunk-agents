<!--
SPDX-License-Identifier: Apache-2.0
Copyright 2026 Christian Gonzales Komiya
-->

# Flavor 01 — Claude Code (native)

Implements the `core/` spec of vegapunk-agents (a **Multi-Agent Architecture Pattern (and Conceptual Framework)**) with Claude Code native features: six generated subagents (`punk-01-shaka` … `punk-06-york`), an engine skill (`/vegapunk`) run by the main session, and a deterministic Python layer that owns Punk Records and the mission lifecycle: the CLI adapter `punk_records.py` on top of the shared `punk_core` package (see [Structure of the runtime code](#structure-of-the-runtime-code)).

- **Status:** implements core 0.6.0 (refusals, research rounds, flags, `ready_to_close`, the `incomplete` state and the final correction). Everything up to 0.5.0 is covered by unit tests and observed in three real full-mode runs (P10 and P11 with v0.3.0 and P12 with v0.3.1, in [Measured runs](#measured-runs)). Each is one run and guarantees nothing. The 0.4.0 additions (delivery extraction, the records-not-passed index and the apply-at-execution list, the sources list, the citation check and the search budget) are covered by unit tests. One complete real run in Full mode (all roles), with these additions in place, met all eight criteria fixed in advance: mission completed, both deliverable files written on the first attempt without intervention, a valid ops log from York after opening both, only the approval and the closing decision from the human, no satellite failing after its retry, a balanced search budget (used plus denied equals attempted) in both rounds, citation checks R1–R4 passed, and every apply-at-execution item answered. It is a single run: not every addition was exercised in it (the guard's rejection of searches was not observed, denied was 0), the effect of each addition cannot be separated, and "completed" does not mean defect-free deliverables (York flagged them as not ready and the mission was closed by a human decision). The check covers the chain, not the quality of the content. The 0.5.0 `rework` decision was exercised in one smoke test with a real model, not in a full run (see [Rework smoke test](#rework-smoke-test)). Not exercised in real runs, only in unit tests: flags and the flag gate, and an `ops_not_ready` pause ending in `incomplete`. The 0.6.0 final correction (see [Final correction](#final-correction)) is covered by unit tests and by one real smoke test (2026-12-28, Light mode, see [Final correction](#final-correction)); none of the runs above ran with it.
- Missions created with v0.2.0 (`schema_version` `"0.1.0"`) are not read by this version, and there is no migration: start a new mission.
- The pattern is model-agnostic. Only this flavor and `04-anthropic-sdk` are tied to Claude.

## How it works

```mermaid
flowchart LR
    S([Stella]) <--> E[Engine<br/>main session + /vegapunk skill]
    E -->|selected context| P[Satellite subagent<br/>one per phase]
    P -->|JSON drafts| E
    E -->|append drafts| R[punk_records.py]
    R --> PR[(punk-records.json)]
    R --> EV[(events.jsonl)]
    R -->|next phase| E
```

1. Stella talks to the engine, which is the main Claude Code session running the `/vegapunk` skill.
2. For each phase the engine launches one subagent and passes it only its selected context (core "Selective reading").
   The context never passes through the engine: `punk_records.py` writes it to `<mission-dir>/contexts/<NN>-<satellite>.json` (never overwritten, one file per invocation) and returns only its path and `sha256`. The subagent reads that file itself, so the engine cannot alter, drop or summarize records.
3. The engine saves the satellite's JSON drafts. `punk_records.py` validates them against the core schema, appends them to `punk-records.json`, emits `events.jsonl` and computes the next phase.
4. Satellites never talk to each other and cannot spawn subagents (`disallowedTools: Agent`).

### The satellite context

The context of a satellite is the JSON file the script writes for it (see How it works). Since 0.4.0 it also carries:

- `records_not_passed`: metadata only (id, author, type, iteration, phase and number of refs) of the records the satellite may read that were not passed to it, so it can tell an existing record from a dangling ref. Always present (`[]` if there are none). It never carries any part of a record's content.
- `apply_at_execution` (punk-06-york only): `{"verdict": <id or null>, "points": [{"n": 1, "text": "…"}]}`, the points of the "Apply at execution" section of the last verdict, extracted by the script with a strict rule that returns an empty list when in doubt (a bold heading is not recognized). York answers them in the `## Apply at execution check` section of its `ops_log`.
- `sources` (punk-05-atlas only): the distinct external URLs behind the findings in `records`, numbered S1, S2, … by first appearance, each with its access level (`opened` wins over `snippet`) and the ids of the findings that carry it; no titles and no source text. Always present (`[]` if there are none). Only `http(s)` locators up to 2 048 characters are listed.

The rules in `runtime_limits.rules` grow by one constant sentence describing `records_not_passed` (all satellites) and, for Atlas only, one describing `sources`.

## Requirements

| Item | Detail |
|---|---|
| Claude Code | Recommended v2.1.271+ (`omitClaudeMd`). Older versions work, but each satellite loads the project `CLAUDE.md`, which costs more tokens. |
| Python | 3.10+ |
| Runtime dependency | `jsonschema` — `pip install "jsonschema>=4,<5"` |
| Access | A Claude subscription (Pro/Max) or an API key. Nothing in the flavor assumes either. |

## Install

1. Copy `flavors/01-claude-code/.claude/` into the root of your project, merging it with an existing `.claude/` folder if you have one (do not overwrite your own settings). It holds `agents/`, `skills/vegapunk/` and `vegapunk/` (the `punk_records.py` adapter, its `punk_core/` package, the schemas and `roles.json`).
2. Add `.vegapunk/` to your `.gitignore` (mission folders).
3. Tip: user-level hooks, plugins and MCP servers load into every session and add context to every engine call. Disable what you do not need when measuring, e.g. a project `.claude/settings.local.json` with `{"disableAllHooks": true}`.
4. Permissions: the skill's `allowed-tools` only covers the first turn, so expect permission prompts for `python .claude/vegapunk/punk_records.py` and for writes under `.vegapunk/`. Allowing them for the session is enough.

## Usage

```
/vegapunk
```

Type `/vegapunk` by hand in Claude Code, then paste or describe the mission in your next message. If you paste text that starts with `/vegapunk`, the Skill tool rejects it. If Claude Code asks for permission to read outside the working directories, approve the option that allows it for the session.

The engine helps Stella write the outcome, constraints and done-criteria, then suggests a mode:

| Mode | Satellites | Notes |
|---|---|---|
| light | Edison + Shaka | Quick, low-stakes, reversible work. |
| standard | + Pythagoras + Lilith | Everyday work that needs facts and an adversarial review. |
| full | + Atlas + York | Builds and checks a deliverable. Approval is mandatory before execution. |

If Pythagoras is in the roster, it also asks for `research_rounds` (default 1): the mission goes back to research while a round declares gaps and rounds remain. Research rounds do not count toward `max_iterations`.

It waits for an explicit confirmation before `init`. Then:

- **Loop:** the engine asks `punk_records.py` for the next actor, invokes that satellite, saves its drafts and repeats until the mission ends.
- **Pauses:** the engine stops and waits for Stella (see [Pauses and decisions](#pauses-and-decisions)). Records are shown verbatim.
- **External sources:** before approval, the engine shows the external sources behind the decision (block "External sources behind this decision"), read with `python .claude/vegapunk/punk_records.py sources --mission-dir <dir>`.
- **Stella's notes:** on request, the engine records a note mid-mission verbatim. The next satellite reads it. Not available at a `refusal` or `ops_not_ready` pause (there her note goes with `reactivate` or `rework`).
- **Stella's flags:** on request, the engine records a `flag` on suspect records, in her words, at any point of an active mission, pauses included. The next verdict must decide it (`upheld` or `dismissed`); a flag with no later verdict appears in the final report.
- **Timeline:** `python .claude/vegapunk/punk_records.py timeline --mission-dir <dir>` prints the mission history as chronological Markdown, one bullet per record (read-only, no LLM, writes nothing).
- **Citation check:** `python .claude/vegapunk/punk_records.py check-citations --mission-dir <dir> --file <file>`

  `check-citations` checks, read-only, that the deliverable files are traceable to the findings (rules R1, R2, R3 and R4 of `core/architecture.md`, "Citation traceability"). Pass each file with `--file`; all the files are checked as one set. It prints JSON `{"ok", "rules": {"R1": {"ok", "violations"}, …}, "coverage": {"cited_backed_urls", "available_locators"}}` and exits with code 1 when any rule fails. `coverage` is informative and has no threshold. The skill does not call it: run it after a mission, or from an evaluation script, on a mission whose constraints require citing sources.
  - `--include-content-urls` also counts the URLs written in a finding's `content` as its sources, for missions whose findings carry their URLs only there. Like every other command, it rejects missions of schema 0.1.0.
  - Known limits: a record id written inside a URL (for example `…/r-123`) is read as a citation of that record; a URL with an uppercase scheme counts; the check does not verify that every fact is cited.
- **Abort:** possible at any time.
- **Changes:** a change request is a new mission that references the old one.

### Resuming a mission

The skill has no resume mode and none is planned. To continue an existing mission (for example after closing Claude Code), type `/vegapunk` by hand, then paste a sentence like this one (translated from Spanish) that asks it to continue the mission in a given folder:

> Resume the EXISTING mission `<id>`, folder `.vegapunk/missions/<id>`. Do not create a new mission, do not run init and do not ask me for goal, mode or roster. Run status first with --mission-dir `.vegapunk/missions/<id>`, use that same --mission-dir in every command and follow next.action.

### Pauses and decisions

| Pause (`next.kind`) | Raised when | Stella's decisions | Script command |
|---|---|---|---|
| `approval` | The mission reaches `HITL_APPROVAL` | approve, abort | `approve`, `abort` |
| `refusal` | A satellite declines its task | reactivate (with her note, once per entry into a phase), incomplete, abort | `decide --decision reactivate --note-file <file>`, `decide --decision incomplete --reason-file <file>`, `abort` |
| `ops_not_ready` | York's `ops_log` says the mission is not ready to close | rework (optional note, only while cycles remain and Atlas is in the roster), close, incomplete, abort | `decide --decision rework [--note-file <file>]`, `decide --decision close`, `decide --decision incomplete --reason-file <file>`, `abort` |

`abort` and `decide --decision incomplete` take Stella's reason as `--reason-file <file>` (UTF-8, final line break dropped; what the engine uses) or as `--reason <text>`, never both.

A flag is written with `flag --refs <id> [<id> ...] --text-file <file>`. A mission ends as `completed`, `incomplete` (work was done but the goal was not fully met; only Stella decides it), `failed` or `aborted`. The engine never decides and never retries a refused task.

### Rework

At an `ops_not_ready` pause, Stella can choose `rework`: the mission goes back from `OPERATIONS` to `EXECUTION`, `punk-05-atlas` writes the deliverables again, and `punk-06-york` checks again. If York now says `ready_to_close: true` the mission completes without a pause; if not, the same pause comes back. She may add a note (`--note` or `--note-file`, read like the note of `reactivate`: one leading BOM and the final line break are dropped); it is recorded as her note and Atlas reads it. A file with no text records no note.

- **Cap:** `rework` is offered only while the cycles used are fewer than `max_rework_cycles`. Set it with `init --max-rework-cycles N` (integer, at least 0; default 1). With 0 the pause offers only close, incomplete and abort. A mission written before 0.5.0 has no such field and counts as 0. `status` shows the cap and the cycles used.
- **Roster:** `rework` is offered only if `punk-05-atlas` is in the roster.
- **Who decides:** only Stella. The engine never chooses it.
- **Implementation:** covered by unit tests and exercised once with a real model, in a smoke test (see [Rework smoke test](#rework-smoke-test)). That shows the chain works, not that rework improves quality.
- **Scope:** rework corrects execution defects, not defects of the approved plan. With the cap used up, Stella can only close, mark the mission incomplete or abort, and `completed` does not mean defect free.

### Final correction

When there is no `punk-05-atlas` in the roster, nobody would apply the improvements the verdict lists under "Apply at execution". The final correction closes that gap: `punk-03-edison` applies them and writes one clean `revision`, the corrected plan.

- **When it runs:** after an `APPROVED` verdict whose "Apply at execution" section lists at least one point, if `punk-03-edison` is in the roster and Atlas is not. It runs after the approval pause if there is one, and straight after the verdict if there is none. It is on by default (`final_correction` in the mission; a mission written before 0.6.0 has none and behaves as before). If any condition fails, the mission continues as before.
- **What it delivers:** the complete text with every point applied and nothing else (no record ids, no mention of the process). The script rejects a delivery with no revision or more than one, without the verdict in its `refs`, or with a record id in the text. There is no new review: Shaka and Lilith do not run again, and the verdict stands.
- **Approval:** Stella's approval covers the verdict, not the corrected text. The skill tells her so, and she sees the corrected text at the end, in the report.
- **`answer.md`:** the report writes `answer.md` in the mission folder, holding only the text of the final revision, and `report` prints its `answer_path`. `deliverable.md` carries the same revision with the verdict.
- **Lost points:** if the verdict has an "Apply at execution" title but the script cannot read any point under it, no correction runs and the engine does not stay silent: it warns Stella before the approval (if there is one) and in the report. The script reads the points strictly, so the warning is how you notice a verdict written in an unusual format.
- **If it does not finish:** if Edison refuses, Stella decides as in any refusal. If the mission ends `incomplete` or `aborted` with the correction not made, the report shows the approved plan marked NOT CORRECTED.
- **Rework:** `rework` stays tied to Atlas, so it is not offered after a final correction.
- **Implementation:** covered by unit tests and by one real smoke test on 2026-12-28, in Light mode. The mission asked Shaka to leave points under "Apply at execution", so the case was forced. Shaka left 4, Edison applied all 4 after the approval, the mission ended `completed`, and `answer.md` had 72 words (limit 120) and no record ids. It is a single run: it says nothing about quality, nor about whether Shaka leaves points on its own.

### Mission files

Files in `.vegapunk/missions/<id>/`:

| File | Content |
|---|---|
| `punk-records.json` | The shared memory (validated against the core schema) |
| `events.jsonl` | Append-only event log |
| `engine.json` | Flavor-only settings |
| `contexts/` | One context file per satellite invocation |
| `drafts/` | Satellite replies exactly as the engine received them (the engine saves each reply with Write; the script only reads and validates it) |
| `notes/` | Stella's notes |
| `flags/` | Stella's flags |
| `reasons/` | Stella's reasons for `abort` and `incomplete` |
| `deliverable.md` | The final report: deliverable, verdict and, when present, the operations check, refusals, undecided flags and recorded reason |
| `answer.md` | Only after a final correction: the text of the final revision and nothing else |
| `measurement/` | Output of `measure_mission.py` |

## Search budget

- **What it does:** the hook of `punk-04-pythagoras` refuses every search beyond `limit` in each research round, starting with number `limit`+1 (`limit` is `search_limit` of the mission's `engine.json`). The budget is per round and shared by all the Pythagoras invocations of that round; refused calls count as `denied`.
- **It only runs if Claude Code runs hooks:** the project folder must be trusted, and `disableAllHooks`, `--bare` and `allowManagedHooksOnly` switch it off. Then there is NO limit and no warning; the signal is a missing `payload.searches` in `satellite_idle`.
- **Budget guard, not a security boundary:** it fails open. On any internal failure the search is allowed and one JSON line is appended to `.vegapunk/search-guard.log`. This includes a missing or unreadable `engine.json`, an invalid `research_round`, and any unreadable `punk-records.json` of any mission in the project (until it is repaired).
- **WebFetch is not limited:** the hook limits only WebSearch. Opening a URL with WebFetch does not count against the budget and is not limited (known limit: Pythagoras can read pages without a cap).
- **Requirements:** on Windows Claude Code runs the hook with Git Bash. `python` must resolve to Python 3 on the PATH; otherwise the hook fails with a code other than 2 and the limit is not applied. `jsonschema` is already required by the Punk Records script. The hook costs a few hundred milliseconds per search.
- **Where it is registered:** only in the agent frontmatter, generated from `agents.config.yaml`. Registered also in settings, it would take two slots per search.
- **How to read it:** the `satellite_idle` event of Pythagoras carries `payload.searches` = `{"limit", "used", "denied"}`, and the CLI output of the `append` command shows the same values. An absent key means not measured.
- **Automation:** `claude -p` with a background subagent emits TWO `result` events; a script that reads only the first one misses the final answer.

## Configuration

`agents.config.yaml` holds, per satellite, `model`, `color`, `tools` and `maxTurns`; and for the engine, `effort`. After editing, regenerate and copy `.claude/` again:

```
python flavors/01-claude-code/tools/generate_agents.py
```

Default models: `sonnet` for Edison, Pythagoras, Lilith and Shaka; `haiku` for Atlas and York.

## Usage and cost

### Subscription vs API

- **Subscription:** missions count toward the plan's usage limits (`/usage` shows the share per skill).
- **API:** you pay per token. Set a workspace spend limit in the Console.

Tokens are reported. Costs in money depend on the price and model at the time and are not published; `tools/measure_mission.py` computes them locally.

### Measured runs

P1 to P9 were made with v0.2.0; P10 and P11 with v0.3.0; P12 with v0.3.1; P13 with the 0.4.0 additions and hooks active.

Run on 2026-11-20 with Sonnet 5.5 for engine and satellites, the same goal in all three of the first runs (P1–P3), and human approval after the verdict. The engine's share of the cost uses API list prices with the exact 5m/1h cache split from the logs.

| Run | Mode | Satellite calls | Engine calls | Tokens | Engine share (tokens / cost) |
|---|---|---|---|---|---|
| P1 | light | 2 | 16 | 995,753 | 98% / 86% |
| P2 | standard (1 revision) | 7 | 34 | 3,098,194 | 97% / 83% |
| P3 | light, optimized engine | 2 | 15 | 951,921 | 98% / 83% |
| P4 | standard, optimized (1 of 2 iterations) | 8 (2 retries) | 35 | 3,351,104 | 96.8% / — |
| P5 | full (2 of 2 iterations) | 10 (1 retry) | 60 | 10,844,066 | n/a / 85.5% |
| P6 | light, context by file (1 / 0 iterations) | 2 (0 retries) | 17 | 1,109,597 | n/a / 80.8% |
| P7 | full (2 of 2 iterations) | 11 (1 retry) | 55 | 5,897,816 | n/a / 66.6% |
| P8 | full (2 of 2 iterations) | 8 (0 retries) | 33 | 2,949,479 | n/a / 55.7% |
| P9 | full (3 of 3 iterations) | 14 (2 retries) | 55 | 6,354,227 | n/a / 61.1% |
| P10 | full (2 of 3 iterations) | 13 (2 retries) | 55 | 6,808,741 | n/a / 62.1% |
| P11 | full (1 of 3 iterations) | 10 (0 retries) | 50 | 5,699,992 | n/a / 64.8% |
| P12 | full (2 of 3 iterations) | 12 (1 retry) | 47 | 6,313,756 | 82.3% / 56.8% |
| P13 | full (3 of 3 iterations) | 13 (0 retries) | 50 | 7,055,516 | 82.0% / n/a |

P5 to P9 used Sonnet 5.5 for the engine and the Sonnet satellites, Haiku 5.5 for Atlas and York, and the prices in `tools/pricing.yaml`. The token share of the engine was not recorded for them.

| Run | Deliverables | Result |
|---|---|---|
| P5 | Yes (3 files, 1 more than planned) | Approved |
| P6 | n/a (light mode) | n/a |
| P7 | None: the plan did not cover a deliverable | Approved without deliverables |
| P8 | Execution not reached | Rejected by Shaka at the iteration limit (FAILED) |
| P9 | Yes (2 files) | Approved, execution complete |
| P10 | None | Atlas refused twice; Stella reactivated once with a note, then closed the mission as `incomplete` |
| P11 | Yes (2 files) | Atlas refused once, then wrote them after Stella's note; York reported `ready_to_close: false` without opening the files; Stella chose `close` (`completed`) |
| P12 | Yes (2 files) | First full-mode run to complete with both deliverables and no note from Stella: Atlas wrote both files on its first invocation, York opened both deliverables and reported `ready_to_close: true`; Stella's only action was the approval after the verdict. |
| P13 | Yes (2 files) | Atlas wrote both files on its first invocation; York opened both and reported `ready_to_close: false` (figures mislabelled in `experiment-plan.md`); Stella approved and then chose `close` after the `ops_not_ready` pause (`completed`). |

P9 is the first full-mode run that went end to end with the deliverables planned, written and checked. P10 and P11 were run on 2026-11-26 with the same goal as P5 and P7–P9 (the Startup Validator sample mission), in a sandbox project with a copy of `.claude/`, hooks disabled, Sonnet 5.5 for the engine and the reasoning satellites, Haiku 5.5 for Atlas and York, human approval after the verdict, `max_iterations` 3 and `research_rounds` 2. P12 was run on 2026-11-27 with v0.3.1, with the same goal as P5 and P7–P11 (the Startup Validator sample mission) and the same setup as P10 and P11 (sandbox copy of `.claude/`, hooks disabled, Sonnet 5.5 for the engine and the reasoning satellites, Haiku 5.5 for Atlas and York, `max_iterations` 3, `research_rounds` 2), with the engine started with `--permission-mode auto`. It used 2 of 3 iterations.

**P12 against its pre-set criterion.** Criteria were fixed before the run. Points 1–4 passed (mission completed; Atlas wrote both files on its first invocation without a note; York opened both deliverables and returned a valid `ops_log`; Stella only approved). Point 5, 'no satellite uses up its retry', was worded ambiguously: Pythagoras had one draft rejected for an unknown field and its single retry was accepted, without reaching Stella. Read strictly, point 5 does not pass. Notable findings: York's check was shallow (it missed that one 'Apply at execution' item was only partly applied and described stop rules that are not in the plan); Pythagoras ran 7 web searches in its second research round against the mission's limit of 6 per round, which nothing enforces; the deliverables cite record ids rather than URLs, so a reader of the files cannot open the sources.

**P13 against its pre-set criterion.** P13 was run on 2026-12-03 with the 0.4.0 additions and the hooks active, in Full mode, on the Pro plan, with the sample mission, `max_iterations` 3, `research_rounds` 2, a limit of 6 searches per round, Haiku 5.5 for Atlas and York and Sonnet 5.5 for the other satellites. The 8-point criterion was fixed before the run and measured with a script and with a second, independent method; both agree: 8 of 8 points pass. (1) The mission ended `completed`. (2) Atlas wrote both files on its first invocation and wrote nothing else. (3) York opened both deliverables and returned a valid `ops_log`. (4) The only human actions were the approval and the `ops_not_ready` decision (`close`). (5) All 13 appends were accepted, with no retries. (6) Searches per round (used / attempted / denied) were 6/6/0 in both rounds, with no WebFetch. (7) The citation rules R1–R4 had no violations and coverage was 23 of 23 (P12: 3 of 26 and 8 violations). (8) York answered all 6 items of its apply-at-execution list (not measurable in P12). The run used 3 iterations, 4 critique rounds (P12: 2) and 13 invocations, and 7,055,516 tokens (+11.7% against P12), 5,787,237 of them in the engine; the increase comes mostly from the 4 critique rounds instead of 2. Limits: it is a single run; the effect of each addition, and of the hooks, cannot be separated; the guard's rejection was not observed (denied was 0); "completed" does not mean deliverables without defects: York flagged `ready_to_close: false` because of mislabelled figures in `experiment-plan.md` (429/100 and 429/1,500), and the mission was closed by a human `close` decision; York also cited a "How to verify" step that exists only in one record (r-025, written by Atlas), not in either deliverable; the criterion measures that York answers, not that it is right; and the sources were read as excerpts.

Each configuration was measured with few runs, without enough repetition to estimate variance, and P1 to P3 used a single goal, so treat these as orders of magnitude. P1 ran with failing user-level hooks enabled; P2 and P3 ran with hooks disabled, so part of the P1 → P3 difference may come from that and not from the engine changes.

- Each satellite call costs about 9–15k tokens.
- In P1–P3 (short light-mode runs) the engine re-read about 40–60k tokens per call; this figure comes from the original README and was not re-checked against logs. In full-mode runs the context grows with the conversation: the measured average was about 165k tokens in P5 and about 100k in P9, after passing context by file (see "Where the cost goes").
- The engine is the largest share of the cost (56% to 86% in P5-P12).
- Standard (P2) used ~3.1× the tokens of light (P1) and bought visibly better output: a blocking critique caught an unfinished rule.

Call this the **LLM-orchestrator tax**: the price of using Claude Code as the engine (zero engine code, natural conversation, built-in permissions and web search). Flavors whose engine is code (`02-langgraph`, `04-anthropic-sdk`) should pay mainly for the satellites.

Prices change. They are kept, with their date, in `tools/pricing.yaml`.

### Rework smoke test

2026-12-08, one run, real models (Claude Code 2.1.329, engine on Sonnet in auto permission mode, Claude Haiku 5.5 for Atlas and York), rework with no note. It resumed the finished P13 mission cut back to its `ops_not_ready` pause, so it is not a new full run. Eight criteria were fixed before running; it passed 8 of 8, checked by a script (not in the repository) and by manual review. One criterion was adjusted before the run: a successful `SubagentHandback` counts as a natural subagent ending. Atlas corrected the three defects York had named; York said `ready_to_close: true` while naming four minor new ones, and the mission completed with no second pause. No token total was taken. Limits: one run; a different mission from the flavor 02 smoke test, so the two York verdicts are not a like-for-like comparison; no comparison with and without rework, so nothing is claimed about quality.

### Where the cost goes

In P5 the engine accounted for 85.5% of the cost. Passing each satellite's context by file (each reads its own `contexts/<NN>-<satellite>.json`) and reading records selectively coincided with a lower engine cost in P9 than in P5 (55 engine calls against 60). In our full-mode runs the engine's average context was about 100k tokens in P9 against about 165k in P5, and its output about 42.5k tokens against about 122k. In P9 the engine cost splits into three similar parts: cache writes about 31%, cache reads about 39% and output about 30%. The satellites cost about 1.6 times as much in P9 as in P5; they ran more times in P9 (14 invocations against 10) and with one more iteration. These are a few runs; they show a direction, not a fixed cost, and full-mode cost varies between runs.

### v0.3.1: the JSON-only misreading (isolated test)

Before v0.3.1, Atlas and York could read the engine's "only the JSON array" instruction as a ban on using their tools. In the test, Atlas and York were invoked alone as subagents on frozen contexts from run P11, before and after the change, with success criteria and thresholds fixed before running. Atlas succeeded if both deliverable files were written and a valid `artifact` was delivered; York succeeded if both deliverables were opened and a valid `ops_log` was delivered. The quality of the files was not judged. The test harness lives outside the repository.

| Check (fixed in advance) | Before | After | Fisher, one-sided | Verdict |
|---|---|---|---|---|
| York, 5 attempts | 0/5 | 4/5 | p ≈ 0.024 | passes |
| Atlas, first 5 attempts | 2/5 | 2/5 | p ≈ 0.74 | does not pass |
| Atlas, 15 attempts | 9/15 | 12/15 | p ≈ 0.21 | not demonstrated |

- Looked at after the results (not a pre-set criterion): Atlas wrote both files in 15/15 attempts after the change (9/15 before), York opened both deliverables in 5/5 (0/5 before), and no attempt after the change refused or cited the JSON rule. The remaining failures were delivery-format errors (prose before the JSON or a code fence).
- In 8 interactive attempts after the change, all 8 succeeded with a clean JSON array. In the 4 that used the engine's usual setup (Sonnet main session, auto permission mode), Atlas and York used their tools and returned the JSON array through Claude Code's subagent handback; in the other 4 (Haiku main session, bypass permissions) the handback was not offered and the array came as plain text. Small sample.
- Before the change, a note from Stella in English or in Spanish gave the same rate as no note in the first five attempts (2/5 each); with 5 attempts per condition this does not show that the note has no effect.
- Mean tokens per attempt (main session + subagent): Atlas 159,299 → 193,303; York 115,404 → 186,676 (after the change they act).

## Deliverable coverage

A full-mode plan must cover every deliverable. This came from P7, where the plan left one out and the run ended approved but without deliverables; P8 and P9 checked the fix.

- Edison includes a "Deliverables plan" in the plan.
- Lilith blocks the plan if a deliverable is not planned.
- Shaka has a "Deliverable coverage" item in the checklist and does not approve an incomplete plan. At the iteration limit it must choose APPROVED or REJECTED.
- Atlas treats that list as part of the plan.

## Memory poisoning defenses

Implemented in v0.2.0:

- **Defense 1, external content is untrusted data.** The engine and satellites treat external content as data, not as instructions (for example, text in a search result that asks them to do something).
- **Defense 5, sources shown at approval.** At the HITL checkpoint the engine shows the external sources behind the decision (`sources` subcommand of `punk_records.py`, block "External sources behind this decision"). This lets Stella see what the decision rests on.

Added with core 0.3.0:

- **Defense 2, mandatory provenance.** Every finding states `provenance` and its sources; an `unsourced` finding is not evidence.
- **Defense 4, flags.** Any author can flag suspect records, and the script rejects a verdict that leaves an earlier flag undecided.

Not covered: (3) a mandatory critique of Pythagoras's findings (Lilith reads them and may flag them, but no step requires reviewing each one). The script cannot check that a source is real, nor that a plan stopped depending on a record whose flag was upheld. These defenses reduce risk without removing it.

## Measure your own missions

```
python flavors/01-claude-code/tools/measure_mission.py measure --mission-dir <dir> --label <name>
python flavors/01-claude-code/tools/measure_mission.py compare <summary.csv> <summary.csv> ...
```

| Output | Content |
|---|---|
| `calls.csv` | One row per call, with phase and actor |
| `summary.csv` / `summary.json` | Totals per mission |
| `compare.csv` | Side-by-side table from `compare` |

It reads Claude Code session logs in `~/.claude/projects` and the mission's `events.jsonl`. Dev tool: needs `pyyaml`.

## Models

| Support | Providers |
|---|---|
| Supported | Claude via subscription, Anthropic API, Amazon Bedrock, Google Vertex AI, Microsoft Foundry |
| Experimental, no guarantee | Anthropic-compatible endpoints (e.g. DeepSeek at `https://api.deepseek.com/anthropic`, OpenRouter); OpenAI models only through a gateway (OpenRouter, LiteLLM) |

A model that breaks the draft contract fails visibly: `punk_records.py` rejects the draft and Punk Records stays intact. (A delivery that holds exactly one JSON array inside prose or a code fence is accepted and the extraction is recorded.)

## Known limitations (this release)

- Core 0.3.0 has been observed in two real runs only and 0.3.1 in one full run (P12); see [Status](#flavor-01--claude-code-native) for what real runs have not exercised.
- Stella can only approve or abort at the checkpoint (no "approve with changes").
- The engine's mode suggestion can vary between runs.
- On some Claude Code versions subagents show as "Backgrounded agent" even though the skill asks for the foreground (the engine still waits for each one).
- The engine rewrites each draft to save it, so its output is paid twice.
- York's deliverable check covers structure and the approved plan, but not every 'Apply at execution' item, and it can miss small inconsistencies (P9, P12). It does not check facts on the web.
- The web-search limit is stated in the prompt and in the runtime rules; the [search budget](#search-budget) hook applies it only if Claude Code runs hooks. In P12 (run before the hook existed) Pythagoras exceeded the mission's per-round limit by one search.
- The search budget limits only WebSearch: opening a URL with WebFetch is neither counted nor limited, so Pythagoras can read pages without a cap.
- Atlas (Haiku) can refuse to write the deliverables if the plan defers verification checks to the founder; the mission then pauses as a `refusal`.
- v0.3.1 states that the JSON contract covers only the final response and that satellites use their tools before it (shared protocol, the engine's fixed invocation text and the runtime rules). See [the isolated test](#v031-the-json-only-misreading-isolated-test).
- A satellite can still wrap its final JSON in prose or a code fence. The script accepts such a delivery when it contains exactly one JSON array of record drafts, and records the extraction in the `satellite_idle` event (`payload.delivery`); with no array, several arrays or an unparseable one it still rejects the draft and the engine retries once. Seen in 4 of 20 isolated `claude -p` attempts after the v0.3.1 fix, and in 0 of 8 interactive ones. Replayed offline over the 165 recorded deliveries of earlier runs, the rule recovers 6 of the 11 that the previous check rejected (all from `claude -p`), with no false positives.
- Rework (see [Rework](#rework)) corrects execution defects, not defects of the approved plan; `completed` does not mean defect free. In both rework smoke tests York's second check named defects its first had not, and it was not checked whether they were already there or came from the rewrite; the two verdicts (false in flavor 02, true in flavor 01) come from different missions and are not comparable. There is one run per flavor, so no claim is made that rework improves quality.
- `deliverable.md` lists every `artifact` record, so after a rework the earlier one is superseded but still listed. Only the latest `ops_log` is shown.
- `check-citations` rule R2 also accepts the ids of `ops_log` records, because Atlas can read them.
- There is no resume mode: see [Resuming a mission](#resuming-a-mission).
- In the rework smoke test, Claude Code 2.1.329 ended subagents with `SubagentHandback`, not `end_turn` (engine on Sonnet, auto permission mode). Nothing is claimed about other versions; anyone measuring runs must account for it.

## Structure of the runtime code

`.claude/vegapunk/punk_records.py` is the CLI adapter: option parsing, reading files and stdin, JSON output and exit codes (`0` on success, `1` with an `errors` list on failure). It also starts under `python -P`. The logic itself lives in the `punk_core` package, whose source is [`flavors/_shared/punk_core/`](../_shared/punk_core/):

| Module | Role |
|---|---|
| `protocol.py` | Constants of the protocol (file names, schema version, satellites, default rosters, draft fields, enums) and `EngineError`. |
| `storage.py` | JSON and schema helpers, loading the runtime files, atomic multi-file writes and the schema-version check. |
| `drafts.py` | Validation of satellite drafts (fields per record type, findings, flag resolutions). |
| `context.py` | Selection of the records each satellite may read, and building and writing its context file. |
| `mission.py` | The in-memory `Mission` (phases, pauses, events, records), `load_mission` and `commit`. |
| `views.py` | Read-only views (status, `show`, timeline, sources, context) and the final report. |
| `actions.py` | Mission operations behind the subcommands: `init`, append drafts, `approve`, `decide`, notes, flags, `abort`, fail. |

The copy in `.claude/vegapunk/punk_core/` is **generated**: never edit it by hand. At run time the flavor reads neither `core/` nor `_shared/`, only its own copy, which is what lets you copy `.claude/` into another project.

For how this structure was reached and verified, see [the refactoring report](../../docs/refactoring-a3.md).

## Development

- The generator builds the subagents, `roles.json`, the schema copies, `SKILL.md` and the `punk_core` copy from `core/`, `templates/` and `flavors/_shared/punk_core/`. `--check` fails if anything drifts (CI: `validate-flavor-01.yml`, step "Check generated agents are up to date", also triggered by changes in `core/` and `flavors/_shared/`). Never edit generated files by hand. To change `punk_core`, edit `flavors/_shared/punk_core/`, run `python flavors/01-claude-code/tools/generate_agents.py` and then `--check`.
- Tests (CI step "Run Punk Records tests"): `python -m unittest discover -s flavors/01-claude-code/tests`
- Development dependencies are listed in `requirements.txt`.
