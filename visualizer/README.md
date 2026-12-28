<!--
SPDX-License-Identifier: Apache-2.0
Copyright 2026 Christian Gonzales Komiya
-->

# Egghead Monitor

## 1. What it is

The Egghead Monitor is the generic, **read-only** visualizer for vegapunk-agents. It consumes the
framework-level artifacts a mission writes and turns them into an animated scene; it never drives a
mission, never mutates its files and assumes nothing about a concrete use case. It is **under
development**, with no target version yet; it shares its version number with the repository.

## 2. Input contract

### events.jsonl

One event per line, defined by [`core/schemas/event.schema.json`](../core/schemas/event.schema.json)
(each flavor's runtime carries a generated copy of the same schema).

Required fields of every event:

| Field | Type | Notes |
| --- | --- | --- |
| `ts` | string, `date-time` | Timestamp of the event. |
| `mission_id` | string | Matches `^[A-Za-z0-9][A-Za-z0-9._-]*$`. |
| `seq` | integer, minimum 1 | Monotonically increasing per mission, starting at 1. |
| `type` | string enum | One of the event types below. |
| `actor` | string enum | `stella`, one of the six satellites, or `system`. |
| `payload` | object | Type-specific; see the table below. |

Exact event types from the schema:

- `mission_started`
- `phase_changed`
- `satellite_activated`
- `satellite_idle`
- `record_written`
- `hitl_requested`
- `hitl_resolved`
- `mission_completed`
- `mission_incomplete`
- `mission_failed`
- `mission_aborted`

### Payload by event type

These rules come from the schema's `allOf` clauses. The base `actor` is any `actorId`, so the
table only narrows it where the schema does:

| Type | Allowed actor | Required payload fields | Relevant values and enums |
| --- | --- | --- | --- |
| `mission_started` | any `actorId` | `mode`, `roster` | `mode`: `light`, `standard`, `full`; `roster` items: `satelliteId` |
| `phase_changed` | any `actorId` | `from`, `to`; `research_round` when `to` is `RESEARCH` | `from`, `to`: phase; `research_round`: integer, minimum 1 |
| `satellite_activated` | satellite (`satelliteId`) | none; optional `phase` | `phase`: phase |
| `satellite_idle` | satellite (`satelliteId`) | none; optional `phase` | `phase`: phase |
| `record_written` | `stella` or satellite (`authorId`) | `record_id`, `record_type` | `record_id`: id pattern; `record_type`: `recordType` |
| `hitl_requested` | any `actorId` | `reason`, `kind`; optional `record_id` | `kind`: `approval`, `refusal`, `ops_not_ready`; `record_id`: id pattern |
| `hitl_resolved` | `stella` | `decision` | `decision`: `approved`, `aborted`, `reactivate`, `incomplete`, `close`, `rework` |
| `mission_completed` | any `actorId` | none | none |
| `mission_incomplete` | any `actorId` | `reason` | `reason`: string |
| `mission_failed` | any `actorId` | `reason` | `reason`: string |
| `mission_aborted` | any `actorId` | `reason` | `reason`: string |

Enumerations from the schema:

- `mode`: `light`, `standard`, `full`.
- `phase`: `DEFINED`, `RESEARCH`, `IDEATION`, `CRITIQUE`, `REVISION`, `VERDICT`, `HITL_APPROVAL`,
  `EXECUTION`, `OPERATIONS`, `COMPLETED`, `INCOMPLETE`, `FAILED`, `ABORTED`.
  The satellite active in `EXECUTION` is `punk-05-atlas` when it is in the mission roster; without
  it (final correction, specification 0.6.0) it is `punk-03-edison`.
- `kind`: `approval`, `refusal`, `ops_not_ready`.
- `decision`: `approved`, `aborted`, `reactivate`, `incomplete`, `close`, `rework`.
- `recordType` (payload `record_type`): `goal`, `finding`, `proposal`, `critique`, `revision`,
  `verdict`, `approval`, `artifact`, `ops_log`, `flag`, `refusal`, `note`.

The schema does not close `payload` (`additionalProperties` is not set to `false` there), so a
payload may carry extra fields; the table lists only the fields the schema defines. The event
object itself does reject unknown top-level fields.

### Reader rules

The monitor treats the event log as an **untrusted, whole-file snapshot**, not as an append-only
stream:

- The file may be rewritten in full on every commit, so it is **re-read completely** and events are
  **deduplicated by `seq`**. The reader never follows a byte offset.
- When the same `seq` appears on more than one line, the **first occurrence wins**; later ones are
  counted as duplicates and dropped.
- An unreadable line is **skipped and counted**, never fatal.
- An unknown `type` is **ignored without failing**.
- `satellite_activated` and `satellite_idle` are optional (SHOULD), so the scene never depends on
  them.
- A satellite failure leaves **no event of its own**, so the monitor cannot show it directly; it only
  reflects what the mission-level events report.
- Events carry **no record text**: the actual record text lives in `punk-records.json`.
- Several events produced by one commit share the same `ts`, so **playback keeps its own pace**
  instead of trusting timestamps for timing.

### Optional inputs

- `punk-records.json`: the mission document with the record contents.
- `contexts/`: per-satellite context files, when the mission wrote them.

Both are optional: without them the monitor still plays the event log.

## 3. Modes

- **Playback**: loads a single events file (plus the optional inputs) and replays the mission at a
  controllable pace.
- **Live**: watches a mission folder served by a **minimal local server built on Python's standard
  `http.server`**. The server is read-only, is confined to the folder it was given, rejects any path
  that resolves outside it, and writes nothing. Each request reads the file **completely and closes
  it immediately**; the server never keeps it open (to be verified on Windows in F4-3).

## 4. Technical decisions

- **Pure JavaScript + `<canvas>` + hand-written CSS** with custom properties (variables). No
  Tailwind, no Phaser, no Three.js.
- **2D top-down pixel art**. Sprites are plain **matrices in JavaScript**; there are no image files.
- The **inactive roster stays still and dimmed**; motion is reserved for what is actually happening.

## 5. Scene principles

- Nothing travels directly from one satellite to another: **everything passes through Punk
  Records**.
- Punk Records is drawn as a **console-archive with a tape of cards that only grows**.
- Record content is always rendered as **text, never as HTML**.

## 6. JavaScript tests

What exists today:

- Node.js `v26.13.0` and npm `11.20.0` are available on the development machine.
- The repository has **no `package.json`**, so there is no JavaScript test harness, runner or
  dependency set yet. The repository's automated tests are Python-based.

What is still to decide:

- The test runner and assertion style for the monitor's JavaScript.
- A **mutation testing** tool to detect "dead mutants" (mutations that survive the suite). This is
  **not chosen yet**. Compatible options, given Node/npm are present but no npm project exists:
  1. **Stryker Mutator** (`@stryker-mutator/core`), if a `package.json` and a test runner are
     introduced.
  2. **A small custom Node script** that copies the source, applies simple mutations and compares
     test outcomes, with no external dependency.

  **Pending decision.**

## 7. Status

**Planned.** No visualizer code exists yet: this document fixes its contract and decisions before
implementation.
