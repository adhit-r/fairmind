import type { ComparisonStatus, DriftStatus } from './api/hooks/useSystemFile'

const comparisons: Record<ComparisonStatus, { reason: string | null; historical: boolean; next: string | null }> = {
  current: { reason: null, historical: false, next: null },
  no_baseline: {
    reason: 'No baseline', historical: false,
    next: 'Run a fairness test if needed, then record a new snapshot with the same attributes and groups.',
  },
  baseline_changed: {
    reason: 'Baseline changed', historical: true,
    next: 'Record a new snapshot against the latest fairness test.',
  },
  superseded: {
    reason: 'System changed', historical: true,
    next: 'Check the fairness baseline and record a snapshot after the system change.',
  },
  stale: {
    reason: 'Snapshot stale', historical: true,
    next: 'Record a new snapshot and check the upload cadence.',
  },
  incomplete: {
    reason: 'Incomplete comparison', historical: false,
    next: 'Check that the attributes and groups match the fairness test and have enough data, then record a new snapshot.',
  },
}

function comparisonDetails(comparison?: ComparisonStatus) {
  // Legacy responses omit the status. A newer, unrecognised status cannot establish stability.
  return comparisons[comparison ?? 'current'] ?? comparisons.incomplete
}

export function historicalSnapshot(comparison?: ComparisonStatus) {
  return comparisonDetails(comparison).historical
}

export function snapshotReason(comparison?: ComparisonStatus) {
  return comparisonDetails(comparison).reason
}

/** A snapshot can measure disparity even when it cannot establish drift. */
export function snapshotStatus(drift: DriftStatus | undefined, passed: boolean | null, comparison?: ComparisonStatus) {
  const { reason, historical } = comparisonDetails(comparison)
  if (reason) {
    // A failed check against a previous baseline is a historical result.
    const failed = passed === false && !historical
    return `${failed ? 'Outside thresholds · ' : ''}Drift unknown · ${reason}`
  }
  if (drift === 'drifting') return 'Drift detected'
  if (drift === 'stable') {
    if (passed === false) return 'Disparity outside thresholds'
    if (passed === true) return 'Stable against the baseline'
  }
  return passed === false ? 'Outside thresholds · Drift unknown' : 'Drift unknown'
}

export function snapshotNextStep(comparison?: ComparisonStatus) {
  return comparisonDetails(comparison).next
}
