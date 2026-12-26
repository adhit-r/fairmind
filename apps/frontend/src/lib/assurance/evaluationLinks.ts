export function evaluationHref(evaluationId: string, systemId?: string | null, runId?: string, findingId?: string): string {
  const path = `/compliance/evaluations/${encodeURIComponent(evaluationId)}`
  const query = new URLSearchParams()
  if (systemId) query.set('system', systemId)
  if (runId) query.set('run', runId)
  if (findingId) query.set('finding', findingId)
  return query.size ? `${path}?${query}` : path
}

export function findingHref(systemId: string, findingId: string): string {
  return `/findings?${new URLSearchParams({ system: systemId, finding: findingId })}`
}

/** A review link must never follow a replacement request on the same finding. */
export function findingReviewHref({ systemId, findingId, proposalId, orgId, updatedAt }: {
  systemId: string
  findingId: string
  proposalId: string
  orgId: string
  updatedAt: string
}) {
  const query = new URLSearchParams({ system: systemId, finding: findingId, proposal: proposalId, org: orgId, version: updatedAt })
  return `/findings?${query}`
}

/** Missing scope allows a chooser. An empty or repeated identifier is an invalid link. */
export function recordParam(query: Pick<URLSearchParams, 'getAll'>, key: string): string | undefined | null {
  const values = query.getAll(key)
  if (!values.length) return undefined
  const [value] = values
  return values.length === 1 && value && value === value.trim() ? value : null
}

/** Keep the original review through a retest and back, even if the finding changes meanwhile.
 * Append only to links already scoped to this system and finding. Preserve duplicate keys
 * so that a malformed link is rejected by the finding page instead of becoming actionable. */
export function findingReviewSuffix(query: Pick<URLSearchParams, 'getAll' | 'has'>): string {
  if (!query.has('proposal') && !query.has('version')) return ''
  const review = new URLSearchParams()
  for (const key of ['proposal', 'org', 'version', 'from', 'type']) {
    for (const value of query.getAll(key)) review.append(key, value)
  }
  return '&' + review.toString()
}
