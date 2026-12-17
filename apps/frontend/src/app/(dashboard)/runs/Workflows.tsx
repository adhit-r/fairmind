'use client'

import Link from 'next/link'
import { useMemo } from 'react'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { EmptyState } from '@astryxdesign/core/EmptyState'
import { VStack } from '@astryxdesign/core/Layout'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Text } from '@astryxdesign/core/Text'
import { Token } from '@astryxdesign/core/Token'
import { LABEL, lifecycleStage } from '@/components/packs/parts'
import { useJourneys, type JourneySummary } from '@/lib/api/hooks/usePacks'
import { withPackSystem } from '@/lib/assurance/packScope'
import { STATUS_COLOR, STATUS_WORD } from './status'

type Row = JourneySummary['workflows'][number] & { frameworks: string[] }
const ORDER: Record<string, number> = { waiting: 0, running: 1, blocked: 2, failed: 2, queued: 3, done: 4 }

/** Workflows of the installed packs, one row each, with the latest run and the frameworks a run counts toward. */
export function Workflows({ system }: { system?: string }) {
  const journeys = useJourneys(system)
  const rows = useMemo(() => {
    const byId = new Map<string, Row>()
    for (const j of journeys.data ?? []) {
      for (const w of j.workflows) byId.set(w.id, { ...w, frameworks: [...(byId.get(w.id)?.frameworks ?? []), j.name] })
    }
    return [...byId.values()].sort((a, b) => (ORDER[a.status ?? ''] ?? 5) - (ORDER[b.status ?? ''] ?? 5) || a.name.localeCompare(b.name))
  }, [journeys.data])

  if (journeys.loading && !journeys.data) return <Skeleton height={240} />
  if (journeys.error && !journeys.data)
    return <Banner status="error" title="Workflows could not load" description={journeys.error} endContent={<Button label="Try again" size="sm" onClick={journeys.reload} />} />
  if (rows.length === 0)
    return <EmptyState title="No workflows yet" description="Install a pack or follow a framework to get workflows." actions={<Button label="Open packs" href="/frameworks?tab=packs" />} />

  return (
    <section className="fm-card" aria-label="Workflows of your installed packs">
      <VStack gap={2}>
        <Text type="supporting">Waiting and running first. Stage is where it runs in the lifecycle. Open a workflow to start a run.</Text>
        <div className="max-w-full overflow-x-auto">
          <table aria-label="Workflows" className="w-full min-w-[640px] border-collapse text-left text-[13px]">
            <thead>
              <tr>
                <th scope="col" className={`px-2 py-2 ${LABEL}`}>Workflow</th>
                <th scope="col" className={`px-2 py-2 ${LABEL}`}>Stage</th>
                <th scope="col" className={`px-2 py-2 ${LABEL}`}>Latest run</th>
                <th scope="col" className={`px-2 py-2 ${LABEL}`}>Counts toward</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((w) => (
                <tr key={w.id} className="border-t border-[var(--fm-line)]">
                  <td className="px-2 py-3">
                    <Link href={withPackSystem(`/compliance/workflows/${encodeURIComponent(w.id)}`, system)} style={{ fontWeight: 600 }}>{w.name}</Link>
                  </td>
                  <td className="px-2 py-3"><Token size="sm" label={lifecycleStage(w.stage)} /></td>
                  <td className="px-2 py-3">{w.status ? <Token size="sm" color={STATUS_COLOR[w.status]} label={STATUS_WORD[w.status]} /> : <Text type="supporting">Not run yet</Text>}</td>
                  <td className="px-2 py-3"><Text type="supporting">{w.frameworks.join(', ')}</Text></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </VStack>
    </section>
  )
}
