// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Christian Gonzales Komiya

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';

import { EVENT_TYPES, parseEventLog } from '../src/reader.js';

const here = import.meta.dirname;
const repoRoot = path.resolve(here, '..', '..');
const examplePath = path.join(repoRoot, 'core', 'schemas', 'examples', 'events.example.jsonl');
const schemaPath = path.join(repoRoot, 'core', 'schemas', 'event.schema.json');

function baseEvent(overrides = {}) {
  return {
    ts: '2026-11-20T10:00:00Z',
    mission_id: 'mission-0001',
    seq: 1,
    type: 'mission_started',
    actor: 'stella',
    payload: {},
    ...overrides,
  };
}

function asLine(overrides = {}) {
  return JSON.stringify(baseEvent(overrides));
}

function expectClassifiedAsSkipped(text) {
  const result = parseEventLog(text);
  assert.equal(result.skipped, 1);
  assert.equal(result.ignored, 0);
  assert.equal(result.duplicates, 0);
  assert.deepEqual(result.events, []);
  assert.equal(result.problems.length, 1);
  assert.equal(result.problems[0].line, 1);
  assert.equal(result.problems[0].kind, 'skipped');
  assert.equal(typeof result.problems[0].reason, 'string');
}

test('reads the example log completely and in ascending seq order', () => {
  const text = readFileSync(examplePath, 'utf8');
  const result = parseEventLog(text);
  assert.equal(result.events.length, 23);
  assert.equal(result.skipped, 0);
  assert.equal(result.ignored, 0);
  assert.equal(result.duplicates, 0);
  assert.deepEqual(result.problems, []);
  for (let index = 1; index < result.events.length; index += 1) {
    assert.ok(result.events[index].seq > result.events[index - 1].seq);
  }
});

test('EVENT_TYPES matches the schema enum as a set and in order', () => {
  const schema = JSON.parse(readFileSync(schemaPath, 'utf8'));
  const schemaTypes = schema.properties.type.enum;
  assert.deepEqual([...EVENT_TYPES].sort(), [...schemaTypes].sort());
  assert.deepEqual(EVENT_TYPES, schemaTypes);
});

test('blank lines and CRLF do not change the result compared with clean LF', () => {
  const lines = [
    asLine({ seq: 1 }),
    asLine({ seq: 2, type: 'record_written', payload: { record_id: 'r-001', record_type: 'goal' } }),
    asLine({ seq: 3, type: 'mission_completed' }),
  ];
  const cleanLf = lines.join('\n');
  const crlf = lines.join('\r\n');
  const withBlankLines = ['', lines[0], '   \t', lines[1], lines[2], '', '\r'].join('\n');
  const expected = parseEventLog(cleanLf);
  assert.equal(expected.events.length, 3);
  assert.deepEqual(parseEventLog(crlf), expected);
  assert.deepEqual(parseEventLog(withBlankLines), expected);
});

test('a broken JSON line is skipped without touching the other lines', () => {
  const text = [
    asLine({ seq: 1 }),
    asLine({ seq: 2, type: 'mission_completed' }),
    '{"ts": "broken"',
    asLine({ seq: 3, type: 'mission_aborted', payload: { reason: 'x' } }),
  ].join('\n');
  const result = parseEventLog(text);
  assert.equal(result.skipped, 1);
  assert.equal(result.events.length, 3);
  assert.deepEqual(
    result.events.map((event) => event.seq),
    [1, 2, 3],
  );
  assert.equal(result.problems.length, 1);
  assert.equal(result.problems[0].line, 3);
  assert.equal(result.problems[0].kind, 'skipped');
});

const invalidStructureCases = [
  ['JSON null', 'null'],
  ['JSON array', '[1]'],
  ['JSON string', '"x"'],
  ['JSON number', '5'],
  ['seq 0', asLine({ seq: 0 })],
  ['seq 1.5', asLine({ seq: 1.5 })],
  ['seq "1"', asLine({ seq: '1' })],
  ['payload null', asLine({ payload: null })],
  ['payload array', asLine({ payload: [] })],
  ['payload string', asLine({ payload: 'x' })],
];

for (const field of ['ts', 'mission_id', 'seq', 'type', 'actor', 'payload']) {
  const event = baseEvent();
  delete event[field];
  invalidStructureCases.push([`missing ${field}`, JSON.stringify(event)]);
}

for (const [name, text] of invalidStructureCases) {
  test(`invalid structure is skipped: ${name}`, () => {
    expectClassifiedAsSkipped(text);
  });
}

test('an unknown but well-formed type is ignored and does not reserve its seq', () => {
  const text = [
    asLine({ seq: 7, type: 'mission_paused' }),
    asLine({ seq: 7, type: 'mission_completed' }),
  ].join('\n');
  const result = parseEventLog(text);
  assert.equal(result.ignored, 1);
  assert.equal(result.skipped, 0);
  assert.equal(result.events.length, 1);
  assert.equal(result.events[0].seq, 7);
  assert.equal(result.events[0].type, 'mission_completed');
  assert.equal(result.problems.length, 1);
  assert.equal(result.problems[0].line, 1);
  assert.equal(result.problems[0].kind, 'ignored');
});

test('a repeated seq keeps the first occurrence', () => {
  const text = [
    asLine({ seq: 4, type: 'record_written', payload: { record_id: 'r-001', marker: 'first' } }),
    asLine({ seq: 4, type: 'record_written', payload: { record_id: 'r-002', marker: 'second' } }),
  ].join('\n');
  const result = parseEventLog(text);
  assert.equal(result.duplicates, 1);
  assert.equal(result.events.length, 1);
  assert.equal(result.events[0].payload.marker, 'first');
  assert.equal(result.problems.length, 1);
  assert.equal(result.problems[0].line, 2);
  assert.equal(result.problems[0].kind, 'duplicate');
});

test('an identical repeated line is still a duplicate', () => {
  const line = asLine({ seq: 4, type: 'mission_completed' });
  const result = parseEventLog([line, line].join('\n'));
  assert.equal(result.duplicates, 1);
  assert.equal(result.events.length, 1);
});

test('events are sorted by seq even when the file is unordered', () => {
  const text = [
    asLine({ seq: 3, type: 'mission_completed' }),
    asLine({ seq: 1 }),
    asLine({ seq: 2, type: 'phase_changed', payload: { from: 'DEFINED', to: 'RESEARCH', research_round: 1 } }),
  ].join('\n');
  const result = parseEventLog(text);
  assert.deepEqual(
    result.events.map((event) => event.seq),
    [1, 2, 3],
  );
});

test('empty text yields no events and zero counters', () => {
  const result = parseEventLog('');
  assert.deepEqual(result, { events: [], skipped: 0, ignored: 0, duplicates: 0, problems: [] });
});

test('non-string input throws TypeError', () => {
  for (const value of [undefined, null, 5, { text: '' }]) {
    assert.throws(() => parseEventLog(value), TypeError);
  }
});

test('re-reading a rewritten file starts with the events of the partial reading', () => {
  const text = readFileSync(examplePath, 'utf8');
  const partialText = text.split('\n').slice(0, 9).join('\n');
  const partial = parseEventLog(partialText);
  const full = parseEventLog(text);
  assert.ok(partial.events.length > 0);
  assert.ok(partial.events.length < full.events.length);
  assert.deepEqual(full.events.slice(0, partial.events.length), partial.events);
});

test('parsing the same text twice gives deeply equal results', () => {
  const text = [
    asLine({ seq: 2 }),
    'not json',
    asLine({ seq: 1 }),
    asLine({ seq: 2 }),
    asLine({ seq: 3, type: 'unknown_type' }),
  ].join('\n');
  assert.deepEqual(parseEventLog(text), parseEventLog(text));
});
