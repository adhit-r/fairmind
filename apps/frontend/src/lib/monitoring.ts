import type { DriftStatus } from './api/hooks/useSystemFile'

/** A snapshot can measure disparity even when it cannot establish drift. */
export function snapshotStatus(drift: DriftStatus | undefined, passed: boolean | null) {
  if (drift === 'drifting') return 'Drift detected'
  if (drift === 'stable') {
    if (passed === false) return 'Disparity outside thresholds'
    if (passed === true) return 'Stable against the baseline'
  }
  return passed === false ? 'Outside thresholds · Drift unknown' : 'Drift unknown'
}
