'use client'

import '@/astryx/pages/discovery.css'
import '@/astryx/pages/shadow-ai.css'
import { useRouter, useSearchParams } from 'next/navigation'
import Link from 'next/link'
import { Button as Action } from '@/components/ui/button'
import { Suspense, useEffect, useMemo, useState } from 'react'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { EmptyState } from '@astryxdesign/core/EmptyState'
import { VStack } from '@astryxdesign/core/Layout'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Tab, TabList } from '@astryxdesign/core/TabList'
import { Heading, Text } from '@astryxdesign/core/Text'
import { useOrg } from '@/context/OrgContext'
import { pollWhileVisible } from '@/lib/poll'
import { useShadowAI, type FindingType } from '@/astryx/data/review'
import { Tiles, UsageMap, FindingList, FindingPanel } from './_parts/Findings'
import { LaptopsTab } from './_parts/LaptopsTab'
import { ReadsTab, SourceFreshness, StoryCards, CoverageStrip } from './_parts/ReadsTab'
import { ToolsTab } from './_parts/ToolsTab'
import { UnknownAppsTab } from './_parts/UnknownAppsTab'
import { CHECKS, currentChecks, timestamp } from './_parts/shared'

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
  // Keep the implicit selection when a poll moves a more urgent finding
  // ahead of it. Changing the panel key would discard the reviewer's draft.
  const [lastSelected, setLastSelected] = useState<string | null>(null)
  const selected = list.find((f) => f.key === picked) ?? list.find((f) => f.key === lastSelected) ?? list[0] ?? null
  const selectedKey = selected?.key ?? null
  if (lastSelected !== selectedKey) setLastSelected(selectedKey)
  const go = (tab: string, f?: string) => router.replace(`/shadow-ai${tab === 'open' ? '' : `?view=${tab}`}${f ? `${tab === 'open' ? '?' : '&'}f=${encodeURIComponent(f)}` : ''}`)
  useEffect(() => pollWhileVisible(refresh, 60_000), [refresh])
  const active = data ? currentChecks(data.coverage).length : 0
  const off = data ? CHECKS.length - active : 0
  const sources = data?.coverage.sources
  const stale = sources?.filter((s) => s.status === 'stale' || s.factsStale).length ?? 0
  const failed = sources?.filter((s) => s.status === 'failed').length ?? 0
  const directoryFailed = sources?.some((s) => s.directoryFailed)
  const never = sources?.filter((s) => s.status === 'never').length ?? 0
  const sourceHref = data?.coverage.sourceKinds?.length ? '/discovery?view=sources' : '/discovery/connect'
  const freshness = [
    stale && `${stale} stale`,
    failed && `${failed} failed`,
    directoryFailed && 'Directory refresh failed',
    never && `${never} never scanned`,
    sources?.some((s) => s.status === 'snapshot' || s.status === 'report') && 'Snapshot data available',
    sources?.some((s) => s.disabledStep) && 'Some steps are off',
    sources?.some((s) => s.pendingStep) && 'Some steps still need a scan',
    (!sources || !data?.coverage.current || sources.some((s) => s.status === 'unknown')) && 'Freshness unavailable',
  ].filter(Boolean).join(' · ')
  const firstSyncPending = sources?.length === never && active === 0
  const filtering = view === 'open' && open.length > 0 && list.length === 0

  return (
    <div className="fm-page">
      <VStack gap={5}>
        <VStack gap={1}>
          <Heading level={1}>Shadow AI</Heading>
          <Text color="secondary">AI used outside what you approved, worked out by comparing your connected sources with each other. It never reads prompts or file contents.</Text>
        </VStack>
        {data && (error ? (
          <Banner
            status="warning"
            title="Shadow AI could not refresh"
            description="The last results may be out of date. Try again to verify coverage and findings."
            endContent={<Action size="sm" variant="outline" onClick={() => void refresh()}>Try again</Action>}
          />
        ) : <CoverageStrip kinds={data.coverage.current?.observedKinds ?? []} browsers={data.coverage.current?.browsers ?? 0} />)}
        <TabList value={view} onChange={(t) => go(t)} hasDivider aria-label="Shadow AI view">
          <Tab value="open" label={`Open${open.length ? ` ${open.length}` : ''}`} />
          <Tab value="expected" label={`Expected${expected.length ? ` ${expected.length}` : ''}`} />
          <Tab value="laptops" label={`Laptops${data?.coverage.laptops ? ` ${data.coverage.laptops}` : ''}`} />
          <Tab value="unknown" label={`Unknown apps${data?.unknownApps ? ` ${data.unknownApps}` : ''}`} />
          <Tab value="resolved" label="No longer seen" />
          <Tab value="tools" label="Approved tools" />
          <Tab value="reads" label={`What it reads${data && !error ? ` · ${active} active` : ''}`} />
        </TabList>
        {loading ? (
          <Skeleton height={360} />
        ) : !data ? (
          <EmptyState title="Shadow AI could not load" description={error ?? ''} actions={<Button label="Try again" onClick={() => void refresh()} />} />
        ) : view === 'unknown' ? (
          <UnknownAppsTab picked={picked} onPick={(k) => go('unknown', k)} onChanged={() => void refresh()} />
        ) : view === 'laptops' ? (
          <LaptopsTab picked={picked} onPick={(id) => go('laptops', id)} />
        ) : view === 'tools' ? (
          <ToolsTab onSaved={() => void refresh()} />
        ) : view === 'reads' ? !error && (
          <>
            <SourceFreshness sources={sources} />
            <ReadsTab coverage={data.coverage} />
          </>
        ) : view === 'resolved' ? (
          <section className="fm-card">
            <VStack gap={2}>
              <Heading level={2}>No longer seen</Heading>
              <Text size="sm" color="secondary" className="max-w-[70ch]">
                These findings stopped appearing in your sources. Expired or missing data can also cause this. Check source freshness before closing a review.
              </Text>
              {!error && data.resolved.length === 0 && <Text color="secondary">No findings have stopped appearing yet.</Text>}
              {data.resolved.map((r) => (
                <div key={r.key} className="dv-row" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                  <span className="nm" style={{ overflowWrap: 'anywhere' }}>
                    {r.key.split(':').slice(1).join(':')}
                  </span>
                  <Text size="sm" color="secondary">
                    Last seen {timestamp(r.lastSeen)}
                  </Text>
                </div>
              ))}
            </VStack>
          </section>
        ) : (
          <>
            {!error && (freshness || off > 0) && (
              <Banner
                status={stale || failed || directoryFailed ? 'warning' : 'info'}
                title={`${active} of ${CHECKS.length} checks have current scheduled data`}
                description={freshness ? `${freshness}. Findings can include older evidence.` : 'See which source data and tool settings each check needs.'}
                endContent={<Action size="sm" variant="outline" onClick={() => go('reads')}>Check source freshness</Action>}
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
            ) : list.length === 0 && error ? null : list.length === 0 && view === 'expected' ? (
              <EmptyState title="Nothing marked as expected" description="Findings you mark as expected, with the reason, appear here." />
            ) : list.length === 0 && freshness && !firstSyncPending ? (
              <EmptyState
                title="Coverage is incomplete"
                description="An empty queue cannot rule out activity. Check the last successful sync and update any missing data."
                actions={<Action asChild><Link href={sourceHref}>Review sources</Link></Action>}
              />
            ) : list.length === 0 && active === 0 ? (
              <EmptyState
                title="No checks are running"
                description="Connect and sync the required sources before reviewing findings."
                actions={<Action asChild><Link href={sourceHref}>Review sources</Link></Action>}
              />
            ) : list.length === 0 ? (
              <EmptyState title="No open findings in active checks" description={`This result covers ${active} of ${CHECKS.length} checks.`} />
            ) : (
              <div className="dv-split">
                <FindingList findings={list} selected={selectedKey} onPick={(k) => go(view, k)} />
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
  const { selectedOrg } = useOrg()
  return (
    <Suspense fallback={null}>
      <ShadowView key={selectedOrg?.id} />
    </Suspense>
  )
}
