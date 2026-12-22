'use client'

import { useCallback } from 'react'
import { useOrg } from '@/context/OrgContext'
import { apiClient, type ApiResponse } from '../api-client'
import { useOrgResource, withRequiredOrg } from './usePacks'

const BASE = '/api/v1/integrations'

export type IntegrationKind =
  | 'mlflow'
  | 'github'
  | 'huggingface'
  | 'anthropic'
  | 'claude_enterprise'
  | 'openai'
  | 'aws'
  | 'azure'
  | 'gcp'
  | 'okta'
  | 'entra'
  | 'm365_copilot'
  | 'cursor'
  | 'github_copilot'
  | 'chatgpt_enterprise'
  | 'jamf'
  | 'intune'
  | 'defender'
  | 'crowdstrike'
  | 'defender_cloud_apps'
  | 'chrome'
  | 'fleet'
  | 'laptop_script'
  | 'osquery_agent'
  | 'litellm'
  | 'proxy_logs'
  | 'mcp_registry'
  | 'vllm'
  | 'chatgpt_workspace'
  | 'claude_team'

export interface Integration {
  id: string
  kind: IntegrationKind
  name: string
  config: Record<string, unknown>
  hasToken: boolean
  lastSyncedAt: string | null
  lastSync: { found?: number; created?: number; updated?: number; error?: string; at: string; scanned?: { read: number; listed: number; token: boolean } } | null
  createdAt: string
  /** 0 = only when someone presses Sync now. Optional for the legacy page, which predates monitoring. */
  scheduleMinutes?: number
  nextSyncAt?: string | null
  /** What a read of this source is made of; a step can be turned off when there is more than one. */
  steps?: IntegrationStep[]
  recentRuns?: IntegrationRun[]
}

export interface IntegrationStep {
  key: string
  title: string
  call: string
  on: boolean
  toggleable: boolean
}

export interface RunStep {
  key: string
  found: number
  created: number
  off: boolean
  samples: { id: string; name: string; new: boolean }[]
}

export interface IntegrationRun {
  id: string
  trigger: 'manual' | 'schedule' | 'upload'
  startedAt: string
  finishedAt: string
  status: 'ok' | 'failed'
  found: number | null
  created: number | null
  updated: number | null
  error: string | null
  newNames: string[]
  steps?: RunStep[]
}

export interface DiscoveredAsset {
  id: string
  integrationId: string
  source: IntegrationKind
  externalId: string
  name: string
  kind: 'ml_model' | 'llm_app' | 'ai_assisted_dev' | 'agent' | 'ai_service' | 'mcp_server'
  metadata: Record<string, any>
  suggestedTier: 'low' | 'medium' | 'high' | 'critical'
  suggestedStage: 'onboard' | 'assess' | 'govern' | 'remediate' | 'operate'
  status: 'new' | 'promoted' | 'ignored'
  systemId: string | null
  discoveredAt: string
}

function unwrap<T>(res: ApiResponse<T>): T {
  if (res.success && res.data !== undefined) return res.data
  throw new Error(res.error || 'Request failed')
}

export function useIntegrations() {
  const { selectedOrg } = useOrg()
  const sources = useOrgResource<Integration[]>(BASE)
  const sightings = useOrgResource<DiscoveredAsset[]>(`${BASE}/discovered?status=new`)
  const { reload: reloadSources } = sources
  const { reload: reloadSightings } = sightings
  const refresh = useCallback(async () => {
    reloadSources()
    reloadSightings()
  }, [reloadSources, reloadSightings])
  const loading = (sources.loading && !sources.data) || (sightings.loading && !sightings.data)
  const invalid = !loading && (!Array.isArray(sources.data) || !Array.isArray(sightings.data))
  const error = sources.error || sightings.error || (invalid ? 'Discovery returned an unreadable source inventory.' : null)
  const integrations = Array.isArray(sources.data) ? sources.data : []
  const discovered = Array.isArray(sightings.data) ? sightings.data : []

  const scoped = (path: string) => withRequiredOrg(path, selectedOrg?.id)
  const create = async (body: { kind: IntegrationKind; name: string; config: Record<string, unknown>; token?: string }) => {
    unwrap(await apiClient.post<Integration>(scoped(BASE), body))
    await refresh()
  }
  const remove = async (id: string) => {
    // 204 has no body, so data is undefined on success: check success, not data.
    const res = await apiClient.delete<null>(scoped(`${BASE}/${encodeURIComponent(id)}`))
    if (!res.success) throw new Error(res.error || 'The source could not be removed')
    await refresh()
  }
  const sync = async (id: string) => {
    try {
      return unwrap(await apiClient.post<Integration['lastSync']>(scoped(`${BASE}/${encodeURIComponent(id)}/sync`), {}))
    } finally {
      await refresh()
    }
  }
  const promote = async (
    id: string,
    body: { risk_tier?: string; lifecycle_stage?: string; business_line?: string; owner?: string } = {},
  ) => {
    const out = unwrap(await apiClient.post<{ systemId: string }>(scoped(`${BASE}/discovered/${encodeURIComponent(id)}/promote`), body))
    await refresh()
    return out
  }
  const ignore = async (id: string) => {
    unwrap(await apiClient.post<{ status: string }>(scoped(`${BASE}/discovered/${encodeURIComponent(id)}/ignore`), {}))
    await refresh()
  }

  return { integrations, discovered, loading, error, refresh, create, remove, sync, promote, ignore }
}
