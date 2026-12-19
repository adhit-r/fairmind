import assert from 'node:assert/strict'
import { test } from 'node:test'

import { historicalSnapshot, snapshotNextStep, snapshotReason, snapshotStatus } from './monitoring'

test('comparison reasons distinguish historical snapshots from gaps in current evidence', () => {
  for (const comparison of [undefined, 'current'] as const) {
    assert.equal(snapshotReason(comparison), null)
    assert.equal(snapshotNextStep(comparison), null)
    assert.equal(historicalSnapshot(comparison), false)
  }
  for (const comparison of ['no_baseline', 'incomplete'] as const) {
    assert.equal(historicalSnapshot(comparison), false)
  }
  assert.equal(snapshotReason('stale'), 'Snapshot stale')
  assert.equal(snapshotReason('superseded'), 'System changed')
  assert.equal(snapshotReason('baseline_changed'), 'Baseline changed')
})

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
