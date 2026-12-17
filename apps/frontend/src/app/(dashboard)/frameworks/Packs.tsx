'use client'

import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { EmptyState } from '@astryxdesign/core/EmptyState'
import { HStack, VStack } from '@astryxdesign/core/Layout'
import { Selector } from '@astryxdesign/core/Selector'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Text } from '@astryxdesign/core/Text'
import { Token } from '@astryxdesign/core/Token'
import { useCatalogue, useInstaller, usePacks } from '@/lib/api/hooks/usePacks'
import { withPackSystem } from '@/lib/assurance/packScope'

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1).toLowerCase()

/** Packs one at a time: install or remove a single pack; adding a framework installs the packs it needs. */
export function Packs({ system }: { system?: string }) {
  const packs = usePacks()
  const catalogue = useCatalogue()
  const params = useSearchParams()
  const pillar = params.get('pillar') || 'all'
  // The pillar lives in the address so Back and reload keep it.
  const setPillar = (value: string) => {
    const url = new URL(window.location.href)
    if (value === 'all') url.searchParams.delete('pillar')
    else url.searchParams.set('pillar', value)
    window.history.replaceState(null, '', url)
  }
  const installer = useInstaller(() => packs.reload())
  const pillars = catalogue.data?.pillars ?? []
  const pillarName = (id: string) => pillars.find((p) => p.id === id)?.name ?? cap(id)
  const all = packs.data ?? []
  const shown = pillar === 'all' ? all : all.filter((p) => p.pillar === pillar)
  const open = (id: string) => withPackSystem(`/compliance/packs/${encodeURIComponent(id)}`, system)

  return (
    <VStack gap={4}>
      <HStack gap={3} hAlign="between" vAlign="end" wrap="wrap">
        <Text color="secondary">
          Packs are what you install: workflows and evaluations that each serve many frameworks. Adding a framework installs the packs it needs; here you add or remove one at a time.
        </Text>
        <Selector
          label="Pillar"
          size="sm"
          value={pillar}
          onChange={setPillar}
          options={[{ value: 'all', label: 'All pillars' }, ...pillars.map((p) => ({ value: p.id, label: p.name }))]}
        />
      </HStack>
      {installer.failure && <Banner status="error" title="The pack was not changed" description={installer.failure} />}
      {packs.loading && !packs.data ? (
        <VStack gap={2} aria-busy="true" aria-label="Loading packs">
          <Skeleton height={140} />
        </VStack>
      ) : packs.error && !packs.data ? (
        <Banner status="error" title="Packs could not load" description={packs.error} endContent={<Button label="Try again" size="sm" onClick={packs.reload} />} />
      ) : shown.length === 0 ? (
        <EmptyState title={pillar === 'all' ? 'No packs in the catalogue' : 'No packs in this pillar'} />
      ) : (
        <div className="fx-suggest">
          {shown.map((p) => (
            <article key={p.id} className="fm-card">
              <VStack gap={2} hAlign="start">
                <HStack gap={1} wrap="wrap">
                  {p.installed && <Token size="sm" color="green" label="Installed" />}
                  {p.agentic && <Token size="sm" label="Agentic" />}
                  <Token size="sm" label={pillarName(p.pillar)} />
                </HStack>
                <Link href={open(p.id)} style={{ fontWeight: 600 }}>{p.name}</Link>
                <Text type="supporting">{p.description}</Text>
                <Text type="supporting">
                  {plural(p.patterns.length, 'pattern')}, {plural(p.workflowCount, 'workflow')}, {plural(p.evaluationCount, 'evaluation')}
                </Text>
                <HStack gap={2}>
                  <Button
                    size="sm"
                    variant={p.installed ? 'secondary' : 'primary'}
                    label={installer.busy === p.id ? (p.installed ? 'Removing' : 'Installing') : p.installed ? 'Remove' : 'Install'}
                    aria-label={`${p.installed ? 'Remove' : 'Install'} ${p.name}`}
                    isDisabled={installer.busy !== null}
                    onClick={() => installer.pack(p.id, p.installed)}
                  />
                  <Button size="sm" variant="secondary" label="Open" aria-label={`Open ${p.name}`} href={open(p.id)} />
                </HStack>
              </VStack>
            </article>
          ))}
        </div>
      )}
      <details className="fm-card">
        <summary style={{ cursor: 'pointer', fontWeight: 600 }}>How packs, frameworks and workflows fit together</summary>
        <VStack gap={2} style={{ marginTop: 12, maxWidth: '70ch' }}>
          <Text color="secondary">A <b>workflow</b> does one job end to end, such as reviewing who has access. Each of its steps collects, checks, suggests, asks you or files evidence.</Text>
          <Text color="secondary">A <b>pack</b> is what you install: a set of workflows and evaluations. One pack serves many frameworks, so a run counts toward all of them.</Text>
          <Text color="secondary">A <b>framework</b> page shows it requirement by requirement: which installed workflows cover it and what is left. Following a framework installs the packs it needs.</Text>
        </VStack>
      </details>
    </VStack>
  )
}
