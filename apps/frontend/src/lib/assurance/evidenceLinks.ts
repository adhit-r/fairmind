import type { Evidence } from '@/lib/api/hooks/useEvidence'
import type { ClauseMap } from '@/lib/api/hooks/useSystemFile'

export function evidenceSystemHref(systemId: string, search = ''): string {
  const query = new URLSearchParams({ system: systemId })
  if (search) query.set('q', search)
  return `/evidence?${query}`
}

export function evidenceRecordHref(systemId: string, evidenceId: string, search = ''): string {
  const query = new URLSearchParams({ system: systemId, evidence: evidenceId })
  if (search) query.set('q', search)
  return `/evidence?${query}`
}

// For upload hints before a record exists and older API responses without gateCheck.
const GATE_CHECK_TYPES: Record<string, string[]> = {
  fairness: ['fairness_test'],
  data_governance: ['data', 'dataset', 'data_governance', 'data_lineage', 'provenance', 'training_data'],
  human_oversight: ['human_oversight', 'policy', 'oversight', 'approval_policy'],
  monitoring: ['monitoring', 'monitoring_snapshot', 'drift'],
  environmental: ['environmental', 'environmental_assessment'],
}

export function releaseCheckForEvidence(type: string) {
  const key = type.trim().toLowerCase()
  return Object.keys(GATE_CHECK_TYPES).find((check) => GATE_CHECK_TYPES[check].includes(key))
}

/** Only the scoped clause map knows which active controls and current results refer to this record. */
export function evidenceContext(
  record: Pick<Evidence, 'id' | 'systemId' | 'type' | 'gateCheck' | 'linkedEntities'>,
  map?: ClauseMap | null,
) {
  const scoped = map?.systemId === record.systemId ? map : null
  const key = record.gateCheck === undefined ? releaseCheckForEvidence(record.type) : record.gateCheck
  const check = key && (scoped?.gateChecks ? scoped.gateChecks.includes(key) : key !== 'environmental') ? key : null
  const controls = new Set(record.linkedEntities.filter((link) => link.entityType === 'control').map((link) => link.entityId))
  const confirmed = new Set(scoped?.confirmed?.map((fw) => fw.key))
  const clauses = scoped?.scoped ? scoped.frameworks.flatMap((fw) => {
    if (!confirmed.has(fw.key)) return []
    return fw.clauses.flatMap((clause) => {
      const linked = clause.assessmentIds?.some((id) => controls.has(id))
      const referenced = clause.checks.some((c) => c.fails
        ? c.failureEvidenceIds?.includes(record.id) : c.evidenceId === record.id)
      return linked || referenced ? [{ framework: fw.key, name: fw.name, control: clause.control, title: clause.title, referenced }] : []
    })
  }) : []
  return { check, clauses }
}
