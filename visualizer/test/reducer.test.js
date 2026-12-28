// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Christian Gonzales Komiya

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';

import { parseEventLog } from '../src/reader.js';
import {
  MODES,
  PHASES,
  RECORD_TYPES,
  RESPONSIBLE_BY_PHASE,
  SATELLITE_IDS,
  applyEvent,
  buildScene,
  initialScene,
} from '../src/reducer.js';

const here = import.meta.dirname;
const repoRoot = path.resolve(here, '..', '..');
const examplePath = path.join(repoRoot, 'core', 'schemas', 'examples', 'events.example.jsonl');
const schemaPath = path.join(repoRoot, 'core', 'schemas', 'event.schema.json');
const architecturePath = path.join(repoRoot, 'core', 'architecture.md');

const exampleEvents = parseEventLog(readFileSync(examplePath, 'utf8')).events;
const prefix = exampleEvents.slice(0, 18);

/** Builds a valid event, overriding only what a test needs. */
function event(overrides = {}) {
  return {
    ts: '2026-11-20T10:00:00Z',
    mission_id: 'mission-0001',
    seq: 1,
    type: 'mission_started',
    actor: 'stella',
    payload: { mode: 'standard', roster: [...SATELLITE_IDS] },
    ...overrides,
  };
}

/** Drops the fields that bookkeeping events are allowed to change. */
function withoutBookkeeping(state) {
  const { lastSeq, anomalies, ...rest } = state;
  return rest;
}

test('initialScene returns the documented empty scene with fresh objects', () => {
  const expected = {
    missionId: null,
    mode: null,
    roster: null,
    phase: null,
    researchRound: 0,
    iteration: 0,
    reworkCycles: 0,
    working: null,
    cards: [],
    pause: null,
    lastDecision: null,
    terminal: null,
    lastSeq: 0,
    anomalies: [],
  };
  const first = initialScene();
  const second = initialScene();
  assert.deepEqual(first, expected);
  assert.notEqual(first, second);
  assert.notEqual(first.cards, second.cards);
  assert.notEqual(first.anomalies, second.anomalies);
});

test('exported enums match the event schema in order', () => {
  const schema = JSON.parse(readFileSync(schemaPath, 'utf8'));
  assert.deepEqual(SATELLITE_IDS, schema.$defs.satelliteId.enum);
  assert.deepEqual(PHASES, schema.$defs.phase.enum);
  assert.deepEqual(RECORD_TYPES, schema.$defs.recordType.enum);

  const started = schema.allOf.find(
    (rule) => rule.if?.properties?.type?.const === 'mission_started',
  );
  assert.ok(started, 'the schema must define a mission_started rule');
  assert.deepEqual(MODES, started.then.properties.payload.properties.mode.enum);
});

test('RESPONSIBLE_BY_PHASE covers exactly the phases with valid values', () => {
  assert.deepEqual(Object.keys(RESPONSIBLE_BY_PHASE).sort(), [...PHASES].sort());
  const allowed = new Set(['stella', ...SATELLITE_IDS]);
  for (const [phase, responsible] of Object.entries(RESPONSIBLE_BY_PHASE)) {
    const valid = responsible === null || allowed.has(responsible);
    assert.ok(valid, `${phase} has an invalid responsible satellite: ${responsible}`);
  }
});

test('RESPONSIBLE_BY_PHASE matches the architecture phase table', () => {
  const lines = readFileSync(architecturePath, 'utf8').split(/\r?\n/);
  const start = lines.findIndex((line) => line.trim().startsWith('| Phase | Active satellite |'));
  assert.notEqual(start, -1, 'architecture.md must contain the "| Phase | Active satellite |" table');

  const fromTable = new Map();
  for (let index = start + 1; index < lines.length; index += 1) {
    const line = lines[index].trim();
    if (!line.startsWith('|')) break;
    if (/^\|[\s:|-]+\|$/.test(line)) continue;

    const cells = line
      .split('|')
      .slice(1, -1)
      .map((cell) => cell.trim());
    const phases = [...cells[0].matchAll(/`([^`]+)`/g)].map((match) => match[1]);
    assert.ok(phases.length > 0, `unparsable phase cell: ${cells[0]}`);

    let responsible;
    if (cells[1] === '—') {
      responsible = null;
    } else {
      const match = cells[1].match(/`([^`]+)`/);
      assert.ok(match, `unparsable satellite cell: ${cells[1]}`);
      responsible = match[1];
    }
    for (const phase of phases) fromTable.set(phase, responsible);
  }

  assert.deepEqual(
    [...fromTable.keys()].sort(),
    [...PHASES].sort(),
    'the architecture table must cover the 13 phases exactly',
  );
  for (const phase of PHASES) {
    assert.equal(
      RESPONSIBLE_BY_PHASE[phase],
      fromTable.get(phase),
      `the responsible for ${phase} differs from architecture.md`,
    );
  }
});

test('buildScene folds the first 18 example events into the expected scene', () => {
  const scene = buildScene(prefix);
  assert.equal(scene.missionId, 'mission-0001');
  assert.equal(scene.mode, 'standard');
  assert.deepEqual(scene.roster, [
    'punk-04-pythagoras',
    'punk-03-edison',
    'punk-02-lilith',
    'punk-01-shaka',
  ]);
  assert.equal(scene.phase, 'HITL_APPROVAL');
  assert.equal(scene.researchRound, 2);
  assert.equal(scene.iteration, 1);
  assert.equal(scene.reworkCycles, 0);
  assert.equal(scene.working, 'stella');
  assert.equal(scene.pause, null);
  assert.equal(scene.lastDecision, null);
  assert.equal(scene.terminal, null);
  assert.equal(scene.lastSeq, 18);
  assert.deepEqual(scene.anomalies, []);
  assert.equal(scene.cards.length, 9);
  assert.deepEqual(scene.cards[0], {
    seq: 2,
    recordId: 'r-001',
    recordType: 'goal',
    author: 'stella',
  });
  assert.deepEqual(scene.cards.at(-1), {
    seq: 17,
    recordId: 'r-009',
    recordType: 'verdict',
    author: 'punk-01-shaka',
  });
});

test('applyEvent follows the example phase by phase', () => {
  const expectations = new Map([
    [1, { phase: 'DEFINED', working: 'stella' }],
    [3, { phase: 'RESEARCH', researchRound: 1, working: 'punk-04-pythagoras' }],
    [5, { researchRound: 2 }],
    [7, { phase: 'IDEATION', working: 'punk-03-edison' }],
    [9, { phase: 'CRITIQUE', working: 'punk-02-lilith' }],
    [12, { phase: 'REVISION', iteration: 1, working: 'punk-03-edison' }],
    [14, { phase: 'CRITIQUE', iteration: 1, working: 'punk-02-lilith' }],
    [16, { phase: 'VERDICT', working: 'punk-01-shaka' }],
    [18, { phase: 'HITL_APPROVAL', working: 'stella' }],
  ]);

  let scene = initialScene();
  for (const current of prefix) {
    scene = applyEvent(scene, current);
    const expected = expectations.get(current.seq);
    if (expected === undefined) continue;
    for (const [key, value] of Object.entries(expected)) {
      assert.equal(scene[key], value, `after seq ${current.seq}, ${key}`);
    }
  }
  assert.equal(scene.lastSeq, 18);
  assert.deepEqual(scene.anomalies, []);
});

test('buildScene is the fold of applyEvent from initialScene', () => {
  assert.deepEqual(buildScene([]), initialScene());
  const manual = prefix.reduce(applyEvent, initialScene());
  assert.deepEqual(buildScene(prefix), manual);
});

test('working filters satellites by roster but never filters stella', () => {
  let scene = applyEvent(
    initialScene(),
    event({ seq: 1, payload: { mode: 'standard', roster: ['punk-03-edison', 'punk-01-shaka'] } }),
  );
  scene = applyEvent(
    scene,
    event({
      seq: 2,
      type: 'phase_changed',
      actor: 'system',
      payload: { from: 'DEFINED', to: 'RESEARCH', research_round: 1 },
    }),
  );
  assert.equal(scene.phase, 'RESEARCH');
  assert.equal(scene.working, null);

  const noRoster = applyEvent(
    initialScene(),
    event({
      seq: 1,
      type: 'phase_changed',
      actor: 'system',
      payload: { from: 'DEFINED', to: 'CRITIQUE' },
    }),
  );
  assert.equal(noRoster.working, 'punk-02-lilith');

  const defined = applyEvent(
    initialScene(),
    event({ seq: 1, payload: { mode: 'light', roster: ['punk-01-shaka'] } }),
  );
  assert.equal(defined.phase, 'DEFINED');
  assert.equal(defined.working, 'stella');
});

test('EXECUTION is worked by atlas when in the roster, otherwise by edison', () => {
  const rosters = {
    light: ['punk-03-edison', 'punk-01-shaka'],
    standard: ['punk-04-pythagoras', 'punk-03-edison', 'punk-02-lilith', 'punk-01-shaka'],
    full: [...SATELLITE_IDS],
  };
  const expected = { light: 'punk-03-edison', standard: 'punk-03-edison', full: 'punk-05-atlas' };
  for (const [mode, roster] of Object.entries(rosters)) {
    let scene = applyEvent(initialScene(), event({ seq: 1, payload: { mode, roster } }));
    scene = applyEvent(
      scene,
      event({
        seq: 2,
        type: 'phase_changed',
        actor: 'system',
        payload: { from: 'DEFINED', to: 'EXECUTION' },
      }),
    );
    assert.equal(scene.phase, 'EXECUTION');
    assert.equal(scene.working, expected[mode], `${mode} mode`);
    assert.deepEqual(scene.anomalies, []);
  }
});

test('satellite_activated and satellite_idle never change the scene', () => {
  const inserted = [
    ...prefix.slice(0, 7),
    event({ seq: 0, type: 'satellite_activated', actor: 'punk-06-york', payload: {} }),
    event({ seq: 0, type: 'satellite_idle', actor: 'punk-05-atlas', payload: {} }),
    ...prefix.slice(7),
  ].map((current, index) => ({ ...current, seq: index + 1 }));

  const base = buildScene(prefix);
  const withSatellites = buildScene(inserted);

  const comparable = (scene) => {
    const { lastSeq, ...rest } = scene;
    return { ...rest, cards: rest.cards.map(({ seq, ...card }) => card) };
  };
  assert.deepEqual(comparable(withSatellites), comparable(base));
  assert.equal(withSatellites.working, base.working);
  assert.equal(withSatellites.lastSeq, inserted.length);
});

test('previous checks reject repeated seqs, other missions and unknown types', () => {
  const started = event({ seq: 5, mission_id: 'mission-a' });
  const scene = applyEvent(initialScene(), started);
  assert.equal(scene.lastSeq, 5);

  const repeated = applyEvent(scene, started);
  assert.equal(repeated.lastSeq, 5);
  assert.deepEqual(repeated.anomalies, [{ seq: 5, reason: 'out of order or repeated seq' }]);

  const lower = applyEvent(scene, event({ seq: 4, mission_id: 'mission-a' }));
  assert.equal(lower.lastSeq, 5);
  assert.deepEqual(lower.anomalies, [{ seq: 4, reason: 'out of order or repeated seq' }]);

  const otherMission = applyEvent(scene, event({ seq: 6, mission_id: 'mission-b' }));
  assert.equal(otherMission.lastSeq, 5);
  assert.equal(otherMission.phase, 'DEFINED');
  assert.deepEqual(otherMission.anomalies, [{ seq: 6, reason: 'event of another mission' }]);

  const unknown = applyEvent(
    scene,
    event({ seq: 6, mission_id: 'mission-a', type: 'mission_paused', payload: {} }),
  );
  assert.equal(unknown.lastSeq, 6);
  assert.deepEqual(unknown.anomalies, [{ seq: 6, reason: 'unknown event type: mission_paused' }]);
});

test('invalid payloads add one anomaly and only advance the bookkeeping', () => {
  const startedState = applyEvent(initialScene(), event({ seq: 1 }));

  const cases = [
    [
      'mission_started mode',
      event({ seq: 2, payload: { mode: 'x', roster: [...SATELLITE_IDS] } }),
      'invalid mission_started payload',
    ],
    [
      'mission_started roster type',
      event({ seq: 2, payload: { mode: 'standard', roster: 'punk-01-shaka' } }),
      'invalid mission_started payload',
    ],
    [
      'mission_started roster item',
      event({ seq: 2, payload: { mode: 'standard', roster: ['punk-99'] } }),
      'invalid mission_started payload',
    ],
    [
      'phase_changed from',
      event({
        seq: 2,
        type: 'phase_changed',
        actor: 'system',
        payload: { from: 'NOPE', to: 'RESEARCH', research_round: 1 },
      }),
      'invalid phase_changed payload',
    ],
    [
      'phase_changed without to',
      event({ seq: 2, type: 'phase_changed', actor: 'system', payload: { from: 'DEFINED' } }),
      'invalid phase_changed payload',
    ],
    [
      'phase_changed without research_round',
      event({
        seq: 2,
        type: 'phase_changed',
        actor: 'system',
        payload: { from: 'DEFINED', to: 'RESEARCH' },
      }),
      'invalid phase_changed payload',
    ],
    [
      'phase_changed research_round 0',
      event({
        seq: 2,
        type: 'phase_changed',
        actor: 'system',
        payload: { from: 'DEFINED', to: 'RESEARCH', research_round: 0 },
      }),
      'invalid phase_changed payload',
    ],
    [
      'record_written empty id',
      event({
        seq: 2,
        type: 'record_written',
        actor: 'stella',
        payload: { record_id: '', record_type: 'goal' },
      }),
      'invalid record_written payload',
    ],
    [
      'record_written type',
      event({
        seq: 2,
        type: 'record_written',
        actor: 'stella',
        payload: { record_id: 'r-001', record_type: 'x' },
      }),
      'invalid record_written payload',
    ],
    [
      'record_written actor',
      event({
        seq: 2,
        type: 'record_written',
        actor: 'system',
        payload: { record_id: 'r-001', record_type: 'goal' },
      }),
      'invalid record_written payload',
    ],
  ];

  for (const [name, badEvent, reason] of cases) {
    const next = applyEvent(startedState, badEvent);
    assert.equal(next.lastSeq, badEvent.seq, name);
    assert.equal(next.anomalies.length, startedState.anomalies.length + 1, name);
    assert.deepEqual(next.anomalies.at(-1), { seq: badEvent.seq, reason }, name);
    assert.deepEqual(withoutBookkeeping(next), withoutBookkeeping(startedState), name);
  }
});

test('a repeated mission_started does not change mode, roster or phase', () => {
  let scene = applyEvent(initialScene(), event({ seq: 1 }));
  const before = withoutBookkeeping(scene);

  scene = applyEvent(scene, event({ seq: 2, payload: { mode: 'full', roster: ['punk-06-york'] } }));

  assert.equal(scene.lastSeq, 2);
  assert.deepEqual(scene.anomalies, [{ seq: 2, reason: 'mission_started repeated' }]);
  assert.deepEqual(withoutBookkeeping(scene), before);
});

test('phase_changed with a mismatched from is applied with one anomaly', () => {
  let scene = applyEvent(initialScene(), event({ seq: 1 }));
  scene = applyEvent(
    scene,
    event({
      seq: 2,
      type: 'phase_changed',
      actor: 'system',
      payload: { from: 'RESEARCH', to: 'IDEATION' },
    }),
  );

  assert.equal(scene.phase, 'IDEATION');
  assert.equal(scene.working, 'punk-03-edison');
  assert.deepEqual(scene.anomalies, [
    { seq: 2, reason: 'phase_changed.from does not match the current phase' },
  ]);
});

test('iteration counts every entry into REVISION and researchRound comes from the payload', () => {
  const change = (seq, from, to, extra = {}) =>
    event({ seq, type: 'phase_changed', actor: 'system', payload: { from, to, ...extra } });

  let scene = initialScene();
  scene = applyEvent(scene, change(1, 'DEFINED', 'CRITIQUE'));
  scene = applyEvent(scene, change(2, 'CRITIQUE', 'REVISION'));
  assert.equal(scene.iteration, 1);

  scene = applyEvent(scene, change(3, 'REVISION', 'CRITIQUE'));
  scene = applyEvent(scene, change(4, 'CRITIQUE', 'VERDICT'));
  scene = applyEvent(scene, change(5, 'VERDICT', 'REVISION'));
  assert.equal(scene.iteration, 2);
  assert.deepEqual(scene.anomalies, []);

  scene = applyEvent(scene, change(6, 'REVISION', 'RESEARCH', { research_round: 5 }));
  assert.equal(scene.researchRound, 5);
});

test('applyEvent is pure: frozen inputs work and nothing is mutated', () => {
  function deepFreeze(value) {
    if (value !== null && typeof value === 'object') {
      for (const key of Object.keys(value)) deepFreeze(value[key]);
      Object.freeze(value);
    }
    return value;
  }

  const frozenEvents = prefix.map((current) => deepFreeze(structuredClone(current)));
  let scene = deepFreeze(initialScene());

  for (const current of frozenEvents) {
    const before = structuredClone(scene);
    const next = applyEvent(scene, current);
    assert.notEqual(next, scene);
    assert.deepEqual(scene, before);
    scene = next;
  }
  assert.equal(scene.lastSeq, 18);

  const beforeCard = scene;
  const afterCard = applyEvent(
    beforeCard,
    deepFreeze(
      event({
        seq: 19,
        type: 'record_written',
        actor: 'stella',
        payload: { record_id: 'r-011', record_type: 'note' },
      }),
    ),
  );
  assert.notEqual(afterCard.cards, beforeCard.cards);
  assert.equal(beforeCard.cards.length, 9);
  assert.equal(afterCard.cards.length, 10);
});

test('applyEvent throws TypeError for non-objects and non-integer seqs', () => {
  for (const bad of [null, undefined, 'event', 5, [], {}, { seq: 1.5 }, { seq: '1' }]) {
    assert.throws(() => applyEvent(initialScene(), bad), TypeError);
  }
});
