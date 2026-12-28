// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Christian Gonzales Komiya

/**
 * Pure reducer for mission event logs.
 *
 * The reducer has no imports and performs no I/O, so the same module runs in a browser and in
 * Node. It folds the events of one mission into a small scene state: the current phase, the
 * satellite working on it, the cards written to Punk Records and the anomalies found in the log.
 *
 * Every result is a new object: the input state and the input event are never mutated.
 */

/** Canonical satellite ids, in the order of the event schema. */
export const SATELLITE_IDS = [
  'punk-01-shaka',
  'punk-02-lilith',
  'punk-03-edison',
  'punk-04-pythagoras',
  'punk-05-atlas',
  'punk-06-york',
];

/** Mission phases, in the order of the event schema. */
export const PHASES = [
  'DEFINED',
  'RESEARCH',
  'IDEATION',
  'CRITIQUE',
  'REVISION',
  'VERDICT',
  'HITL_APPROVAL',
  'EXECUTION',
  'OPERATIONS',
  'COMPLETED',
  'INCOMPLETE',
  'FAILED',
  'ABORTED',
];

/** Record types, in the order of the event schema. */
export const RECORD_TYPES = [
  'goal',
  'finding',
  'proposal',
  'critique',
  'revision',
  'verdict',
  'approval',
  'artifact',
  'ops_log',
  'flag',
  'refusal',
  'note',
];

/** Activation modes accepted by mission_started. */
export const MODES = ['light', 'standard', 'full'];

/**
 * Satellite responsible for each phase, taken from the mission lifecycle.
 * Terminal phases have no responsible satellite.
 */
export const RESPONSIBLE_BY_PHASE = {
  DEFINED: 'stella',
  RESEARCH: 'punk-04-pythagoras',
  IDEATION: 'punk-03-edison',
  CRITIQUE: 'punk-02-lilith',
  REVISION: 'punk-03-edison',
  VERDICT: 'punk-01-shaka',
  HITL_APPROVAL: 'stella',
  EXECUTION: 'punk-05-atlas',
  OPERATIONS: 'punk-06-york',
  COMPLETED: null,
  INCOMPLETE: null,
  FAILED: null,
  ABORTED: null,
};

const SATELLITE_SET = new Set(SATELLITE_IDS);
const PHASE_SET = new Set(PHASES);
const RECORD_TYPE_SET = new Set(RECORD_TYPES);
const MODE_SET = new Set(MODES);

/** Same id pattern as the schema's id definition. */
const ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function anomaly(seq, reason) {
  return { seq, reason };
}

function withAnomaly(state, seq, reason) {
  return { ...state, anomalies: [...state.anomalies, anomaly(seq, reason)] };
}

/**
 * Satellite that works on a phase, or null when nobody does.
 *
 * `stella` is never filtered: she is not a satellite. A satellite is filtered out when the
 * mission has a roster and the roster does not include it. With no roster nothing is filtered.
 * EXECUTION is the one phase with two possible satellites: punk-05-atlas when it is in the
 * roster, punk-03-edison (final correction) otherwise.
 */
function workingFor(phase, roster) {
  let responsible = RESPONSIBLE_BY_PHASE[phase] ?? null;
  // Final correction (spec 0.6.0): without punk-05-atlas in the roster, punk-03-edison executes.
  if (phase === 'EXECUTION' && roster !== null && !roster.includes('punk-05-atlas')) {
    responsible = 'punk-03-edison';
  }
  if (responsible === null) return null;
  if (responsible === 'stella') return 'stella';
  if (roster !== null && !roster.includes(responsible)) return null;
  return responsible;
}

/** Empty scene, the starting point of a fold. Every call returns fresh arrays. */
export function initialScene() {
  return {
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
}

/**
 * Applies one event to a scene and returns the next scene.
 *
 * The event must be an object with an integer seq. Out-of-order events and events of another
 * mission are recorded as anomalies without moving lastSeq; everything else advances lastSeq,
 * even when its payload is invalid or its type is unknown.
 *
 * @param {object} state Scene returned by initialScene or by an earlier call.
 * @param {object} event One event of the mission log.
 * @returns {object} A new scene.
 */
export function applyEvent(state, event) {
  if (!isPlainObject(event)) {
    throw new TypeError('applyEvent expects the event as an object');
  }
  if (!Number.isInteger(event.seq)) {
    throw new TypeError('applyEvent expects event.seq to be an integer');
  }

  if (event.seq <= state.lastSeq) {
    return withAnomaly(state, event.seq, 'out of order or repeated seq');
  }

  if (state.missionId !== null && event.mission_id !== state.missionId) {
    return withAnomaly(state, event.seq, 'event of another mission');
  }

  const base = {
    ...state,
    missionId: state.missionId === null ? event.mission_id : state.missionId,
    lastSeq: event.seq,
  };
  const payload = event.payload ?? {};

  switch (event.type) {
    case 'mission_started': {
      const valid =
        MODE_SET.has(payload.mode) &&
        Array.isArray(payload.roster) &&
        payload.roster.every((id) => SATELLITE_SET.has(id));
      if (!valid) {
        return withAnomaly(base, event.seq, 'invalid mission_started payload');
      }
      if (base.phase !== null) {
        return withAnomaly(base, event.seq, 'mission_started repeated');
      }
      const roster = [...payload.roster];
      return {
        ...base,
        mode: payload.mode,
        roster,
        phase: 'DEFINED',
        working: workingFor('DEFINED', roster),
      };
    }
    case 'phase_changed': {
      const validFrom = PHASE_SET.has(payload.from);
      const validTo = PHASE_SET.has(payload.to);
      const validRound =
        payload.to !== 'RESEARCH' ||
        (Number.isInteger(payload.research_round) && payload.research_round >= 1);
      if (!validFrom || !validTo || !validRound) {
        return withAnomaly(base, event.seq, 'invalid phase_changed payload');
      }
      let next = base;
      if (base.phase !== null && base.phase !== payload.from) {
        next = withAnomaly(next, event.seq, 'phase_changed.from does not match the current phase');
      }
      const applied = { ...next, phase: payload.to, working: workingFor(payload.to, next.roster) };
      if (payload.to === 'RESEARCH') applied.researchRound = payload.research_round;
      if (payload.to === 'REVISION') applied.iteration = next.iteration + 1;
      return applied;
    }
    case 'record_written': {
      const validId = typeof payload.record_id === 'string' && ID_PATTERN.test(payload.record_id);
      const validType = RECORD_TYPE_SET.has(payload.record_type);
      const validActor = event.actor === 'stella' || SATELLITE_SET.has(event.actor);
      if (!validId || !validType || !validActor) {
        return withAnomaly(base, event.seq, 'invalid record_written payload');
      }
      return {
        ...base,
        cards: [
          ...base.cards,
          {
            seq: event.seq,
            recordId: payload.record_id,
            recordType: payload.record_type,
            author: event.actor,
          },
        ],
      };
    }
    case 'satellite_activated':
    case 'satellite_idle':
      // Optional events: the scene never depends on them.
      return base;
    case 'hitl_requested':
    case 'hitl_resolved':
    case 'mission_completed':
    case 'mission_incomplete':
    case 'mission_failed':
    case 'mission_aborted':
      // Provisional: handled in the next step (F4-1b2).
      return base;
    default:
      return withAnomaly(base, event.seq, `unknown event type: ${event.type}`);
  }
}

/**
 * Folds a whole event sequence into a scene.
 *
 * @param {object[]} events Events in log order.
 * @returns {object} The final scene.
 */
export function buildScene(events) {
  return events.reduce(applyEvent, initialScene());
}
