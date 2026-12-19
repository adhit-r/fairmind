import assert from 'node:assert/strict'
import { test } from 'node:test'

import { historicalSnapshot, snapshotNextStep, snapshotStatus } from './monitoring'

test('receiving a snapshot and measuring drift are separate outcomes', () => {
  assert.equal(snapshotStatus(undefined, true), 'Drift unknown')
  assert.equal(snapshotStatus('unknown', true, 'no_baseline'), 'Drift unknown · No baseline')
  assert.equal(snapshotStatus('unknown', false, 'no_baseline'), 'Outside thresholds · Drift unknown · No baseline')
  assert.equal(snapshotStatus('unknown', false, 'incomplete'), 'Outside thresholds · Drift unknown · Incomplete comparison')
  assert.match(snapshotNextStep('incomplete')!, /groups/)
  assert.match(snapshotNextStep('no_baseline')!, /fairness test/)
})

test('historical outcomes cannot show as current stability or drift', () => {
  for (const comparison of ['baseline_changed', 'stale', 'superseded'] as const) {
    assert.ok(historicalSnapshot(comparison))
    const current = snapshotStatus('unknown', true, comparison)
    assert.match(current, /^Drift unknown · /)
    assert.equal(snapshotStatus('stable', true, comparison), current)
    assert.equal(snapshotStatus('drifting', false, comparison), current)
    assert.match(snapshotNextStep(comparison)!, /snapshot/)
  }
})

test('a current comparison can detect drift or disparity independently', () => {
  assert.equal(snapshotStatus('stable', true, 'current'), 'Stable against the baseline')
  assert.equal(snapshotStatus('stable', false, 'current'), 'Disparity outside thresholds')
  assert.equal(snapshotStatus('drifting', false, 'current'), 'Drift detected')
  assert.equal(snapshotNextStep('current'), null)
})
