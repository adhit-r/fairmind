import { apiClient, type ApiResponse } from './api-client'
import { API_ENDPOINTS } from './endpoints'
import { withOrg } from './hooks/usePacks'
import type { SystemRecord } from './hooks/useSystemFile'

type Registration = {
  id?: string
  name: string
  owner: string
}

export type SystemRegistration = Registration & {
  workspaceId: string
  workspaceName: string
  riskTier: SystemRecord['riskTier']
  stage: SystemRecord['lifecycleStage']
  source: 'csv_import' | 'onboard'
  businessLine?: string
  systemVersion?: string
  kind?: string
  complianceFrameworks?: string[]
}

function registrationPath(path: string, orgId: string) {
  if (!orgId?.trim()) throw new Error('Choose an organisation before registering an AI system.')
  return withOrg(path, orgId)
}

// Batch-wide problems should pause the importer instead of sending the same
// failing request for every remaining row.
export class RegistrationPaused extends Error {}

/** Retrying a create must return the original record before another write can use its ID. */
function created<T extends { id: string }>(response: ApiResponse<T>, expectedId: string | undefined, label: string): T {
  if (!response.success || !response.data) {
    const status = response.apiError?.status
    if (status === 429) throw new RegistrationPaused('Request limit reached. Wait a minute, then retry the unfinished rows.')
    if (status === 0) throw new RegistrationPaused('The server did not confirm the save. Check your connection, then retry from this checklist.')
    if (status === 401 || status === 403) throw new RegistrationPaused('Check your access to this organisation before retrying.')
    throw new Error(response.error || `Failed to create ${label}`)
  }
  const { id } = response.data
  if (typeof id !== 'string' || !id.trim() || (expectedId !== undefined && id !== expectedId)) {
    throw new Error(`Could not confirm the registered ${label} ID.`)
  }
  return response.data
}

export async function createRegistrationWorkspace(orgId: string, input: Registration) {
  const response = await apiClient.post<{ id: string }>(
    registrationPath(API_ENDPOINTS.aiGovernance.workspaces, orgId),
    { ...(input.id !== undefined && { id: input.id }), name: input.name, owner: input.owner },
  )
  return created(response, input.id, 'workspace')
}

export async function createRegisteredSystem(orgId: string, input: SystemRegistration): Promise<SystemRecord> {
  if (!input.workspaceId?.trim()) throw new Error('A workspace is required before registering an AI system.')
  const response = await apiClient.post<SystemRecord>(
    registrationPath(API_ENDPOINTS.aiGovernance.systems, orgId),
    {
      ...(input.id !== undefined && { id: input.id }),
      workspace_id: input.workspaceId,
      name: input.name,
      owner: input.owner,
      risk_tier: input.riskTier,
      lifecycle_stage: input.stage,
      metadata: {
        created_from: input.source,
        workspace_name: input.workspaceName,
        ...(input.kind && { asset_kind: input.kind }),
        ...(input.systemVersion && { system_version: input.systemVersion }),
        ...(input.businessLine && { business_line: input.businessLine }),
        ...(input.complianceFrameworks && { compliance_frameworks: input.complianceFrameworks }),
      },
    },
  )
  const system = created(response, input.id, 'AI system')
  if (system.workspaceId !== input.workspaceId) {
    throw new Error('Could not confirm the workspace for the registered AI system.')
  }
  return system
}
