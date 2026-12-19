import type { ComparisonStatus, DriftStatus } from './api/hooks/useSystemFile'

const comparisonReason = {
  no_baseline: 'No baseline',
  baseline_changed: 'Baseline changed',
  superseded: 'System changed',
  stale: 'Snapshot stale',
  incomplete: 'Incomplete comparison',
}

export function historicalSnapshot(comparison?: ComparisonStatus) {
  return comparison === 'baseline_changed' || comparison === 'superseded' || comparison === 'stale'
}

/** A snapshot can measure disparity even when it cannot establish drift. */
export function snapshotStatus(drift: DriftStatus | undefined, passed: boolean | null, comparison?: ComparisonStatus) {
  if (comparison && comparison !== 'current') {
    // A failed check against a previous baseline is a historical result.
    const failed = passed === false && !historicalSnapshot(comparison)
    return `${failed ? 'Outside thresholds · ' : ''}Drift unknown · ${comparisonReason[comparison]}`
  }
  if (drift === 'drifting') return 'Drift detected'
  if (drift === 'stable') {
    if (passed === false) return 'Disparity outside thresholds'
    if (passed === true) return 'Stable against the baseline'
  }
  return passed === false ? 'Outside thresholds · Drift unknown' : 'Drift unknown'
}

export function snapshotNextStep(comparison?: ComparisonStatus) {
  switch (comparison) {
    case 'no_baseline': return 'Run a fairness test if needed, then record a new snapshot with the same attributes and groups.'
    case 'baseline_changed': return 'Record a new snapshot against the latest fairness test.'
    case 'superseded': return 'Check the fairness baseline and record a snapshot after the system change.'
    case 'stale': return 'Record a new snapshot and check the upload cadence.'
    case 'incomplete': return 'Check that the attributes and groups match the fairness test and have enough data, then record a new snapshot.'
    default: return null
  }
}
