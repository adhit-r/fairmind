import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { MonitoringRunSummary } from '@/lib/api/hooks/useSystemFile'
import { snapshotBar, snapshotLabel, workflow } from './WatchPanel'

test('the monitoring workflow installs the CLI from git, so it runs in any repository', () => {
  const yaml = workflow('sys-1', '0 6 * * 1', ['gender'])
  assert.match(yaml, /pipx install fairmind-cli/)
  assert.doesNotMatch(yaml, /pipx install \.\/apps\/cli/)
})

test('a snapshot label names the checks that failed, not just the impact ratio', () => {
  const attr = (checks: Record<string, boolean>) => [{ attribute: 'gender', disparateImpactRatio: 0.9, maxRateDrift: 0.2, worstPsi: null, checks }]
  assert.equal(snapshotLabel({ allChecksPass: true, attributes: attr({ disparate_impact: true }) }, 0.9), 'Lowest impact ratio 0.90, drift unknown')
  assert.equal(snapshotLabel({ allChecksPass: true, driftStatus: 'unknown', attributes: attr({ disparate_impact: true }) }, 0.9), 'Lowest impact ratio 0.90, drift unknown')
  assert.equal(snapshotLabel({ allChecksPass: true, driftStatus: 'stable', attributes: attr({ disparate_impact: true }) }, 0.9), 'Lowest impact ratio 0.90, stable against the baseline')
  assert.equal(
    snapshotLabel({ allChecksPass: false, attributes: attr({ disparate_impact: true, selection_rate_stable: false }) }, 0.9),
    'Lowest impact ratio 0.90, outside thresholds: gender selection-rate drift',
  )
  assert.equal(snapshotLabel({ allChecksPass: true, driftStatus: 'unknown', recordedDriftStatus: 'stable', attributes: [] }, 0.9), 'Lowest impact ratio 0.90, stable against the baseline')
  assert.equal(snapshotLabel({ allChecksPass: null, attributes: [] }, null), 'Lowest impact ratio not available, check result not recorded')
})

const snapshot: MonitoringRunSummary = {
  evidenceId: 'snapshot-1', title: 'First snapshot', createdAt: '2026-11-10T12:00:00Z',
  rows: 200, confidence: 0.9, overallPsi: null, allChecksPass: true, driftStatus: 'stable',
  attributes: [{ attribute: 'gender', disparateImpactRatio: 0.9, maxRateDrift: 0.01, worstPsi: null, checks: {} }],
}
const uploaded = Date.parse(snapshot.createdAt)

test('Watch labels separate historical comparisons from the stable result at upload', () => {
  for (const [comparisonStatus, reason] of [['stale', 'Snapshot stale'], ['baseline_changed', 'Baseline changed'], ['superseded', 'System changed']] as const) {
    const bar = snapshotBar({ ...snapshot, comparisonStatus, recordedDriftStatus: 'stable', driftStatus: 'unknown' }, 24, uploaded)
    assert.equal(bar.status, reason)
    assert.equal(bar.upload, 'Stable against the baseline')
    assert.ok(bar.label.includes('At upload · Lowest impact ratio 0.90, stable against the baseline'))
    assert.ok(bar.label.endsWith('Now · Drift unknown · ' + reason))
    assert.equal(bar.stable, false)
    assert.equal(bar.failed, false)
  }
})

test('each legacy snapshot expires after one and a half cadences and missing values stay unavailable', () => {
  const boundary = uploaded + 36 * 3_600_000
  assert.equal(snapshotBar(snapshot, 24, boundary).status, 'Stable')
  const old = snapshotBar({ ...snapshot, attributes: [] }, 24, boundary + 1)
  assert.equal(old.status, 'Snapshot stale')
  assert.equal(old.ratio, null)
  assert.equal(old.drift, null)
  assert.match(old.label, /Lowest impact ratio not available/)
})

test('a corrected threshold decision never rewrites the original Watch label', () => {
  const corrected = snapshotBar({
    ...snapshot, comparisonStatus: 'current', recordedDriftStatus: 'stable', recordedAllChecksPass: true,
    driftStatus: 'drifting', allChecksPass: false,
  }, 24, uploaded)
  assert.equal(corrected.status, 'Drift detected')
  assert.equal(corrected.upload, 'Stable against the baseline')
  assert.equal(corrected.failed, true)
  assert.match(corrected.label, /stable against the baseline · Now · Drift detected/)
  const unavailable = snapshotBar({ ...snapshot, recordedAllChecksPass: null }, 24, uploaded)
  assert.equal(unavailable.upload, 'Check result not recorded')
  assert.match(unavailable.label, /check result not recorded · Now · Stable/)
})

test('Watch keeps current disparity failures visible without claiming measured drift', () => {
  const bar = snapshotBar({ ...snapshot, comparisonStatus: 'no_baseline', allChecksPass: false, driftStatus: 'unknown' }, 24, uploaded)
  assert.equal(bar.failed, true)
  assert.equal(bar.status, 'Outside thresholds · Drift unknown · No baseline')
})
