'use client'

import { useOrg } from '@/context/OrgContext'
import { useOrgResource, withOrg } from './usePacks'
import type { ReportVersion } from '@/app/(dashboard)/reports/system/report-version'
import { apiClient } from '../api-client'
import type { ClauseMapFramework, GateCheck } from './useSystemFile'

const GOV = '/api/v1/ai-governance'

export interface PackShare {
  shared: boolean
  expiresAt: string | null
  expired: boolean
}

export interface PackSummary {
  id: string
  title: string
  frameworks: string[]
  systemIds: string[]
  manifestHash: string
  createdBy: string | null
  createdAt: string
  share: PackShare
}

/** Version 1 packs carry neither the sealed gate, the decision id nor the approver's notes. */
export interface PackSeal {
  id: string
  decisionId?: string
  decision: 'approved' | 'rejected'
  chainHead: string
  evidenceCount: number
  gate?: { verdict?: string | null; riskTier?: string | null; effectiveTier?: string | null; reasons?: string[]; applicabilityEvidenceId?: string | null }
  sealedBy: string | null
  createdAt: string
  notes?: string | null
  verification: { status: 'intact' | 'broken'; changed: string[]; missing: string[]; addedSince: number }
}

/** From version 2 each record carries the fields its hash covers; content and metadata are the stored JSON text. */
export interface PackEvidence {
  id: string
  type: string
  hash: string
  createdAt: string
  title?: string | null
  source?: string | null
  content?: string
  confidence?: number | null
  status?: string | null
  metadata?: string | null
}

/** One assessed control: the Statement of Applicability row, with the evidence a reviewer accepted for it. */
export interface PackControlApplicability {
  framework: string
  version: string
  control: string
  title: string
  applicability: string
  justification: string | null
  status: string
  owner: string | null
  updated_at: string
  accepted_evidence: string[]
}

export interface PackRisk {
  id: string
  title: string
  severity: string
  likelihood: string
  risk_score: number
  status: string
  mitigation: string
  source: string
  created_at: string
  updated_at: string
  // The latest accept or mitigate decision recorded for the risk; absent on older packs.
  // An acceptance also names who proposed it and who approved it; absent on mitigations and older packs.
  decision?: { decision: string; rationale: string; owner: string | null; decidedBy: string; decidedAt: string; proposedBy?: string | null; approvedBy?: string | null } | null
}

interface PackTask {
  id: string
  title: string
  owner: string | null
  priority: string
  status: string
  due_date: string | null
  linked_risk_ids_json: string
  retest_status: string
  created_at: string
  updated_at: string
}

export interface PackViolationRemediation extends PackTask {
  source: 'compliance_violation'
  task_id: string
  task_number: number
  violation_id: string
  violation_status: 'in_remediation' | 'resolved'
  finding_id: string
  finding_status: string
  evaluation_id: string | null
  verified_by: string | null
  verified_at: string | null
  verification_note: string | null
  retest_evidence_id: string | null
}

/** Existing remediation tasks have no source field. */
export type PackRemediation = (PackTask & { source?: undefined }) | PackViolationRemediation

export interface PackControlLink {
  id: string
  evidence_id: string
  entity_type: string
  entity_id: string
  created_at: string
}

/** Packs built before these sections existed leave them out. */
export interface PackSystemEntry {
  system: { id: string; name: string; riskTier: string }
  gate: { verdict: 'go' | 'conditional_go' | 'no_go' | null; approvalStatus?: string | null; retired?: boolean | null; confidence: number | null; checks: GateCheck[]; reasons: string[] }
  clauseMap: { frameworks: ClauseMapFramework[] }
  evidence: PackEvidence[]
  chainHead: string
  seals: PackSeal[]
  controlApplicability?: PackControlApplicability[]
  risks?: PackRisk[]
  remediation?: PackRemediation[]
  controlLinks?: PackControlLink[]
}

export interface PackAttestation {
  task_key: string
  statement: string
  reference: string | null
  attested_by: string
  created_at: string
}

/** A done workflow run a reviewer did not reject. */
export interface PackWorkflowRun {
  id: string
  workflow_id: string
  workflow_version: string
  ai_system_id: string | null
  finished_at: string | null
  approval: string | null
  name: string | null
  common_control: string | null
}

export interface PackPolicy {
  source?: 'policy_centre'
  published_at?: string
  acknowledged_count?: number
  rule_results?: { system_id: string; run_id: string; rule_id: string; outcome: string; severity: string; enforcement: string; evaluated_at: string }[]
  id: string
  name: string
  framework: string
  description: string | null
  status: string
  version: number
  owner: string | null
  reviewer: string | null
  approver: string | null
  approved_at: string | null
  created_at: string
  updated_at: string
  versions: { version: number; status: string; description: string | null; changed_by: string | null; change_summary: string | null; created_at: string }[]
}

/** Organisation-level records; attestations only, in packs built before workflows and policies were added. */
export interface PackOrganisation {
  attestations: PackAttestation[]
  workflows?: PackWorkflowRun[]
  policies?: PackPolicy[]
}

/** One entry of the organisation ledger, with every field its hash covers (manifest version 3 and later). */
export interface LedgerEntry {
  org_id: string
  seq: number
  kind: string
  subject_type: string
  subject_id: string
  actor: string | null
  payload: Record<string, unknown>
  created_at: string
  prev_hash: string
  hash: string
}

export interface PackManifest {
  /** Report packs contain only the approved snapshot, without current system or organisation records. */
  approvedReport?: ReportVersion
  version: number
  title: string
  organisation?: PackOrganisation
  frameworks: string[]
  createdAt: string
  createdBy: string | null
  systems: PackSystemEntry[]
  ledger?: LedgerEntry[]
}

export interface PackDetail extends PackSummary {
  manifest: PackManifest
}

export interface PackFramework {
  key: string
  name: string
}

export interface PackShareResult {
  packId: string
  token: string
  expiresAt: string
}

/** The pack list and creation for the caller's organisation. */
export function useEvidencePacks() {
  const { selectedOrg } = useOrg()
  const list = useOrgResource<PackSummary[]>(`${GOV}/packs`)
  const frameworks = useOrgResource<PackFramework[]>(`${GOV}/packs/frameworks`)

  async function create(input: { title: string; frameworks: string[]; systemIds: string[] }) {
    if (!selectedOrg) throw new Error('Select an organisation first.')
    const res = await apiClient.post<PackSummary>(withOrg(`${GOV}/packs`, selectedOrg.id), {
      title: input.title, frameworks: input.frameworks, system_ids: input.systemIds,
    })
    if (res.success) list.reload()
    return res
  }

  return {
    packs: list.data ?? [], frameworks: frameworks.data ?? [],
    loading: list.loading || frameworks.loading, error: list.error || frameworks.error,
    refresh: () => { list.reload(); frameworks.reload() }, create,
  }
}

/** One pack with its manifest, plus share, revoke and download. */
export function useEvidencePack(packId: string | undefined) {
  const { selectedOrg } = useOrg()
  const base = packId ? `${GOV}/packs/${encodeURIComponent(packId)}` : null
  const { data: pack, loading, error, reload } = useOrgResource<PackDetail>(base)
  const canShare = Boolean(selectedOrg && (['owner', 'admin', 'editor'].includes(selectedOrg.role) || selectedOrg.permissions?.includes('model:write')))

  function path(suffix: string) {
    if (!selectedOrg || !base) throw new Error('Select a pack and organisation first.')
    return withOrg(base + suffix, selectedOrg.id)
  }

  async function share() {
    const res = await apiClient.post<PackShareResult>(path('/share'))
    if (res.success) reload()
    return res
  }

  async function revoke() {
    const res = await apiClient.delete<{ packId: string; shared: boolean }>(path('/share'))
    if (res.success) reload()
    return res
  }

  /** The pack as {manifest, manifestHash}, the file `fairmind verify` reads, or as one CSV of its records. Saved as the server's own bytes: re-serialising in the browser would change the numbers the hash covers. */
  async function download(format: 'json' | 'csv' = 'json') {
    const res = await apiClient.get<Blob>(path(`/download?format=${format}`), { responseType: 'blob' })
    if (!res.success || !res.data) return false
    const url = URL.createObjectURL(res.data)
    const link = document.createElement('a')
    link.href = url
    link.download = `inspection-pack-${packId}.${format}`
    link.click()
    URL.revokeObjectURL(url)
    return true
  }

  return { pack, loading, error, canShare, share, revoke, download }
}
