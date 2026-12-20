'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { Button as Action } from '@/components/ui/button'
import { Pill } from '@/components/packs/parts'
import { useOrgId } from '@/lib/api/hooks/useOrgId'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { HStack, VStack } from '@astryxdesign/core/Layout'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Heading, Text } from '@astryxdesign/core/Text'
import { LANES, SOURCES, ago, type IntegrationKind } from '@/astryx/data/discovery'
import {
  getReading,
  useEvidence,
  writeReading,
  type Evidence,
  type EvidenceRow,
  type Reading,
  type Story,
  type ShadowAI,
  type ShadowSource,
} from '@/astryx/data/review'
import { TYPE_LABEL, STANCE_LABEL, CHECKS, currentChecks, size, timestamp } from './shared'

const STEP_LABEL = { apps: 'App discovery', sso: 'Single sign-on', mcp: 'MCP discovery' }

const SOURCE_STATUS = {
  current: ['On schedule', 'done'],
  stale: ['Stale', 'warn'],
  failed: ['Last sync failed', 'block'],
  never: ['Never scanned', 'plain'],
  snapshot: ['Manual snapshot', 'info'],
  report: ['Report only', 'info'],
  unknown: ['Sync time unknown', 'plain'],
} as const

export function SourceFreshness({ sources }: { sources?: ShadowSource[] }) {
  return (
    <section className="fm-card">
      <VStack gap={3}>
        <Heading level={2}>Source freshness</Heading>
        <Text size="sm" color="secondary" className="max-w-[70ch]">
          Only scheduled sources count toward active checks. A sync is stale 15 minutes after it was due.
          Uploads and device reports provide snapshots. A sync or check-in can succeed without seeing new activity.
          Laptop and browser reports expire after 30 days. Agent contact is stale after 3 days.
        </Text>
        {!sources ? <Text>Freshness is unavailable. Refresh to check again.</Text> : !sources.length ? (
          <Text>No sources connected yet.</Text>
        ) : sources.map((source) => {
          const [label, tone] = SOURCE_STATUS[source.status] ?? SOURCE_STATUS.unknown
          return (
            <div key={source.id} className="sh-source">
              <div>
                <strong>{source.name}</strong>
                <span><Pill tone={tone} dot>{label}</Pill></span>
                {source.pendingStep && <span>{STEP_LABEL[source.pendingStep]} needs its first sync</span>}
                {source.directoryFailed && <span>Directory read failed</span>}
                {source.disabledStep && <span>{STEP_LABEL[source.disabledStep]} is off</span>}
              </div>
              <div>
                {'lastContactAt' in source ? (
                  <span>{source.lastContactAt ? `Last contact ${timestamp(source.lastContactAt)}` : 'No contact recorded'}</span>
                ) : (
                  <span>{source.lastSyncedAt ? `Last successful sync ${timestamp(source.lastSyncedAt)}` : 'No successful sync recorded'}</span>
                )}
                {source.status === 'failed' && <span>Last attempt {timestamp(source.lastAttemptAt)}</span>}
                {source.nextSyncAt && <span>Next sync due {timestamp(source.nextSyncAt)}</span>}
              </div>
              <div>
                <span>{source.lastObservedAt ? `Last observation ${timestamp(source.lastObservedAt)}` : 'No observation recorded'}</span>
                {source.factsStale && <span>Stale data from {timestamp(source.lastFactsAt)}</span>}
              </div>
            </div>
          )
        })}
        <HStack><Action asChild variant="outline" size="sm"><Link href="/discovery?view=sources">Manage sources</Link></Action></HStack>
      </VStack>
    </section>
  )
}

export function ReadsTab({ coverage }: { coverage: ShadowAI['coverage'] }) {
  const current = currentChecks(coverage)
  return (
    <div className="dv-two">
      <section className="fm-card">
        <VStack gap={3}>
          <Heading level={2}>Checks</Heading>
          {CHECKS.map((c) => {
            const on = current.includes(c)
            const details = c.type === 'gateway_bypass'
              ? 'Snapshot check. Upload new proxy logs and connect a LiteLLM gateway to compare traffic.'
              : c.on(coverage) ? `Stored evidence only. Check the inputs for this comparison. It needs ${c.needs}.` : `Off. Needs ${c.needs}.`
            return (
              <div key={c.type} className="sh-check">
                <i className={`dv-dot ${on ? 'live' : ''}`} aria-hidden="true" />
                <span>
                  <span className="t">{TYPE_LABEL[c.type][0].toUpperCase() + TYPE_LABEL[c.type].slice(1)}</span>
                  <span className="s">{on ? 'Running on scheduled data.' : details}</span>
                </span>
              </div>
            )
          })}
          <HStack>
            <Button variant="secondary" label="Connect a source" href="/discovery/connect" />
          </HStack>
        </VStack>
      </section>
      <section className="fm-card">
        <VStack gap={2}>
          <Heading level={2}>What this reads</Heading>
          <Text size="sm" weight="semibold" color="secondary">
            Reads
          </Text>
          <ul className="sh-rd">
            <li>Web domains and request counts per person, from log exports you upload</li>
            <li>Sign-ins to company apps, people&apos;s teams and who has left</li>
            <li>Vendor and gateway keys: owner and when last used</li>
            <li>Company seat lists and when each seat was last used</li>
            <li>AI apps installed on company laptops; other apps are not stored</li>
            <li>MCP servers in code and in your registry</li>
          </ul>
          <Text size="sm" weight="semibold" color="secondary">
            Never reads
          </Text>
          <ul className="sh-rd">
            <li>Prompts, replies or file contents</li>
            <li>The address of anyone&apos;s personal account</li>
            <li>Screens or keystrokes</li>
          </ul>
          <Text size="sm" color="secondary">
            Tell staff about this in your acceptable use policy. People&apos;s names are shown only to members of your organisation in FairMind.
          </Text>
        </VStack>
      </section>
    </div>
  )
}

function Refs({ cites, evidence }: { cites: number[]; evidence: Reading['evidence'] }) {
  return (
    <>
      {cites.map((n) => {
        const e = evidence.find((x) => x.id === n)
        return (
          <span key={n} className="sh-ref" title={e ? `${e.title}: ${e.detail}` : undefined} aria-label={e ? `Evidence ${n}: ${e.title}, ${e.detail}` : `Evidence ${n}`}>
            {n}
          </span>
        )
      })}
    </>
  )
}

/** FairMind's reading: written by the organisation's own model, kept until the evidence changes. */
export function ReadingCard({ subjectKey, onUseNudge }: { subjectKey: string; onUseNudge?: (text: string) => void }) {
  const orgId = useOrgId()
  const [state, setState] = useState<{ reading: Reading | null; modelConnected: boolean } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let cancelled = false
    getReading(subjectKey, orgId)
      .then((r) => !cancelled && setState(r))
      .catch((e) => !cancelled && setError(e instanceof Error ? e.message : 'Could not load the reading'))
    return () => {
      cancelled = true
    }
  }, [orgId, subjectKey])
  async function write() {
    setBusy(true)
    setError(null)
    try {
      setState(await writeReading(subjectKey, orgId))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'FairMind could not read it')
    } finally {
      setBusy(false)
    }
  }
  const r = state?.reading
  const cited = r ? [...new Set([...r.paragraphs.flatMap((p) => p.cites), ...(r.next_step?.cites ?? [])])].sort((a, b) => a - b) : []
  return (
    <section className="fm-card" aria-labelledby={`reading-${subjectKey}`}>
      <VStack gap={3}>
        <HStack hAlign="between" vAlign="center" wrap="wrap" gap={2}>
          <Heading level={3} id={`reading-${subjectKey}`}>
            FairMind&apos;s reading
          </Heading>
          {r && <span className="dv-chip">Written by your connected model</span>}
        </HStack>
        {error && <Banner status="error" title="Not read" description={error} />}
        {!state && !error ? (
          <Skeleton height={80} />
        ) : r ? (
          <>
            {r.stale && (
              <Banner
                status="warning"
                title="The evidence changed since this was written"
                endContent={<Button size="sm" variant="secondary" label={busy ? 'Reading' : 'Read again'} isDisabled={busy} onClick={() => void write()} />}
              />
            )}
            <div className="sh-reading">
              {r.paragraphs.map((p, i) => (
                <p key={i}>
                  {p.text} <Refs cites={p.cites} evidence={r.evidence} />
                </p>
              ))}
            </div>
            {r.next_step && (
              <div className="dv-miss">
                <span className="dot" aria-hidden="true" />
                <span>
                  <b>Suggested next step.</b> {r.next_step.text} <Refs cites={r.next_step.cites} evidence={r.evidence} />
                </span>
              </div>
            )}
            {r.nudge && onUseNudge && (
              <HStack>
                <Button size="sm" variant="secondary" label="Use the drafted message" onClick={() => onUseNudge(r.nudge)} />
              </HStack>
            )}
            <ol className="sh-cites">
              {r.evidence
                .filter((e) => cited.includes(e.id))
                .map((e) => (
                  <li key={e.id}>
                    <span className="sh-ref" aria-hidden="true">
                      {e.id}
                    </span>
                    <span>
                      {e.title}: {e.detail}
                    </span>
                  </li>
                ))}
            </ol>
            <Text size="sm" color="secondary">
              {r.model ? `${r.model}, ` : ''}written {ago(r.createdAt)}. It explains and cites the evidence; it does not set how serious a finding is or how sure FairMind is. Names, laptops and serial numbers are replaced before anything is sent to the model.
            </Text>
          </>
        ) : (
          <VStack gap={2}>
            <Text size="sm" color="secondary">
              {state?.modelConnected
                ? 'FairMind can explain this in plain words with your connected model, citing the evidence above. Names and laptops are replaced before anything is sent.'
                : "Connect your organisation's AI model to have FairMind explain findings in plain words."}
            </Text>
            <HStack>
              {state?.modelConnected ? (
                <Button variant="secondary" label={busy ? 'Reading' : 'Read it with FairMind'} isDisabled={busy} onClick={() => void write()} />
              ) : (
                <Button variant="secondary" label="Connect a model" href="/settings" />
              )}
            </HStack>
          </VStack>
        )}
      </VStack>
    </section>
  )
}

export function StoryCards({ stories, showing, onShow }: { stories: Story[]; showing: string | null; onShow: (key: string | null) => void }) {
  const [open, setOpen] = useState<string | null>(null)
  if (!stories.length) return null
  return (
    <VStack gap={3}>
      {stories.map((s) => (
        <section key={s.key} className="fm-card sh-story" aria-label={s.title}>
          <VStack gap={2}>
            <Text size="sm" weight="semibold" color="secondary">
              {s.findingKeys.length} findings are one story
            </Text>
            <Heading level={3}>{s.title}</Heading>
            <Text size="sm">{s.summary}</Text>
            <HStack gap={2} wrap="wrap">
              <Button size="sm" variant={showing === s.key ? 'primary' : 'secondary'} label={showing === s.key ? 'Show all findings' : 'Show these findings'} onClick={() => onShow(showing === s.key ? null : s.key)} />
              <Button size="sm" variant="ghost" label={open === s.key ? 'Hide the reading' : "FairMind's reading"} onClick={() => setOpen(open === s.key ? null : s.key)} />
            </HStack>
            {open === s.key && <ReadingCard subjectKey={s.key} />}
          </VStack>
        </section>
      ))}
    </VStack>
  )
}

/** Which places the connected sources watch, as a bar of segments, one per Discovery area. */
export function CoverageStrip({ kinds, browsers }: { kinds: string[]; browsers: number }) {
  const lanes = LANES.filter((l) => l.key !== 'code' && l.key !== 'cloud')
  const on = new Set(kinds.map((k) => SOURCES[k as IntegrationKind]?.lane).filter(Boolean))
  const seen = lanes.filter((l) => on.has(l.key))
  const labels = [...seen.map((l) => l.label), ...(browsers ? ['Browsers'] : [])]
  return (
    <div className="sh-strip">
      <Text size="sm" weight="semibold" color="secondary">
        Scheduled coverage
      </Text>
      <span className="sh-seg" aria-hidden="true">
        {lanes.map((l) => (
          <i key={l.key} className={on.has(l.key) ? 'f' : undefined} />
        ))}
      </span>
      <Text size="sm">{labels.length ? labels.join(', ') : 'None'}</Text>
      {seen.length > 0 && seen.length < lanes.length && (
        <Text size="sm" color="secondary">
          Missing {lanes.filter((l) => !on.has(l.key)).map((l) => l.label).join(', ')}
        </Text>
      )}
      <span className="sh-strip-end">
        <Action asChild size="sm" variant="outline"><Link href="/discovery?view=sources">Sources</Link></Action>
      </span>
    </div>
  )
}

function cell(r: EvidenceRow, k: 'onLaptop' | 'traffic'): { cls: string; label: string } {
  const approved = r.stance === 'approved' || r.stance === 'limited'
  const v = r[k]
  if (!v) return { cls: 'none', label: 'Not seen' }
  const how =
    k === 'onLaptop' && r.onLaptop
      ? `${r.onLaptop.kinds.map((x) => (x === 'used' ? 'run' : x === 'extension' ? 'browser extension' : 'installed')).join(', ')}, seen by ${r.onLaptop.sources.join(', ')}`
      : r.traffic
        ? `${r.traffic.requests ? `${r.traffic.requests} connections` : 'Reached'}, seen by ${r.traffic.sources.join(', ')}`
        : ''
  return { cls: approved ? 'co' : 'un', label: `${approved ? '' : 'Not approved: '}${how}` }
}

function seatCell(r: EvidenceRow): { cls: string; label: string } {
  if (!r.seat) return { cls: 'none', label: 'No seat list connected' }
  if (r.seat.status === 'held') return { cls: 'co', label: `Company seat, from ${r.seat.source}` }
  if (r.seat.status === 'unknown') return { cls: 'none', label: `${r.seat.source} shows too few emails to compare` }
  return r.onLaptop || r.traffic ? { cls: 'pe', label: `In use with no company seat, from ${r.seat.source}` } : { cls: 'none', label: `No company seat, from ${r.seat.source}` }
}

function signedInCell(r: EvidenceRow): { cls: string; label: string } {
  if (!r.signedIn) return { cls: 'none', label: 'Not reported' }
  const on = r.signedIn.laptops.length ? `on ${r.signedIn.laptops.join(', ')}` : ''
  const browsers = r.signedIn.browsers?.length ? `in ${r.signedIn.browsers.join(', ')}` : ''
  const where = [on, browsers].filter(Boolean).join(' and ')
  return r.signedIn.class === 'work' ? { cls: 'co', label: `Company account, ${where}` } : { cls: 'pe', label: `Account outside your company, ${where}` }
}

/** Each AI tool against each kind of evidence, as squares. */
export function EvidenceGrid({ ev }: { ev: Evidence }) {
  if (!ev.rows.length) return <Text color="secondary">No AI tools seen yet.</Text>
  return (
    <VStack gap={2}>
      <div className="sh-mapwrap">
        <table className="sh-map sh-grid">
          <thead>
            <tr>
              <th scope="col">Tool</th>
              <th scope="col">On the laptop</th>
              <th scope="col">Traffic</th>
              <th scope="col">Company seat</th>
              <th scope="col">Signed in</th>
              <th scope="col">Your stance</th>
            </tr>
          </thead>
          <tbody>
            {ev.rows.map((r) => {
              const cells = [cell(r, 'onLaptop'), cell(r, 'traffic'), seatCell(r), signedInCell(r)]
              return (
                <tr key={r.service}>
                  <th scope="row">
                    {r.label}
                    <span className="st">{r.vendor}</span>
                  </th>
                  {cells.map((c, i) => (
                    <td key={i}>
                      <span className={`sh-sq ${c.cls}`} title={c.label} role="img" aria-label={c.label} />
                      {i === 1 && r.traffic ? <span className="sh-n">{r.traffic.requests}</span> : null}
                    </td>
                  ))}
                  <td>
                    <span className={`st ${r.stance}`}>{STANCE_LABEL[r.stance]}</span>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <div className="sh-legend">
        <span><span className="sh-sq co" />Seen, approved or company seat</span>
        <span><span className="sh-sq pe" />No company seat, or a personal account</span>
        <span><span className="sh-sq un" />Seen, not approved</span>
        <span><span className="sh-sq none" />Not seen</span>
      </div>
    </VStack>
  )
}

export function PersonTools({ person }: { person: string }) {
  const { data, error } = useEvidence(person, null)
  return (
    <section className="fm-card" aria-labelledby="tools-title">
      <VStack gap={3}>
        <div>
          <Heading level={3} id="tools-title">
            Every AI tool for {person}
          </Heading>
          <Text size="sm" color="secondary">
            {data?.laptops.length ? `On ${data.laptops.map((l) => l.name).join(', ')}, merged from ${[...new Set(data.laptops.flatMap((l) => l.sources))].join(', ')}.` : 'From every connected source.'} Hover a square to see which sources said it.
          </Text>
        </div>
        {error ? <Text color="secondary">{error}</Text> : data ? <EvidenceGrid ev={data} /> : <Skeleton height={140} />}
      </VStack>
    </section>
  )
}
