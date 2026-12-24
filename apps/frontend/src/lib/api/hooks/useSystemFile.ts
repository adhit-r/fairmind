'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useOrg } from '@/context/OrgContext'
import { evaluationScopeKey, readEvaluationScopeState, writeEvaluationScopeState, type EvaluationScopeState } from '@/lib/evaluation-scope-state'
import { apiClient, type ApiResponse } from '../api-client'
import { API_ENDPOINTS } from '../endpoints'
import type { CellState } from '@/components/ui/matrix'
import { withOrg, type EngineRun, type LiveRunSummary } from './usePacks'

const GOV = '/api/v1/ai-governance'

export type StageKey = 'onboard' | 'assess' | 'govern' | 'remediate' | 'operate' | 'retired'

export interface LifecycleSummary {
  stage: StageKey
  readiness: number
  failedControls: number
  criticalBlockers: number
  missingEvidence: number
  openRisks: number
  activeRemediation: number
  approvalStatus: string | null
}

export interface SystemRecord {
  id: string
  workspaceId: string
  name: string
  owner: string | null
  riskTier: 'low' | 'medium' | 'high' | 'critical'
  lifecycleStage: StageKey
  metadata: Record<string, any>
  createdAt: string
  updatedAt: string
  readiness: number
  lifecycleSummary: LifecycleSummary
  pendingRiskReviews?: Array<{ id: string; title: string; proposalId: string; proposedById: string; updatedAt: string }>
  /** The confirmed tier and frameworks; null until a person confirms them. */
  applicability?: import('./useApplicability').ApplicabilityRecord | null
}

export interface EvidenceSummary {
  totalEvidence: number
  linkedEvidence: number
  averageConfidence: number
  highConfidenceEvidence: number
  evidenceTypes: string[]
  workflowState: string
  decisionReadiness: 'empty' | 'collected' | 'linked' | 'review_ready' | 'needs_evidence'
  missingSignals: string[]
  recommendedNextStep: string
}

export interface ApprovalRequestRecord {
  id: string
  status: string
  requestedBy?: string | null
  currentStep?: string | null
  decisionNotes?: string | null
  createdAt?: string
  updatedAt?: string
}

export interface ApprovalStatus {
  systemId: string
  request: ApprovalRequestRecord | null
  decisions: Array<{ id: string; decision: string; decided_by?: string | null; notes?: string | null; createdAt?: string }>
}

export interface RemediationStatus {
  tasks: Array<{ id: string; title: string; status: string; priority: string; dueDate: string | null }>
  summary: { activeTasks: number; byStatus?: Record<string, number>; byPriority?: Record<string, number> }
}

export interface RiskStatus {
  risks: Array<{ id: string; title?: string; severity: string; status: string; source?: string | null }>
  suggested: Array<{ id: string; title: string; severity: string; source: string }>
  summary: { total: number; open: number; automated: number; suggested: number; bySeverity: Record<'low' | 'medium' | 'high' | 'critical', number> }
}

export interface AuditReport {
  id: string
  reportType: string
  title: string
  createdAt: string
}

export interface GateCheck {
  key: 'fairness' | 'data_governance' | 'human_oversight' | 'monitoring' | 'environmental'
  label: string
  state: 'proven' | 'attested' | 'open'
  confidence: number
  evidenceId: string | null
  /** Records that still cause this check to fail. Its newest record (evidenceId) can be a pass. */
  failureEvidenceIds?: string[]
  detail: { all_checks_pass?: boolean | null; drift_status?: DriftStatus; comparison_status?: ComparisonStatus; rows?: number; attributes?: string[] } | null
  /** The provenance class of the record the check read; null when nothing current is on file. Absent in payloads older than the field. */
  evidenceClass?: string | null
  /** The monitoring snapshot is older than its cadence allows; the check reads open. */
  stale?: true
  /** A measured or tool-estimated record that fails its own thresholds. */
  fails?: true
  /** The number of the recorded change that reopened this check; its older evidence no longer counts. */
  reopenedBy?: number
}

export interface ReleaseGate {
  verdict: 'go' | 'conditional_go' | 'no_go'
  /** The pending request's verdict before applying any previous rejection. */
  reviewVerdict?: ReleaseGate['verdict']
  confidence: number
  band: 'measured' | 'estimated' | 'unknown'
  checks: GateCheck[]
  monitoringBaselineId?: string | null
  monitoringSnapshot?: MonitoringSnapshot | null
  reasons: string[]
  /** Checks proven and passing; a failing check is counted in failing instead. */
  proven: number
  attested: number
  open: number
  failing?: number
  /** Retirement takes precedence over a historical approval. */
  retired?: boolean
  /** The latest approval request's status, or not_requested. */
  approvalStatus?: string
  systemId?: string
  riskTier?: SystemRecord['riskTier']
  /** Published policy rules that fail for this system once released. */
  policy?: { blocking: PolicyRuleFailure[]; warnings: PolicyRuleFailure[] }
  /** How the verdict was reached: the tier it was computed on and that tier's row of the decision matrix. */
  explain?: GateExplain
  /** The cheapest steps FairMind can record that move the verdict up, worked out by the gate itself. */
  path?: GatePath
}

export type Verdict = ReleaseGate['verdict']

export interface GateExplain {
  tier: string
  effectiveTier: SystemRecord['riskTier']
  impact: 'low' | 'medium' | 'high'
  tierNote: string | null
  tierSource: {
    suggestedTier: SystemRecord['riskTier']
    ruleIds: string[]
    confirmedBy: string
    confirmedAt: string
    tierBelowSuggestion: boolean
    overrideAcceptedBy: string | null
  } | null
  perCheck: number
  row: Array<{ band: ReleaseGate['band']; from: number; to: number | null; verdict: Verdict }>
}

export interface GatePathStep {
  check: GateCheck['key']
  action: 'fairness_run' | 'evaluation_run' | 'environmental_assessment' | 'monitoring_snapshot' | 'attest' | 'evidence_upload'
  evidenceClass: 'measured' | 'tool_estimated' | 'manual'
  counts: number
  gain: number
  note: string | null
  /** Set when the step names one evaluation: EV-MON-02 on live runs (source 'traces'). */
  evaluationId?: string
  source?: 'traces'
}

export interface GatePathOption {
  kind: 'measured_first' | 'attestations'
  steps: GatePathStep[]
  confidenceAfter: number
  verdictAfter: Verdict
  approvalReady: boolean
}

export interface GatePath {
  target: 'go' | 'conditional_go' | null
  options: GatePathOption[]
  /** The shortest route to Go when Go is reachable; null when it is not, or when a warning-level policy rule caps the verdict. */
  toGo?: GatePathOption | null
  ceiling: { confidence: number; verdict: Verdict }
  notes: string[]
  approvalBlockers: Array<{ key: string; text: string; met: boolean }>
}

export interface PolicyRuleFailure {
  policyId: string
  policyName: string
  ruleId: string
  ruleTitle: string
  detail: string
}

/** The latest stored policy gate for a system: allowed is false while a blocking rule fails. Reading it records no evaluation run. */
export interface PolicyGate {
  systemId: string
  allowed: boolean
  blocking: PolicyRuleFailure[]
  warnings: PolicyRuleFailure[]
  runId: string
  evaluatedAt: string
}

export interface FairnessRunSummary {
  evidenceId: string
  title: string
  rows: number | null
  allChecksPass: boolean | null
  /** passedOnSignificance: checks that pass with the value past its threshold, because the difference is not significant. */
  attributes: Array<{ attribute: string; disparateImpactRatio: number; checks: Record<string, boolean>; passedOnSignificance: string[] }>
  confidence: number
  createdAt: string
}

/** One measured metric: the value, its threshold, and the permutation test that decides whether a crossing counts. */
export interface FairnessMetric {
  value: number
  confidence_interval: [number, number]
  is_fair: boolean
  threshold: number
  crosses_threshold: boolean
  significant: boolean
  p_value: number
  alpha: number
}

export interface CsvInspection {
  rows: number
  columns: Array<{
    name: string
    dtype: string
    distinct: number
    sample: string[]
    /** ground: the one ground this column covers when ticked, by the server's name and value checks. */
    attribute: { status: 'suggested' | 'possible' | 'too_many_values' | null; basis: string | null; ground: string | null }
  }>
  suggested: { outcome: string | null; prediction: string | null; score: string | null; attributes: string[] }
  /** SHA-256 of the uploaded bytes; a confirmed run sends it back so the server can refuse a changed file. */
  fileSha256: string
  attributeSource: 'inferred' | 'confirmed' | 'none'
  confirmedBy: string | null
  confirmedAt: string | null
  /** The reused attributes come from a run nobody confirmed (older, or sent through the API). */
  previousRunUnconfirmed: boolean
  needsBinning: Array<{ name: string; distinct: number }>
  uncoveredGrounds: string[]
}

/** What the person confirmed with the mapping; the server records it and checks the reasons. */
export interface AttributeConfirmation {
  sha256: string
  removalReason?: string
  uncoveredReason?: string
  /** Keep the file so the release autopilot can re-run it with these attributes. */
  keepForAgent?: boolean
}

export interface FairnessMapping {
  outcome: string
  prediction?: string
  score?: string
  attributes: string[]
  favorableLabel?: string
}

export interface FairnessRunResult {
  runId: string
  systemId?: string
  evidenceId: string
  title: string
  result: {
    rows: number
    all_checks_pass: boolean
    smallest_group: number | null
    mapping?: { outcome: string; prediction: string | null; score: string | null; attributes: string[]; favorable_label: string | null }
    evidence_confidence: number
    /** alpha: the significance level after the Bonferroni split over `tests` checks. */
    thresholds: { disparate_impact_ratio: number; gap: number; alpha: number; tests: number }
    attributes: Array<{
      attribute: string
      groups: Record<string, number>
      selection_rates: Record<string, number>
      disparate_impact_ratio: number
      disparate_impact: FairnessMetric
      demographic_parity: FairnessMetric
      equal_opportunity: FairnessMetric
      equalized_odds: FairnessMetric
      calibration: FairnessMetric | null
      checks: Record<string, boolean>
      small_groups: string[]
    }>
  }
  /** What the server recorded as confirmed; notTested is the grounds no confirmed attribute covers. */
  confirmation: { confirmed: boolean; by: string | null; at: string | null; attributes: string[]; notTested: string[] } | null
  gate: ReleaseGate
}

export type DriftStatus = 'stable' | 'drifting' | 'unknown'

export type ComparisonStatus = 'current' | 'no_baseline' | 'baseline_changed' | 'superseded' | 'stale' | 'incomplete'

export interface MonitoringSnapshot {
  evidenceId: string
  createdAt: string
  baselineEvidenceId?: string | null
  allChecksPass: boolean | null
  /** The original threshold result and drift judgment stay with the evidence. */
  recordedDriftStatus?: DriftStatus
  recordedAllChecksPass?: boolean | null
  /** What this snapshot can say about the system and its baseline today. */
  driftStatus?: DriftStatus
  comparisonStatus?: ComparisonStatus
}

export interface MonitoringRunSummary extends MonitoringSnapshot {
  title: string
  rows: number | null
  overallPsi: number | null
  attributes: Array<{ attribute: string; disparateImpactRatio: number; maxRateDrift: number | null; worstPsi: number | null; checks: Record<string, boolean> }>
  confidence: number
}

export interface MonitoringMapping {
  prediction?: string
  score?: string
  attributes: string[]
}

export interface MonitoringPolicy {
  cadenceHours: number
  driftWindow: number
  updatedBy: string | null
  updatedAt: string | null
  isDefault: boolean
}

export interface MonitoringWatch {
  policy: MonitoringPolicy
  consecutiveDrifting: number
  consecutiveOutsideThresholds?: number
  findingId: string | null
  findingOpened: boolean
}

export interface MonitoringRunResult {
  evidenceId: string
  title: string
  watch: MonitoringWatch
  result: {
    rows: number
    all_checks_pass: boolean
    drift_status?: DriftStatus
    overall_psi: number | null
    evidence_confidence: number
    baseline: { present: boolean; rows: number | null }
    thresholds: { disparate_impact_ratio: number; rate_drift: number; psi_moderate: number; psi_significant: number }
    attributes: Array<{
      attribute: string
      groups: Record<string, number>
      selection_rates: Record<string, number>
      baseline_selection_rates: Record<string, number>
      rate_drift: Record<string, number>
      max_rate_drift: number | null
      disparate_impact_ratio: number
      impact_ratio_change: number | null
      psi_by_group: Record<string, number | null>
      worst_psi: number | null
      checks: Record<string, boolean>
    }>
  }
  gate: ReleaseGate
}

export interface DecisionSeal {
  id: string
  decisionId?: string | null
  requestId: string
  decision: 'approved' | 'rejected'
  chainHead: string
  evidenceCount: number
  evidenceIds?: string[]
  gate: { verdict?: string; confidence?: number; systemVersion?: string | null }
  sealedBy: string | null
  createdAt: string
  verification: { status: 'intact' | 'broken'; changed: string[]; missing: string[]; addedSince: number }
}

export interface ClauseMapFramework {
  key: string
  name: string
  counts: { proven: number; partial?: number; attested: number; excluded?: number; open: number; total: number }
  clauses: Array<{
    key: string
    control: string
    /** Active control assessments for this clause in the confirmed system scope. */
    assessmentIds?: string[]
    title: string
    group: string | null
    /** proven only through a check that satisfies the clause; partial when the proof comes through a weaker link. */
    /** excluded: every control behind the clause is assessed not applicable for this system with a justification; counts as closed. */
    state: 'proven' | 'partial' | 'attested' | 'excluded' | 'open'
    /** From the system's control assessments, when any is recorded for the clause. */
    applicability?: string
    justification?: string | null
    /** The grid state derived on the server from the contributing checks' class, result and freshness; none when nothing reaches the clause. */
    cell: CellState | 'none'
    checks: Array<{ check: string; label: string; state: 'proven' | 'attested' | 'open'; confidence: number; evidenceId: string | null; failureEvidenceIds?: string[]; relation: string; evidenceClass?: GateCheck['evidenceClass']; stale?: true; fails?: true }>
  }>
}

export interface ClauseMap {
  systemId?: string
  gateChecks?: string[]
  verdict: string | null
  confidence: number | null
  frameworks: ClauseMapFramework[]
  /** True when the map is limited to the frameworks confirmed for this system. */
  scoped?: boolean
  /** The confirmed frameworks, including any with no clause mapped to a gate check. */
  confirmed?: Array<{ key: string; name: string }>
}

/** Saves one framework's Statement of Applicability for a system as the server's CSV; an error message, or null when saved. */
export async function downloadSoa(systemId: string, framework: string): Promise<string | null> {
  const res = await apiClient.get<Blob>(`${GOV}/systems/${systemId}/soa/${encodeURIComponent(framework)}`, { responseType: 'blob' })
  if (!res.success || !res.data) return res.error || 'The Statement of Applicability could not be downloaded'
  const url = URL.createObjectURL(res.data)
  const link = document.createElement('a')
  link.href = url
  link.download = `soa-${framework}-${systemId}.csv`
  link.click()
  URL.revokeObjectURL(url)
  return null
}

/** Environmental is not attested from the UI: an attestation would shadow any later assessment. */
export type AttestableCheck = 'data_governance' | 'human_oversight' | 'monitoring'

export interface SystemFile {
  system: SystemRecord | null
  evidence: EvidenceSummary | null
  approval: ApprovalStatus | null
  remediation: RemediationStatus | null
  risks: RiskStatus | null
  reports: AuditReport[]
  gate: ReleaseGate | null
  /** The latest stored policy gate; null before any evaluation run. */
  policyGate: PolicyGate | null
  fairnessRuns: FairnessRunSummary[]
  /** Catalogue evaluation runs for this system, every evaluation, newest first. */
  evaluationRuns: EngineRun[]
  monitoringRuns: MonitoringRunSummary[]
  monitoringPolicy: MonitoringPolicy | null
  seals: DecisionSeal[]
  clauseMap: ClauseMap | null
  /** Live runs the system's own code sends; null when there is no organisation to read them in. */
  liveRuns: LiveRunSummary | null
}

function unwrap<T>(res: ApiResponse<T>, fallback: T): T {
  return res.success && res.data !== undefined ? res.data : fallback
}

export interface SystemFileView {
  file: SystemFile
  loading: boolean
  error: string | null
}
/** System file state keyed by organisation and system. */
export type SystemFileState = EvaluationScopeState<SystemFileView>

const EMPTY_FILE: SystemFile = { system: null, evidence: null, approval: null, remediation: null, risks: null, reports: [], gate: null, policyGate: null, fairnessRuns: [], evaluationRuns: [], monitoringRuns: [], monitoringPolicy: null, seals: [], clauseMap: null, liveRuns: null }
const PENDING: SystemFileView = { file: EMPTY_FILE, loading: true, error: null }

export const systemFileScopeKey = (organizationId: string | null | undefined, systemId: string | undefined) =>
  evaluationScopeKey({ organizationId, systemId })

/** What a scope shows: its own state, or an empty loading file while the state still belongs to the previous scope. */
export const viewSystemFile = (state: SystemFileState, scopeKey: string) => readEvaluationScopeState(state, scopeKey, PENDING)

/** Move the state to a new scope, dropping the previous scope's file. */
export const enterSystemFileScope = (state: SystemFileState, scopeKey: string): SystemFileState =>
  state.scopeKey === scopeKey ? state : { scopeKey, value: PENDING }

/** True while the organisations are still loading and none is selected yet: fetching now would only be redone once the org arrives. */
export const systemFileAwaitsOrg = (orgsLoading: boolean, organizationId: string | null | undefined) => orgsLoading && !organizationId

type Get = <T>(path: string) => Promise<ApiResponse<T>>
type UpdateFile = (next: (s: SystemFileState) => SystemFileState) => void
type ReadMode = 'all' | 'decision'

/** Fetch one system's file into its scope; every write is dropped once the state has moved to another scope.
 *  The packs routes are scoped by `orgId`; without one the file has no evaluation runs. */
export async function loadSystemFile(
  request: Get, systemId: string, scopeKey: string, update: UpdateFile,
  orgId?: string | null, mode: ReadMode = 'all', isCurrent = () => true,
) {
  // One rejected panel must not start a replacement batch while its siblings are still running.
  async function get<T>(path: string): Promise<ApiResponse<T>> {
    try {
      return await request<T>(orgId ? withOrg(path, orgId) : path)
    } catch (error) {
      return { success: false, error: error instanceof Error ? error.message : 'Request failed' }
    }
  }
  const write = (next: (v: SystemFileView) => SystemFileView) => update((s) => writeEvaluationScopeState(s, scopeKey, next(s.value)))
  write((v) => ({ ...v, loading: true }))
  const sys = await get<SystemRecord>(`${GOV}/systems/${systemId}`)
  if (!isCurrent()) return
  if (!sys.success || sys.data?.id !== systemId) {
    write((v) => ({ file: { ...v.file, system: null }, loading: false, error: sys.error || 'System not found' }))
    return
  }
  const system = sys.data
  // A successful release decision changes the lifecycle stage, approval, gate and seals.
  // Preserve unrelated data and avoid refetching every panel on a single write.
  const approvalRead = get<ApprovalStatus>(`${GOV}/approval/system/${systemId}`)
  const gateRead = get<ReleaseGate>(`${GOV}/systems/${systemId}/gate`)
  const sealsRead = get<DecisionSeal[]>(`${GOV}/systems/${systemId}/seals`)
  const [approval, gate, seals] = await Promise.all([approvalRead, gateRead, sealsRead])
  if (!isCurrent()) return
  if (mode === 'decision') {
    write((v) => ({
      file: {
        ...v.file, system,
        approval: unwrap(approval, null), gate: unwrap(gate, null), seals: unwrap(seals, []),
      },
      loading: false, error: null,
    }))
    return
  }
  const q = `system_id=${encodeURIComponent(systemId)}`
  // Keep panel reads in small batches. A deep link also loads the dashboard and its
  // review register, which share the API database pool with this file.
  // The policy gate is a read of the latest stored evaluation: no run is recorded.
  const policyGateRequest = orgId
    ? get<PolicyGate | null>(API_ENDPOINTS.aiGovernance.policyGate(orgId, systemId))
    : Promise.resolve<ApiResponse<PolicyGate | null>>({ success: false, error: 'no organization' })
  const [evidence, remediation, risks, policyGate] = await Promise.all([
    get<EvidenceSummary>(`${GOV}/evidence/${systemId}/summary`),
    get<RemediationStatus>(`${GOV}/remediation?${q}`),
    get<RiskStatus>(`${GOV}/dashboard/risk?${q}`),
    policyGateRequest,
  ])
  if (!isCurrent()) return
  const [reports, fairnessRuns, evaluationRuns, monitoringRuns] = await Promise.all([
    get<AuditReport[]>(`${GOV}/reports?${q}`),
    get<FairnessRunSummary[]>(`${GOV}/systems/${systemId}/fairness-runs`),
    orgId ? get<EngineRun[]>(`/api/v1/packs/systems/${encodeURIComponent(systemId)}/evaluation-runs`) : Promise.resolve<ApiResponse<EngineRun[]>>({ success: true, data: [] }),
    get<MonitoringRunSummary[]>(`${GOV}/systems/${systemId}/monitoring-runs`),
  ])
  if (!isCurrent()) return
  const [monitoringPolicy, clauseMap, liveRuns] = await Promise.all([
    get<MonitoringPolicy>(`${GOV}/systems/${systemId}/monitoring-policy`),
    get<ClauseMap>(`${GOV}/systems/${systemId}/clause-map`),
    orgId ? get<LiveRunSummary | null>(`/api/v1/packs/ai-systems/${encodeURIComponent(systemId)}/traces/summary`) : Promise.resolve<ApiResponse<LiveRunSummary | null>>({ success: true, data: null }),
  ])
  if (!isCurrent()) return
  const file: SystemFile = {
    system: sys.data,
    evidence: unwrap(evidence, null),
    approval: unwrap(approval, null),
    remediation: unwrap(remediation, null),
    risks: unwrap(risks, null),
    reports: unwrap(reports, []),
    gate: unwrap(gate, null),
    policyGate: unwrap(policyGate, null),
    fairnessRuns: unwrap(fairnessRuns, []),
    evaluationRuns: unwrap(evaluationRuns, []),
    monitoringRuns: unwrap(monitoringRuns, []),
    monitoringPolicy: unwrap(monitoringPolicy, null),
    seals: unwrap(seals, []),
    clauseMap: unwrap(clauseMap, null),
    liveRuns: unwrap(liveRuns, null),
  }
  write(() => ({ file, loading: false, error: null }))
}

/** Finish the active batch before starting a replacement. A full read covers every
 *  invalidation that arrived during that batch, including changes from another tab. */
export function createSystemFileReader(request: Get, systemId: string, orgId: string | undefined, update: UpdateFile) {
  const scopeKey = systemFileScopeKey(orgId, systemId)
  let mounted = false
  let invalidated = false
  let running: Promise<void> | null = null
  const isCurrent = () => mounted && !invalidated

  async function read(mode: ReadMode) {
    try {
      do {
        invalidated = false
        await loadSystemFile(request, systemId, scopeKey, update, orgId, mode, isCurrent)
        mode = 'all'
      } while (mounted && invalidated)
    } finally {
      running = null
    }
  }

  function refresh(mode: ReadMode = 'all') {
    if (!mounted) return Promise.resolve()
    if (running) invalidated = true
    else running = read(mode)
    return running
  }

  return {
    start: () => { mounted = true; return refresh() },
    stop: () => { mounted = false },
    refresh,
  }
}

/** Everything the system file shows, fetched once per organisation and system from the governance API. */
export function useSystemFile(systemId: string | undefined) {
  const { selectedOrg, isLoading: orgsLoading } = useOrg()
  const scopeKey = systemFileScopeKey(selectedOrg?.id, systemId)
  const awaitsOrg = systemFileAwaitsOrg(orgsLoading, selectedOrg?.id)
  const [state, setState] = useState<SystemFileState>(() => ({ scopeKey, value: PENDING }))
  const { file, loading, error } = viewSystemFile(state, scopeKey)
  const reader = useMemo(() => systemId && !awaitsOrg
    ? createSystemFileReader((path) => apiClient.get(path), systemId, selectedOrg?.id, setState)
    : null, [awaitsOrg, systemId, selectedOrg?.id])
  const refresh = useCallback(async () => { await reader?.refresh() }, [reader])

  useEffect(() => {
    setState((s) => enterSystemFileScope(s, scopeKey))
    void reader?.start()
    return reader?.stop
  }, [reader, scopeKey])

  const requestDecision = async () => {
    if (!systemId) return
    const res = await apiClient.post<ApprovalRequestRecord>(`${GOV}/approval/system/${encodeURIComponent(systemId)}/request`, {}, { enableRetry: false })
    if (!res.success) throw new Error(res.error || 'Could not request a decision')
    await refresh()
  }

  const recordDecision = async (requestId: string, decision: 'approved' | 'rejected', notes = '') => {
    // A reviewer can leave the form open while another reviewer closes or replaces the request.
    if (!systemId || !selectedOrg) throw new Error('Select an organisation and system to review.')
    const current = await apiClient.get<ApprovalStatus>(withOrg(`${GOV}/approval/system/${encodeURIComponent(systemId)}`, selectedOrg.id))
    if (!current.success || current.data?.systemId !== systemId) throw new Error('Could not verify the current request. Please try again.')
    if (current.data.request?.id !== requestId || current.data.request.status !== 'pending') {
      await refresh()
      return false
    }
    const res = await apiClient.post<ApprovalRequestRecord>(`${GOV}/approval-requests/${encodeURIComponent(requestId)}/decision`, { decision, notes }, { enableRetry: false })
    if (!res.success) {
      // The gate or the decision may have changed after the preflight read.
      if (res.apiError?.status === 409) await refresh()
      throw new Error(res.error || 'Could not record the decision')
    }
    await reader?.refresh('decision')
    return true
  }

  const inspectCsv = async (file: File) => {
    const form = new FormData()
    form.append('file', file)
    const res = await apiClient.post<CsvInspection>(`${GOV}/systems/${systemId}/fairness-runs/inspect`, form, { enableRetry: false })
    if (!res.success || !res.data) throw new Error(res.error || 'Could not read the file')
    return res.data
  }

  const runFairness = async (file: File, mapping: FairnessMapping, confirmation?: AttributeConfirmation) => {
    const form = new FormData()
    form.append('file', file)
    form.append('outcome', mapping.outcome)
    form.append('attributes', mapping.attributes.join(','))
    if (mapping.prediction) form.append('prediction', mapping.prediction)
    if (mapping.score) form.append('score', mapping.score)
    if (mapping.favorableLabel) form.append('favorable_label', mapping.favorableLabel)
    if (confirmation) {
      form.append('confirm', '1')
      form.append('confirm_sha256', confirmation.sha256)
      if (confirmation.removalReason) form.append('removal_reason', confirmation.removalReason)
      if (confirmation.uncoveredReason) form.append('uncovered_reason', confirmation.uncoveredReason)
      if (confirmation.keepForAgent) form.append('keep_for_agent', '1')
    }
    const res = await apiClient.post<FairnessRunResult>(`${GOV}/systems/${systemId}/fairness-runs`, form, { enableRetry: false, timeout: 120_000 })
    if (!res.success || !res.data) throw new Error(res.error || 'The run failed')
    await refresh()
    return res.data
  }

  const runMonitoring = async (file: File, mapping: MonitoringMapping) => {
    const form = new FormData()
    form.append('file', file)
    form.append('attributes', mapping.attributes.join(','))
    if (mapping.prediction) form.append('prediction', mapping.prediction)
    if (mapping.score) form.append('score', mapping.score)
    const res = await apiClient.post<MonitoringRunResult>(`${GOV}/systems/${systemId}/monitoring-runs`, form, { enableRetry: false, timeout: 120_000 })
    if (!res.success || !res.data) throw new Error(res.error || 'The monitoring run failed')
    await refresh()
    return res.data
  }

  const saveMonitoringPolicy = async (policy: { cadenceHours?: number; driftWindow?: number }) => {
    const res = await apiClient.put<MonitoringPolicy>(`${GOV}/systems/${systemId}/monitoring-policy`, policy)
    if (!res.success || !res.data) throw new Error(res.error || 'Could not save the monitoring cadence')
    await refresh()
    return res.data
  }

  const attest = async (check: AttestableCheck, statement: string, reference?: string) => {
    const res = await apiClient.post<{ evidenceId: string }>(`${GOV}/systems/${systemId}/attestations`, { check, statement, reference: reference || null })
    if (!res.success || !res.data) throw new Error(res.error || 'Could not record the attestation')
    await refresh()
    return res.data
  }

  return { ...file, loading, error, refresh, requestDecision, recordDecision, inspectCsv, runFairness, runMonitoring, saveMonitoringPolicy, attest }
}
