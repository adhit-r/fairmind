'use client'

import '@/astryx/pages/system-file.css'
import NextLink from 'next/link'
import { useParams, useRouter, useSearchParams } from 'next/navigation'
import { Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { ArrowDown, ArrowLeft, ChevronDown } from 'lucide-react'
import { Divider } from '@astryxdesign/core/Divider'
import { useMediaQuery } from '@astryxdesign/core/hooks'
import { Avatar } from '@astryxdesign/core/Avatar'
import { Badge } from '@astryxdesign/core/Badge'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { Card } from '@astryxdesign/core/Card'
import { Dialog, DialogHeader } from '@astryxdesign/core/Dialog'
import { Drawer } from '@astryxdesign/core/Drawer'
import { EmptyState } from '@astryxdesign/core/EmptyState'
import { HStack, StackItem, VStack } from '@astryxdesign/core/Layout'
import { Layout, LayoutContent } from '@astryxdesign/core/Layout'
import { Link } from '@astryxdesign/core/Link'
import { MetadataList, MetadataListItem } from '@astryxdesign/core/MetadataList'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Tab, TabList } from '@astryxdesign/core/TabList'
import { Heading, Text } from '@astryxdesign/core/Text'
import { TextArea } from '@astryxdesign/core/TextArea'
import { Token } from '@astryxdesign/core/Token'
import { useOrg } from '@/context/OrgContext'
import { toast } from '@/hooks/use-toast'
import { replaceReviewParams, reviewReturn } from '@/lib/assurance/reviewLinks'
import { announceReviewChange, useReviewUpdates } from '@/astryx/data/reviewUpdates'
import { useCanDecide } from '@/astryx/data/approvals'
import { useNeedsYou } from '@/astryx/data/needsYou'
import { useSystemContext } from '@/components/workflow/SystemContext'
import { FindingRetestDraft } from '@/components/workflow/FindingRetestDraft'
import { recordParam } from '@/lib/assurance/evaluationLinks'
import { CheckEvidenceLinks } from '@/components/workflow/CheckEvidenceLinks'
import { HomeFailureEvidence, useHomeFailureRecord } from '@/components/workflow/HomeFailureEvidence'
import { Button as Pill } from '@/components/ui/button'
import { ApplicabilityForm } from '@/components/workflow/ApplicabilityForm'
import { ProhibitedScreenPanel } from './ProhibitedScreenPanel'
import { StoredAnalyses } from '@/components/workflow/StoredAnalyses'
import { gateCheckLabel, gateCheckSummary, releaseSummary } from '@/lib/assurance/releaseReadiness'
import { checkCell, classLabel } from '@/components/ui/matrix'
import { needsSecondReview, shortFrameworkName, tierBasis, useApplicability } from '@/lib/api/hooks/useApplicability'
import { snapshotNextStep, snapshotStatus } from '@/lib/monitoring'
import { useAutopilot } from '@/lib/api/hooks/useAutopilot'
import { isOpenRisk } from '@/lib/api/hooks/useRisks'
import { useEnvironmentalImpact } from '@/lib/api/hooks/useAIGovernance'
import { systemFileScopeKey, useSystemFile, type AttestableCheck, type GateCheck, type GatePathStep, type ReleaseGate } from '@/lib/api/hooks/useSystemFile'
import {
  KIND_LABEL, RISK_TONE, SOURCE_LABEL, STAGE_LABEL, systemSource, VERDICT_META, approvalStatusOf, buildTrace, cap, stepWho, when,
} from '@/astryx/data/system-file'
import { AutopilotCard } from './AutopilotCard'
import { AttestPanel } from './AttestPanel'
import { FairnessRunPanel } from './FairnessRunPanel'
import { AssuredInputsPanel } from '@/components/evaluations/AssuredInputsPanel'
import { MonitoringRunPanel } from './MonitoringRunPanel'
import { WatchPanel } from './WatchPanel'
import { DecisionsCard, ReasonStack } from '@/components/explain/ExplainParts'
import { TargetPanel } from './TargetPanel'
import { OwnerPanel } from './OwnerPanel'
import { RequirementsTab } from './RequirementsTab'
import { RecordTab } from './RecordTab'
import { LeavesOpen } from './LeavesOpen'
import { HASH_PANEL, VerdictExplainer, stepLine, stepTitle, tierOverride } from './VerdictExplainer'
import { RetiredCard, VersionsCard } from './Lifecycle'
import { useRetirement, useSystemChanges } from '@/lib/api/hooks/useLifecycle'
import { SystemReviewHistory, SystemReviewTrail } from './SystemReviewTrail'

// Environmental is left out: an attestation would shadow any later assessment, which the path recommends instead.
const ATTESTABLE = new Set<string>(['data_governance', 'human_oversight', 'monitoring'])
const isAttestable = (key: string): key is AttestableCheck => ATTESTABLE.has(key)

const CHECK_STATE = {
  proven: 'Passes', attested: 'Attested', estimated: 'Estimated', fails: 'Fails',
  stale: 'Out of date', open: 'Nothing on file', partial: 'Partial evidence', excluded: 'Out of scope',
  planned: 'Planned', atorg: 'Covered by the organisation',
} as const
function CheckStatus({ check }: { check: GateCheck }) {
  const cell = checkCell(check)
  const comparison = check.detail?.comparison_status
  const unknownDrift = check.key === 'monitoring' && cell === 'proven' &&
    (check.detail?.drift_status === 'unknown' || (comparison && comparison !== 'current'))
  return (
    <span className="fm-sf-check-state" data-state={unknownDrift ? 'recorded' : cell}>
      {unknownDrift ? 'Recorded · Drift unknown' : CHECK_STATE[cell]}
    </span>
  )
}
const READINESS_LABEL: Record<string, string> = {
  empty: 'No evidence yet',
  needs_evidence: 'Needs evidence',
  collected: 'Evidence collected, not yet linked',
  linked: 'Evidence linked to controls',
  review_ready: 'Review-ready',
}
const REQUEST_TONE = { unavailable: 'neutral', not_requested: 'neutral', pending: 'orange', approved: 'green', rejected: 'red' } as const

type Panel =
  | { kind: 'monitoring'; findingId?: string | null }
  | { kind: 'fairness' | 'watch' | 'target' | 'analyses' | 'explain' | 'tier' | 'owner' | 'art5' }
  | { kind: 'decide'; requestId: string }
  | { kind: 'attest'; check: AttestableCheck }

const PANEL_TITLE: Record<Panel['kind'], string> = {
  fairness: 'Run a fairness test',
  monitoring: 'Record a monitoring snapshot',
  watch: 'Monitoring and live runs',
  target: 'Model connection',
  analyses: 'Stored analyses',
  explain: 'How the verdict was reached',
  tier: 'Tier and rules',
  decide: 'Release decision',
  owner: 'Change owner',
  art5: 'EU AI Act Art 5 screen',
  attest: 'Attest a check',
}

// The page's own menu: the lifecycle stages already on record, with Govern shown as Decide.
const STAGE_RAIL = [['onboard', 'Onboard'], ['assess', 'Assess'], ['decide', 'Decide'], ['remediate', 'Remediate'], ['operate', 'Operate']] as const
type Stage = typeof STAGE_RAIL[number][0]
const isStage = (v: string | null | undefined): v is Stage => STAGE_RAIL.some(([key]) => key === v)
const DECIDE_LINE = {
  unavailable: 'Approval status unavailable. Refresh the file to check the current request.',
  not_requested: 'No release decision has been requested.', pending: 'A release decision is requested and waits for a person.',
  approved: 'Approval recorded. Check the current gate before release.', rejected: 'Release rejected.',
} as const

/** Remounts per organisation and system, so open forms, errors and busy flags never carry over to another system. */
export default function SystemFilePage() {
  const { id } = useParams<{ id: string }>()
  const { selectedOrg, isLoading } = useOrg()
  const pending = <div className="fm-system-file"><Skeleton width="100%" height={280} /></div>
  // Wait for the scope before mounting the lifecycle and monitoring readers.
  if (isLoading && !selectedOrg) return pending
  return (
    <Suspense fallback={pending}>
      <SystemFileBody key={systemFileScopeKey(selectedOrg?.id, id)} id={id} />
    </Suspense>
  )
}

function SystemFileBody({ id }: { id: string }) {
  const router = useRouter()
  const search = useSearchParams()
  const { selectedOrg } = useOrg()
  const { setSelectedSystemId, systems, refreshSystems } = useSystemContext()
  const { approvals: { reload: refreshApprovals }, refreshRegister } = useNeedsYou()
  const canDecide = useCanDecide()
  const file = useSystemFile(id)
  useReviewUpdates(file.refresh, id)
  // The latest Explanation quality run on live runs: whether the reasons this system states for its decisions hold.
  const reasons = file.liveRuns?.evaluations.find((e) => e.evaluationId === 'EV-OVS-04')?.metrics ?? null
  const { system, evidence, remediation, risks, reports, policyGate, fairnessRuns, evaluationRuns, monitoringRuns, monitoringPolicy, seals, clauseMap, loading, error, refresh } = file
  const approval = file.approval?.systemId === id && Array.isArray(file.approval.decisions) ? file.approval : null
  const rawGate = file.gate?.systemId && file.gate.systemId !== id ? null : file.gate
  const status = approvalStatusOf(rawGate, approval) as keyof typeof REQUEST_TONE
  const gate = rawGate && { ...rawGate, approvalStatus: status }
  const hasBaseline = gate?.monitoringBaselineId === undefined ? fairnessRuns.length > 0 : Boolean(gate.monitoringBaselineId)
  const latestSnapshot = gate?.monitoringSnapshot ?? monitoringRuns[0]
  const drift = latestSnapshot && snapshotStatus(latestSnapshot.driftStatus, latestSnapshot.allChecksPass, latestSnapshot.comparisonStatus)
  const monitoringStep = snapshotNextStep(latestSnapshot?.comparisonStatus)
  // Only start the auxiliary readers once the selected system has been confirmed.
  const changes = useSystemChanges(system?.id)
  const retirement = useRetirement(system?.id)
  const ap = useAutopilot(system?.id, `${gate?.confidence ?? ''}-${evidence?.totalEvidence ?? 0}-${approval?.decisions.length ?? 0}`)
  const { confirm: confirmApplicability, acceptOverride } = useApplicability()
  const env = useEnvironmentalImpact(selectedOrg?.id, id)
  const failures = (gate?.checks ?? []).filter((check) => checkCell(check) === 'fails')
  const lead = failures[0]
  const gateSystemId = system?.id === id && gate?.systemId === id ? id : undefined
  const proof = useHomeFailureRecord(gateSystemId, lead)

  const [localPanel, setPanel] = useState<Exclude<Panel, { kind: 'decide' }> | null>(null)
  // The stage a person picked, or the one a link names with ?stage=; with neither, the system's own stage opens.
  const urlStage = search.get('stage')
  const fromCsv = recordParam(search, 'from') === 'csv-import'
  const origin = reviewReturn(search)
  const backHref = origin?.href ?? (fromCsv ? '/onboard#import' : '/systems')
  const backLabel = origin?.label ?? (fromCsv ? 'Back to CSV import' : 'AI systems')
  const [picked, setPicked] = useState<Stage | null>(isStage(urlStage) ? urlStage : null)
  const selectedTab = search.get('tab')
  const tab = selectedTab === 'requirements' || selectedTab === 'record' ? selectedTab : 'file'
  const setTab = (value: string) => {
    const next = new URLSearchParams(search)
    if (value === 'file') next.delete('tab')
    else next.set('tab', value)
    router.push(`/systems/${encodeURIComponent(id)}${next.size ? `?${next}` : ''}`, { scroll: false })
  }
  const [busy, setBusy] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [railOpen, setRailOpen] = useState(false)
  const isNarrow = useMediaQuery('(max-width: 1024px)')

  useEffect(() => {
    if (!gateSystemId || urlStage !== 'assess' || tab !== 'file') return
    const anchor = window.location.hash.slice(1)
    if (anchor.startsWith('check-')) document.getElementById(anchor)?.focus()
  }, [gateSystemId, tab, urlStage])

  // Switching between Watch and upload changes only the fragment, so the page stays mounted.
  useEffect(() => {
    function openLinkedPanel() {
      if (window.location.hash === '#target') { setPanel({ kind: 'target' }); setPicked('onboard') }
      if (window.location.hash === '#watch') { setPanel({ kind: 'watch' }); setPicked('operate') }
      if (window.location.hash === '#operate') {
        setPicked('operate')
        const findingId = recordParam(new URLSearchParams(window.location.search), 'finding')
        setPanel({ kind: 'monitoring', findingId })
      }
    }
    openLinkedPanel()
    window.addEventListener('hashchange', openLinkedPanel)
    return () => window.removeEventListener('hashchange', openLinkedPanel)
  }, [])

  // The Autopilot section is mounted only after the system file has loaded.
  useEffect(() => {
    if (!loading && window.location.hash === '#autopilot') document.getElementById('autopilot')?.focus()
  }, [loading])

  // The legacy pages read the system from the URL or the context.
  useEffect(() => {
    if (id) setSelectedSystemId(id)
  }, [id, setSelectedSystemId])

  const open = (href: string) => {
    const [path, hash] = href.split('#')
    router.push(`${path}${path.includes('?') ? '&' : '?'}system=${encodeURIComponent(id)}${hash ? `#${hash}` : ''}`)
  }

  const act = async (key: string, fn: () => Promise<void>) => {
    setBusy(key)
    setActionError(null)
    try {
      await fn()
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'Action failed')
    } finally {
      setBusy(null)
    }
  }

  const trace = useMemo(() => buildTrace(ap.data?.events, approval), [ap.data?.events, approval])

  // A decision is always tied to a single request, even when opened from this file.
  const linkedId = recordParam(search, 'decide')
  const inspecting = recordParam(search, 'view') === 'file'
  // Returning to the same request, including via Back, starts a separate review visit.
  const reviewVisit = useRef(0)
  useLayoutEffect(() => () => { reviewVisit.current += 1 }, [linkedId, inspecting, origin?.href, id, selectedOrg?.id])
  const retirementRecord = retirement.data?.retired
  const retired = Boolean(retirementRecord || gate?.retired || system?.lifecycleStage === 'retired')
  const req = approval?.request
  const pendingId = req?.status === 'pending' ? req.id : null
  const staleLink = Boolean(linkedId && req !== undefined && linkedId !== pendingId)
  const verified = req !== undefined && !!gateSystemId && status === (req?.status ?? 'not_requested')
  const writable = verified && canDecide && !retired && linkedId !== null && !staleLink
  const reviewId = writable ? pendingId : null
  const panel: Panel | null = reviewId && linkedId === reviewId && !inspecting ? { kind: 'decide', requestId: reviewId } : localPanel
  const openDecision = () => {
    if (!reviewId) return
    replaceReviewParams({ decide: reviewId, view: undefined })
    setPanel(null)
  }
  const closePanel = () => {
    if (panel?.kind === 'decide') replaceReviewParams({ view: 'file' })
    setPanel(null)
  }

  // A reviewer may follow a link after someone else has settled its request.
  useEffect(() => {
    if (staleLink) refreshApprovals()
  }, [staleLink, refreshApprovals])

  if (loading && !system) {
    return (
      <div className="fm-system-file">
        <VStack gap={4}>
          <Skeleton width={220} height={14} />
          <Skeleton width="min(100%, 420px)" height={34} />
          <Skeleton width="100%" height={220} />
        </VStack>
      </div>
    )
  }
  if (error || !system) {
    return (
      <div className="fm-system-file">
        <EmptyState
          title="System file unavailable"
          description={error || 'This record could not be loaded for the selected organisation.'}
          actions={<><Button label="Try again" variant="secondary" onClick={() => void refresh()} /><Button label={origin || fromCsv ? backLabel : 'Back to AI systems'} variant="primary" href={backHref} /></>}
        />
      </div>
    )
  }

  const s = system
  const meta = s.metadata ?? {}
  const kind = KIND_LABEL[meta.asset_kind as string] ?? (meta.asset_kind ? cap(String(meta.asset_kind)) : '')
  const sourceKey = systemSource(meta)
  const description = typeof meta.description === 'string' ? meta.description.trim() : ''
  const applicability = s.applicability ?? null
  const awaitingSecond = needsSecondReview(applicability)
  const frameworks = (applicability?.frameworks ?? clauseMap?.confirmed ?? []).map((f) => shortFrameworkName(f.name))
  const verdict = gate ? VERDICT_META[gate.verdict] : null
  const option = gate?.path?.toGo ?? gate?.path?.options?.[0] ?? null
  const override = tierOverride(gate?.explain)
  const seal = seals[0]
  const recordedOpen = (risks?.risks ?? []).filter(isOpenRisk)
  const envRec = env.data?.recommendation
  const envStatus = typeof envRec === 'string' ? envRec : envRec?.status
  const envFigures = [
    env.data?.totals?.energyKwh != null ? `${env.data.totals.energyKwh.toLocaleString('en-GB', { maximumFractionDigits: 2 })} kWh` : null,
    env.data?.totals?.carbonKgCo2e != null ? `${env.data.totals.carbonKgCo2e.toLocaleString('en-GB', { maximumFractionDigits: 2 })} kg CO2e` : null,
  ].filter(Boolean).join(', ')
  const canRequest = writable && (status === 'not_requested' || status === 'rejected')
  const requestRelease = () => {
    if (!canRequest || busy) return
    void act('request', async () => {
      const visit = reviewVisit.current
      await file.requestDecision()
      if (visit === reviewVisit.current) refreshRegister()
      announceReviewChange(selectedOrg?.id, id, visit !== reviewVisit.current)
    })
  }

  const stepButton = (step: GatePathStep): ReactNode => {
    switch (step.action) {
      case 'fairness_run': return <Button label="Run the test" variant="secondary" onClick={() => setPanel({ kind: 'fairness' })} />
      case 'monitoring_snapshot': return <Button label="Record a snapshot" variant="secondary" onClick={() => setPanel({ kind: 'monitoring' })} />
      case 'evaluation_run': return step.evaluationId && step.source === 'traces'
        ? <Button label="Run on live runs" variant="secondary" onClick={() => open(`/compliance/evaluations/${encodeURIComponent(step.evaluationId as string)}?source=traces`)} />
        : <Button label="Run an evaluation" variant="secondary" onClick={() => open('/evaluations')} />
      case 'attest': return isAttestable(step.check) ? <Button label="Attest" variant="secondary" onClick={() => setPanel({ kind: 'attest', check: step.check as AttestableCheck })} /> : null
      case 'environmental_assessment': return <Button label="Open assessment" variant="secondary" href={`/evaluations?category=environment&system=${encodeURIComponent(id)}`} />
      case 'evidence_upload': return <Button label="Record evidence" variant="secondary" href={`/evidence?system=${encodeURIComponent(id)}&check=${step.check}`} />
    }
  }

  // The explainer's in-page links open the matching panel; a decision opens only while a request waits for one,
  // and with none yet the link requests it.
  const openFromExplainer = (href: string) => {
    const kind = HASH_PANEL[href]
    if (kind && kind !== 'decide') return setPanel({ kind })
    if (kind === 'decide' && reviewId) return openDecision()
    setPanel(null)
    if (kind === 'decide') return requestRelease()
    if (!href.startsWith('#')) open(href)
  }

  const lifecycleActions = retired ? null : (
    <>
      <Button label="Record a change" variant="secondary" href={`/systems/${encodeURIComponent(id)}/change`} />
      <Button label="Retire" variant="ghost" href={`/systems/${encodeURIComponent(id)}/retire`} />
    </>
  )
  const versions = gate ? <VersionsCard changes={changes.data?.changes ?? []} checks={gate.checks} approved={status === 'approved'} createdAt={s.createdAt} /> : null
  const primary = retired ? null : canRequest
    ? <Button label={status === 'rejected' ? 'Request a new decision' : 'Request release decision'} variant="primary" isDisabled={busy !== null} isLoading={busy === 'request'} onClick={requestRelease} />
    : reviewId
      ? <Button label="Decide" variant="primary" onClick={openDecision} />
      : null
  const showRequestInMenu = canRequest && !retired && (Boolean(lead) || gate?.verdict === 'no_go')
  const visibleChecks = (gate?.checks ?? []).slice().sort((a, b) =>
    Number(checkCell(b) === 'fails') - Number(checkCell(a) === 'fails'))

  const ownStage = status === 'pending' ? 'decide' : (s.lifecycleSummary?.stage ?? s.lifecycleStage)
  const currentStage: Stage = ownStage === 'govern' ? 'decide' : isStage(ownStage) ? ownStage : 'assess'
  const stage = picked ?? currentStage

  function jumpToChecks() {
    setPicked('assess')
    // The checks are hidden until the Assess stage has rendered.
    requestAnimationFrame(() => {
      const checks = document.getElementById('sf-checks')
      checks?.focus({ preventScroll: true })
      checks?.scrollIntoView({ block: 'start' })
    })
  }

  const releaseOverview = (
    <section className="fm-sf-overview" aria-label="Release overview">
      <div className="fm-sf-focus">
        <div className="fm-sf-verdict" data-verdict={gate?.verdict ?? 'unavailable'}>
          <i aria-hidden />{verdict?.label ?? 'Release status unavailable'}
        </div>
        {gate && (
          <p className="fm-sf-context">
            <strong>{retired ? 'Retired · Historical checks' : releaseSummary(gate)}</strong>
            <br />{gateCheckSummary(gate.checks)}
          </p>
        )}
        <h2>{lead ? (lead.key === 'fairness' ? 'Fairness check failed' : lead.label) : gate ? 'Release readiness' : 'Release gate unavailable'}</h2>
        {lead ? (
          <>
            <p className="fm-sf-context">{failures.length === 1 ? '1 failing release check' : `${failures.length} failing release checks`}</p>
            {gateSystemId ? <HomeFailureEvidence systemId={gateSystemId} check={lead} {...proof} showGroupComparison={false} />
              : <p className="fm-sf-context">Source record unavailable.</p>}
            {reviewId && <div className="fm-sf-release-action">{primary}</div>}
          </>
        ) : gate ? (
          <>
            <p className="fm-sf-context">{gate.reasons[0] ?? 'Review the checks that support this verdict.'}</p>
            <div className="fm-sf-release-action">
              {(!showRequestInMenu && primary) ||
                <Pill type="button" size="lg" onClick={jumpToChecks}>View release checks <ArrowDown size={15} aria-hidden /></Pill>}
            </div>
          </>
        ) : (
          <div className="fm-sf-release-action">
            <Pill type="button" variant="outline" size="lg" onClick={() => void refresh()}>Retry release checks</Pill>
          </div>
        )}
      </div>
      {lead && gateSystemId ? <SystemReviewTrail systemId={gateSystemId} check={lead} risks={risks} /> : (
        <div className="fm-sf-readiness">
          <h2>Check status</h2>
          {gate && visibleChecks.length > 0 ? (
            <ul>
              {visibleChecks.map((check) => <li key={check.key}><span>{check.label}</span>
                <CheckStatus check={check} /></li>)}
            </ul>
          ) : <p className="fm-sf-context">Check results are unavailable for this system.</p>}
        </div>
      )}
    </section>
  )

  const rail = (
    <VStack gap={8}>
      <VStack gap={3}>
        <Heading level={3}>Details</Heading>
        <MetadataList label={{ width: 110 }}>
          <MetadataListItem label="Stage"><Text type="body">{STAGE_LABEL[status === 'pending' ? 'decision' : (s.lifecycleSummary?.stage ?? s.lifecycleStage)] ?? cap(s.lifecycleStage)}</Text></MetadataListItem>
          <MetadataListItem label="Risk tier"><Badge variant={RISK_TONE[s.riskTier]} label={cap(s.riskTier)} /></MetadataListItem>
          <MetadataListItem label="Owner">
            <HStack gap={2} vAlign="center" wrap="wrap">
              <Text type="body">{s.owner || 'No owner'}</Text>
              {!retired && <Button label="Change" variant="secondary" size="sm" onClick={() => { setPanel({ kind: 'owner' }); setRailOpen(false) }} />}
            </HStack>
          </MetadataListItem>
          {kind && <MetadataListItem label="Kind"><Text type="body">{kind}</Text></MetadataListItem>}
          <MetadataListItem label="Source"><Text type="body">{SOURCE_LABEL[sourceKey] ?? cap(sourceKey)}</Text></MetadataListItem>
          <MetadataListItem label="Created"><Text type="body">{when(s.createdAt)}</Text></MetadataListItem>
          {ap.data && <MetadataListItem label="Autopilot"><Text type="body">{ap.data.mode === 'ask' ? 'Ask first' : cap(ap.data.mode)}</Text></MetadataListItem>}
          <MetadataListItem label="Frameworks">
            {frameworks.length ? <HStack gap={1} wrap="wrap">{frameworks.map((f) => <Token key={f} label={f} color="blue" size="sm" />)}</HStack> : <Text type="body" color="secondary">Not chosen</Text>}
          </MetadataListItem>
        </MetadataList>
      </VStack>

      <VStack gap={3}>
        <Heading level={3}>Decisions and seals</Heading>
        <HStack gap={2} vAlign="center" wrap="wrap">
          <Badge variant={REQUEST_TONE[status] ?? 'neutral'} label={cap(status)} />
          {req?.createdAt && <Text type="supporting" color="secondary">since {when(req.createdAt)}</Text>}
        </HStack>
        {(approval?.decisions ?? []).map((d) => (
          <VStack key={d.id} gap={0}>
            <Text type="body" weight="semibold">{cap(d.decision)} by {d.decided_by || 'a reviewer'}</Text>
            <Text type="supporting" color="secondary">{when(d.createdAt)}{d.notes ? `. ${d.notes}` : ''}</Text>
          </VStack>
        ))}
        {seals.length === 0 ? (
          <Text type="supporting" color="secondary">A seal is taken when a decision is recorded.</Text>
        ) : (
          seals.map((sl) => (
            <Card key={sl.id} variant="muted" padding={3}>
              <HStack gap={2} vAlign="center" wrap="wrap">
                <Badge variant={sl.verification.status === 'intact' ? 'green' : 'red'} label={sl.verification.status === 'intact' ? 'Intact' : 'Broken'} />
                <Text type="supporting" color="secondary">{cap(sl.decision)}, {sl.evidenceCount} record{sl.evidenceCount === 1 ? '' : 's'}, {when(sl.createdAt)}</Text>
                <span className="fm-sf-hash">{sl.chainHead.slice(0, 12)}</span>
              </HStack>
              {sl.verification.status === 'broken' && (
                <Text type="supporting" color="secondary">
                  {[sl.verification.changed.length && `${sl.verification.changed.length} changed`, sl.verification.missing.length && `${sl.verification.missing.length} missing`].filter(Boolean).join(', ')} since the seal.
                </Text>
              )}
            </Card>
          ))
        )}
        <Button label="Open the full record" variant="secondary" onClick={() => { setTab('record'); setRailOpen(false) }} />
      </VStack>

      <VStack gap={3}>
        <Heading level={3}>Findings</Heading>
        {risks ? (
          <Text type="body">{recordedOpen.length} open of {risks.summary.total} recorded{risks.suggested.length ? `, ${risks.suggested.length} suggested` : ''}</Text>
        ) : (
          <Text type="supporting" color="secondary">Not available yet</Text>
        )}
        <HStack gap={2} wrap="wrap">
          <Button label="Open findings" variant="secondary" href={`/findings?system=${encodeURIComponent(id)}`} />
          <Button label={`Remediation${remediation ? ` (${remediation.summary.activeTasks})` : ''}`} variant="secondary" onClick={() => open('/remediation')} />
        </HStack>
      </VStack>

      <VStack gap={3}>
        <Heading level={3}>Evidence</Heading>
        <MetadataList label={{ width: 110 }}>
          {evidence && <MetadataListItem label="Linked"><Text type="body">{evidence.linkedEvidence} of {evidence.totalEvidence} to controls</Text></MetadataListItem>}
          {evidence && <MetadataListItem label="Review state"><Text type="body">{READINESS_LABEL[evidence.decisionReadiness] ?? evidence.decisionReadiness}</Text></MetadataListItem>}
          {evidence && evidence.missingSignals.length > 0 && <MetadataListItem label="Missing"><Text type="body">{evidence.missingSignals.join(', ')}</Text></MetadataListItem>}
          <MetadataListItem label="Fairness"><Text type="body">{fairnessRuns.length ? `${fairnessRuns.length} run${fairnessRuns.length === 1 ? '' : 's'}, latest ${when(fairnessRuns[0].createdAt)}` : evaluationRuns.length ? 'No fairness test; see evaluations' : 'Not measured yet'}</Text></MetadataListItem>
          <MetadataListItem label="Evaluations">
            {evaluationRuns.length ? (
              <Text type="body">
                {/* the endpoint returns the newest 20 runs */}
                {evaluationRuns.length >= 20 ? '20+' : evaluationRuns.length} run{evaluationRuns.length === 1 ? '' : 's'}, latest{' '}
                <Link href={`/compliance/evaluations/${encodeURIComponent(evaluationRuns[0].evaluationId)}?system=${encodeURIComponent(id)}`}>{evaluationRuns[0].evaluationId}</Link>{' '}
                {evaluationRuns[0].status} on {when(evaluationRuns[0].createdAt)}
              </Text>
            ) : <Text type="body">None run</Text>}
          </MetadataListItem>
          <MetadataListItem label="Monitoring"><Text type="body">{latestSnapshot ? `${drift} · Snapshot received ${when(latestSnapshot.createdAt)}` : 'None recorded'}</Text></MetadataListItem>
          <MetadataListItem label="Live runs">
            {file.liveRuns?.lastRunAt
              ? <Link onClick={() => setPanel({ kind: 'watch' })}>{`${file.liveRuns.week.runs.toLocaleString()} this week, last run ${when(file.liveRuns.lastRunAt)}`}</Link>
              : <Text type="body">None sent</Text>}
          </MetadataListItem>
          {file.liveRuns?.decisions && (
            <MetadataListItem label="Decisions">
              <Text type="body">{(() => {
                const x = file.liveRuns.decisions.explained
                const tested = x.held + x.notHeld
                return tested ? `${x.held} of ${tested} reasons held` : `${file.liveRuns.decisions.total.toLocaleString()} sent, reasons not checked yet`
              })()}</Text>
            </MetadataListItem>
          )}
          <MetadataListItem label="Environmental">
            <Text type="body">
              {env.loading ? 'Checking' : env.data ? `Assessed${envStatus ? `, ${String(envStatus).replace(/_/g, ' ')}` : ''}${envFigures ? ` · ${envFigures}` : ''}` : 'No assessment yet'}
              {env.data && <> · <NextLink href={`/evaluations?category=environment&system=${encodeURIComponent(id)}`}>See the assessment</NextLink></>}
            </Text>
          </MetadataListItem>
          <MetadataListItem label="Audit reports"><Text type="body">{reports.length ? `${reports.length}, latest ${when(reports[0].createdAt)}` : 'None generated'}</Text></MetadataListItem>
        </MetadataList>
        {evidence?.recommendedNextStep && <Text type="supporting" color="secondary">{evidence.recommendedNextStep}</Text>}
        <HStack gap={2} wrap="wrap">
          <Button label="Evidence" variant="secondary" href={`/evidence?system=${encodeURIComponent(id)}`} />
          <Button label="Audit reports" variant="secondary" onClick={() => open('/reports/system?view=assurance')} />
        </HStack>
      </VStack>
    </VStack>
  )

  const drawerBody = (() => {
    if (!panel) return null
    switch (panel.kind) {
      case 'fairness': return <FairnessRunPanel inspect={file.inspectCsv} run={file.runFairness} onDecide={reviewId || canRequest ? () => openFromExplainer('#decision') : undefined} decideLabel={canRequest ? (status === 'rejected' ? 'Request a new decision' : 'Request release decision') : undefined} />
      case 'monitoring': {
        if (retired) return <Text>This system is retired.</Text>
        const form = <MonitoringRunPanel inspect={file.inspectCsv} run={file.runMonitoring} hasBaseline={hasBaseline} />
        return panel.findingId === undefined ? form : (
          <FindingRetestDraft systemId={id} findingId={panel.findingId} source="fairmind.watch">{form}</FindingRetestDraft>
        )
      }
      case 'watch': return <WatchPanel systemId={id} policy={monitoringPolicy} runs={monitoringRuns} live={file.liveRuns} save={file.saveMonitoringPolicy} />
      case 'target': return <TargetPanel systemId={id} />
      case 'art5': return <ProhibitedScreenPanel systemId={id} onChanged={refresh} />
      case 'analyses': return <StoredAnalyses systemId={id} sources={['judge', 'advanced']} />
      case 'explain': return gate ? <VerdictExplainer gate={gate} onAttest={(c) => isAttestable(c) && setPanel({ kind: 'attest', check: c })} onOpen={openFromExplainer} /> : null
      case 'attest': return (
        <AttestPanel
          key={panel.check}
          check={panel.check}
          onCancel={() => setPanel(null)}
          onSubmit={async (statement, reference) => {
            await file.attest(panel.check, statement, reference)
            setPanel(null)
          }}
        />
      )
      case 'tier': return (
        <VStack gap={4}>
          <ApplicabilityForm
            autoFocus
            record={applicability}
            currentTier={s.riskTier}
            submitLabel="Confirm"
            onCancel={() => setPanel(null)}
            onSubmit={async (body) => {
              await confirmApplicability(s.id, body, selectedOrg?.id)
              setPanel(null)
              await Promise.all([refreshSystems(), refresh()])
            }}
          />
        </VStack>
      )
      case 'owner': return (
        <OwnerPanel
          orgId={selectedOrg?.id}
          current={s.owner ?? ''}
          onCancel={() => setPanel(null)}
          onSubmit={async (owner) => {
            await changes.setOwner(owner)
            setPanel(null)
            await refresh()
          }}
        />
      )
      case 'decide': return gate && panel.requestId === reviewId ? (
        <DecidePanel
          key={panel.requestId}
          requestId={panel.requestId}
          gate={gate}
          blocker={gate.reasons[0]}
          note={[
            gate.reviewVerdict && gate.reviewVerdict !== gate.verdict &&
              'The previous rejection keeps the release at no go until a reviewer approves this request.',
            override?.text,
          ].filter(Boolean).join(' ')}
          onDecide={async (decision, notes) => {
            const visit = reviewVisit.current
            let recorded: boolean
            try {
              recorded = await file.recordDecision(panel.requestId, decision, notes)
            } finally {
              if (visit === reviewVisit.current) refreshRegister()
              else announceReviewChange(selectedOrg?.id, id, true)
            }
            if (visit !== reviewVisit.current) return
            // A failed preflight can also reveal that another reviewer settled this request.
            announceReviewChange(selectedOrg?.id, id)
            if (!recorded) return
            if (origin) {
              toast({ title: `Release ${decision} for ${s.name}.` })
              router.replace(origin.href)
            } else replaceReviewParams({ decide: undefined })
          }}
          onCancel={closePanel}
        />
      ) : null
    }
  })()

  const stageNote: Record<Stage, string> = {
    onboard: applicability ? 'Tier and rules confirmed' : 'Tier unconfirmed',
    assess: gate ? `${gate.open} open${gate.failing ? `, ${gate.failing} failing` : ''}` : 'Checks unavailable',
    decide: { unavailable: 'Approval status unavailable', not_requested: 'No decision requested', pending: 'Waiting on a person', approved: 'Approved', rejected: 'Rejected' }[status],
    remediate: risks ? `${recordedOpen.length} open ${recordedOpen.length === 1 ? 'finding' : 'findings'}` : 'Findings unavailable',
    operate: monitoringRuns.length ? `${monitoringRuns.length} ${monitoringRuns.length === 1 ? 'snapshot' : 'snapshots'}` : latestSnapshot ? 'Snapshot received' : 'No snapshots yet',
  }
  const stageRail = (
    <nav className="fm-sf-rail" aria-label="Lifecycle stages">
      {STAGE_RAIL.map(([key, label], i) => (
        <button key={key} type="button" aria-current={stage === key ? 'step' : undefined} data-own={currentStage === key || undefined} onClick={() => setPicked(key)}>
          <i aria-hidden>{i + 1}</i>
          <span><b>{label}</b>{currentStage === key && <em>Current stage</em>}<small>{stageNote[key]}</small></span>
        </button>
      ))}
    </nav>
  )

  const mainFile = (
    <div className="fm-sf-main">
      {releaseOverview}
      <div className="fm-sf-work">
      {stageRail}
      <div className="fm-sf-main">

      {stage === 'decide' && (
        <section className="fm-card" aria-labelledby="sf-decide">
          <VStack gap={3}>
            <Heading level={2} id="sf-decide">Release decision</Heading>
            <Text type="body" color="secondary">{retired ? 'This system is retired. Decisions are historical.' : DECIDE_LINE[status]}</Text>
            <HStack gap={2} wrap="wrap">
              {showRequestInMenu && primary}
              {gate && <Button label="How the verdict was reached" variant="secondary" size="sm" onClick={() => setPanel({ kind: 'explain' })} />}
              <Button label="Open the decision record" variant="secondary" size="sm" onClick={() => setTab('record')} />
            </HStack>
          </VStack>
        </section>
      )}

      {stage === 'remediate' && (
        <section className="fm-card" aria-labelledby="sf-remediate">
          <VStack gap={3}>
            <Heading level={2} id="sf-remediate">Findings</Heading>
            <Text type="body" color="secondary">{risks ? `${recordedOpen.length} open of ${risks.summary.total} recorded.` : 'Findings are not available yet.'}</Text>
            <HStack gap={2} wrap="wrap"><Button label="Open findings" variant="secondary" size="sm" href={`/findings?system=${encodeURIComponent(id)}`} /></HStack>
          </VStack>
        </section>
      )}

      {stage === 'operate' && (
        <section className="fm-card" aria-labelledby="sf-operate">
          <VStack gap={3}>
            <Heading level={2} id="sf-operate">Monitoring</Heading>
            <Text type="body" color="secondary">{latestSnapshot ? `Snapshot received ${when(latestSnapshot.createdAt)}. ${drift}.` : 'No monitoring snapshot is recorded for this system.'}</Text>
            {monitoringStep && <Text type="body">{monitoringStep}</Text>}
            <HStack gap={2} wrap="wrap">
              {!hasBaseline && <Button label="Run a fairness test" variant="secondary" size="sm" onClick={() => setPanel({ kind: 'fairness' })} />}
              <Button label="Record a monitoring snapshot" variant="secondary" size="sm" onClick={() => setPanel({ kind: 'monitoring' })} />
              <Button label="Monitoring and live runs" variant="secondary" size="sm" onClick={() => setPanel({ kind: 'watch' })} />
              <Button label="Monitoring" variant="secondary" size="sm" onClick={() => open('/monitoring')} />
            </HStack>
          </VStack>
        </section>
      )}

      <section className="fm-card fm-sf-checks" aria-labelledby="sf-checks" hidden={stage !== 'assess'}>
        <VStack gap={4}>
          <h2 id="sf-checks" tabIndex={-1}>Release checks</h2>
          {gate && verdict ? (
            <VStack gap={4}>
              <p className="fm-sf-context">Gate confidence <strong>{Math.round(gate.confidence * 100)}%</strong> · {gateCheckSummary(gate.checks)}</p>
              <ul className="fm-sf-check-list">
                {visibleChecks.map((c) => {
                  const cell = checkCell(c)
                  return (
                    <li key={c.key} id={`check-${c.key}`} tabIndex={-1} className="fm-sf-check" data-state={cell}>
                      <div>
                        <h3>{c.label}</h3>
                        {c.evidenceClass && <p>{classLabel(c.evidenceClass)}{c.stale ? ' · Out of date' : ''}</p>}
                        {(c.evidenceId || cell === 'fails') && <CheckEvidenceLinks systemId={gateSystemId} check={c} failed={cell === 'fails'} showRecordId={false} />}
                      </div>
                      <CheckStatus check={c} />
                      {c.key === 'monitoring' && monitoringStep && <p className="fm-sf-check-more">{monitoringStep}</p>}
                      {c.key === 'human_oversight' && reasons && (
                        <div className="fm-sf-check-more">
                          <ReasonStack held={Number(reasons.reasonHeld ?? 0)} notHeld={Number(reasons.reasonTested ?? 0) - Number(reasons.reasonHeld ?? 0)}
                            notReproducible={Number(reasons.notReproducible ?? 0)} floor={typeof reasons.minReasonHeld === 'number' ? reasons.minReasonHeld : null} />
                        </div>
                      )}
                    </li>
                  )
                })}
              </ul>
              {gate.reasons.length > 0 && (
                <VStack gap={1}>
                  <Text type="supporting" weight="semibold">Why this verdict</Text>
                  {gate.reasons.map((r) => <Text key={r} type="supporting" color="secondary">{r}</Text>)}
                </VStack>
              )}
              {/* The policy gate section below lists the same rules; show them here only when it has none. */}
              {gate.policy && gate.policy.blocking.length + gate.policy.warnings.length > 0 && !(policyGate && policyGate.blocking.length + policyGate.warnings.length > 0) && (
                <VStack gap={1}>
                  <Text type="supporting" weight="semibold">Policy rules</Text>
                  {[...gate.policy.blocking.map((r) => ({ ...r, blocks: true })), ...gate.policy.warnings.map((r) => ({ ...r, blocks: false }))].map((r) => (
                    <HStack key={`${r.policyId}:${r.ruleId}`} gap={2} vAlign="center" wrap="wrap">
                      <Badge variant={r.blocks ? 'red' : 'orange'} label={r.blocks ? 'Blocks release' : 'Warning'} />
                      <Text type="supporting">{r.ruleTitle}</Text>
                      <Link href={`/policies/${r.policyId}`} type="supporting">{r.policyName}</Link>
                      {r.detail && <Text type="supporting" color="secondary">{r.detail}</Text>}
                    </HStack>
                  ))}
                </VStack>
              )}
              <div className="fm-sf-embed"><LeavesOpen clauseMap={clauseMap} /></div>
              <HStack><Button label="How the verdict was reached" variant="secondary" size="sm" onClick={() => setPanel({ kind: 'explain' })} /></HStack>
            </VStack>
          ) : (
            <EmptyState isCompact title="Release gate not available yet" description="The gate could not be read for this system." actions={<Button label="Try again" variant="secondary" onClick={() => void refresh()} />} />
          )}
          {policyGate && (
            <VStack gap={3}>
              <Divider />
              <HStack gap={3} vAlign="center" wrap="wrap">
                <Heading level={3}>Policy gate</Heading>
                <Badge variant={policyGate.allowed ? 'green' : 'red'} label={policyGate.allowed ? 'Allowed' : 'Blocked'} />
                <Text type="supporting" color="secondary">
                  {policyGate.blocking.length} blocking, {policyGate.warnings.length} {policyGate.warnings.length === 1 ? 'warning' : 'warnings'}. Evaluated {when(policyGate.evaluatedAt)}.
                </Text>
              </HStack>
              {policyGate.blocking.length > 0 && (
                <VStack gap={1}>
                  <Text type="supporting" weight="semibold">Blocking rules</Text>
                  {policyGate.blocking.map((r) => (
                    <HStack key={`${r.policyId}:${r.ruleId}`} gap={2} vAlign="center" wrap="wrap">
                      <Badge variant="red" label="Blocks release" />
                      <Text type="supporting">{r.ruleTitle}</Text>
                      <Link href={`/policies/${r.policyId}`} type="supporting">{r.policyName}</Link>
                      {r.detail && <Text type="supporting" color="secondary">{r.detail}</Text>}
                    </HStack>
                  ))}
                </VStack>
              )}
              {policyGate.warnings.length > 0 && (
                <VStack gap={1}>
                  <Text type="supporting" weight="semibold">Warnings</Text>
                  {policyGate.warnings.map((r) => (
                    <HStack key={`${r.policyId}:${r.ruleId}`} gap={2} vAlign="center" wrap="wrap">
                      <Badge variant="orange" label="Warning" />
                      <Text type="supporting">{r.ruleTitle}</Text>
                      <Link href={`/policies/${r.policyId}`} type="supporting">{r.policyName}</Link>
                      {r.detail && <Text type="supporting" color="secondary">{r.detail}</Text>}
                    </HStack>
                  ))}
                </VStack>
              )}
              {policyGate.blocking.length === 0 && policyGate.warnings.length === 0 && (
                <Text type="supporting" color="secondary">No policy rule fails for this system.</Text>
              )}
            </VStack>
          )}
        </VStack>
      </section>

      {file.liveRuns?.decisions && (
        <section className="fm-card" aria-labelledby="sf-decisions" hidden={stage !== 'operate'}>
          <VStack gap={4}>
            <HStack gap={3} hAlign="between" vAlign="center" wrap="wrap">
              <Heading level={2} id="sf-decisions">Decisions</Heading>
              <Text type="supporting" color="secondary">Last {file.liveRuns.days.length} days</Text>
            </HStack>
            <DecisionsCard d={file.liveRuns.decisions} latest={reasons ?? undefined} onOpen={() => open('/compliance/evaluations/EV-OVS-04?source=traces')} />
          </VStack>
        </section>
      )}

      {versions && <div hidden={stage !== 'operate'}>{versions}</div>}

      <AssuredInputsPanel key={JSON.stringify([selectedOrg?.id, id])} systemId={id} hidden={stage !== 'assess'} />

      <section className="fm-card" aria-labelledby="sf-needs" hidden={stage !== 'assess'}>
        <VStack gap={4}>
          <HStack gap={2} vAlign="center" hAlign="between" wrap="wrap">
            <Heading level={2} id="sf-needs">Next steps</Heading>
            {option && <Text type="supporting" color="secondary">Confidence <span className="fm-sf-num">{gate?.confidence.toFixed(2)}</span> to <span className="fm-sf-num">{option.confidenceAfter.toFixed(2)}</span>, {VERDICT_META[option.verdictAfter].label}</Text>}
          </HStack>
          {gate && option && option.steps.length > 0 ? (
            <VStack gap={2}>
              {option.steps.map((step, i) => {
                const who = stepWho(step, ap.data?.steps)
                return (
                  <div key={`${step.check}:${step.action}`} className="fm-sf-step">
                    <span className="fm-sf-step-n">{i + 1}</span>
                    <VStack gap={0}>
                      <Text type="body" weight="semibold">{stepTitle(step, gate)}</Text>
                      <Text type="supporting" color="secondary">{stepLine(step)}</Text>
                      <HStack gap={1} wrap="wrap">
                        <Badge variant={who === 'agent' ? 'blue' : 'orange'} label={who === 'agent' ? 'Agent' : 'Person'} />
                        <Badge variant="green" label={`+${step.gain.toFixed(2)}`} />
                      </HStack>
                    </VStack>
                    {stepButton(step)}
                  </div>
                )
              })}
            </VStack>
          ) : gate ? (
            <Text type="body" color="secondary">{gate.verdict === 'go' ? releaseSummary(gate) : 'No steps FairMind can record today move the verdict up.'}</Text>
          ) : null}
          {gate?.path && gate.path.approvalBlockers.length > 0 && (
            <VStack gap={1}>
              <Text type="supporting" weight="semibold">Before a decision can be approved</Text>
              {gate.path.approvalBlockers.map((b) => (
                <HStack key={b.key} gap={2} vAlign="center">
                  <Badge variant={b.met ? 'green' : 'red'} label={b.met ? 'Met' : 'Open'} />
                  <Text type="supporting">{b.text}</Text>
                </HStack>
              ))}
            </VStack>
          )}
          {gate?.path && (
            <VStack gap={1}>
              <Text type="supporting" color="secondary">Highest reachable today: {VERDICT_META[gate.path.ceiling.verdict].label} at <span className="fm-sf-num">{gate.path.ceiling.confidence.toFixed(2)}</span>.</Text>
              {gate.path.notes.map((n) => <Text key={n} type="supporting" color="secondary">{n}</Text>)}
            </VStack>
          )}
          <details className="fm-sf-disclosure">
            <summary>More assessment actions <ChevronDown size={15} aria-hidden /></summary>
            <HStack gap={2} wrap="wrap">
            <Button label="Run a fairness test" variant="secondary" size="sm" onClick={() => setPanel({ kind: 'fairness' })} />
            <Button label="Stored analyses" variant="secondary" size="sm" onClick={() => setPanel({ kind: 'analyses' })} />
            <Button label="System setup" variant="secondary" size="sm" href={`/systems/${encodeURIComponent(id)}/plan`} />
            <Button label="Run an evaluation" variant="secondary" size="sm" onClick={() => open('/evaluations')} />
            <Button label="Frameworks" variant="secondary" size="sm" href="/frameworks" />
            <Button label="Runs" variant="secondary" size="sm" href="/runs" />
            </HStack>
          </details>
        </VStack>
      </section>

      <section className="fm-card" aria-labelledby="sf-what" hidden={stage !== 'onboard'}>
        <VStack gap={3}>
          <Heading level={2} id="sf-what">About this system</Heading>
          {description && <Text type="body">{description}</Text>}
          <Text type="supporting" color="secondary">
            {[kind, SOURCE_LABEL[sourceKey] ?? cap(sourceKey), s.createdAt ? `Created ${when(s.createdAt)}` : ''].filter(Boolean).join(' · ')}
          </Text>
          <HStack gap={2} vAlign="center" wrap="wrap">
            <Text type="supporting" color="secondary">{applicability ? tierBasis(applicability) : 'Tier unconfirmed'}</Text>
            <Button label={applicability ? 'Change tier or rules' : 'Confirm tier and rules'} variant="secondary" size="sm" onClick={() => setPanel({ kind: 'tier' })} />
            <Button label="Model connection" variant="secondary" size="sm" onClick={() => setPanel({ kind: 'target' })} />
            <Button label="EU AI Act Art 5 screen" variant="secondary" size="sm" onClick={() => setPanel({ kind: 'art5' })} />
            {awaitingSecond && applicability && (
              <Button label="Accept the lower tier" variant="secondary" size="sm" isDisabled={busy !== null} isLoading={busy === 'accept'}
                onClick={() => void act('accept', async () => {
                  await acceptOverride(id, applicability.evidenceId, selectedOrg?.id)
                  await Promise.all([refreshSystems(), refresh()])
                })}
              />
            )}
          </HStack>
          {override && <Text type="supporting" color="secondary">{override.text}</Text>}
        </VStack>
      </section>

      <section className="fm-card fm-sf-embed" id="autopilot" tabIndex={-1} aria-label="Autopilot" hidden={stage !== 'assess'}>
        <AutopilotCard
          ap={ap}
          onChanged={refresh}
          onPersonStep={(step) => {
            if (step.action === 'attest') return isAttestable(step.check) && setPanel({ kind: 'attest', check: step.check })
            if (step.action === 'request_release') return requestRelease()
            if (step.action === 'fairness_run') return setPanel({ kind: 'fairness' })
            if (step.action === 'monitoring_snapshot') return setPanel({ kind: 'monitoring' })
            if (step.action === 'evaluation_run') return open(step.evaluationId ? `/compliance/evaluations/${encodeURIComponent(step.evaluationId)}` : '/evaluations')
            if (step.action === 'environmental_assessment') return router.push(`/evaluations?category=environment&system=${encodeURIComponent(id)}`)
            return router.push(`/evidence?system=${encodeURIComponent(id)}&check=${step.check}`)
          }}
        />
      </section>

      <section className="fm-card" aria-labelledby="sf-trace">
        <VStack gap={4}>
          <Heading level={2} id="sf-trace">Agent and people trace</Heading>
          {trace.length === 0 ? (
            <Text type="body" color="secondary">Nothing recorded yet. Autopilot steps and release decisions appear here, newest first.</Text>
          ) : (
            <ol className="fm-sf-trace">
              {trace.map((e) => (
                <li key={e.key}>
                  <HStack gap={3} vAlign="start">
                    <Avatar name={e.who} size="sm" />
                    <StackItem size="fill">
                      <VStack gap={0}>
                        <HStack gap={2} vAlign="center" wrap="wrap">
                          <Text type="body" weight="semibold">{e.who}</Text>
                          {e.failed && <Badge variant="red" label="Failed" />}
                          <Text type="supporting" color="secondary">{when(e.at)}</Text>
                        </HStack>
                        <Text type="supporting" color="secondary">{e.body}</Text>
                      </VStack>
                    </StackItem>
                  </HStack>
                </li>
              ))}
            </ol>
          )}
        </VStack>
      </section>
      </div>
      </div>
    </div>
  )

  return (
    <div className="fm-system-file">
      <VStack gap={5}>
        <header className="fm-sf-header">
          <div className="fm-sf-header-bar">
            <NextLink href={backHref} className="fm-sf-crumb"><ArrowLeft size={15} aria-hidden /> {backLabel}</NextLink>
            <div className="fm-sf-tools">
              <Pill type="button" variant="outline" className="fm-sf-details-button" onClick={() => setRailOpen(true)}>Details</Pill>
              {!retired && (
                <details className="fm-sf-manage">
                  <summary>Manage system <ChevronDown size={15} aria-hidden /></summary>
                  <div>
                    {showRequestInMenu && primary}
                    {lifecycleActions}
                  </div>
                </details>
              )}
            </div>
          </div>
          <HStack gap={3} hAlign="between" vAlign="center" wrap="wrap">
            <h1>{s.name}</h1>
            <Pill asChild variant="outline" size="lg" className="px-4">
              <NextLink href={`/reports/system?system=${encodeURIComponent(id)}`} aria-label="Prepare system assurance report">
                System assurance report
              </NextLink>
            </Pill>
          </HStack>
          <dl className="fm-sf-identity">
            <div><dt>Owner</dt><dd>{s.owner || 'Unassigned'}</dd></div>
            <div><dt>Risk</dt><dd>{cap(s.riskTier)}</dd></div>
            <div><dt>Stage</dt><dd>{STAGE_LABEL[s.lifecycleSummary?.stage ?? s.lifecycleStage] ?? cap(s.lifecycleStage)}</dd></div>
          </dl>
        </header>

        <TabList value={tab} onChange={setTab} hasDivider>
          <Tab value="file" label="System file" />
          <Tab value="requirements" label="Requirements" />
          <Tab value="record" label="Record" />
        </TabList>

        {linkedId === null && <Banner status="warning" title="Invalid release request link." description="Open Decisions to select a request." />}
        {staleLink && <Banner status="warning" title="This request is no longer pending." description="Open Decisions to review the current requests." />}
        {linkedId && !loading && !staleLink && !verified && <Banner status="error" title="Could not verify this request" description="Reload the system file before reviewing a release." />}
        {actionError && <Banner status="error" title="That did not work" description={actionError} isDismissable onDismiss={() => setActionError(null)} />}
        {tab === 'file' && (retirementRecord ? (
          <div className="fm-sf-main">
            <RetiredCard record={retirementRecord} createdAt={s.createdAt} replacementName={systems.find((o) => o.id === retirementRecord.replacedBy)?.name} chain={retirement.data?.chain} />
            {versions}
          </div>
        ) : retired ? (
          retirement.loading ? <Skeleton width="100%" height={220} /> : (
            <EmptyState title="This system is retired" description="Its file is read only. The retirement record could not be loaded."
              actions={<Button label="Retry retirement record" variant="secondary" onClick={() => void retirement.refresh()} />} />
          )
        ) : mainFile)}
        {tab === 'requirements' && (
          <div className="fm-sf-embed">
            <RequirementsTab confirmed={applicability?.frameworks ?? clauseMap?.confirmed ?? []} clauseMap={clauseMap}
              onConfirmRules={retired ? undefined : () => setPanel({ kind: 'tier' })} />
          </div>
        )}
        {tab === 'record' && (
          <div className="fm-sf-main fm-sf-embed">
            <RecordTab seals={seals} approval={approval} />
            <SystemReviewHistory systemId={id} risks={risks} />
          </div>
        )}
      </VStack>

      <Drawer isOpen={panel !== null && (panel.kind !== 'decide' || panel.requestId === reviewId)} onOpenChange={(o) => !o && closePanel()} label={panel ? PANEL_TITLE[panel.kind] : 'Panel'} width={560} padding={5}>
        {panel && (
          <VStack gap={4}>
            <Heading level={2}>{PANEL_TITLE[panel.kind]}</Heading>
            <div className="fm-sf-embed">{drawerBody}</div>
          </VStack>
        )}
      </Drawer>

      <Drawer isOpen={!isNarrow && railOpen} onOpenChange={setRailOpen} label="System details" width={460} padding={5}>
        {railOpen && rail}
      </Drawer>
      <Dialog variant="fullscreen" isOpen={isNarrow && railOpen} onOpenChange={setRailOpen}>
        <Layout
          header={<DialogHeader title="System details" onOpenChange={setRailOpen} />}
          content={<LayoutContent padding={4}>{rail}</LayoutContent>}
        />
      </Dialog>
    </div>
  )
}

/** Record the release decision: approve or reject with notes. A conditional go needs the conditions in writing. */
function DecidePanel({ requestId, gate, blocker, note, onDecide, onCancel }: {
  requestId: string
  gate: ReleaseGate
  blocker?: string
  note?: string
  onDecide: (decision: 'approved' | 'rejected', notes: string) => Promise<void>
  onCancel: () => void
}) {
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState<'approved' | 'rejected' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const verdict = gate.reviewVerdict ?? gate.verdict
  const conditional = verdict === 'conditional_go'
  const send = async (d: 'approved' | 'rejected') => {
    setBusy(d)
    setError(null)
    try {
      await onDecide(d, notes.trim())
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not record the decision')
      setBusy(null)
    }
  }
  return (
    <VStack gap={4}>
      <Text type="supporting" color="secondary">Request {requestId} · {VERDICT_META[verdict].label}</Text>
      <Text type="body">{releaseSummary(gate)}</Text>
      {gate.checks.length > 0 && (
        <MetadataList label={{ width: 140 }}>
          {gate.checks.map(check => (
            <MetadataListItem key={check.key} label={check.label}>{gateCheckLabel(check)}</MetadataListItem>
          ))}
        </MetadataList>
      )}
      {error && <Banner status="error" title="Not recorded" description={error} />}
      {verdict === 'no_go' && <Banner status="warning" title="Approval is blocked" description={`${blocker?.replace(/\.$/, '') ?? 'The release gate says no go'}.`} />}
      {note && <Text type="supporting" color="secondary">{note}</Text>}
      <TextArea
        label={conditional ? 'Conditions' : 'Notes'}
        description={conditional ? 'The gate reads conditional go. Say what has to hold for this release to stay approved; it is recorded with your decision.' : 'Recorded with your decision and sealed with the evidence.'}
        isOptional={!conditional}
        value={notes}
        onChange={setNotes}
        rows={4}
      />
      <HStack gap={2}>
        <Button label="Approve release" variant="primary" isDisabled={busy !== null || verdict === 'no_go' || (conditional && notes.trim().length === 0)} isLoading={busy === 'approved'} onClick={() => void send('approved')} />
        <Button label="Reject" variant="destructive" isDisabled={busy !== null} isLoading={busy === 'rejected'} onClick={() => void send('rejected')} />
        <Button label="Cancel" variant="secondary" onClick={onCancel} />
      </HStack>
    </VStack>
  )
}
