'use client'

import Link from 'next/link'
import { useEffect } from 'react'
import { Selector } from '@astryxdesign/core/Selector'
import { useSystemContext } from '@/components/workflow/SystemContext'

/** The "For system" picker for pages that read the selected system from the context. The choice is kept in ?system= so a link opens the same system. */
export function SystemPicker() {
  const { systems, selectedSystem, setSelectedSystemId } = useSystemContext()
  const real = systems.filter((s) => s.metadata?.source !== 'fallback')
  useLinkedSystem()

  if (real.length === 0) return null
  const pick = (id: string) => {
    setSelectedSystemId(id)
    const query = new URLSearchParams(window.location.search)
    query.set('system', id)
    window.history.replaceState(null, '', `${window.location.pathname}?${query}`)
  }
  return (
    <div className="flex items-center gap-2.5">
      <span aria-hidden className="text-[13px] text-[var(--fm-ink2)]">For system</span>
      <div className="w-[300px] max-w-full">
        <Selector
          label="For system"
          isLabelHidden
          placeholder="Choose an AI system"
          options={real.map((s) => ({ value: s.id, label: s.name }))}
          value={real.some((s) => s.id === selectedSystem.id) ? selectedSystem.id : undefined}
          onChange={(v) => v && pick(v)}
        />
      </div>
    </div>
  )
}

/** A link that names its system in ?system= selects that system once the register has it. */
export function useLinkedSystem() {
  const { systems, selectedSystem, setSelectedSystemId } = useSystemContext()
  const linked = typeof window === 'undefined' ? null : new URLSearchParams(window.location.search).get('system')
  const known = Boolean(linked && systems.some((s) => s.id === linked && s.metadata?.source !== 'fallback'))
  useEffect(() => {
    if (linked && known && linked !== selectedSystem.id) setSelectedSystemId(linked)
  }, [linked, known, selectedSystem.id, setSelectedSystemId])
}

/** Names the one system a record belongs to, as a link to its file. */
export function SystemLink({ id, name }: { id: string; name: string }) {
  return (
    <Link
      href={`/systems/${encodeURIComponent(id)}`}
      className="inline-flex h-[34px] items-center gap-2 rounded-full border border-[var(--fm-line)] bg-white px-3.5 text-[13px] font-medium text-[var(--fm-ink)] hover:bg-black/[.03]"
    >
      System: {name}
    </Link>
  )
}
