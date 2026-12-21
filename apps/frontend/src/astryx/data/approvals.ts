'use client'

import { useEffect, useEffectEvent } from 'react'
import { useSearchParams } from 'next/navigation'
import { recordParam } from '@/lib/assurance/evaluationLinks'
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

// Share only an invalidation signal. Each tab reads its own authorised records.
const channel = typeof window !== 'undefined' && typeof window.BroadcastChannel === 'function'
  ? new window.BroadcastChannel('fairmind-release-reviews') : null
const updates = channel ?? new EventTarget()

export function announceReviewChange(orgId: string | undefined, systemId: string, includeCurrentTab = false) {
  if (!orgId) return
  const data = { orgId, systemId }
  channel?.postMessage(data)
  // A response from a previous visit also invalidates the view now open in this tab.
  if (includeCurrentTab) updates.dispatchEvent(new MessageEvent('message', { data }))
}

export function useReviewUpdates(refresh: (systemId: string) => void) {
  const { selectedOrg } = useOrg()
  const receive = useEffectEvent((event: MessageEvent) => {
    if (selectedOrg && selectedOrg.id === event.data?.orgId && typeof event.data.systemId === 'string') {
      refresh(event.data.systemId)
    }
  })
  useEffect(() => {
    const listener = (event: Event) => { if (event instanceof MessageEvent) receive(event) }
    updates.addEventListener('message', listener)
    return () => updates.removeEventListener('message', listener)
  }, [])
}

export function replaceReviewParam(key: string, value?: string) {
  const url = new URL(window.location.href)
  if (value) url.searchParams.set(key, value)
  else url.searchParams.delete(key)
  window.history.replaceState(null, '', url)
}

export function useReviewFilter<Key extends string>(param: string, values: readonly Key[], fallback: Key) {
  const search = useSearchParams()
  const value = recordParam(search, param)
  const filter = values.find(key => key === value) ?? fallback
  const select = (next: string) => replaceReviewParam(param, next === fallback ? undefined : next)
  return [filter, select] as const
}

type ReviewOrigin = 'queue' | 'decisions' | 'home'

export function reviewHref(systemId: string, requestId: string, from: ReviewOrigin, filter?: string) {
  const query = new URLSearchParams({ decide: requestId, from })
  if (from === 'queue' && filter === 'approval') query.set('type', filter)
  return `/systems/${encodeURIComponent(systemId)}?${query}`
}

// Only the All and Release approval filters can lead to a release review.
export function reviewReturn(search: Pick<URLSearchParams, 'getAll'>) {
  switch (recordParam(search, 'from')) {
    case 'queue': return {
      label: 'Back to review queue',
      href: recordParam(search, 'type') === 'approval' ? '/needs-you?type=approval' : '/needs-you',
    }
    case 'decisions': return { label: 'Back to Decisions', href: '/decisions' }
    case 'home': return { label: 'Back to Home', href: '/dashboard' }
    default: return null
  }
}

const validId = (id: unknown) => typeof id === 'string' && id.length > 0 && id === id.trim()

/** Only a complete register can establish that a system has never had a request. */
export function useApprovalRequests() {
  const requests = useOrgResource<ApprovalRequest[]>(`${API_ENDPOINTS.aiGovernance.approvalRequests}?entity_type=ai_system`)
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
