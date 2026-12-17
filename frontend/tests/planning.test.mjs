import test from 'node:test';
import assert from 'node:assert/strict';
import { coordinatesAreValid, istInput, presetPlan, toIst, toggleVenue, upcoming, validatePlan } from '../src/services/planning.ts';

const now = Date.parse('2026-12-17T22:45:00+05:30');
test('upcoming range crosses midnight in IST with its offset preserved', () => {
  assert.deepEqual(upcoming(now), { start:'2026-12-17T23:00', end:'2026-12-18T03:00' });
  const plan = presetPlan('delhi_local',now);
  assert.equal(plan.latest_end,'2026-12-18T03:00:00+05:30');
  assert.equal(plan.original_plan, undefined);
  assert.equal(plan.forecast_mode, 'auto');
  assert.equal(plan.ranking_strategy, 'balanced');
  assert.equal(istInput('2026-12-17T18:30:00Z'),'2026-12-18T00:00');
  assert.doesNotThrow(() => validatePlan(plan,now));
});

test('invalid hours, dates, past times and duration are rejected', () => {
  assert.throws(() => toIst('2026-12-17T23:35'),/whole/);
  assert.throws(() => toIst('2026-02-30T12:00'),/valid/);
  const plan = presetPlan('delhi_local',now);
  assert.throws(() => validatePlan(plan, Date.parse(plan.earliest_start)),/future/);
  assert.throws(() => validatePlan({ ...plan,duration_minutes:90 }, now),/duration/);
  assert.throws(() => validatePlan({ ...plan,latest_end:'2026-12-18T11:00:00+05:30' },now),/12/);
  assert.doesNotThrow(() => validatePlan({ ...plan,forecast_mode:'regional_only',
    latest_end:'2026-12-18T10:00:00+05:30' },now));
});

test('venue bounds and duplicate coordinates are enforced', () => {
  const full = ['a','b','c','d','e'];
  assert.equal(toggleVenue(full,'f'),full);
  assert.deepEqual(toggleVenue(full,'c'),['a','b','d','e']);
  assert.equal(coordinatesAreValid(90.1,77),false);
  assert.equal(coordinatesAreValid(28,77),true);
  const plan = presetPlan('delhi_local',now);
  assert.throws(() => validatePlan({ ...plan,locations:[] },now),/one to five/);
  const samePoint = { ...plan.locations[0],location_id:'another-id' };
  assert.throws(() => validatePlan({ ...plan,locations:[plan.locations[0],samePoint] },now),/distinct/);
  assert.throws(() => validatePlan({ ...plan,original_plan:{ ...plan.original_plan,location_id:'missing' } },now),/original/);
});
