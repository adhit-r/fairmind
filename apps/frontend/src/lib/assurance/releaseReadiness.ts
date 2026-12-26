/** Only the effective verdict belongs here. A proposed decision can differ after rejection. */
type Gate = { verdict: string | null; approvalStatus?: string | null; retired?: boolean | null }
type Check = { state: string; evidenceClass?: string | null; fails?: boolean; stale?: boolean }

export function gateReadiness(gate: Gate) {
  if (gate.retired) return 'Retired · Release blocked'
  switch (gate.verdict) {
    case 'go': return 'Evidence ready'
    case 'conditional_go': return 'Conditions apply'
    case 'no_go': return 'Release blocked'
    default: return 'No verdict recorded'
  }
}

export function releaseReview(gate: Gate) {
  if (gate.retired) return gate.approvalStatus === 'approved' ? 'Historical approval' : 'Review closed'
  switch (gate.approvalStatus) {
    case 'pending': return 'Awaiting reviewer'
    case 'approved': return 'Approval recorded'
    case 'rejected': return 'Request rejected'
    case 'not_requested': return 'Approval not requested'
    default: return 'Approval status unavailable'
  }
}

export function releaseSummary(gate: Gate) {
  return `${gateReadiness(gate)} · ${releaseReview(gate)}`
}

export const isMeasurement = (source?: string | null) =>
  source === 'measured' || source === 'measured_live' || source === 'computed_from_upload'

/** A proven check may be a tool estimate. A low-confidence measurement can have state 'attested'. */
export function gateCheckLabel(check: Check) {
  if (check.fails) return 'Fails'
  if (check.stale) return 'Out of date'
  if (check.state === 'open') return 'Open'
  if (check.evidenceClass === 'manual') return 'Attested'
  if (check.evidenceClass === 'tool_estimated') return 'Tool estimate'
  if (isMeasurement(check.evidenceClass)) return check.state === 'proven' ? 'Measured' : 'Measured (limited confidence)'
  return check.state === 'attested' ? 'Attested' : 'Source unavailable'
}

export function gateCheckSummary(checks: Check[]) {
  const counts = new Map<string, number>()
  for (const check of checks) {
    const label = gateCheckLabel(check)
    counts.set(label, (counts.get(label) ?? 0) + 1)
  }
  return Array.from(counts, ([label, n]) => {
    const text = label === 'Fails' ? 'failing' : label === 'Tool estimate' && n > 1 ? 'tool estimates' : label.toLowerCase()
    return `${n} ${text}`
  }).join(' · ') || 'No checks recorded'
}
