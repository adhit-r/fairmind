'use client'

import { useEffect, useEffectEvent } from 'react'
import { useOrg } from '@/context/OrgContext'
import { apiClient } from '@/lib/api/api-client'
import { withOrg } from '@/lib/api/hooks/usePacks'
import type { ApprovalRequest } from '@/lib/api/hooks/useAIGovernance'
import { approvalRegisterPath } from './approvals'

// Each tab reads its own authorised records. No review content crosses tabs.
function openChannel() {
  if (typeof window === 'undefined' || !window.BroadcastChannel) return null
  try {
    return new window.BroadcastChannel('fairmind-release-reviews')
  } catch {
    // Some embedded browsers block storage access. Focus and interval checks still work.
    return null
  }
}

const channel = openChannel()
const updates = channel ?? new EventTarget()

export function announceReviewChange(orgId: string | undefined, systemId: string, includeCurrentTab = false) {
  if (!orgId) return
  const data = { orgId, systemIds: [systemId] }
  channel?.postMessage(data)
  // BroadcastChannel excludes the sender, which may now be viewing another page.
  if (includeCurrentTab) updates.dispatchEvent(new MessageEvent('message', { data }))
}

export function useReviewUpdates(refresh: () => void, systemId?: string) {
  const { selectedOrg } = useOrg()
  const receive = useEffectEvent((event: MessageEvent) => {
    if (!selectedOrg || selectedOrg.id !== event.data?.orgId) return
    const { systemIds } = event.data
    if (Array.isArray(systemIds) && systemIds.length && (!systemId || systemIds.includes(systemId))) refresh()
  })
  useEffect(() => {
    const listener = (event: Event) => { if (event instanceof MessageEvent) receive(event) }
    updates.addEventListener('message', listener)
    return () => updates.removeEventListener('message', listener)
  }, [])
}

// A reviewer on another device cannot send a browser event. Compare the register
// in the background so an unchanged response never dismisses an open drawer.
export function useReviewRevalidation(orgId: string | null, requests: ApprovalRequest[] | null | undefined) {
  useEffect(() => {
    if (!orgId || !requests) return
    let active = true
    let checking = false
    const check = async () => {
      if (checking || document.hidden) return
      checking = true
      try {
        const response = await apiClient.get<ApprovalRequest[]>(withOrg(approvalRegisterPath, orgId))
        if (!active || !response.success || !Array.isArray(response.data)) return
        const previous = new Map(requests.map(row => [row.id, row]))
        const changed = new Set<string>()
        for (const row of response.data) {
          if (!row?.id || !row.entity_id) continue
          const before = previous.get(row.id)
          if (!before || before.status !== row.status || before.updatedAt !== row.updatedAt) changed.add(row.entity_id)
          previous.delete(row.id)
        }
        for (const row of previous.values()) changed.add(row.entity_id)
        // Refresh the shared register just once, even after many decisions while away.
        if (changed.size) {
          updates.dispatchEvent(new MessageEvent('message', { data: { orgId, systemIds: [...changed] } }))
        }
      } finally {
        checking = false
      }
    }
    const timer = window.setInterval(check, 60_000)
    window.addEventListener('focus', check)
    document.addEventListener('visibilitychange', check)
    return () => {
      active = false
      window.clearInterval(timer)
      window.removeEventListener('focus', check)
      document.removeEventListener('visibilitychange', check)
    }
  }, [orgId, requests])
}
