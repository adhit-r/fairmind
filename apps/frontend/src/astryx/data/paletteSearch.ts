import { createElement } from 'react'
import type { SearchSource, SearchableItem } from '@astryxdesign/core/Typeahead'
import { apiClient } from '@/lib/api/api-client'
import { API_ENDPOINTS } from '@/lib/api/endpoints'
import { withOrg } from '@/lib/api/hooks/usePacks'
import { findingHref, findingReviewHref } from '@/lib/assurance/evaluationLinks'
import { evidenceRecordHref } from '@/lib/assurance/evidenceLinks'
import { reportHref } from '@/lib/assurance/reportDefinitions'

export const SEARCH_DEBOUNCE_MS = 200
export const UNAVAILABLE_ID = 'search-unavailable'
const MIN_QUERY = 2

export interface PaletteMeta {
  group: string
  system?: string
  status?: string
}
export type PaletteItem = SearchableItem<PaletteMeta>

interface Hit {
  id: string
  label: string
  systemId: string
  systemName: string
  status: string | null
  proposalId?: string
  updatedAt?: string
}
type Groups = Record<'systems' | 'checks' | 'findings' | 'evidence' | 'reports', Hit[]>

const GROUPS: { key: keyof Groups; title: string; href: (h: Hit, orgId: string) => string }[] = [
  { key: 'systems', title: 'Systems', href: (h) => `/systems/${encodeURIComponent(h.id)}` },
  { key: 'checks', title: 'Checks', href: (h) => `/tests/${encodeURIComponent(h.id)}?${new URLSearchParams({ system: h.systemId })}` },
  { key: 'findings', title: 'Findings', href: (h, orgId) => h.proposalId && h.updatedAt
    ? findingReviewHref({ systemId: h.systemId, findingId: h.id, proposalId: h.proposalId, orgId, updatedAt: h.updatedAt })
    : findingHref(h.systemId, h.id) },
  { key: 'evidence', title: 'Evidence', href: (h) => evidenceRecordHref(h.systemId, h.id) },
  { key: 'reports', title: 'Reports', href: (h) => reportHref(h.systemId, h.id) },
]

const humanise = (status: string | null) => (status ? status.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase()) : undefined)

/** Two lines for a record: its name, then the system it belongs to and its status. */
export function renderPaletteItem(item: PaletteItem) {
  const { system, status } = item.auxiliaryData ?? { group: '' }
  const second = [system, status].filter(Boolean).join(' - ')
  return createElement(
    'span',
    { style: { display: 'flex', flexDirection: 'column', minWidth: 0 } },
    createElement('span', null, item.label),
    second ? createElement('span', { style: { fontSize: 12, color: 'var(--fm-ink3)' } }, second) : null,
  )
}

/**
 * Pages and systems match locally at once; records come from the server after a short pause in typing.
 * A failed search keeps the local matches and says search is unavailable, never "no results".
 */
export function createPaletteSource(
  orgId: string | undefined,
  pages: { href: string; label: string }[],
  systems: { id: string; name: string }[],
): SearchSource<PaletteItem> {
  const pageItems = (q: string): PaletteItem[] =>
    pages.filter((p) => p.label.toLowerCase().includes(q)).map((p) => ({ id: p.href, label: p.label, auxiliaryData: { group: 'Pages' } }))
  const systemItems = (q: string): PaletteItem[] =>
    systems
      .filter((s) => s.name.toLowerCase().includes(q) || s.id.toLowerCase() === q)
      .map((s) => ({ id: `/systems/${encodeURIComponent(s.id)}`, label: s.name, auxiliaryData: { group: 'Systems' } }))
  let latest = 0

  return {
    bootstrap: () => [...systemItems(''), ...pageItems('')],
    cancel() {
      latest++
    },
    async search(query) {
      const q = query.trim().toLowerCase()
      const local = [...systemItems(q), ...pageItems(q)]
      if (q.length < MIN_QUERY || !orgId) return local
      const mine = ++latest
      await new Promise((resolve) => setTimeout(resolve, SEARCH_DEBOUNCE_MS))
      if (mine !== latest) return []
      const res = await apiClient.get<Groups>(withOrg(`${API_ENDPOINTS.search}?${new URLSearchParams({ q: query.trim() })}`, orgId))
      if (mine !== latest) return []
      if (!res.success || !res.data) {
        return [{ id: UNAVAILABLE_ID, label: 'Search is unavailable right now. Pages and systems still match.', auxiliaryData: { group: 'Records' } }, ...local]
      }
      const data = res.data
      const exact = GROUPS.find((g) => (data[g.key] ?? []).some((h) => h.id.toLowerCase() === q))
      const ordered = exact ? [exact, ...GROUPS.filter((g) => g !== exact)] : GROUPS
      const records = ordered.flatMap((g) =>
        (data[g.key] ?? []).map((h): PaletteItem => ({
          id: g.href(h, orgId),
          label: h.label,
          auxiliaryData: g.key === 'systems' ? { group: g.title } : { group: g.title, system: h.systemName, status: humanise(h.status) },
        })),
      )
      return [...records, ...pageItems(q)]
    },
  }
}
