// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Christian Gonzales Komiya

/**
 * Pure reader for mission event logs (JSON Lines).
 *
 * The reader has no imports and performs no I/O, so the same module runs in a browser and in Node.
 * It treats the log as an untrusted, whole-file snapshot: every line is handled independently and a
 * bad line is counted, never fatal.
 */

/** Event types accepted by the reader, in the order defined by the event schema. */
export const EVENT_TYPES = [
  'mission_started',
  'phase_changed',
  'satellite_activated',
  'satellite_idle',
  'record_written',
  'hitl_requested',
  'hitl_resolved',
  'mission_completed',
  'mission_incomplete',
  'mission_failed',
  'mission_aborted',
];

const EVENT_TYPE_SET = new Set(EVENT_TYPES);

/** Fields every event must carry, as checked by the reader. */
const REQUIRED_FIELDS = ['ts', 'mission_id', 'seq', 'type', 'actor', 'payload'];

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/**
 * Checks only the minimum structure shared by every event: the six required fields and their basic
 * types. Enumerations, patterns and type-specific payload fields are intentionally left to the
 * reducer that consumes the events.
 */
function hasMinimumStructure(value) {
  if (!isPlainObject(value)) return false;
  for (const field of REQUIRED_FIELDS) {
    if (!Object.hasOwn(value, field)) return false;
  }
  if (typeof value.ts !== 'string') return false;
  if (typeof value.mission_id !== 'string') return false;
  if (!Number.isInteger(value.seq) || value.seq < 1) return false;
  if (typeof value.type !== 'string') return false;
  if (typeof value.actor !== 'string') return false;
  return isPlainObject(value.payload);
}

function stripTrailingCarriageReturn(line) {
  return line.endsWith('\r') ? line.slice(0, -1) : line;
}

/**
 * Reads a whole event log.
 *
 * Lines are handled independently, in this order: blank lines are ignored, unparsable or
 * structurally invalid lines are skipped, unknown event types are ignored without reserving their
 * seq, repeated seq values are dropped, and everything else is accepted. Accepted events are
 * returned sorted by seq.
 *
 * @param {string} text Raw content of an events file.
 * @returns {{events: object[], skipped: number, ignored: number, duplicates: number,
 *   problems: {line: number, kind: string, reason: string}[]}} The accepted events and the counters
 *   plus per-line problems, where line is 1-based and kind is 'skipped', 'ignored' or 'duplicate'.
 */
export function parseEventLog(text) {
  if (typeof text !== 'string') {
    throw new TypeError('parseEventLog expects the event log as a string');
  }

  const events = [];
  const problems = [];
  const acceptedSeqs = new Set();
  let skipped = 0;
  let ignored = 0;
  let duplicates = 0;

  const lines = text.split('\n');
  for (let index = 0; index < lines.length; index += 1) {
    const line = stripTrailingCarriageReturn(lines[index]);
    if (line.trim() === '') continue;

    const lineNumber = index + 1;
    let parsed;
    try {
      parsed = JSON.parse(line);
    } catch {
      skipped += 1;
      problems.push({ line: lineNumber, kind: 'skipped', reason: 'invalid JSON' });
      continue;
    }

    if (!hasMinimumStructure(parsed)) {
      skipped += 1;
      problems.push({ line: lineNumber, kind: 'skipped', reason: 'missing or invalid required field' });
      continue;
    }

    if (!EVENT_TYPE_SET.has(parsed.type)) {
      ignored += 1;
      problems.push({ line: lineNumber, kind: 'ignored', reason: `unknown event type: ${parsed.type}` });
      continue;
    }

    if (acceptedSeqs.has(parsed.seq)) {
      duplicates += 1;
      problems.push({ line: lineNumber, kind: 'duplicate', reason: `duplicate seq: ${parsed.seq}` });
      continue;
    }

    acceptedSeqs.add(parsed.seq);
    events.push(parsed);
  }

  events.sort((a, b) => a.seq - b.seq);

  return { events, skipped, ignored, duplicates, problems };
}
