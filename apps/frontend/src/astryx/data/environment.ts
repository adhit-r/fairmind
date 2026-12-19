'use client'

import { useEffect, useState } from 'react'
import { useOrgResource } from '@/lib/api/hooks/usePacks'
import { apiClient } from '@/lib/api/api-client'

const root = (orgId: string, systemId: string) =>
  `/api/v1/ai-governance/organizations/${encodeURIComponent(orgId)}/systems/${encodeURIComponent(systemId)}/environmental-impact`

/** One stored environmental assessment as the API returns it (snake_case lives inside `result`). */
export interface EnvAssessment {
  assessmentId: string
  version: number | string
  createdAt: string
  impactTier?: string | null
  riskTier?: string | null
  confidenceBand?: string | null
  confidenceScore?: number | null
  recommendation?: string | null
  reviewerState?: string | null
  mitigationReadiness?: string | null
  measurementSource?: string | null
  provenanceClass?: string | null
  lifecyclePhase?: string | null
  functionalUnit?: string | null
  uncertaintyPct?: number | null
  intensityVsBaseline?: number | null
  coverageRate?: number | null
  controls?: { code: string; name: string; status: string; optional?: boolean }[] | null
  blockers?: { code: string; severity?: string; message: string }[] | null
  evidenceRefs?: string[] | null
  metrics?: Record<string, number | null | undefined>
  assessment?: Record<string, unknown> & {
    mitigations_json?: { description: string; owner?: string; status?: string; measured_reduction_pct?: number | null }[]
  }
  exception?: { owner?: string; expiry?: string; rationale?: string } | null
  result?: { requires_mitigation?: boolean; mitigation_blocking?: boolean; approval_blocking?: boolean; has_remeasured_mitigation?: boolean } | null
}

export interface EnvGate {
  code: string
  blocked: boolean
  assessmentId: string | null
}
interface EnvPayload {
  gate?: EnvGate
  latest: EnvAssessment | null
  versionTrail: EnvAssessment[]
  empty?: boolean
}

/** Latest assessment and the version trail for one system. */
export function useEnvAssessments(orgId: string | undefined, systemId: string) {
  const resource = useOrgResource<EnvPayload>(orgId ? root(orgId, systemId) : null)
  const payload = resource.data
  const valid = payload && typeof payload === 'object' && Array.isArray(payload.versionTrail) &&
    (payload.latest ? typeof payload.latest === 'object' : payload.latest === null && payload.versionTrail.length === 0)
  const error = resource.error || (!resource.loading && !valid ? 'The assessment response was incomplete.' : null)
  return {
    latest: valid && !error ? payload.latest : null,
    gate: valid && !error && payload.gate?.assessmentId === payload.latest?.assessmentId ? payload.gate : undefined,
    history: valid && !error ? payload.versionTrail : [],
    loading: resource.loading,
    error,
    reload: resource.reload,
  }
}

/** POST /assess with the assessment body; throws the API's message on failure. */
export async function runEnvAssessment(orgId: string, systemId: string, assessment: Record<string, unknown>) {
  const res = await apiClient.post<unknown>(`${root(orgId, systemId)}/assess`, { assessment }, { enableRetry: false })
  if (!res.success) throw new Error(res.error || 'The assessment was not saved')
  return res
}

export async function recordEnvMitigation(orgId: string, systemId: string, assessmentId: string, description: string, owner: string) {
  const res = await apiClient.put<EnvAssessment>(`${root(orgId, systemId)}/${encodeURIComponent(assessmentId)}/mitigation`,
    { mitigation: { description, owner, status: 'proposed' } }, { enableRetry: false })
  if (!res.success) throw new Error(res.error || 'The mitigation was not saved.')
}

export async function reviewEnvAssessment(orgId: string, systemId: string, assessmentId: string, attestation: string) {
  const res = await apiClient.post<EnvAssessment>(`${root(orgId, systemId)}/${encodeURIComponent(assessmentId)}/approve`,
    { attestation }, { enableRetry: false })
  if (!res.success) throw new Error(res.error || 'The review was not saved.')
}

/** Fetches the CSRD (ESRS E1) disclosure and hands it to the browser as a JSON file. */
export async function downloadCsrd(orgId: string, systemId: string, name: string) {
  const res = await apiClient.get<Record<string, unknown>>(`${root(orgId, systemId)}/export`, { enableRetry: false })
  if (!res.success || !res.data) throw new Error(res.error || 'Nothing to export')
  const url = URL.createObjectURL(new Blob([JSON.stringify(res.data, null, 2)], { type: 'application/json' }))
  const a = document.createElement('a')
  a.href = url
  a.download = `csrd-${name.toLowerCase().replace(/[^a-z0-9]+/g, '-')}.json`
  a.click()
  URL.revokeObjectURL(url)
}

export interface EnvBenchmarks {
  provisional: boolean
  thresholds: Record<string, { metric: string; unit: string; low_max: number; high_min: number }>
}

export function useEnvBenchmarks() {
  const [state, setState] = useState<{ data: EnvBenchmarks | null; loading: boolean; error: string | null }>({ data: null, loading: true, error: null })
  useEffect(() => {
    let live = true
    void apiClient.get<EnvBenchmarks>('/api/v1/environment/benchmarks', { enableRetry: false }).then((res) => {
      if (live) setState({ data: res.success ? (res.data ?? null) : null, loading: false, error: res.success ? null : res.error || 'Could not load the thresholds' })
    })
    return () => {
      live = false
    }
  }, [])
  return state
}
