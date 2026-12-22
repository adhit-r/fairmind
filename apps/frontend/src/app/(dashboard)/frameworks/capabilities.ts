// framework_catalog_service.CATALOGUE_STORE_KEYS translates catalogue IDs to the assurance store.
const storeKeys: Record<string, string> = { ISO42001: 'iso-42001', AIUC1: 'aiuc-1', OECDAI: 'oecd-ai' }

export function frameworkCapabilities(key: string, mapped: Set<string> | null, reports: Set<string> | null) {
  const clauses = mapped === null ? 'Mapping and audit export unknown'
    : mapped.has(key) ? 'Clause mapping and audit export' : 'No clause mapping or audit export'
  const report = reports === null ? 'System reporting unknown'
    : reports.has(storeKeys[key] ?? key) || reports.has(key) ? 'System reports after assignment' : 'No system reporting'
  return `Scope review · ${clauses} · ${report}`
}
