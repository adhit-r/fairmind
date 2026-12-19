'use client'

import '@/astryx/pages/discovery.css'
import '@/astryx/pages/shadow-ai.css'
import { useRouter, useSearchParams } from 'next/navigation'
import { Suspense, useMemo, useState } from 'react'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { EmptyState } from '@astryxdesign/core/EmptyState'
import { VStack } from '@astryxdesign/core/Layout'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Tab, TabList } from '@astryxdesign/core/TabList'
import { Heading, Text } from '@astryxdesign/core/Text'
import { ago } from '@/astryx/data/discovery'
import { useShadowAI, type FindingType } from '@/astryx/data/review'
import { Tiles, UsageMap, FindingList, FindingPanel } from './_parts/Findings'
import { LaptopsTab } from './_parts/LaptopsTab'
import { ReadsTab, StoryCards, CoverageStrip } from './_parts/ReadsTab'
import { ToolsTab } from './_parts/ToolsTab'
import { UnknownAppsTab } from './_parts/UnknownAppsTab'
import { CHECKS } from './_parts/shared'

function ShadowView() {
  const router = useRouter()
  const params = useSearchParams()
  const v = params.get('view')
  const view = v === 'expected' || v === 'resolved' || v === 'tools' || v === 'reads' || v === 'laptops' || v === 'unknown' ? v : 'open'
  const { data, loading, error, refresh } = useShadowAI()
  const [type, setType] = useState<FindingType | null>(null)
  const [story, setStory] = useState<string | null>(null)
  const open = useMemo(() => (data?.findings ?? []).filter((f) => f.status === 'open'), [data])
  const expected = useMemo(() => (data?.findings ?? []).filter((f) => f.status === 'expected'), [data])
  const storyKeys = view === 'open' ? data?.stories?.find((s) => s.key === story)?.findingKeys : undefined
  const list = view === 'expected' ? expected : open.filter((f) => (!type || f.type === type) && (!storyKeys || storyKeys.includes(f.key)))
  const picked = params.get('f')
  const selected = list.find((f) => f.key === picked) ?? list[0] ?? null
  const go = (tab: string, f?: string) => router.replace(`/shadow-ai${tab === 'open' ? '' : `?view=${tab}`}${f ? `${tab === 'open' ? '?' : '&'}f=${encodeURIComponent(f)}` : ''}`)
  const off = data ? CHECKS.filter((c) => !c.on(data.coverage)).length : 0
  const active = CHECKS.length - off
  const filtering = view === 'open' && open.length > 0 && list.length === 0

  return (
    <div className="fm-page">
      <VStack gap={5}>
        <VStack gap={1}>
          <Heading level={1}>Shadow AI</Heading>
          <Text color="secondary">AI used outside what you approved, worked out by comparing your connected sources with each other. It never reads prompts or file contents.</Text>
        </VStack>
        {data && <CoverageStrip kinds={data.coverage.observedKinds ?? data.coverage.sourceKinds ?? []} browsers={data.coverage.browsers ?? 0} />}
        <TabList value={view} onChange={(t) => go(t)} hasDivider aria-label="Shadow AI view">
          <Tab value="open" label={`Open${open.length ? ` ${open.length}` : ''}`} />
          <Tab value="expected" label={`Expected${expected.length ? ` ${expected.length}` : ''}`} />
          <Tab value="laptops" label={`Laptops${data?.coverage.laptops ? ` ${data.coverage.laptops}` : ''}`} />
          <Tab value="unknown" label={`Unknown apps${data?.unknownApps ? ` ${data.unknownApps}` : ''}`} />
          <Tab value="resolved" label="Resolved" />
          <Tab value="tools" label="Approved tools" />
          <Tab value="reads" label={`What it reads${off ? ` · ${off} off` : ''}`} />
        </TabList>
        {loading ? (
          <Skeleton height={360} />
        ) : error || !data ? (
          <EmptyState title="Shadow AI could not load" description={error ?? ''} actions={<Button label="Try again" onClick={() => void refresh()} />} />
        ) : view === 'unknown' ? (
          <UnknownAppsTab picked={picked} onPick={(k) => go('unknown', k)} onChanged={() => void refresh()} />
        ) : view === 'laptops' ? (
          <LaptopsTab picked={picked} onPick={(id) => go('laptops', id)} />
        ) : view === 'tools' ? (
          <ToolsTab onSaved={() => void refresh()} />
        ) : view === 'reads' ? (
          <ReadsTab coverage={data.coverage} />
        ) : view === 'resolved' ? (
          <section className="fm-card">
            <VStack gap={2}>
              <Heading level={2}>Resolved</Heading>
              <Text size="sm" color="secondary">
                Findings that stopped showing up in your sources.
              </Text>
              {data.resolved.length === 0 && <Text color="secondary">Nothing resolved yet.</Text>}
              {data.resolved.map((r) => (
                <div key={r.key} className="dv-row" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                  <span className="nm" style={{ overflowWrap: 'anywhere' }}>
                    {r.key.split(':').slice(1).join(':')}
                  </span>
                  <Text size="sm" color="secondary">
                    last seen {ago(r.lastSeen)}
                  </Text>
                </div>
              ))}
            </VStack>
          </section>
        ) : (
          <>
            {view === 'open' && off > 0 && (
              <Banner
                status="info"
                title={`${off} of ${CHECKS.length} checks are not running yet`}
                description="See which source data and tool settings each check needs."
                endContent={<Button size="sm" variant="secondary" label="See what it needs" onClick={() => go('reads')} />}
              />
            )}
            {view === 'open' && <Tiles findings={open} type={type} onType={setType} />}
            {view === 'open' && <UsageMap map={data.map} />}
            {view === 'open' && <StoryCards stories={data.stories ?? []} showing={story} onShow={setStory} />}
            {filtering ? (
              <EmptyState
                title="No findings match these filters"
                description="Clear the filters to see all open findings."
                actions={<Button label="Clear filters" onClick={() => { setType(null); setStory(null) }} />}
              />
            ) : list.length === 0 && view === 'expected' ? (
              <EmptyState title="Nothing marked as expected" description="Findings you mark as expected, with the reason, appear here." />
            ) : list.length === 0 && active === 0 ? (
              <EmptyState
                title="No checks are running"
                description="Connect and sync the required sources before reviewing findings."
                actions={<Button label="Review sources" href="/discovery/connect" />}
              />
            ) : list.length === 0 ? (
              <EmptyState title="No open findings in active checks" description={`This result covers ${active} of ${CHECKS.length} checks.`} />
            ) : (
              <div className="dv-split">
                <FindingList findings={list} selected={selected?.key ?? null} onPick={(k) => go(view, k)} />
                {selected && <FindingPanel key={selected.key} f={selected} onChanged={refresh} />}
              </div>
            )}
          </>
        )}
      </VStack>
    </div>
  )
}

export default function ShadowAIPage() {
  return (
    <Suspense fallback={null}>
      <ShadowView />
    </Suspense>
  )
}
