'use client'

import '@/astryx/pages/findings.css'
import Link from 'next/link'
import { Fragment, Suspense, useEffect, useState } from 'react'
import { useRouter, useSearchParams } from 'next/navigation'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { Drawer } from '@astryxdesign/core/Drawer'
import { EmptyState } from '@astryxdesign/core/EmptyState'
import { Heading, Text } from '@astryxdesign/core/Text'
import { MetadataList, MetadataListItem } from '@astryxdesign/core/MetadataList'
import { Selector } from '@astryxdesign/core/Selector'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { TextArea } from '@astryxdesign/core/TextArea'
import { TextInput } from '@astryxdesign/core/TextInput'
import { Token } from '@astryxdesign/core/Token'
import { VStack } from '@astryxdesign/core/Layout'
import { evaluationHref, findingReviewSuffix, recordParam } from '@/lib/assurance/evaluationLinks'
import { evidenceRecordHref } from '@/lib/assurance/evidenceLinks'
import { useOrg } from '@/context/OrgContext'
import { useCanDecide } from '@/astryx/data/approvals'
import { announceReviewChange } from '@/astryx/data/reviewUpdates'
import { replaceReviewParams } from '@/lib/assurance/reviewLinks'
import { proposalOf, RiskDecision } from './RiskDecision'
import { useSystemContext } from '@/components/workflow/SystemContext'
import { isOpenRisk, useRisks, type Risk, type SubmittedReview } from '@/lib/api/hooks/useRisks'
import { useRemediation, type RemediationPriority, type RemediationStatus } from '@/lib/api/hooks/useRemediation'

type Severity = Risk['severity']
const SEVERITIES: Array<{ key: Severity; title: string; color: 'red' | 'orange' | 'yellow' | 'default' }> = [
  { key: 'critical', title: 'Critical', color: 'red' },
  { key: 'high', title: 'High', color: 'red' },
  { key: 'medium', title: 'Medium', color: 'orange' },
  { key: 'low', title: 'Low', color: 'default' },
]
const TASK_STATUS = [
  { value: 'open', label: 'Open' },
  { value: 'in_progress', label: 'In progress' },
  { value: 'blocked', label: 'Blocked' },
  { value: 'ready_for_retest', label: 'Fixed, ready for retest' },
  { value: 'resolved', label: 'Resolved' },
  { value: 'closed', label: 'Closed' },
]
const PRIORITY = SEVERITIES.map((s) => ({ value: s.key, label: s.title }))
const words = (s: string) => s.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase())
const sourceName = (s: string | undefined) => (!s ? 'Not recorded' : s === 'manual_assessment' ? 'Entered by a person' : s === 'fairmind.watch' ? 'Monitoring watch' : words(s.replace(/\./g, ' ')))
const hasId = (id: unknown): id is string => typeof id === 'string' && id.length > 0 && id === id.trim()

function Tasks({ risk, orgId, writable, onStatusChange }: { risk: Risk; orgId: string; writable: boolean; onStatusChange: () => void }) {
  const systemId = risk.systemId
  const { tasks, loading, saving, error, createTask, updateTaskStatus } = useRemediation(
    systemId, orgId, risk.updatedAt ? { id: risk.id, updatedAt: risk.updatedAt } : undefined,
  )
  const [adding, setAdding] = useState(false)
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [priority, setPriority] = useState<RemediationPriority>(risk.severity)
  const [problem, setProblem] = useState<string | null>(null)

  const act = async (fn: () => Promise<unknown>) => {
    setProblem(null)
    try {
      await fn()
    } catch (e) {
      setProblem(e instanceof Error ? e.message : 'The change was not saved')
    }
  }
  const mine = tasks.filter((t) => (t.sourceType === 'risk' && t.sourceId === risk.id) || t.linkedRiskIds.includes(risk.id))
  const linked = risk.violationTasks ?? []
  const others = tasks.length - mine.length
  const closingTasks = risk.metadata?.resolution?.taskIds ?? []

  if (!systemId) return <Text color="secondary">This finding is not tied to a system, so it has no remediation tasks.</Text>
  return (
    <VStack gap={3}>
      <Heading level={3}>Remediation tasks</Heading>
      {linked.map((task) => (
        <div className="fm-fnd-task [overflow-wrap:anywhere]" key={task.taskId}>
          <header>
            <Link className="underline" href={`/plan?task=${encodeURIComponent(task.taskId)}`}>Task #{task.taskNumber}</Link>
            <small>{words(task.taskStatus)} · {task.assigneeName ? `Assigned to ${task.assigneeName}` : 'Unassigned'}</small>
          </header>
          <small>
            <Link className="underline" href={`/compliance-automation?violation=${encodeURIComponent(task.violationId)}`}>Violation {task.violationId}</Link>
            {' · '}{task.resolved ? 'Resolved' : 'In remediation'}
          </small>
        </div>
      ))}
      {(error || problem) && <Banner status="error" title="Remediation" description={problem ?? error?.message}
        endContent={<Button label="Reload tasks" onClick={() => { setProblem(null); onStatusChange() }} />} />}
      {loading && <Skeleton height={48} />}
      {!loading && !error && !mine.length && !linked.length && (
        <Text color="secondary">No task is linked to this finding yet.{others > 0 ? ` The system has ${others} other task${others === 1 ? '' : 's'}.` : ''}</Text>
      )}
      {!loading && mine.length > 0 && (
        <div>
          {mine.map((t) => (
            <div className="fm-fnd-task" key={t.id}>
              <header>
                <span>{t.title}</span>
                <small>
                  {words(t.priority)} priority{t.owner ? ` · ${t.owner}` : ''}
                  {t.dueDate ? ` · due ${t.dueDate}` : ''}
                </small>
              </header>
              {closingTasks.includes(t.id) && <small>Included in the resolution</small>}
              {writable && hasId(t.updatedAt) ? <Selector
                label="Status"
                size="sm"
                options={TASK_STATUS}
                value={t.status}
                isDisabled={saving}
                onChange={(v) => void act(async () => {
                  await updateTaskStatus(t.id, v as RemediationStatus, t.updatedAt)
                  onStatusChange()
                })}
              /> : <Text color="secondary">{words(t.status)}{writable && ' · Reload to get the latest task version.'}</Text>}
            </div>
          ))}
        </div>
      )}
      {writable && !loading && (adding ? (
        <VStack gap={3}>
          <TextInput label="Task" value={title} onChange={setTitle} isRequired />
          <TextArea label="What needs to change" value={description} onChange={setDescription} rows={3} isRequired />
          <Selector label="Priority" options={PRIORITY} value={priority} onChange={(v) => setPriority(v as RemediationPriority)} />
          <Button
            label="Add task"
            variant="primary"
            isDisabled={!title.trim() || !description.trim() || saving}
            onClick={() =>
              void act(async () => {
                await createTask({ title, description, priority, riskId: risk.id, source: 'risk' })
                setTitle('')
                setDescription('')
                setAdding(false)
                onStatusChange()
              })
            }
          />
          <Button label="Cancel task" variant="ghost" isDisabled={saving} onClick={() => setAdding(false)} />
        </VStack>
      ) : (
        <Button label="Add a remediation task" variant="secondary" onClick={() => setAdding(true)} />
      ))}
    </VStack>
  )
}

function Retest({ risk, writable }: { risk: Risk; writable: boolean }) {
  const systemId = risk.systemId
  const router = useRouter()
  const params = useSearchParams()
  const review = findingReviewSuffix(params)
  const historyOpen = params.get('retests') === 'all'
  function toggleHistory() {
    const next = new URLSearchParams(params.toString())
    if (historyOpen) next.delete('retests')
    else next.set('retests', 'all')
    router.replace(`/findings?${next}`, { scroll: false })
  }
  const metadata = risk.metadata
  const { systems, loading, error } = useSystemContext()
  const system = systems.find((item) => item.id === systemId && item.metadata?.source !== 'fallback')
  const canPrepare = Boolean(writable && !loading && !error && system?.stage && system.stage !== 'retired' && isOpenRisk(risk))
  if (!systemId) return <Text color="secondary">No system is recorded for this finding. A retest cannot be scoped.</Text>

  if (risk.source === 'fairmind.eval_engines' && hasId(metadata?.evaluationId)) {
    const evaluationId = metadata.evaluationId
    const history = Array.isArray(metadata.retestEvidenceIds)
      ? metadata.retestEvidenceIds.filter((id) => typeof id === 'string' && id && id !== metadata.evidenceId && id !== metadata.retestEvidenceId)
      : []
    const href = (runId?: string) => evaluationHref(evaluationId, systemId, runId, risk.id) + review
    return (
      <VStack gap={2} align="start">
        <Text>{evaluationId}</Text>
        {hasId(metadata.evidenceId)
          ? <Link href={href(metadata.evidenceId)}>View original failed run</Link>
          : <Text color="secondary">The original run ID was not recorded.</Text>}
        {hasId(metadata.retestEvidenceId) && metadata.retestEvidenceId !== metadata.evidenceId
          ? <Link href={href(metadata.retestEvidenceId)}>View recorded retest</Link>
          : <Text color="secondary">No separate retest result is linked to this finding.</Text>}
        {history.length > 0 && (
          <details open={historyOpen}>
            <summary onClick={(event) => { event.preventDefault(); toggleHistory() }}>Earlier retests ({history.length})</summary>
            <ol>{history.map((id, index) => <li key={id}><Link href={href(id)}>Retest {index + 1}</Link></li>)}</ol>
          </details>
        )}
        {canPrepare && <Button label="Prepare a retest" variant="secondary" href={href()} />}
      </VStack>
    )
  }
  if (risk.source === 'fairmind.eval_engines' && hasId(metadata?.evidenceId)) {
    return <VStack gap={2} align="start">
      <Link href={evidenceRecordHref(systemId, metadata.evidenceId)}>View original evidence</Link>
      <Text color="secondary">The check ID is missing, so a retest cannot be prepared.</Text>
    </VStack>
  }
  if (risk.source === 'fairmind.watch' && hasId(metadata?.latest_snapshot_id)) {
    return (
      <VStack gap={2} align="start">
        <Link href={evidenceRecordHref(systemId, metadata.latest_snapshot_id)}>View triggering monitoring snapshot</Link>
        <Text color="secondary">Subsequent snapshots do not close this finding automatically.</Text>
        {canPrepare && <Button label="Prepare a monitoring snapshot" variant="secondary" href={`/systems/${encodeURIComponent(systemId)}?${new URLSearchParams({ finding: risk.id })}${review}#operate`} />}
      </VStack>
    )
  }
  if (risk.source === 'environmental_impact' && hasId(metadata?.assessment_id)) {
    return (
      <VStack gap={2} align="start">
        <Text color="secondary">Original assessment ID: {metadata.assessment_id}. No subsequent assessment is linked as a retest.</Text>
        {canPrepare && <Button label="Prepare an environmental assessment" variant="secondary" href={`/environment?${new URLSearchParams({ system: systemId, action: 'assess', finding: risk.id })}${review}`} />}
      </VStack>
    )
  }
  return (
    <Text color="secondary">
      {risk.source?.startsWith('fairmind.bias_analysis:') && hasId(metadata?.analysis_id)
        ? `Original bias analysis ID: ${metadata.analysis_id}. No retest is linked to this analysis.`
        : 'No originating check is recorded for a retest.'}
    </Text>
  )
}

function FindingsView() {
  const params = useSearchParams()
  const router = useRouter()
  const systemParam = recordParam(params, 'system')
  const openId = recordParam(params, 'finding')
  const proposal = recordParam(params, 'proposal')
  const version = recordParam(params, 'version')
  const org = recordParam(params, 'org')
  const { selectedOrg, isLoading: orgLoading } = useOrg()
  const orgId = selectedOrg?.id
  const canDecide = useCanDecide()
  const [notice, setNotice] = useState<{ id: string; orgId: string; message: string } | null>(null)
  const invalid = [org, systemParam, openId, proposal, version].includes(null)
    || (proposal !== undefined && (!openId || !systemParam || !org || !version))
    || (version !== undefined && !proposal)
  const wrongOrg = !!org && org !== orgId
  const focus = invalid || wrongOrg ? null : systemParam ?? undefined
  const { systems, error: systemError, loading: systemLoading } = useSystemContext()
  const { data: risks, loading, error, reload, treatRisk, settleAcceptance } = useRisks(focus)
  function selectFinding(risk: Risk | null) {
    const next = new URLSearchParams(params.toString())
    setNotice(null)
    for (const key of ['retests', 'org', 'proposal', 'version', 'from', 'type']) next.delete(key)
    if (risk) {
      if (orgId) next.set('org', orgId)
      const review = proposalOf(risk)
      if (review && orgId && risk.updatedAt) {
        next.set('proposal', review)
        next.set('version', risk.updatedAt)
      }
      const system = risk.systemId
      if (system) next.set('system', system)
      next.set('finding', risk.id)
    } else next.delete('finding')
    router.push(next.size ? `/findings?${next}` : '/findings', { scroll: false })
  }
  const nameOf = (id: string | undefined) => systems.find((s) => s.id === id)?.name ?? (id ? 'Unknown system' : 'No system')

  const open = risks.find((r) => r.id === openId && r.systemId === focus) ?? null
  const counts = (key: Severity) => risks.filter((r) => r.severity === key).length

  const system = systems.find(s => s.id === open?.systemId && s.metadata?.source !== 'fallback')
  const writable = !!(hasId(open?.updatedAt) && canDecide && !systemLoading && !systemError && system?.stage && system.stage !== 'retired')
  const current = open && proposalOf(open)
  const stale = Boolean(proposal && (proposal !== current || (version && version !== open?.updatedAt)))
  const queue = recordParam(params, 'from') === 'queue'
  const back = queue && <Link className="underline" href={recordParam(params, 'type') === 'risk' ? '/needs-you?type=risk' : '/needs-you'}>Back to review queue</Link>

  // Pin a generic link once it displays a proposal. Reloading it must not
  // substitute a different review on the same finding.
  useEffect(() => {
    if (!proposal && current && orgId && open?.systemId && open.updatedAt) {
      replaceReviewParams({ org: orgId, proposal: current, version: open.updatedAt })
    }
  }, [current, open, orgId, proposal])

  function refreshTasks() {
    if (open?.systemId) announceReviewChange(orgId, open.systemId, true)
    setNotice(null)
    // Task edits can change the version under review. Keep the original
    // request pinned until the reviewer chooses to examine the new version.
    reload()
  }

  function refresh(message?: string, submitted?: SubmittedReview) {
    if (!orgId || !open?.systemId) return
    announceReviewChange(orgId, open.systemId, true)
    // An old write can finish after navigation. Only update its own review.
    const query = new URLSearchParams(window.location.search)
    if (window.location.pathname !== '/findings' || recordParam(query, 'finding') !== open.id
      || recordParam(query, 'system') !== open.systemId || recordParam(query, 'proposal') !== proposal
      || recordParam(query, 'org') !== org || recordParam(query, 'version') !== version) return
    setNotice(message ? { id: open.id, orgId, message } : null)
    // Pin our receipt before the reload. A concurrent withdrawal and replacement
    // must not make the success notice or copy button point to someone else's request.
    if (submitted) replaceReviewParams({ org: orgId, ...submitted })
    else if (proposal) replaceReviewParams({ proposal: undefined, version: undefined })
    reload()
  }

  if (invalid) return (
    <div className="fm-page fm-fnd"><Banner status="warning" title="Finding unavailable" description="The link has an empty, missing or repeated identifier." endContent={<Link href="/findings">Show every finding</Link>} /></div>
  )

  if (wrongOrg) return orgLoading ? <Skeleton height={64} /> : (
    <div className="fm-page fm-fnd"><Banner status="warning" title="Different organisation"
      description="Switch to the organisation that issued this link to review the finding." /></div>
  )

  return (
    <div className="fm-page fm-fnd">
      <VStack gap={5}>
        <VStack gap={1}>
          <Heading level={1}>Findings</Heading>
          <Text color="secondary">
            {focus ? `Findings on ${nameOf(focus)}. ` : 'Showing up to 50 findings across systems, most serious first. '}
            {focus && <Link href="/findings">Show every system</Link>}
          </Text>
        </VStack>

        {!open && back}
        {openId && !loading && !error && !open && <Banner status="warning" title="Finding unavailable" description="This finding could not be located in the requested system scope." />}
        {error ? (
          <Banner status="error" title="Findings could not load" description={error.message} endContent={<Button label="Retry findings" onClick={reload} />} />
        ) : loading ? (
          <VStack gap={2}>
            {[0, 1, 2, 3].map((i) => (
              <Skeleton key={i} height={40} />
            ))}
          </VStack>
        ) : risks.length === 0 ? (
          <EmptyState title={focus ? 'No findings on this system' : 'No findings'} description="Findings appear when a check fails, the monitoring watch sees a system keep drifting, or someone records one on a system." actions={<Button label="Open AI systems" href="/systems" />} />
        ) : (
          <>
            <ul className="fm-fnd-counts" aria-label="Findings shown by severity">
              <li>
                <b>{risks.length}</b>
                <span>Findings shown</span>
              </li>
              <li>
                <b>{risks.filter(isOpenRisk).length}</b>
                <span>Open</span>
              </li>
              {SEVERITIES.map((s) => (
                <li key={s.key}>
                  <b>{counts(s.key)}</b>
                  <span>{s.title}</span>
                </li>
              ))}
            </ul>
            <section className="fm-card fm-fnd-scroll" aria-label="Findings grouped by severity">
              <table>
                <thead>
                  <tr>
                    <th scope="col">Finding</th>
                    <th scope="col">System</th>
                    <th scope="col">Source</th>
                    <th scope="col">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {SEVERITIES.map((sev) => {
                    const mine = risks.filter((r) => r.severity === sev.key)
                    if (!mine.length) return null
                    return (
                      <Fragment key={sev.key}>
                        <tr className="sec">
                          <th colSpan={4} scope="rowgroup">
                            {sev.title} <span>{mine.length}</span>
                          </th>
                        </tr>
                        {mine.map((r) => (
                          <tr className="item" key={r.id}>
                            <td>
                              <button type="button" className="title" onClick={() => selectFinding(r)}>
                                {r.title}
                              </button>
                            </td>
                            <td>{nameOf(r.systemId)}</td>
                            <td>{sourceName(r.source)}</td>
                            <td>
                              <Token size="sm" color={isOpenRisk(r) ? sev.color : 'default'} label={words(r.status)} />
                            </td>
                          </tr>
                        ))}
                      </Fragment>
                    )
                  })}
                </tbody>
              </table>
            </section>
          </>
        )}
      </VStack>

      <Drawer isOpen={open !== null} onOpenChange={(o) => !o && selectFinding(null)} label={open ? `Finding: ${open.title}` : 'Finding'} width={480} padding={5}>
        {open && orgId && (stale ? (
          <VStack gap={3}>
            {back}
            <Banner status="warning" title="This risk review has changed"
              description="This request was withdrawn, decided or replaced, or the finding changed. Open the current finding to review it separately." />
            <Button label="Open current finding" onClick={() => refresh()} />
          </VStack>
        ) : (
          <VStack gap={5}>
            {back}
            {notice?.id === open.id && notice.orgId === orgId && <Banner status="success" title={notice.message} />}
            <VStack gap={2} align="start">
              <Token size="sm" color={SEVERITIES.find((s) => s.key === open.severity)?.color ?? 'default'} label={`${words(open.severity)} severity`} />
              <Heading level={2}>{open.title}</Heading>
            </VStack>
            <MetadataList label={{ width: 110 }}>
              <MetadataListItem label="Organisation">{selectedOrg?.name}</MetadataListItem>
              <MetadataListItem label="System">{open.systemId ? <Link href={`/systems/${encodeURIComponent(open.systemId)}?stage=remediate`}>{nameOf(open.systemId)}</Link> : 'Not tied to a system'}</MetadataListItem>
              <MetadataListItem label="Finding ID"><code className="break-all">{open.id}</code></MetadataListItem>
              <MetadataListItem label="Status">{words(open.status)}</MetadataListItem>
              <MetadataListItem label="Source">{sourceName(open.source)}</MetadataListItem>
              <MetadataListItem label="Categories">{open.categories?.map(words).join(', ') || 'None recorded'}</MetadataListItem>
            </MetadataList>
            <VStack gap={2}>
              <Heading level={3}>What was found</Heading>
              <p className="fm-fnd-prose">{open.description || 'No description recorded.'}</p>
            </VStack>
            {isOpenRisk(open) && open.mitigation && <VStack gap={2}>
              <Heading level={3}>Suggested fix</Heading>
              <p className="fm-fnd-prose">{open.mitigation}</p>
            </VStack>}
            {!hasId(open.updatedAt) && isOpenRisk(open) && <Banner status="warning" title="Finding version unavailable"
              description="Reload the finding to check its current version before making changes." endContent={<Button label="Reload finding" onClick={reload} />} />}
            <RiskDecision key={JSON.stringify([orgId, open.id, open.status, current, open.updatedAt])}
              orgId={orgId} risk={open} writable={writable} retired={system?.stage === 'retired'} treat={treatRisk} settle={settleAcceptance}
              onChanged={refresh} onRefresh={() => refresh()} />
            <Tasks key={orgId + open.id} orgId={orgId} writable={writable} risk={open} onStatusChange={refreshTasks} />
            <VStack gap={2}>
              <Heading level={3}>Retest</Heading>
              {system?.stage === 'retired' && <Text color="secondary">This system is retired. Only recorded results are available.</Text>}
              <Retest risk={open} writable={writable} />
            </VStack>
          </VStack>
        ))}
      </Drawer>
    </div>
  )
}

export default function FindingsPage() {
  return (
    <Suspense fallback={<div className="fm-page"><Skeleton height={40} /></div>}>
      <FindingsView />
    </Suspense>
  )
}
