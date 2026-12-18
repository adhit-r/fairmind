export function evidenceSystemHref(systemId: string): string {
  return `/evidence?${new URLSearchParams({ system: systemId })}`
}

export function evidenceRecordHref(systemId: string, evidenceId: string): string {
  return `/evidence?${new URLSearchParams({ system: systemId, evidence: evidenceId })}`
}

// A copy of GATE_CHECKS in fairness_run_service.py (no endpoint serves it): the gate lower-cases a record's type and counts it for the check that lists it.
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
