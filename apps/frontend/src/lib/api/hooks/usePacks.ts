'use client'

import { withPackSystem } from '@/lib/assurance/packScope'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useOrg } from '@/context/OrgContext'
import { apiClient, type ApiResponse } from '../api-client'
import { API_ENDPOINTS } from '../endpoints'
import { readEvaluationScopeState, writeEvaluationScopeState, type EvaluationScopeState } from '@/lib/evaluation-scope-state'

export type RunStatus = 'queued' | 'running' | 'waiting' | 'blocked' | 'done' | 'failed'
export type StepKind =
  | 'trigger'
  | 'collect'
  | 'check'
  | 'suggest'
  | 'preflight'
  | 'ask'
  | 'exception'
  | 'decide'
  | 'act'
  | 'verify'
  | 'escalate'
  | 'file'
/** Step kinds at which a run stops for a person. */
export const GATE_KINDS: readonly StepKind[] = ['ask', 'exception', 'decide']
/** A person must act at this step: a gate, or a step the catalogue says does not run without approval. */
export const needsPerson = (s: { kind: StepKind; runsWithoutApproval: string | null }) =>
  GATE_KINDS.includes(s.kind) || (s.runsWithoutApproval ?? '').startsWith('No')
export type Decision = 'approve' | 'request_changes' | 'reject'
/** Which branch of a gate each decision takes, matched against the branch label the way the backend does. */
const DECISION_EDGES: Record<Decision, string[]> = {
  approve: ['approved', 'conclusions'],
  request_changes: ['changes asked', 'more drafting'],
  reject: ['rejected', 'risk accepted'],
}
/** The decisions a gate step offers, in the order the buttons show them. */
export const decisionsFor = (step: { next: Array<{ label: string | null }> }): Decision[] =>
  (Object.keys(DECISION_EDGES) as Decision[]).filter((d) =>
    step.next.some((e) => e.label && DECISION_EDGES[d].some((n) => e.label!.toLowerCase().includes(n))),
  )
export type ReqStatus = 'covered' | 'tested' | 'available' | 'supported' | 'gap'
/** As the catalogue spells it; the UI shows "Not found" as "Not built yet". */
export type EngineStatus = 'Engine exists' | 'Partial' | 'Not found'

export interface RunSummary {
  id: string
  systemId: string | null
  approvalRequestId: string | null
  workflowId: string
  workflowName: string
  status: RunStatus
  currentStep: string | null
  /** The workflow version the run follows: the catalogue's, or an organisation version like "org-3". */
  version: string
  /** What a waiting run needs: a gate decision, or a person to submit the current step's output. */
  waitingFor: 'approval' | 'input' | null
  createdAt: string
  updatedAt: string
}

export interface CataloguePillar {
  id: string
  name: string
  description: string
  packs: number
  workflows: number
  evaluations: number
  frameworks: number
}

export interface Catalogue {
  version: string
  pillars: CataloguePillar[]
  counts: { packs: number; patterns: number; workflows: number; evaluations: number; frameworks: number; requirements: number }
}

export interface PackPattern {
  id: string
  name: string
  agentic: boolean
  workflowCount: number
  evaluationCount: number
}

export interface Pack {
  id: string
  name: string
  /** Pillar id, as in Catalogue.pillars. */
  pillar: string
  description: string
  installed: boolean
  patterns: PackPattern[]
  workflowCount: number
  evaluationCount: number
  requirementsTouched: number
  agentic: boolean
}

export interface WorkflowRef {
  id: string
  name: string
  autonomy: string
  stage: string
  latestRun: RunSummary | null
}

export interface EvaluationRef {
  id: string
  name: string
  engine: EngineStatus
}

export interface PackDetail extends Omit<Pack, 'patterns'> {
  patterns: Array<{ id: string; name: string; objective: string; agentic: boolean; workflows: WorkflowRef[]; evaluations: EvaluationRef[] }>
  frameworks: Array<{ key: string; name: string; touched: number; covered: number }>
}

/** Requirements covered out of the framework's active requirements. */
export interface TargetCoverage {
  key: string
  name: string
  active: number
  coveredAll: number
  coveredInstalled: number
}

export interface Bundle {
  id: string
  name: string
  for: string
  packs: Array<{ id: string; name: string; installed: boolean }>
  installedCount: number
  targets: TargetCoverage[]
}

export interface JourneySummary {
  key: string
  name: string
  pillar: string
  active: number
  coveredAll: number
  coveredInstalled: number
  contributingPacks: string[]
  type: string | null
  binding: string | null
  /** Workflows of installed packs that map to this framework, with their latest run status. */
  workflows: Array<{ id: string; name: string; stage: string; status: RunStatus | null }>
  /** How many of those workflows have a run waiting for a person. */
  waiting: number
}

export interface JourneyRequirement {
  key: string
  control: string
  title: string
  status: ReqStatus
  workflows: Array<{ id: string; name: string; relation: string; stage: string; pack: string; installed: boolean; latestRun: RunSummary | null }>
  evaluations: Array<{ id: string; name: string; engine: EngineStatus; pack: string; installed: boolean; result: ResultStatus | null; relation: string }>
}

export interface Journey {
  key: string
  name: string
  pillar: string
  version: string | null
  type: string | null
  binding: string | null
  status: string | null
  active: number
  coveredAll: number
  coveredInstalled: number
  groups: Array<{ name: string; requirements: JourneyRequirement[] }>
  steps: Array<{ pack: string; name: string; installed: boolean; newlyCovered: number; cumulative: number }>
}

export type ResultStatus = 'passed' | 'failed' | 'insufficient' | 'not_run'
/** How FairMind can run an evaluation on a system: call it, read its live runs, read the agent platform, or read uploaded files. */
export type RunWay = 'calls_system' | 'live_runs' | 'platform' | 'fairmind_data' | 'files'
/** Whether an evaluation is meant for the system's kind; unknown when the system has no kind yet. */
export type Fit = 'applies' | 'other' | 'unknown'
/** Read with ?system=: the evaluation's fit for that system and each way it runs, with whether that way is set up. */
export type EvaluationReadiness = 'ready' | 'input' | 'connection' | 'derived' | 'other'
export interface MethodReadiness {
  state: 'ready' | 'input' | 'connection'
  reason: string | null
  judge: 'required' | 'optional' | 'limited' | null
  missingTraceData?: boolean
  requiredUpload?: string
  needsProbeSource?: boolean
  needsSystemPrompt?: boolean
  oneOf?: string[]
}

export interface SystemFit {
  readiness?: EvaluationReadiness
  readinessReason?: string | null
  preferredWay?: RunWay | null
  methodReadiness?: Partial<Record<RunWay, MethodReadiness>>
  judgeStatus?: 'missing' | 'incomplete' | 'disabled' | 'unreadable' | 'untested' | 'failed' | 'tested' | 'server'
  canRun?: boolean
  fit?: Fit
  /** reason: why a set-up way still cannot run from here (a replay of live runs on a system the runner calls) */
  ways?: Array<{ way: RunWay; ready: boolean; reason?: string }>
}
/** Results FairMind reads for an evaluation: the organisation-wide status and the latest result per AI system. */
export interface EvaluationResults {
  status: ResultStatus
  /** How many systems are at each status: passed overall only when every system with a result passed. */
  counts?: Record<'passed' | 'failed' | 'insufficient', number>
  systems: Array<{ systemId: string; systemName: string; status: Exclude<ResultStatus, 'not_run'>; detail: string; evidenceId: string; at: string }>
  latestAt: string | null
}

export interface EvaluationRow extends SystemFit {
  id: string
  name: string
  measures: string
  metric: string
  threshold: string
  appliesTo: string
  pillar: string
  pattern: { id: string; name: string }
  pack: { id: string; name: string }
  engine: EngineStatus
  /** A run engine exists. Inputs and provider setup depend on the selected system. */
  runnable: boolean
  /** A result read from another measurement, without a standalone run engine. */
  derivedFrom?: 'fairness_test' | 'monitoring' | 'environmental_impact' | null
  /** A judge model reads this evaluation's verdicts, and no judge has been validated against labelled answers yet. */
  judgeNotValidated?: boolean
  codeLocation: string | null
  /** Every requirement the evaluation counts toward, strongest relation first. */
  tests: Array<{ key: string; framework: string; control: string; title: string; relation: string }>
  installed: boolean
  /** Null when FairMind does not record results for this evaluation yet. */
  results: EvaluationResults | null
}

export interface Step {
  execution?: 'input' | 'automatic' | 'decision'
  id: string
  kind: StepKind
  type: string | null
  title: string
  detail: string
  systems: string[]
  permission: string | null
  /** As the catalogue words it: "Yes", "No", or a condition such as "Yes for routine internal records". */
  runsWithoutApproval: string | null
  next: Array<{ to: string; label: string | null }>
  failure: string | null
  output: string | null
}

export interface Mapping {
  key: string
  framework: string
  control: string
  title: string
  relation: string
  note: string | null
}

export interface Workflow {
  id: string
  name: string
  /** The version new runs use: an organisation version like "org-3", else the catalogue version. */
  version: string
  catalogueVersion: string
  draft: { version: number; updatedAt: string } | null
  stage: string
  description: string
  packId: string
  pack: { id: string; name: string }
  installed: boolean
  pattern: { id: string; name: string }
  pillar: string
  commonControl: string | null
  autonomy: string
  gate: string | null
  gateConditions: string | null
  approver: string | null
  separationOfDuties: string | null
  externalWrite: boolean
  triggers: string[]
  mappings: Mapping[]
  evaluations: EvaluationRef[]
  steps: Step[]
  latestRun: RunSummary | null
}

export interface RunEvent {
  seq: number
  kind: string
  stepId: string | null
  payload: Record<string, unknown> | null
  prevHash: string | null
  hash: string
  createdAt: string
}

export interface Draft {
  workflowId: string
  version: number
  basedOn: string
  steps: Step[]
  /** Why it cannot be published yet; empty when it can. */
  problems: string[]
  updatedAt: string
  updatedBy: string | null
}

/** "org-3" reads as "Version 3"; the catalogue version as "Catalogue 2.3". */
export const versionName = (label: string) => (label.startsWith('org-') ? `Version ${label.slice(4)}` : `Catalogue ${label}`)

export interface Run extends RunSummary {
  /** The steps of the version this run follows, which may differ from the workflow's current ones. */
  steps: Step[]
  approval: { status: string; decisionNotes: string | null } | null
  /** Who recorded the step output now up for approval; deciding on your own proposal is allowed but recorded. */
  proposalBy: string | null
  finishedAt: string | null
  events: RunEvent[]
  chainValid: boolean
}

export interface Resource<T> {
  data: T | null
  loading: boolean
  error: string | null
  errorStatus?: number
  reload: () => void
}

type ResourceValue<T> = Omit<Resource<T>, 'reload'>
/** Resource state keyed by its request path, which carries the organisation and the record id. */
export type ResourceState<T> = EvaluationScopeState<ResourceValue<T>>

const pending = <T,>(path: string | null): ResourceValue<T> => ({ data: null, loading: path !== null, error: null })

/** What a path shows: its own state, or nothing (loading) while the state still belongs to another path. */
export const viewResource = <T,>(state: ResourceState<T>, path: string | null): ResourceValue<T> =>
  readEvaluationScopeState(state, path ?? '', pending<T>(path))

/** Fetch `path` into its own scope; a response that lands after the scope moved on is dropped. */
export async function loadResource<T>(
  get: (path: string) => Promise<ApiResponse<T>>,
  path: string,
  update: (next: (s: ResourceState<T>) => ResourceState<T>) => void,
) {
  update((s) => ({ scopeKey: path, value: s.scopeKey === path ? { ...s.value, loading: true } : pending<T>(path) }))
  const commit = (v: Partial<ResourceValue<T>>) =>
    update((s) => writeEvaluationScopeState(s, path, { data: s.value.data, error: null, ...v, loading: false }))
  try {
    const res = await get(path)
    commit(res.success && res.data !== undefined ? { data: res.data } : { error: res.error || res.message || 'Request failed', errorStatus: res.apiError?.status })
  } catch (e: unknown) {
    commit({ error: e instanceof Error ? e.message : 'Request failed' })
  }
}

/** GET a path; a null path stays idle. Reload keeps the old data on screen while it refetches; a new path never shows the previous one's. */
function useResource<T>(path: string | null): Resource<T> {
  const [state, setState] = useState<ResourceState<T>>(() => ({ scopeKey: path ?? '', value: pending<T>(path) }))
  const [tick, setTick] = useState(0)

  useEffect(() => {
    if (path === null) return
    let active = true
    void loadResource<T>((p) => apiClient.get<T>(p), path, (next) => {
      if (active) setState(next)
    })
    return () => {
      active = false
    }
  }, [path, tick])

  const reload = useCallback(() => setTick((t) => t + 1), [])
  return { ...viewResource(state, path), reload }
}

export const withOrg = (path: string, orgId: string) => `${path}${path.includes('?') ? '&' : '?'}org_id=${encodeURIComponent(orgId)}`

export function withRequiredOrg(path: string, orgId?: string | null) {
  if (!orgId?.trim()) throw new Error('Select an organisation to continue.')
  return withOrg(path, orgId)
}

/** A GET scoped to the organisation picked in the org switcher; waits while organisations load. */
export function useOrgResource<T>(path: string | null): Resource<T> {
  const { selectedOrg, isLoading } = useOrg()
  const res = useResource<T>(path && selectedOrg ? withOrg(path, selectedOrg.id) : null)
  if (path && !selectedOrg) {
    return isLoading
      ? { ...res, loading: true }
      : { ...res, loading: false, error: 'You are not in an organisation yet.' }
  }
  return res
}

export const useCatalogue = () => useOrgResource<Catalogue>(API_ENDPOINTS.packs.catalogue)
export const usePacks = () => useOrgResource<Pack[]>(API_ENDPOINTS.packs.list)
export const usePackDetail = (packId: string | undefined, system?: string) =>
  useOrgResource<PackDetail>(packId ? withPackSystem(API_ENDPOINTS.packs.detail(packId), system) : null)
/** Pack id -> name, from the pack list; an id with no match shows as itself. */
export function usePackNames() {
  const packs = usePacks()
  return useMemo(() => {
    const names = new Map((packs.data ?? []).map((p) => [p.id, p.name]))
    return (id: string) => names.get(id) ?? id
  }, [packs.data])
}
export const useBundles = () => useOrgResource<Bundle[]>(API_ENDPOINTS.packs.bundles)
export const useJourneys = (system?: string) => useOrgResource<JourneySummary[]>(withPackSystem(API_ENDPOINTS.packs.journeys, system))
/** With systemId, each evaluation's result is that system's own latest result, not the organisation-wide one. */
export const useJourney = (frameworkKey: string | undefined, systemId?: string) =>
  useOrgResource<Journey>(
    frameworkKey ? withPackSystem(API_ENDPOINTS.packs.journey(frameworkKey), systemId) : null,
  )
/** The evaluation catalogue; filters are optional and applied by the server. */
export function useEvaluations(filters: { pillar?: string; engine?: string; q?: string; system?: string } = {}, enabled = true) {
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(filters)) if (v) qs.set(k, v)
  const q = qs.toString()
  return useOrgResource<EvaluationRow[]>(enabled ? API_ENDPOINTS.packs.evaluations + (q ? `?${q}` : '') : null)
}
/** One published or draft version of a workflow, as listed by the versions endpoint. */
export interface WorkflowVersion {
  version: number
  label: string
  status: string
  basedOn: string | null
  createdBy: string | null
  publishedBy: string | null
  createdAt: string | null
  publishedAt: string | null
}

export const useWorkflow = (workflowId: string | undefined, system?: string) =>
  useOrgResource<Workflow>(workflowId ? withPackSystem(API_ENDPOINTS.packs.workflow(workflowId), system) : null)
/** Every version of a workflow, newest first. */
export const useWorkflowVersions = (workflowId: string | undefined) =>
  useOrgResource<WorkflowVersion[]>(workflowId ? API_ENDPOINTS.packs.workflowVersions(workflowId) : null)
export const useDraft = (workflowId: string | undefined) =>
  useOrgResource<Draft>(workflowId ? API_ENDPOINTS.packs.draft(workflowId) : null)
export const useRun = (runId: string | undefined) =>
  useOrgResource<Run>(runId ? API_ENDPOINTS.packs.run(runId) : null)
/** Every run of the organisation, newest first. */
export const useRuns = () => useOrgResource<RunSummary[]>(API_ENDPOINTS.packs.runs)
export const useWaitingRuns = () => useOrgResource<RunSummary[]>(`${API_ENDPOINTS.packs.runs}?status=waiting`)

/** A model provider the organisation can bring its own key for. */
export interface AIProviderOption {
  id: string
  name: string
  kind: 'anthropic' | 'openai' | 'cli'
  needs: Array<'baseUrl' | 'endpoint' | 'region'>
  key: 'required' | 'optional' | 'none'
  default_model: string
  model_hint: string
  lists_models: boolean
  docs: string
}

/** The organisation's saved provider. The key itself never comes back, only its last four characters. */
export interface AskAnswer {
  answer: string
  /** An OpenUI Lang program of FairMind widgets; empty when the answer is prose alone. */
  board?: string
  systems: Array<{ id: string; name: string; reason: string }>
  provider: string
  model: string
  systemsRead: number
  runsRead: number
  scope?: {
    exactCounts: boolean
    systemsTotal: number
    waitingRunsTotal: number
    systemsTruncated: boolean
    waitingRunsTruncated: boolean
  }
}

/** A board a person pinned from Ask FairMind: the question and the widget layout; figures are read live when it is drawn. */
export interface SavedBoard {
  id: string
  question: string
  board: string
  createdAt: string
}

export interface AIProviderConfig {
  provider: string
  providerName: string
  model: string
  baseUrl?: string
  endpoint?: string
  region?: string
  hasKey: boolean
  keyHint: string | null
  keyReadable: boolean
  enabled: boolean
  testedOk: boolean | null
  testedAt: string | null
  testMessage: string | null
  updatedAt: string
}

export interface AIProviderBody {
  provider: string
  model: string
  apiKey?: string
  baseUrl?: string
  endpoint?: string
  region?: string
  enabled: boolean
}

export interface AIProviderTest {
  ok: boolean
  message: string
  models: string[]
  latencyMs: number | null
}

export const useAIProviders = () => useOrgResource<AIProviderOption[]>(API_ENDPOINTS.packs.aiProviders)
export const useBoards = () => useOrgResource<{ boards: SavedBoard[] }>(API_ENDPOINTS.packs.boards)

export interface SharedViewRow {
  id: string
  question: string
  access: 'named' | 'link'
  seal: string
  sealedAt: string
  expiresAt: string
  revoked: boolean
  expired: boolean
  readers: { email: string; opens: number; lastOpenedAt: string | null }[]
}
export interface ShareViewBody {
  question: string
  board: string
  paths: string[]
  access: 'named' | 'link'
  emails: string[]
  days: 7 | 30 | 90
}
export const useSharedViews = () => useOrgResource<{ views: SharedViewRow[] }>(API_ENDPOINTS.packs.sharedViews)
export const useAIProvider = () => useOrgResource<{ config: AIProviderConfig | null }>(API_ENDPOINTS.packs.aiProvider)

/** An agent platform the organisation lets FairMind read for configuration audits. The key never comes back. */
export interface PlatformConnection {
  platform: string
  name: string
  docs: string
  connected: boolean
  keyHint?: string | null
  keyReadable?: boolean
  testedOk?: boolean | null
  testedAt?: string | null
  testMessage?: string | null
  updatedAt?: string
}

export interface PlatformTest {
  ok: boolean
  message: string
  counts: Record<string, number> | null
}

export const usePlatformConnections = () => useOrgResource<PlatformConnection[]>(API_ENDPOINTS.packs.platformConnections)

/** What an evaluation engine reads: one file per slot and optional settings, or, when `platform`, a platform connection. */
export interface EngineSpec extends SystemFit {
  id: string
  method: string
  slots: Array<{ name: string; label: string; help: string; kind: 'csv' | 'text' | 'json' | 'binary'; required: boolean }>
  params: Array<{ name: string; label: string; help: string; kind: 'text' | 'number' | 'json'; default: unknown; required: boolean; options?: string[] }>
  platform: boolean
  platformMethod: string
  judge: boolean
  /** The file run takes the organisation's model as judge (null when none is set). */
  fileJudge?: boolean
  /** '' reads uploaded files; 'target' calls the AI system under test; 'agent' calls FairMind's own agent. */
  live: '' | 'target' | 'agent'
  /** A second way to run the same evaluation, against the live system. */
  alternate?: EngineSpec | null
  /** It can read the system's live runs of the last week instead of uploaded files. */
  liveRuns?: boolean
  /** A rate-bounded behaviour test: limit in percent (null when agreed), probes a pass needs, and the 95% bound in percent each offered count shows with none failing. */
  sampling?: { limit: number | null; max: number; needed: number | null; bounds: Array<{ count: number; bound: number }> } | null
  /** With ?system=: the system's kind, null when not set. */
  kind?: string | null
  /** The engine that reads live runs when it is not this one (its settings differ from the upload's). */
  liveRunsEngine?: EngineSpec | null
  /** Slots a person may upload beside live runs, with help for the form. */
  liveRunsUploads?: Array<{ name: string; help: string }>
}

/** A behaviour test running in the background. */
export interface EvaluationJob {
  id: string
  evaluationId: string
  systemId: string
  status: 'running' | 'done' | 'failed'
  phase: string | null
  done: number
  total: number
  error: string | null
  evidenceId: string | null
  createdAt: string
  updatedAt: string
}

/** How FairMind calls an AI system for behaviour tests. The auth value never comes back, only a hint. */
export interface SystemTarget {
  kind: 'openai' | 'http'
  via?: 'runner'
  url: string
  model?: string
  systemPrompt?: string
  intendedUse?: string
  authHeader?: string
  requestTemplate?: string
  responsePath?: string
  hasAuth: boolean
  authHint: string | null
  authReadable: boolean
  testedOk: boolean | null
  testedAt: string | null
  testMessage: string | null
  updatedAt: string
}

export interface SystemTargetBody {
  kind: 'openai' | 'http'
  via: 'fairmind' | 'runner'
  url: string
  model: string
  systemPrompt: string
  intendedUse: string
  authHeader: string
  authValue?: string
  requestTemplate: string
  responsePath: string
}

export const useSystemTarget = (systemId: string | undefined) =>
  useOrgResource<{ target: SystemTarget | null }>(systemId ? API_ENDPOINTS.packs.systemTarget(systemId) : null)

export interface EngineRun {
  id: string
  evaluationId: string
  systemId: string
  systemName: string
  status: Exclude<ResultStatus, 'not_run'>
  summary: string
  metrics: Record<string, number | string | null>
  files: Record<string, string>
  source: 'upload' | 'connection' | 'traces'
  createdAt: string
  createdBy: string | null
  params?: Record<string, unknown>
  detail?: Array<Record<string, unknown>>
  detailTotal?: number
  judge?: { provider: string; model: string; sharesProviderWithSystem?: boolean | null }
  target?: { kind: string; url?: string }
  /** How the run measured; null on runs stored before provenance classes. */
  provenance?: { class: 'measured_live' | 'computed_from_upload'; modelJudged: boolean } | null
  /** Settings looser than the catalogue's: the run shows its result but proves nothing. */
  thresholdLoosened?: Array<{ param: string; value: number; catalogue: number | null }> | null
  /** A zero-tolerance check that read only part of the week's live runs: a pass proves nothing. */
  partialRead?: boolean
  /** A pass that rests on the organisation's model alone (system prompt clauses, tool scope): it does not close an open finding. */
  modelDecided?: boolean
  /** Flagged items a person must review before the run can pass (EV-DAT-02, EV-DAT-07, EV-DEV-03). */
  review?: {
    items: Array<{ item: string; label: string }>
    decisions?: Array<{ item: string; decision: string; note: string; by: string; at: string }>
    choices?: string[]
    state?: 'ready' | 'read_only' | 'superseded'
  } | null
  /** Set on the run that stores the verdict once every flagged item of the run it names was reviewed. */
  reviewOf?: string | null
}

/** One step of a live run, as the system's own code reported it. `rationale` is the reason it stated; FairMind does not check it. */
export interface TraceStep {
  id: string
  parentId: string | null
  kind: 'llm' | 'tool' | 'retrieval' | 'memory' | 'decision' | 'other'
  name: string
  input: unknown
  output: unknown
  rationale: string | null
  /** blocked: a guardrail stopped the call */
  status: 'running' | 'ok' | 'error' | 'blocked'
  error: string | null
  startedAt: string | null
  endedAt: string | null
}

export interface Trace {
  traceId: string
  name: string | null
  status: 'running' | 'ok' | 'error'
  input: unknown
  output: unknown
  rationale: string | null
  startedAt: string | null
  endedAt: string | null
  receivedAt: string
  truncated: boolean
  stepCount: number
  rationaleCoverage: number | null
  steps: TraceStep[]
  /** The run's latest explanation, from an Explanation quality run on live runs or a person's "Explain". */
  explanation?: TraceExplanation | null
  /** It has an input, a decision and a stated reason, so it can be explained. */
  explainable?: boolean
}

/** One fact's change of decision when hidden: 0 never changed it, 1 always did. */
export interface ExplainDriver { factor: string; value: string; score: number }
export interface ExplainEdit { factor: string; from: string; to: string; changed: number; of: number }

/** A recorded decision explained by replaying it on the model connection (EV-OVS-04 on live runs). */
export interface TraceExplanation {
  traceId: string
  decision: string
  reason: string
  verdict: 'held' | 'did not hold' | 'untested' | 'not reproducible' | 'error'
  baseline?: { same: number; of: number }
  drivers?: ExplainDriver[]
  named?: string[]
  topDriver?: string | null
  namedChange?: number | null
  otherChange?: number | null
  faithful?: boolean | null
  reasonCheck?: ExplainEdit
  flip?: ExplainEdit & { decision: string }
  replays?: number
  evidenceId?: string | null
  createdAt?: string
}

/** Decision steps per day by outcome, for the system file's Decisions card. */
export interface DecisionSummary {
  total: number
  withReason: number
  labels: string[]
  topLabel: string | null
  topShare: number | null
  priorTopShare: number | null
  priorTotal: number
  days: Array<{ date: string; total: number; byLabel: Record<string, number>; held: number; tested: number }>
  explained: { held: number; notHeld: number; notReproducible: number; untested: number }
}

/** Records: every system's Explanation quality runs on live runs, and the runs explained in the last 30 days. */
export interface ExplainedDecisions {
  systems: Array<{ systemId: string; name: string; runs: Array<{ evidenceId: string; status: EngineRun['status']; reasonHeldRate: number | null; faithfulness: number | null; createdAt: string }> }>
  totals: { systemsSending: number; explained: number; held: number; notHeld: number; notReproducible: number; scored: number; withFlip: number }
}

/** Live runs for the Watch drawer: runs per day, the last run, and the latest evaluations that read them. */
export interface LiveRunSummary {
  lastRunAt: string | null
  week: { runs: number; errors: number }
  days: Array<{ date: string; runs: number; errors: number }>
  evaluations: Array<{ evaluationId: string; evidenceId: string; status: EngineRun['status']; summary: string; metrics: Record<string, unknown>; createdAt: string }>
  /** None when the system sent no decision step in the last 28 days. */
  decisions?: DecisionSummary | null
}

export const useExplainedDecisions = () => useOrgResource<ExplainedDecisions>('/api/v1/packs/explained-decisions')

export const useTrace = (systemId: string | null, traceId: string | null) =>
  useOrgResource<{ trace: Trace }>(systemId && traceId ? `/api/v1/packs/ai-systems/${encodeURIComponent(systemId)}/traces/${encodeURIComponent(traceId)}` : null)

export const useEvaluation = (evaluationId: string | undefined, systemId?: string) =>
  useOrgResource<EvaluationRow>(evaluationId ? withPackSystem(API_ENDPOINTS.packs.evaluation(evaluationId), systemId) : null)
/** With systemId, the spec also says the system's kind, the evaluation's fit and which ways are set up. */
export const useEngine = (evaluationId: string | undefined, runnable: boolean, systemId?: string) =>
  useOrgResource<EngineSpec>(evaluationId && runnable ? withPackSystem(API_ENDPOINTS.packs.evaluationEngine(evaluationId), systemId) : null)
export const useEngineRuns = (evaluationId: string, systemId: string | undefined) =>
  useOrgResource<EngineRun[]>(systemId ? `${API_ENDPOINTS.packs.evaluationRuns(evaluationId)}?${new URLSearchParams({ system_id: systemId })}` : null)
export const useEngineRun = (runId: string | undefined, evaluationId: string, systemId: string | undefined) =>
  useOrgResource<EngineRun>(runId && systemId
    ? `${API_ENDPOINTS.packs.evaluationRun(runId)}?${new URLSearchParams({ system_id: systemId, evaluation_id: evaluationId })}`
    : null)

/** A step may be current again after it was completed in a previous round. */
export function workflowStepStatus(run: Run) {
  const completed = new Set(run.events.filter(e => e.kind === 'step.completed').map(e => e.stepId))
  return (id: string): 'current' | 'done' | 'next' =>
    run.currentStep === id ? 'current' : completed.has(id) ? 'done' : 'next'
}

export type WorkflowApproval = { runId: string; requestId: string }
export type WorkflowInput = { runId: string; stepId: string; eventSeq: number }

export interface MutationResult<T> {
  status?: number
  data: T | null
  error: string | null
}

async function mutate<T>(call: () => Promise<ApiResponse<T>>): Promise<MutationResult<T>> {
  try {
    const res = await call()
    if (res.success && res.data !== undefined) return { data: res.data, error: null }
    return { data: null, status: res.apiError?.status, error: res.error || res.message || 'Request failed' }
  } catch (e) {
    return { data: null, error: e instanceof Error ? e.message : 'Request failed' }
  }
}

/** Mutations for the selected organisation. Each returns the server's answer or its error; the caller then calls the page's reload. */
export function usePackActions() {
  const { selectedOrg } = useOrg()
  const orgId = selectedOrg?.id
  return useMemo(() => {
    const send = <T,>(path: string, call: (scoped: string) => Promise<ApiResponse<T>>): Promise<MutationResult<T>> =>
      orgId ? mutate<T>(() => call(withOrg(path, orgId))) : Promise.resolve({ data: null, error: 'Select an organisation first.' })
    return {
      installPack: (packId: string) => send<Pack>(API_ENDPOINTS.packs.install(packId), (p) => apiClient.post(p)),
      uninstallPack: (packId: string) => send<Pack>(API_ENDPOINTS.packs.install(packId), (p) => apiClient.delete(p)),
      installBundle: (bundleId: string) => send<Bundle>(API_ENDPOINTS.packs.installBundle(bundleId), (p) => apiClient.post(p)),
      installFramework: (frameworkKey: string) => send<{ installed: string[] }>(API_ENDPOINTS.packs.installFramework(frameworkKey), (p) => apiClient.post(p)),
      startRun: (workflowId: string, systemId?: string) =>
        send<Run>(API_ENDPOINTS.packs.startRun(workflowId), (p) => apiClient.post(p, systemId ? { system_id: systemId } : {})),
      decideRun: ({ runId, requestId }: WorkflowApproval, decision: Decision, notes?: string) =>
        send<Run>(API_ENDPOINTS.packs.decision(runId), (p) => apiClient.post(p, { approval_request_id: requestId, decision, ...(notes ? { notes } : {}) }, { enableRetry: false })),
      createDraft: (workflowId: string) => send<Draft>(API_ENDPOINTS.packs.draft(workflowId), (p) => apiClient.post(p)),
      saveDraft: (workflowId: string, steps: Step[]) => send<Draft>(API_ENDPOINTS.packs.draft(workflowId), (p) => apiClient.put(p, { steps })),
      discardDraft: (workflowId: string) => send<{ discarded: number }>(API_ENDPOINTS.packs.draft(workflowId), (p) => apiClient.delete(p)),
      publishDraft: (workflowId: string) => send<Workflow>(API_ENDPOINTS.packs.publishDraft(workflowId), (p) => apiClient.post(p)),
      // A draft 409 can also mean that the provider is unavailable. Allow manual input
      // only after confirming the same visit to the same step is still waiting.
      isCurrentInput: async ({ runId, stepId, eventSeq }: WorkflowInput) => {
        const { data } = await send<Run>(API_ENDPOINTS.packs.run(runId), (p) => apiClient.get(p, { cache: 'no-store' }))
        const head = data?.events?.at(-1)
        return data?.id === runId && data.chainValid && data.status === 'waiting' && data.waitingFor === 'input' &&
          data.currentStep === stepId && head?.kind === 'step.started' && head.stepId === stepId && head.seq === eventSeq
      },
      draftStep: ({ runId, stepId, eventSeq }: WorkflowInput) =>
        send<{ summary: string; route: string | null; mode: 'llm' | 'rules'; model?: string }>(
          API_ENDPOINTS.packs.stepDraft(runId, stepId), (p) => apiClient.post(p, { expected_event_seq: eventSeq }, { timeout: 90_000, enableRetry: false }),
        ),
      submitStepOutput: ({ runId, stepId, eventSeq }: WorkflowInput, summary: string, route?: string, details?: { draft_mode?: 'llm' | 'rules'; external_completed?: boolean; external_reference?: string }) =>
        send<Run>(API_ENDPOINTS.packs.stepOutput(runId, stepId), (p) => apiClient.post(p, { expected_event_seq: eventSeq, summary, ...(route ? { route } : {}), ...details }, { enableRetry: false })),
      runEvaluation: (evaluationId: string, form: FormData) =>
        send<EngineRun | { job: EvaluationJob }>(API_ENDPOINTS.packs.evaluationRuns(evaluationId), (p) => apiClient.post(p, form)),
      getJob: (jobId: string) => send<EvaluationJob>(API_ENDPOINTS.packs.evaluationJob(jobId), (p) => apiClient.get(p)),
      getRun: (runId: string, systemId: string, evaluationId: string) => send<EngineRun>(
        `${API_ENDPOINTS.packs.evaluationRun(runId)}?${new URLSearchParams({ system_id: systemId, evaluation_id: evaluationId })}`, (p) => apiClient.get(p)),
      reviewRunItem: (runId: string, item: string, decision: string, note: string) =>
        send<EngineRun>(`${API_ENDPOINTS.packs.evaluationRun(runId)}/reviews`, (p) => apiClient.post(p, { item, decision, note })),
      explainTrace: (systemId: string, traceId: string) =>
        send<{ explanation: TraceExplanation }>(`/api/v1/packs/ai-systems/${encodeURIComponent(systemId)}/traces/${encodeURIComponent(traceId)}/explain`, (p) => apiClient.post(p)),
      saveTarget: (systemId: string, body: SystemTargetBody) =>
        send<{ target: SystemTarget | null }>(API_ENDPOINTS.packs.systemTarget(systemId), (p) => apiClient.put(p, body)),
      deleteTarget: (systemId: string) => send<{ target: null }>(API_ENDPOINTS.packs.systemTarget(systemId), (p) => apiClient.delete(p)),
      // A cold endpoint can take a while; the server waits 60s for it (system_targets.TIMEOUT_S), past the client's 10s default.
      testTarget: (systemId: string) =>
        send<{ ok: boolean; message: string; answer: string; latencyMs: number | null }>(API_ENDPOINTS.packs.systemTargetTest(systemId), (p) => apiClient.post(p, undefined, { timeout: 75_000 })),
      runAgent: ({ runId, stepId, eventSeq }: WorkflowInput) =>
        send<Run>(API_ENDPOINTS.packs.agentStep(runId, stepId), (p) => apiClient.post(p, { expected_event_seq: eventSeq }, { enableRetry: false })),
      // The model can take a while; the server gives it 75s (llm.TIMEOUT_S), the client's 10s default would cut it off.
      ask: (question: string) => send<AskAnswer>(API_ENDPOINTS.packs.ask, (p) => apiClient.post(p, { question }, { timeout: 90_000 })),
      pinBoard: (question: string, board: string) => send<SavedBoard>(API_ENDPOINTS.packs.boards, (p) => apiClient.post(p, { question, board })),
      unpinBoard: (id: string) => send<{ deleted: string }>(API_ENDPOINTS.packs.board(id), (p) => apiClient.delete(p)),
      shareView: (body: ShareViewBody) =>
        send<{ id: string; link: string; expiresAt: string; sealedAt: string }>(API_ENDPOINTS.packs.sharedViews, (p) => apiClient.post(p, body, { timeout: 60_000, enableRetry: false })),
      revokeView: (id: string) => send<{ revoked: string }>(API_ENDPOINTS.packs.sharedView(id), (p) => apiClient.delete(p)),
      saveAIProvider: (body: AIProviderBody) =>
        send<{ config: AIProviderConfig | null }>(API_ENDPOINTS.packs.aiProvider, (p) => apiClient.put(p, body)),
      deleteAIProvider: () => send<{ config: null }>(API_ENDPOINTS.packs.aiProvider, (p) => apiClient.delete(p)),
      testAIProvider: (body: AIProviderBody) => send<AIProviderTest>(API_ENDPOINTS.packs.aiProviderTest, (p) => apiClient.post(p, body)),
      savePlatformConnection: (platform: string, apiKey: string) =>
        send<PlatformConnection>(API_ENDPOINTS.packs.platformConnection(platform), (p) => apiClient.put(p, { apiKey })),
      deletePlatformConnection: (platform: string) =>
        send<PlatformConnection>(API_ENDPOINTS.packs.platformConnection(platform), (p) => apiClient.delete(p)),
      testPlatformConnection: (platform: string) =>
        send<PlatformTest>(API_ENDPOINTS.packs.platformConnectionTest(platform), (p) => apiClient.post(p)),
    }
  }, [orgId])
}

/** Install, remove and bundle-install with one busy id and one failure message; `onDone` runs after every attempt so pages can reload. */
export function useInstaller(onDone: () => void) {
  const { installPack, uninstallPack, installBundle, installFramework } = usePackActions()
  const [busy, setBusy] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  async function run(id: string, call: () => Promise<MutationResult<unknown>>) {
    setBusy(id)
    setFailure(null)
    const res = await call()
    setBusy(null)
    if (res.error) setFailure(res.error)
    onDone()
  }
  return {
    busy,
    failure,
    pack: (id: string, remove = false) => run(id, () => (remove ? uninstallPack(id) : installPack(id))),
    bundle: (id: string) => run(id, () => installBundle(id)),
    framework: (key: string) => run(key, () => installFramework(key)),
  }
}
