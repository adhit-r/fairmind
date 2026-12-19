'use client'

import '@/astryx/pages/frameworks.css'
import Link from 'next/link'
import { useParams, useSearchParams } from 'next/navigation'
import { Suspense, useMemo } from 'react'
import { Button } from '@astryxdesign/core/Button'
import { EmptyState } from '@astryxdesign/core/EmptyState'
import { HStack, VStack } from '@astryxdesign/core/Layout'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Heading, Text } from '@astryxdesign/core/Text'
import { classLabel } from '@/components/ui/matrix'
import { evaluationHref } from '@/lib/assurance/evaluationLinks'
import { withPackSystem } from '@/lib/assurance/packScope'
import { evidenceSystemHref } from '@/lib/assurance/evidenceLinks'
import { CheckEvidenceLinks } from '@/components/workflow/CheckEvidenceLinks'
import { shortFrameworkName } from '@/lib/api/hooks/useApplicability'
import { useControls, useFrameworkSystems, type FrameworkCellCheck } from '@/lib/api/hooks/useEstate'
import { useJourney, useJourneys } from '@/lib/api/hooks/usePacks'
import { useTasks } from '@/lib/api/hooks/useTasks'
import { personName, useAssignees } from '@/components/tasks/TaskForm'
import { Glyph, STATE_LABEL, cellIndex, flatRequirements, orgState, requirementHref, type ReqState } from '../../parts'

const RUN_LABEL: Record<string, string> = { queued: 'Queued', running: 'Running', waiting: 'Waiting for a person', blocked: 'Blocked', done: 'Done', failed: 'Failed' }
const RESULT_LABEL: Record<string, string> = { passed: 'Passed', failed: 'Failed', insufficient: 'Insufficient', not_run: 'Not run' }
const STRONG = new Set(['Satisfies', 'Partially satisfies'])

/** What the decision column says for a state. */
const DECISION: Record<ReqState, string> = {
  proven: 'Current evidence proves this on the system.',
  partial: 'Proven through a link that only supports or partly satisfies this; nothing proves it in full.',
  attested: 'A person attested to this; no measured evidence yet.',
  excluded: 'Assessed not applicable to this system, with a recorded justification.',
  estimated: 'Estimated from related evidence; nothing measures it directly.',
  planned: 'Planned, with no evidence yet.',
  open: 'No current evidence for the checks that satisfy this.',
  fails: 'A check behind this fails.',
  stale: 'The evidence behind this is out of date.',
  atorg: 'No system gate tracks this; completed workflows of installed packs cover it at organisation level.',
  none: 'Nothing tracks this yet.',
}

const NOT_IN_GATE = "Not in this organisation's gate"
/** A check's glyph state and label: a check the organisation left out of its gate draws as nothing tracked. */
const checkView = (c: FrameworkCellCheck, fallback: ReqState): { st: ReqState; label: string } =>
  c.cell === 'not in gate' ? { st: 'none', label: NOT_IN_GATE } : { st: (c.cell ?? fallback) as ReqState, label: STATE_LABEL[(c.cell ?? fallback) as ReqState] }

const Arrow = () => (
  <div className="fx-gut" aria-hidden="true">
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M5 12h14M13 6l6 6-6 6" />
    </svg>
  </div>
)

function RequirementOwners({ system, requirement }: { system: string; requirement: string }) {
  const tasks = useTasks({ status: 'open', subject_type: 'requirement', system_id: system })
  const people = useAssignees()
  const matching = (tasks.data?.tasks ?? []).filter((t) => t.systemId === system && t.subject.id === requirement)
  if (tasks.error) return <Text type="supporting">Task owners unavailable</Text>
  if (!matching.length) return null
  return (
    <HStack gap={2} wrap="wrap">
      {matching.map((t) => {
        const member = people.members.find((m) => m.user_id === t.assigneeUserId)
        const owner = t.assigneeAgent ? people.agents.find((a) => a.key === t.assigneeAgent)?.name ?? 'Agent'
          : member ? personName(member) : t.assigneeUserId ? 'Team member' : 'Unassigned'
        return <Link className="fx-chip" key={t.id} href={`/plan?task=${encodeURIComponent(t.id)}`}>Task owner · {owner}</Link>
      })}
    </HStack>
  )
}

function Trace() {
  const params = useParams<{ key: string; control: string }>()
  const key = decodeURIComponent(params.key)
  const control = decodeURIComponent(params.control)
  const requested = useSearchParams().getAll('system')
  const fw = useFrameworkSystems(key)
  const systems = fw.data?.systems ?? []
  const si = requested.length === 1 ? systems.findIndex((s) => s.id === requested[0]) : -1
  const system = systems[si] ?? null
  const orgOnly = fw.data && !systems.length && !requested.length
  const journey = useJourney(system || orgOnly ? key : undefined, system?.id)
  const journeys = useJourneys()
  const controls = useControls()

  const j = journey.data
  const reqs = useMemo(() => (j ? flatRequirements(j) : []), [j])
  const at = reqs.findIndex((r) => r.control === control)
  const req = at >= 0 ? reqs[at] : null
  const cells = useMemo(() => cellIndex(fw.data ?? null), [fw.data])
  const row = req ? cells.get(req.key) ?? [] : []
  const cell = system ? row[si] ?? null : null
  const state: ReqState = cell ? (cell.state as ReqState) : req ? orgState(req.status) : 'none'

  const names = useMemo(() => new Map((journeys.data ?? []).map((x) => [x.key, shortFrameworkName(x.name)])), [journeys.data])
  const mapped = useMemo(() => {
    if (!req || !controls.data) return []
    const byId = new Map(controls.data.controls.map((c) => [c.id, c]))
    return controls.data.crosswalk.filter((x) => x.key === req.key).map((x) => ({ ...x, control: byId.get(x.commonControl) }))
  }, [req, controls.data])
  const alsoCounts = useMemo(() => {
    if (!req || !controls.data) return []
    const strong = new Set(mapped.filter((m) => STRONG.has(m.relation)).map((m) => m.commonControl))
    const seen = new Set<string>()
    return controls.data.crosswalk
      .filter((x) => strong.has(x.commonControl) && x.relation === 'Satisfies' && !x.key.startsWith(`${key}|`))
      .filter((x) => !seen.has(x.key) && seen.add(x.key))
      .slice(0, 6)
  }, [req, controls.data, mapped, key])

  if ((journey.loading && !j) || (fw.loading && !fw.data)) {
    return (
      <VStack gap={3} aria-busy="true">
        <Skeleton height={40} />
        <Skeleton height={300} />
      </VStack>
    )
  }
  if (journey.error || fw.error || !fw.data) {
    return <EmptyState title="This requirement could not load" description={journey.error || fw.error || 'No data came back.'} actions={<Button label="Try again" onClick={() => { journey.reload(); fw.reload() }} />} />
  }
  if (!system && !orgOnly) {
    return (
      <VStack gap={3}>
        <Heading level={1}>{requested.length ? 'Requested system unavailable' : 'Choose a system'}</Heading>
        <Text color="secondary">
          {requested.length
            ? `The link does not identify an available system in this organisation’s scope for ${shortFrameworkName(fw.data.framework.name)} ${control}.`
            : `Choose the system to review for ${shortFrameworkName(fw.data.framework.name)} ${control}.`}
        </Text>
        <nav className="fx-chips" aria-label="AI system">
          {systems.map((s) => <Link key={s.id} className="fx-chip" href={requirementHref(key, control, s.id)}>{s.name}</Link>)}
        </nav>
        <Link href={`/frameworks/${encodeURIComponent(key)}`}>Back to the framework</Link>
      </VStack>
    )
  }
  if (!j) {
    return <EmptyState title="This requirement could not load" actions={<Button label="Try again" onClick={journey.reload} />} />
  }
  if (!req) {
    return <EmptyState title={`${control} is not in ${shortFrameworkName(j.name)}`} description="The link may point at an older version of the framework." actions={<Button variant="secondary" label="Back to the framework" href={`/frameworks/${encodeURIComponent(key)}`} />} />
  }

  const short = shortFrameworkName(j.name)
  const prev = reqs[at - 1]
  const next = reqs[at + 1]
  const checks = cell?.checks ?? []
  const dashed = (s: ReqState) => (s === 'open' || s === 'none' ? ' dash' : '')
  const keep = system ? system.id : undefined
  const frameworkHref = `/frameworks/${encodeURIComponent(key)}${system ? `?system=${encodeURIComponent(system.id)}` : ''}`

  return (
    <VStack gap={5}>
      <VStack gap={3}>
        <Text type="supporting">
          <Link href="/frameworks">Frameworks</Link> / <Link href={frameworkHref}>{short}</Link> / {req.group}
        </Text>
        <HStack gap={3} hAlign="between" vAlign="start" wrap="wrap">
          <VStack gap={1}>
            <Heading level={1}>
              {req.control} {req.title}
            </Heading>
            <Text color="secondary">
              {short} · {req.group}
            </Text>
          </VStack>
          <HStack gap={2}>
            {prev && <Button variant="secondary" label={`Previous: ${prev.control}`} href={requirementHref(key, prev.control, keep)} />}
            {next && <Button variant="secondary" label={`Next: ${next.control}`} href={requirementHref(key, next.control, keep)} />}
          </HStack>
        </HStack>
        {system && <RequirementOwners system={system.id} requirement={req.key} />}
        {systems.length > 0 ? (
          <nav className="fx-chips" aria-label="AI system">
            <Text type="supporting">For</Text>
            {systems.map((s, i) => {
              const st = row[i] ? (row[i]!.state as ReqState) : orgState(req.status)
              return (
                <Link key={s.id} className="fx-chip" href={requirementHref(key, req.control, s.id)} aria-current={i === si ? 'true' : undefined}>
                  <Glyph state={st} />
                  {s.name} <span>{STATE_LABEL[st]}</span>
                </Link>
              )
            })}
          </nav>
        ) : (
          <Text type="supporting">No system has confirmed {short}, so this shows organisation-level coverage only.</Text>
        )}
      </VStack>

      <section className="fm-card" aria-labelledby="fx-trace-title" style={{ padding: 0 }}>
        <div className="fx-pad">
          <Heading level={2} id="fx-trace-title">
            Trace for {system?.name ?? 'the organisation'}
          </Heading>
          <Text type="supporting">Read left to right: what the standard asks, the FairMind controls that check it, the proof, and where it stands.</Text>
        </div>
        <div className="fx-trace">
          <div>
            <h3>The standard asks</h3>
            <div className="fx-node focus">
              <span className="t">
                {short} {req.control}
              </span>
              <span className="s">{req.title}</span>
            </div>
            {alsoCounts.length > 0 && (
              <div className="fx-node">
                <span className="t" style={{ fontWeight: 500 }}>The same proof also counts for</span>
                {alsoCounts.map((x) => {
                  const [fwKey, code] = x.key.split('|')
                  return (
                    <Link key={x.key} className="s" href={requirementHref(fwKey, code, keep)}>
                      {names.get(fwKey) ?? fwKey} {code}
                    </Link>
                  )
                })}
              </div>
            )}
          </div>
          <Arrow />
          <div>
            <h3>FairMind controls</h3>
            {mapped.length ? (
              mapped.map((m) => (
                <div key={m.commonControl} className="fx-node">
                  <span className="t">
                    {m.commonControl} {m.control?.name ?? ''}
                  </span>
                  <span className="s">{m.relation} this requirement</span>
                </div>
              ))
            ) : (
              <div className="fx-node dash">
                <span className="s">{controls.loading ? 'Loading the crosswalk' : 'No FairMind control maps to this yet'}</span>
              </div>
            )}
          </div>
          <Arrow />
          <div>
            <h3>Proof: checks, workflows and evaluations</h3>
            {checks.map((c) => {
              const { st, label } = checkView(c, c.fails ? 'fails' : c.stale ? 'stale' : c.evidenceId ? 'proven' : 'open')
              return (
                <div key={c.check} className={`fx-node${dashed(st)}`}>
                  <span className="t">
                    <Glyph state={st} label={label} />
                    {c.label}
                  </span>
                  <span className="s">
                    Release check · {c.relation}{!c.fails && c.evidenceClass ? ` · ${classLabel(c.evidenceClass)}` : ''}
                  </span>
                </div>
              )
            })}
            {req.workflows.map((w) => (
              <Link key={w.id} className={`fx-node${w.latestRun ? '' : ' dash'}`} href={w.latestRun ? `/compliance/runs/${encodeURIComponent(w.latestRun.id)}` : withPackSystem(`/compliance/workflows/${encodeURIComponent(w.id)}`, system?.id)}>
                <span className="t">{w.name}</span>
                <span className="s">
                  Workflow · {w.latestRun ? `${RUN_LABEL[w.latestRun.status] ?? w.latestRun.status} · ${new Date(w.latestRun.updatedAt).toLocaleDateString()}` : w.installed ? 'Never run' : 'Its pack is not installed'}
                </span>
                <span className="fx-tag">{w.relation}</span>
              </Link>
            ))}
            {req.evaluations.map((e) => (
              <Link key={e.id} className={`fx-node${e.result && e.result !== 'not_run' ? '' : ' dash'}`} href={evaluationHref(e.id, system?.id)}>
                <span className="t">
                  {e.result === 'passed' && <Glyph state="proven" label="Passed" />}
                  {e.result === 'failed' && <Glyph state="fails" label="Failed" />}
                  {e.name}
                </span>
                <span className="s">Evaluation · {e.result ? RESULT_LABEL[e.result] : e.installed ? 'Not run' : 'Its pack is not installed'}</span>
              </Link>
            ))}
            {!checks.length && !req.workflows.length && !req.evaluations.length && (
              <div className="fx-node dash">
                <span className="s">Nothing produces proof for this yet.</span>
              </div>
            )}
          </div>
          <Arrow />
          <div>
            <h3>Where it stands</h3>
            <div className={`fx-node${dashed(state)}`} style={{ padding: 16 }}>
              <span className="fx-verdict">
                <Glyph state={state} size="lg" />
                {STATE_LABEL[state]}
              </span>
              <p style={{ margin: '8px 0 14px' }}>
                <Text color="secondary">{DECISION[state]}</Text>
              </p>
              <VStack gap={2}>
                {system && <Button label="Open the system" href={`/systems/${encodeURIComponent(system.id)}`} />}
                {system && <Button variant="secondary" label="Open system evidence library" href={evidenceSystemHref(system.id)} />}
              </VStack>
            </div>
          </div>
        </div>
      </section>

      {checks.length > 0 && (
        <section className="fm-card" aria-labelledby="fx-ev-title" style={{ padding: 0 }}>
          <div className="fx-pad">
            <Heading level={2} id="fx-ev-title">Release checks behind it</Heading>
            <Text type="supporting">The checks on {system?.name} that speak to {req.control}, with the evidence each holds now.</Text>
          </div>
          <div className="fx-scroll">
            <table className="fx-table">
              <thead>
                <tr>
                  <th scope="col">Check</th>
                  <th scope="col">Relation</th>
                  <th scope="col">Evidence</th>
                  <th scope="col">Check confidence</th>
                  <th scope="col">State</th>
                </tr>
              </thead>
              <tbody>
                {checks.map((c) => {
                  const { st, label } = checkView(c, c.fails ? 'fails' : c.stale ? 'stale' : c.evidenceId ? 'proven' : 'open')
                  return (
                    <tr key={c.check}>
                      <td>{c.label}</td>
                      <td>{c.relation}</td>
                      <td>
                        <CheckEvidenceLinks systemId={system?.id} check={c} failed={Boolean(c.fails || st === 'fails')} />
                      </td>
                      <td className="num">{c.confidence.toFixed(2)}</td>
                      <td>
                        <span className="fx-state">
                          <Glyph state={st} />
                          {label}
                          {c.stale ? ' · stale' : ''}
                        </span>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </VStack>
  )
}

export default function RequirementPage() {
  return (
    <div className="fm-page">
      <Suspense fallback={null}>
        <Trace />
      </Suspense>
    </div>
  )
}
