'use client'

import '@/astryx/pages/evaluations.css'
import Link from 'next/link'
import { useRouter, useSearchParams } from 'next/navigation'
import { Fragment, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import { Activity, ChevronDown, ChevronRight, Database, Eye, FileText, Network, Plug } from 'lucide-react'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { Divider } from '@astryxdesign/core/Divider'
import { EmptyState } from '@astryxdesign/core/EmptyState'
import { VStack, HStack } from '@astryxdesign/core/Layout'
import { MetadataList, MetadataListItem } from '@astryxdesign/core/MetadataList'
import { SegmentedControl, SegmentedControlItem } from '@astryxdesign/core/SegmentedControl'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Selector } from '@astryxdesign/core/Selector'
import { Heading, Text } from '@astryxdesign/core/Text'
import { TextInput } from '@astryxdesign/core/TextInput'
import { Token } from '@astryxdesign/core/Token'
import { useEvaluations, type EvaluationResults, type EvaluationRow, type RunWay } from '@/lib/api/hooks/usePacks'
import { useSystemContext } from '@/components/workflow/SystemContext'
import { evidenceRecordHref } from '@/lib/assurance/evidenceLinks'
import { evaluationHref, recordParam } from '@/lib/assurance/evaluationLinks'
import { KIND_LABEL } from '@/astryx/data/discovery'
import { BUCKET_LABEL, RESULT_COLOR, RESULT_WORD, bucketOf, catalogueView, fmtWhen, groupRows, resultsFor, type Bucket } from '@/astryx/data/evaluations'
import { AgentAudits } from './AgentAudits'
import { Categories } from './Categories'
import { Environment } from './Environment'

/** Pillar labels as the catalogue names them; a pillar not listed here shows as it comes. */
const PILLAR_ORDER = ['GOVERN', 'EVALUATE', 'SECURE', 'COMPLY']
const sentence = (s: string) => s.charAt(0) + s.slice(1).toLowerCase()

function MethodToken({ row }: { row: EvaluationRow }) {
  return <Token size="sm" color="gray" label={row.derivedFrom ? 'Derived from evidence' : row.runnable ? 'Run engine' : 'Unavailable'} />
}

function ResultLink({ result, compact }: { result: EvaluationResults['systems'][number]; compact?: boolean }) {
  const date = fmtWhen(result.at)
  return (
    <Link
      className="fm-ev-source"
      href={evidenceRecordHref(result.systemId, result.evidenceId)}
      onClick={(e) => e.stopPropagation()}
      title={`Evidence ${result.evidenceId} for ${result.systemName}`}
    >
      Evidence {!compact && <span className="fm-ev-id">{result.evidenceId}</span>}
      {date ? <> · <time dateTime={result.at}>{date}</time></> : ' · Date unavailable'}
    </Link>
  )
}

function ResultToken({ row, onOpen }: { row: EvaluationRow; onOpen: () => void }) {
  if (!row.results) return <Text type="supporting" color="secondary">Not recorded</Text>
  const { status, systems } = row.results
  return (
    <VStack gap={1}>
      <Token size="sm" color={RESULT_COLOR[status]} label={RESULT_WORD[status]} />
      {systems.length === 1 && <ResultLink result={systems[0]} compact />}
      {systems.length > 1 && (
        <button type="button" className="fm-ev-source" onClick={(e) => { e.stopPropagation(); onOpen() }}>
          Evidence for {systems.length} systems
        </button>
      )}
    </VStack>
  )
}

function Panel({ row, systemId, onClose }: { row: EvaluationRow; systemId?: string; onClose: () => void }) {
  const systems = resultsFor(row, systemId)
  const panel = useRef<HTMLElement>(null)
  useEffect(() => {
    // On narrow screens the details follow the entire catalogue.
    if (window.matchMedia('(max-width: 1100px)').matches) panel.current?.focus()
  }, [row.id, systemId])
  return (
    <aside ref={panel} tabIndex={-1} className="fm-ev-panel" aria-label="Evaluation details">
      <VStack gap={3}>
        <HStack gap={2} hAlign="between" vAlign="center">
          <span className="fm-ev-id">{row.id}</span>
          <Button label="Close" variant="ghost" size="sm" onClick={onClose} />
        </HStack>
        <Heading level={2}>{row.name}</Heading>
        <MetadataList columns="single" label={{ position: 'start', width: 96 }}>
          <MetadataListItem label="Pillar">{sentence(row.pillar)}</MetadataListItem>
          <MetadataListItem label="Measures">{row.measures || 'Not stated'}</MetadataListItem>
          <MetadataListItem label="Metric">{row.metric || 'Not stated'}</MetadataListItem>
          <MetadataListItem label="Threshold">{row.threshold || 'Not stated'}</MetadataListItem>
          <MetadataListItem label="Applies to">{row.appliesTo || 'Not stated'}</MetadataListItem>
          <MetadataListItem label="Pack">{row.pack.name}{row.installed ? '' : ' (not installed)'}</MetadataListItem>
          <MetadataListItem label="Method">
            <MethodToken row={row} />
            {row.judgeNotValidated && <Token size="sm" color="gray" label="Judge not validated" />}
          </MetadataListItem>
          {systemId && <MetadataListItem label="Readiness">{BUCKET_LABEL[bucketOf(row)]}</MetadataListItem>}
        </MetadataList>
        {systemId && row.readinessReason && <Text type="supporting" color="secondary">{row.readinessReason}</Text>}
        <Button label={row.runnable && row.canRun !== false ? 'Check run requirements' : 'Open details'} variant={row.runnable ? 'primary' : 'secondary'} href={evaluationHref(row.id, systemId)} />
        <Divider />
        <Heading level={3}>{systemId ? 'Result for this system' : 'Results by system'}</Heading>
        {!row.results ? (
          <Text type="supporting" color="secondary">FairMind does not record results for this evaluation yet.</Text>
        ) : systems.length === 0 ? (
          <Text type="supporting" color="secondary">{systemId ? 'No result for this system yet.' : 'No system has a result for this evaluation yet.'}</Text>
        ) : (
          <div>
            {systems.map((s) => (
              <div className="fm-ev-sys" key={`${s.systemId}-${s.evidenceId}`}>
                <div className="fm-ev-sys-top">
                  <Link href={`/systems/${encodeURIComponent(s.systemId)}`}>{s.systemName}</Link>
                  <Token size="sm" color={RESULT_COLOR[s.status]} label={RESULT_WORD[s.status]} />
                </div>
                {s.detail && <Text type="supporting" color="secondary">{s.detail}</Text>}
                <ResultLink result={s} />
              </div>
            ))}
          </div>
        )}
      </VStack>
    </aside>
  )
}

const ALL = 'all'
const SHOWN = 8
const BUCKET_ORDER: Bucket[] = ['ready', 'input', 'connection', 'derived', 'view', 'other', 'unavailable']
const GROUP_ICON: Record<Bucket, typeof Plug> = { ready: Activity, input: FileText, connection: Plug, derived: Database, view: Eye, other: FileText, unavailable: FileText }
const ROW_ICON: Record<RunWay, typeof Plug> = { calls_system: Plug, live_runs: Activity, platform: Network, fairmind_data: Database, files: FileText }
const rowWay = (r: EvaluationRow): RunWay => r.preferredWay ?? r.ways?.[0]?.way ?? 'files'

function Group({ bucket, rows, systemId }: { bucket: Bucket; rows: EvaluationRow[]; systemId: string }) {
  const [all, setAll] = useState(false)
  if (rows.length === 0) return null
  const shown = all ? rows : rows.slice(0, SHOWN)
  const Icon = GROUP_ICON[bucket]
  return (
    <section className="fm-ev-card fm-ev-group-card" aria-labelledby={`ev-${bucket}`}>
      <div className="fm-ev-group-head">
        <span className={`fm-ev-group-icon${bucket === 'ready' ? ' is-ready' : ''}`} aria-hidden><Icon size={14} /></span>
        <h2 id={`ev-${bucket}`} className="fm-ev-h2">{BUCKET_LABEL[bucket]}</h2>
        <span className="fm-ev-muted">{rows.length}</span>
      </div>
      <ul className="fm-ev-rows">
        {shown.map((r) => {
          const RowIcon = r.derivedFrom ? Database : ROW_ICON[rowWay(r)]
          const [mine] = resultsFor(r, systemId)
          return (
            <li key={r.id}>
              <Link className="fm-ev-check" href={evaluationHref(r.id, systemId)}>
                <span className="fm-ev-row-icon" aria-hidden><RowIcon size={14} /></span>
                <span className="fm-ev-name">
                  <span className="fm-ev-row-name">{r.name}</span>
                  {r.readinessReason && <span className="fm-ev-muted fm-ev-small">{r.readinessReason}</span>}
                </span>
                <span className="fm-ev-row-limit" title={r.threshold}>{r.threshold}</span>
              </Link>
              <div className="fm-ev-row-result">
                <Token size="sm" color={mine ? RESULT_COLOR[mine.status] : 'gray'} label={mine ? RESULT_WORD[mine.status] : r.derivedFrom ? 'No evidence yet' : 'No result yet'} />
                {mine && <ResultLink result={mine} />}
              </div>
            </li>
          )
        })}
      </ul>
      {rows.length > SHOWN && (
        <div className="fm-ev-group-more">
          <Button label={all ? 'Show fewer' : `${rows.length - SHOWN} more`} variant="ghost" size="sm" onClick={() => setAll((v) => !v)} />
        </div>
      )}
    </section>
  )
}

function ForSystem({ rows, systemId }: { rows: EvaluationRow[]; systemId: string }) {
  const [showOther, setShowOther] = useState(false)
  const g = useMemo(() => groupRows(rows), [rows])
  const order = BUCKET_ORDER.filter((b) => (b !== 'view' && b !== 'unavailable') || g[b].length > 0)
  return (
    <VStack gap={4}>
      <section className="fm-ev-card fm-ev-cover" aria-label="Coverage for this system">
        {rows.length > 0 && <div className="fm-ev-cover-bar" aria-hidden>
          {order.map((b) => g[b].length > 0 && <span key={b} className={`b-${b}`} style={{ flex: g[b].length }} />)}
        </div>}
        <div className="fm-ev-legend">
          {order.map((b) => (
            <span key={b} className={b === 'other' ? 'fm-ev-muted' : undefined}>
              <span className={`fm-ev-swatch b-${b}`} aria-hidden />
              <strong>{g[b].length}</strong> {BUCKET_LABEL[b]}{b === 'other' && g[b].length > 0 && !showOther ? ', hidden' : ''}
            </span>
          ))}
          {g.other.length > 0 && (
            <span className="fm-ev-end">
              <Button label={showOther ? 'Hide other checks' : 'Show other checks'} variant="ghost" size="sm" onClick={() => setShowOther((v) => !v)} />
            </span>
          )}
        </div>
      </section>
      {rows.length === 0 && <EmptyState title="No matching evaluations" description="Change the search or clear a filter." isCompact />}
      {order.filter((b) => b !== 'other' || showOther).map((b) => (
        <Group key={b} bucket={b} rows={g[b]} systemId={systemId} />
      ))}
    </VStack>
  )
}

function Evaluations() {
  const search = useSearchParams()
  const category = search.get('category')
  const systemId = recordParam(search, 'system')
  if (systemId === null) return <EmptyState title="Evaluation link unavailable" description="Choose a single AI system." actions={<Button label="Open evaluation catalogue" href="/evaluations" />} />
  return category === 'agent-audits' ? <AgentAudits systemId={systemId} /> : category === 'environment' ? <Environment /> : <Catalogue />
}

export default function EvaluationsPage() {
  return (
    <Suspense fallback={<div className="fm-page"><Skeleton height={40} /></div>}>
      <Evaluations />
    </Suspense>
  )
}

function Catalogue() {
  const search = useSearchParams()
  const router = useRouter()
  const { systems: allSystems, loading, error, refreshSystems } = useSystemContext()
  const systems = allSystems.filter((s) => s.metadata?.source !== 'fallback')
  const systemId = recordParam(search, 'system')
  const selectedId = recordParam(search, 'check')
  // Bookmarks from earlier pack, workflow and framework pages used the check ID as a fragment.
  useEffect(() => {
    const followLegacyCheck = () => {
      const id = window.location.hash.slice(1)
      if (/^EV-[A-Z0-9-]+$/.test(id)) router.replace(evaluationHref(id) + window.location.search, { scroll: false })
    }
    followLegacyCheck()
    window.addEventListener('hashchange', followLegacyCheck)
    return () => window.removeEventListener('hashchange', followLegacyCheck)
  }, [router])
  const forSystem = systems.find((s) => s.id === systemId)
  const evals = useEvaluations(forSystem ? { system: forSystem.id } : {}, systemId === undefined || Boolean(forSystem))
  const kind = forSystem?.metadata?.asset_kind as string | undefined
  const selectedButton = useRef<HTMLButtonElement>(null)
  const [q, setQ] = useState('')
  const [pillar, setPillar] = useState('all')
  const [engine, setEngine] = useState('all')
  const [pack, setPack] = useState('all')
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set())
  const updateSelection = (system: string | undefined, check?: string | null) => {
    const query = new URLSearchParams(search)
    if (system) query.set('system', system)
    else query.delete('system')
    if (check) query.set('check', check)
    else query.delete('check')
    window.history.replaceState(null, '', query.size ? `/evaluations?${query}` : '/evaluations')
  }
  const setSelectedId = (id: string | null) => updateSelection(forSystem?.id, id)

  const rows = useMemo(() => evals.data ?? [], [evals.data])
  const pillars = useMemo(() => {
    const found = [...new Set(rows.map((r) => r.pillar))]
    return [...PILLAR_ORDER.filter((p) => found.includes(p)), ...found.filter((p) => !PILLAR_ORDER.includes(p)).sort()]
  }, [rows])

  const { filtered, counts } = useMemo(
    () => catalogueView(rows, { systemId: systemId ?? undefined, query: q, pillar, method: engine, installedOnly: pack === 'installed' }),
    [rows, systemId, q, pillar, engine, pack],
  )

  const groups = pillars.map((p) => ({ pillar: p, rows: filtered.filter((r) => r.pillar === p) })).filter((g) => g.rows.length > 0)
  const selected = filtered.find((r) => r.id === selectedId)
  const toggle = (p: string) =>
    setCollapsed((prev) => {
      const n = new Set(prev)
      if (n.has(p)) n.delete(p)
      else n.add(p)
      return n
    })

  if (systemId !== undefined && loading) return <div className="fm-page" role="status">Loading the system register…</div>
  if (systemId !== undefined && error) return <div className="fm-page"><Banner status="error" title="AI systems unavailable" description={error} endContent={<Button label="Try again" onClick={refreshSystems} />} /></div>
  if (systemId === null || (systemId && !forSystem) || selectedId === null) return (
    <div className="fm-page"><EmptyState title="Evaluation link unavailable" description="This link needs an accessible system and a single check reference." actions={<Button label="Open evaluation catalogue" href="/evaluations" />} /></div>
  )
  if (selectedId && !evals.loading && !evals.error && !rows.some((r) => r.id === selectedId)) return (
    <div className="fm-page"><EmptyState title="Check unavailable" description="This check is not in the current catalogue." actions={<Button label="Clear selection" onClick={() => setSelectedId(null)} />} /></div>
  )
  return (
    <div className="fm-page">
      <VStack gap={5}>
        <div className="fm-ev-head">
        <VStack gap={1}>
          <Heading level={1}>Evaluations</Heading>
          <Text color="secondary">
            {evals.error ? 'Evaluation counts are unavailable.' : evals.loading && !evals.data
              ? 'Loading the evaluation catalogue.'
              : `${counts.total} evaluation${counts.total === 1 ? '' : 's'}. ${counts.runnable} with a run engine, ${counts.derived} derived from evidence. ${counts.installed} in installed packs, ${counts.withResults} with results ${forSystem ? 'on this system' : 'on at least one system'}.`}
          </Text>
          <Text type="supporting" color="secondary">
            {forSystem ? 'Open a check to review its requirements. Evidence links open the record behind each result.' : 'Choose a system to see which checks are ready and what the others need.'}
          </Text>
        </VStack>
          {systems.length > 0 && (
            <HStack gap={2} vAlign="center" wrap="wrap">
              <div className="fm-ev-picker">
                <Selector
                  label="For system"
                  isLabelHidden
                  options={[{ value: ALL, label: 'All systems' }, ...systems.map((s) => ({ value: s.id, label: s.name }))]}
                  value={forSystem ? forSystem.id : ALL}
                  onChange={(v) => updateSelection(v === ALL ? undefined : v, selected?.id)}
                />
              </div>
              {forSystem && <Token size="sm" color={kind ? 'blue' : 'gray'} label={kind ? KIND_LABEL[kind] ?? kind : 'Kind not set'} />}
            </HStack>
          )}
        </div>

        <Categories current="all" systemId={forSystem?.id} />

        {evals.error && (
          <Banner
            status="error"
            title="The evaluations could not be loaded"
            description={evals.error}
            endContent={<Button label="Try again" size="sm" variant="secondary" onClick={evals.reload} />}
          />
        )}

        {evals.loading && !evals.data ? (
          <VStack gap={2}>
            <Skeleton height={40} />
            <Skeleton height={220} />
          </VStack>
        ) : evals.data && !evals.error ? (
          <>
            <div className="fm-ev-filters">
              <div className="fm-ev-search">
                <TextInput label="Search" value={q} onChange={setQ} />
              </div>
              <SegmentedControl label="Pillar" value={pillar} onChange={setPillar} size="sm">
                <SegmentedControlItem label="All" value="all" />
                {pillars.map((p) => (
                  <SegmentedControlItem key={p} label={sentence(p)} value={p} />
                ))}
              </SegmentedControl>
              <SegmentedControl label="Method" value={engine} onChange={setEngine} size="sm">
                <SegmentedControlItem label="All" value="all" />
                <SegmentedControlItem label="Run engine" value="runnable" />
                <SegmentedControlItem label="Derived" value="derived" />
              </SegmentedControl>
              <SegmentedControl label="Packs" value={pack} onChange={setPack} size="sm">
                <SegmentedControlItem label="All" value="all" />
                <SegmentedControlItem label="Installed" value="installed" />
              </SegmentedControl>
            </div>

            <div className={`fm-ev-split${selected ? ' has-panel' : ''}`}>
              {forSystem ? (
                <ForSystem key={forSystem.id} rows={filtered} systemId={forSystem.id} />
              ) : groups.length === 0 ? (
                <EmptyState title="No matching evaluations" description="Change the search or clear a filter." isCompact />
              ) : (
                <div className="fm-ev-wrap">
                  <table className="fm-ev-table">
                    <thead>
                      <tr>
                        <th scope="col">Evaluation</th>
                        <th scope="col">Measures</th>
                        <th scope="col">Metric and threshold</th>
                        <th scope="col">Method</th>
                        <th scope="col">Overall result</th>
                      </tr>
                    </thead>
                    <tbody>
                      {groups.map((g) => {
                        const open = !collapsed.has(g.pillar)
                        return (
                          <Fragment key={g.pillar}>
                            <tr className="fm-ev-group">
                              <td colSpan={5}>
                                <button type="button" aria-expanded={open} onClick={() => toggle(g.pillar)}>
                                  {open ? <ChevronDown size={16} aria-hidden /> : <ChevronRight size={16} aria-hidden />}
                                  {sentence(g.pillar)}
                                  <span className="fm-ev-muted" style={{ fontWeight: 400 }}>
                                    {g.rows.length} evaluations, {g.rows.filter((r) => r.runnable).length} with a run engine
                                  </span>
                                </button>
                              </td>
                            </tr>
                            {open &&
                              g.rows.map((r) => (
                                <tr key={r.id} className={`fm-ev-row${r.id === selectedId ? ' is-selected' : ''}`} onClick={() => setSelectedId(r.id)}>
                                  <td>
                                    <div className="fm-ev-name">
                                      <button
                                        ref={r.id === selectedId ? selectedButton : null}
                                        type="button"
                                        onClick={(e) => {
                                          e.stopPropagation()
                                          setSelectedId(r.id)
                                        }}
                                      >
                                        {r.name}
                                      </button>
                                      <span className="fm-ev-id">{r.id}</span>
                                    </div>
                                  </td>
                                  <td>{r.measures || <span className="fm-ev-muted">Not stated</span>}</td>
                                  <td>
                                    <div className="fm-ev-name">
                                      <span>{r.metric || <span className="fm-ev-muted">Not stated</span>}</span>
                                      {r.threshold && <span className="fm-ev-muted">{r.threshold}</span>}
                                    </div>
                                  </td>
                                  <td>
                                    <MethodToken row={r} />
                                    {r.judgeNotValidated && <Token size="sm" color="gray" label="Judge not validated" />}
                                  </td>
                                  <td>
                                    <ResultToken row={r} onOpen={() => setSelectedId(r.id)} />
                                  </td>
                                </tr>
                              ))}
                          </Fragment>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
              {selected && <Panel row={selected} systemId={forSystem?.id} onClose={() => {
                selectedButton.current?.focus()
                setSelectedId(null)
              }} />}
            </div>
          </>
        ) : null}
      </VStack>
    </div>
  )
}
