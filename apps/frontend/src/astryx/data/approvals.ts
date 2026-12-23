'use client'

import { useOrg } from '@/context/OrgContext'
import { useOrgResource } from '@/lib/api/hooks/usePacks'
import { apiClient } from '@/lib/api/api-client'
import { API_ENDPOINTS } from '@/lib/api/endpoints'
import type { ApprovalDecision, ApprovalRequest } from '@/lib/api/hooks/useAIGovernance'
import type { DecisionSeal } from '@/lib/api/hooks/useSystemFile'

const GOV = '/api/v1/ai-governance'

export function useCanDecide() {
  const { selectedOrg } = useOrg()
  return selectedOrg?.role === 'admin'
    || selectedOrg?.role === 'owner'
    || selectedOrg?.role === 'editor'
    || selectedOrg?.permissions?.includes('model:write') === true
}

export const approvalRegisterPath = `${API_ENDPOINTS.aiGovernance.approvalRequests}?entity_type=ai_system`

const validId = (id: unknown) => typeof id === 'string' && id.length > 0 && id === id.trim()

/** Only a complete register can establish that a system has never had a request. */
export function useApprovalRequests() {
  const requests = useOrgResource<ApprovalRequest[]>(approvalRegisterPath)
  if (requests.loading || requests.error) return { ...requests, data: null }
  if (!Array.isArray(requests.data) || !requests.data.every((row) =>
    validId(row?.id) && validId(row.entity_id) && typeof row.updatedAt === 'string' && ['pending', 'approved', 'rejected'].includes(row.status)
  )) {
    return { ...requests, data: null, error: 'Incomplete approval register. Please try again.' }
  }
  return requests
}

export const useApprovalDecisions = (requestId: string | null) =>
  useOrgResource<ApprovalDecision[]>(requestId ? `${API_ENDPOINTS.aiGovernance.approvalRequest(encodeURIComponent(requestId))}/decisions` : null)

export const useSystemSeals = (systemId: string | null) =>
  useOrgResource<DecisionSeal[]>(systemId ? `${GOV}/systems/${encodeURIComponent(systemId)}/seals` : null)

/** Ask for a release decision on a system, the same request its file makes. Returns an error message, or null on success. */
export async function requestDecision(systemId: string): Promise<string | null> {
  const res = await apiClient.post(API_ENDPOINTS.aiGovernance.systemApprovalRequest(encodeURIComponent(systemId)), {}, { enableRetry: false })
  return res.success ? null : res.error || 'Could not request a decision'
}
