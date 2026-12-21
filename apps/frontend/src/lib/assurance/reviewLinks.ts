'use client'

import { useSearchParams } from 'next/navigation'
import { recordParam } from './evaluationLinks'

export function replaceReviewParams(changes: Record<string, string | undefined>) {
  const url = new URL(window.location.href)
  for (const [key, value] of Object.entries(changes)) {
    if (value) url.searchParams.set(key, value)
    else url.searchParams.delete(key)
  }
  window.history.replaceState(null, '', url)
}

export function useReviewFilter<Key extends string>(param: string, values: readonly Key[], fallback: Key) {
  const search = useSearchParams()
  const value = recordParam(search, param)
  const filter = values.find(key => key === value) ?? fallback
  const select = (next: string) => replaceReviewParams({ [param]: next === fallback ? undefined : next })
  return [filter, select] as const
}

type ReviewOrigin = 'queue' | 'decisions' | 'home' | 'ask'
export type ReleaseReview = { systemId: string; requestId: string }

export function reviewHref({ systemId, requestId }: ReleaseReview, from: ReviewOrigin, { filter, view }: { filter?: string; view?: 'file' } = {}) {
  const query = new URLSearchParams({ decide: requestId, from })
  if (from === 'queue' && filter === 'approval') query.set('type', filter)
  if (view) query.set('view', view)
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
    case 'ask': return { label: 'Back to Ask', href: '/ask' }
    case 'home': return { label: 'Back to Home', href: '/dashboard' }
    default: return null
  }
}
