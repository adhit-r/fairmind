'use client'

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { useOrg } from '@/context/OrgContext'
import { apiClient, type ApiResponse } from '@/lib/api/api-client'
import { useOrgResource, withOrg } from '@/lib/api/hooks/usePacks'
import type { DiscoveredAsset, IntegrationKind } from '@/lib/api/hooks/useIntegrations'

function unwrap<T>(res: ApiResponse<T>): T {
  if (res.success && res.data !== undefined) return res.data
  throw new Error(res.error || 'Request failed')
}

/* ------------------------------------------------------------------ Discovery review */

export function waitingHref(source: string | null, candidate?: string) {
  const query = new URLSearchParams({ view: 'found', show: 'waiting' })
  if (candidate) query.set('c', candidate)
  if (source) query.set('source', source)
  return `/discovery?${query}`
}

export type Strength = 'strong' | 'fair' | 'single'
export type Tier = 'low' | 'medium' | 'high' | 'critical'

export interface OwnerCheck {
  email: string
  sentAt: string
  expiresAt: string
  answeredAt: string | null
}

export interface OwnerAnswers {
  own: 'yes' | 'someone_else' | 'unknown'
  other_owner?: string | null
  purpose: string
  users: string
  data_in: string
  personal_data: boolean | null
  acts_without_person: boolean | null
  moves_money: boolean | null
  decides_about_people: boolean | null
  tools_allowed: string[] | null
  never_do: string
}

export interface ReachFact {
  key: string
  label: string
  value: 'yes' | 'no' | 'unknown'
  detail: string
  by: 'owner' | 'source' | null
}

export interface Candidate {
  id: string
  name: string
  kind: string
  strength: Strength
  sources: IntegrationKind[]
  sightings: number
  firstSeen: string
  lastSeen: string
  suggestedTier: Tier
  ownerCheck: OwnerCheck | null
  owners: { email: string; reasons: string[] }[]
}

export interface CandidateDetail extends Candidate {
  members: DiscoveredAsset[]
  checks: { type: 'name' | 'service' | 'repo' | 'resource' | 'person'; label: string; sources: IntegrationKind[] }[]
  reach: ReachFact[]
  tierReasons: string[]
  frameworks: string[]
  answers: OwnerAnswers | null
  mismatches: string[]
  tools: string[]
}

const D = '/api/v1/discovery'

function isCandidate(c: Candidate | null): c is Candidate {
  return !!c && typeof c.id === 'string' && !!c.id && typeof c.name === 'string' &&
    Number.isInteger(c.sightings) && c.sightings > 0 && ['low', 'medium', 'high', 'critical'].includes(c.suggestedTier) &&
    Array.isArray(c.sources) && Array.isArray(c.owners)
}

/** The navigation badge and the Discovery queue share one read of the merged candidates. */
export function useCandidateQueue() {
  const { data, loading, error, reload } = useOrgResource<Candidate[]>(`${D}/candidates`)
  const candidates = Array.isArray(data) && data.every(isCandidate) ? data : null
  return {
    candidates: error ? [] : candidates ?? [], loading, refresh: reload,
    error: error || (!loading && !candidates ? 'The candidate list was incomplete.' : null),
  }
}

export const CandidateQueueContext = createContext<ReturnType<typeof useCandidateQueue> | null>(null)

export function useCandidates() {
  const queue = useContext(CandidateQueueContext)
  if (!queue) throw new Error('Discovery requires the candidate queue from the dashboard.')
  return queue
}

export function useCandidate(id: string | null) {
  const { data, loading, error, errorStatus, reload } = useOrgResource<CandidateDetail>(id ? `${D}/candidates/${encodeURIComponent(id)}` : null)
  // A merged candidate may also be opened by one of its member sighting IDs.
  const matches = isCandidate(data) && Array.isArray(data.members) && data.members.length > 0 &&
    data.members.every((member) => member && typeof member.id === 'string') && (data.id === id || data.members.some((member) => member.id === id)) &&
    Array.isArray(data.checks) && Array.isArray(data.reach) && Array.isArray(data.tierReasons) && Array.isArray(data.frameworks) &&
    Array.isArray(data.mismatches) && Array.isArray(data.tools)
  return {
    detail: !error && matches ? data : null, loading, notFound: errorStatus === 404,
    error: error || (id && !loading && !matches ? 'The requested candidate and its sightings could not be verified.' : null), refresh: reload,
  }
}

function discoveryAction(path: string, orgId: string | null) {
  if (!orgId) throw new Error('Choose an organisation to review this candidate.')
  return withOrg(`${D}/${path}`, orgId)
}

export async function askOwner(id: string, email: string, orgId: string | null) {
  return unwrap(await apiClient.post<{ link: string; expiresAt: string; emailSent: boolean }>(discoveryAction(`candidates/${encodeURIComponent(id)}/ask`, orgId), { email }))
}

export interface Decision {
  decision: 'approve' | 'conditions' | 'retire'
  conditions: string[]
  review_days: 30 | 90 | 180
  risk_tier?: Tier
  owner?: string
}

export async function decide(id: string, body: Decision, orgId: string | null) {
  return unwrap(await apiClient.post<{ decision: string; systemId: string | null }>(discoveryAction(`candidates/${encodeURIComponent(id)}/decide`, orgId), body))
}

export async function linkCandidate(id: string, systemId: string, orgId: string | null) {
  return unwrap(await apiClient.post<{ decision: 'link'; systemId: string }>(discoveryAction(`candidates/${encodeURIComponent(id)}/link`, orgId), { system_id: systemId }))
}

export async function ignoreCandidate(id: string, orgId: string | null) {
  return unwrap(await apiClient.post<{ status: string }>(discoveryAction(`candidates/${encodeURIComponent(id)}/ignore`, orgId), {}))
}

export async function splitSighting(assetId: string, orgId: string | null) {
  return unwrap(await apiClient.post<{ split: string }>(discoveryAction(`assets/${encodeURIComponent(assetId)}/split`, orgId), {}))
}

/* ------------------------------------------------------------------ Shadow AI */

export type FindingType = 'personal_account' | 'leaver_key' | 'leaver_seat' | 'gateway_bypass' | 'not_allowed' | 'self_consent' | 'unregistered_mcp'
export type Confidence = 'possible' | 'likely' | 'confirmed'

export interface Finding {
  key: string
  type: FindingType
  title: string
  severity: 'critical' | 'high' | 'medium'
  confidence: Confidence
  subject: string
  evidence: { source: IntegrationKind; title: string; detail: string }[]
  verdict: string
  confirm?: string
  service?: string | null
  person?: string | null
  team?: string
  status: 'open' | 'expected'
  reason: string | null
  firstSeen: string
  lastSeen: string
  nudgedAt: string | null
  reviewedAt?: string | null
}

export interface ShadowSource {
  id: string
  name: string
  kind: string
  status: 'current' | 'never' | 'stale' | 'failed' | 'snapshot' | 'report' | 'unknown'
  lastSyncedAt: string | null
  lastAttemptAt: string | null
  lastObservedAt: string | null
  nextSyncAt: string | null
  lastContactAt?: string | null
  lastFactsAt?: string | null
  factsStale?: boolean
  disabledStep?: 'apps' | 'sso' | 'mcp'
  pendingStep?: 'apps' | 'sso' | 'mcp'
  directoryFailed?: boolean
}

interface ShadowInputs {
  proxyLogs: boolean
  okta: boolean
  entra: boolean
  gateway: boolean
  mcpRegistry: boolean
  people: number
  seatLists: string[]
  laptops: number
  observedKinds?: string[]
  laptopScript?: boolean
  browsers?: number
}

export type Stance = 'approved' | 'limited' | 'not_allowed' | 'not_reviewed'

export interface ShadowAI {
  unknownApps?: number
  findings: Finding[]
  resolved: { key: string; firstSeen: string; lastSeen: string }[]
  stories: Story[]
  map: {
    tools: { key: string; label: string; status: Stance; teams: string[] }[]
    teams: string[]
    cells: Record<string, Record<string, { company: number; personal: number; unapproved: number }>>
  }
  coverage: ShadowInputs & {
    approvedTools: number
    ssoTools: number
    blockedTools?: number
    sourceKinds: string[]
    sources?: ShadowSource[]
    current?: ShadowInputs
  }
}

export interface ToolStance {
  key: string
  label: string
  vendor: string
  category: string
  own?: boolean
  stance: { status: Exclude<Stance, 'not_reviewed'>; teams: string[]; sso_required: boolean; note: string | null; updatedAt: string; tenantIds?: string[] } | null
}

const S = '/api/v1/shadow-ai'

// Page actions and background refreshes update the same results as the navigation badge.
export const ShadowContext = createContext<ReturnType<typeof useShadowResults> | null>(null)

export function useShadowAI() {
  const results = useContext(ShadowContext)
  if (!results) throw new Error('Shadow AI requires the results from the dashboard.')
  return results
}

export function useShadowResults(onPage: boolean) {
  const { selectedOrg, isLoading } = useOrg()
  const orgId = selectedOrg?.id
  // A navigation count can be hours old. Require a new read on entry, while
  // keeping same-page results (and unsaved notes) mounted during polls.
  const scope = useMemo(() => ({ orgId, onPage }), [orgId, onPage])
  const active = useRef(scope)
  const [state, setState] = useState<{ scope: typeof scope; data: ShadowAI | null; error: string | null } | null>(null)
  const latest = useRef<Promise<ApiResponse<ShadowAI>> | null>(null)
  const refresh = useCallback(async () => {
    if (!orgId || active.current !== scope) return
    // A slow poll must not overwrite a later read after a review.
    const request = apiClient.get<ShadowAI>(withOrg(S, orgId))
    latest.current = request
    let result: ApiResponse<ShadowAI>
    try {
      result = await request
    } catch (e) {
      result = { success: false, error: e instanceof Error ? e.message : undefined }
    }
    if (request !== latest.current) return
    if (result.success && result.data) {
      setState({ scope, data: result.data, error: null })
    } else {
      const lostAccess = [401, 403, 404].includes(result.apiError?.status ?? 0)
      setState((previous) => ({
        scope,
        data: previous?.scope === scope && !lostAccess ? previous.data : null,
        error: result.error || 'Could not load Shadow AI',
      }))
    }
  }, [orgId, scope])
  useEffect(() => {
    active.current = scope
    void refresh()
    return () => { latest.current = null }
  }, [refresh, scope])
  if (!orgId) return { data: null, loading: isLoading, error: isLoading ? null : 'Choose an organisation to review Shadow AI.', refresh }
  if (state?.scope !== scope) return { data: null, loading: true, error: null, refresh }
  return { data: state.data, loading: false, error: state.error, refresh }
}

function shadowPath(path: string, orgId: string | null) {
  if (!orgId) throw new Error('Choose an organisation to review Shadow AI.')
  return withOrg(`${S}/${path}`, orgId)
}

export async function listTools(orgId: string | null) {
  return unwrap(await apiClient.get<ToolStance[]>(shadowPath('tools', orgId)))
}

export async function setToolStance(key: string, body: { status: Exclude<Stance, 'not_reviewed'> | null; teams: string[]; sso_required: boolean; tenant_ids?: string[] }, orgId: string | null) {
  return unwrap(await apiClient.put<{ key: string }>(shadowPath(`tools/${encodeURIComponent(key)}`, orgId), body))
}

/** An app or host the sources saw that FairMind's catalogue does not know but that looks like AI. */
export interface UnknownApp {
  key: string
  name: string
  kind: 'app' | 'host'
  reason: 'like' | 'category' | 'word' | 'vendor' | 'api' | 'host'
  like: { key: string; label: string; vendor: string } | null
  bundles: string[]
  versions: string[]
  publishers: string[]
  hosts: string[]
  sources: { source: string; laptops: number; kinds: string[]; requests: number }[]
  laptops: number
  people: number
  status: 'open' | 'not_ai'
  firstSeen: string
  lastSeen: string
  decidedBy: string | null
  decidedAt: string | null
}

export type UnknownDecision =
  | { action: 'count'; service_key?: string }
  | { action: 'add'; label: string; vendor: string; category: string; stance?: { status: Exclude<Stance, 'not_reviewed'>; teams: string[]; sso_required: boolean } }
  | { action: 'not_ai' | 'reopen' }

export async function listUnknownApps(orgId: string | null) {
  return unwrap(await apiClient.get<{ open: UnknownApp[]; notAi: UnknownApp[]; categories: string[] }>(shadowPath('unknown-apps', orgId)))
}

export async function decideUnknownApp(key: string, decision: UnknownDecision, orgId: string | null) {
  return unwrap(await apiClient.post<{ key: string; status: string; toolKey: string | null }>(shadowPath('unknown-apps/decide', orgId), { key, ...decision }))
}

export async function markExpected(key: string, reason: string, orgId: string | null) {
  return unwrap(await apiClient.post<{ status: string }>(shadowPath('findings/expected', orgId), { key, reason }))
}

export async function reopenFinding(key: string, orgId: string | null) {
  return unwrap(await apiClient.post<{ status: string }>(shadowPath('findings/reopen', orgId), { key }))
}

export async function nudgePerson(key: string, message: string, orgId: string | null) {
  return unwrap(await apiClient.post<{ sentTo: string }>(shadowPath('findings/nudge', orgId), { key, message }))
}

export interface EvidenceRow {
  service: string
  label: string
  vendor: string
  stance: Stance
  onLaptop: { laptops: string[]; sources: string[]; kinds: string[]; versions: string[] } | null
  traffic: { requests: number; sources: string[] } | null
  seat: { status: 'held' | 'none' | 'unknown'; source: string } | null
  signedIn?: { class: 'work' | 'personal'; laptops: string[]; browsers?: string[] } | null
}

export interface Evidence {
  person: string | null
  team: string | null
  laptops: { id: string; name: string; serial: string | null; sources: string[] }[]
  people: string[]
  rows: EvidenceRow[]
  models?: EdgeModel[]
}

export interface LaptopSummary {
  id: string
  name: string
  serial: string | null
  people: string[]
  team: string
  sources: string[]
  tools: { service: string; label: string; stance: Stance }[]
  flagged: number
  models?: number
}

/** Every AI tool for one person or one laptop, by kind of evidence. */
export function useEvidence(person: string | null, laptop: string | null) {
  const query = person ? `person=${encodeURIComponent(person)}` : laptop ? `laptop=${encodeURIComponent(laptop)}` : null
  return useOrgResource<Evidence>(query ? `${S}/evidence?${query}` : null)
}

export function useLaptops(query: string) {
  const { selectedOrg } = useOrg()
  const orgId = selectedOrg?.id ?? null
  const [data, setData] = useState<{ total: number; laptops: LaptopSummary[] } | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    if (!orgId) return
    let cancelled = false
    const t = setTimeout(() => {
      apiClient
        .get<{ total: number; laptops: LaptopSummary[] }>(withOrg(`${S}/laptops?q=${encodeURIComponent(query)}`, orgId))
        .then((res) => {
          if (cancelled) return
          setData(unwrap(res))
          setError(null)
        })
        .catch((e) => !cancelled && setError(e instanceof Error ? e.message : 'Could not load laptops'))
    }, 250)
    return () => {
      cancelled = true
      clearTimeout(t)
    }
  }, [orgId, query])
  return { data, error }
}

export interface Story {
  key: string
  service: string
  team: string
  title: string
  summary: string
  findingKeys: string[]
}

export interface Cited {
  text: string
  cites: number[]
}

/** FairMind's reading of a finding or story: the organisation's model explains the evidence and cites it. */
export interface Reading {
  paragraphs: Cited[]
  next_step: Cited | null
  nudge: string
  model: string | null
  createdAt: string
  stale: boolean
  evidence: { id: number; title: string; detail: string; source: string }[]
}

export async function getReading(key: string, orgId: string | null) {
  return unwrap(await apiClient.get<{ reading: Reading | null; modelConnected: boolean }>(shadowPath(`reading?key=${encodeURIComponent(key)}`, orgId)))
}

export async function writeReading(key: string, orgId: string | null) {
  return unwrap(await apiClient.post<{ reading: Reading; modelConnected: boolean }>(shadowPath('reading', orgId), { key }))
}

export interface ScriptStatus {
  connected: boolean
  domains: string[]
  hasToken: boolean
  laptops: number
  lastReportAt: string | null
}

export async function getScriptStatus(orgId: string | null) {
  return unwrap(await apiClient.get<ScriptStatus>(shadowPath('laptop-script', orgId)))
}

export async function setScriptDomains(domains: string, orgId: string | null) {
  return unwrap(await apiClient.put<ScriptStatus>(shadowPath('laptop-script', orgId), { domains }))
}

export async function newScriptToken(orgId: string | null) {
  return unwrap(await apiClient.post<{ token: string }>(shadowPath('laptop-script/token', orgId), {}))
}

export async function downloadScript(os: 'macos' | 'windows', orgId: string | null) {
  return unwrap(await apiClient.get<{ filename: string; script: string }>(shadowPath(`laptop-script/download?os=${os}`, orgId)))
}

export interface TenantRules {
  rules: { service: string; label: string; header: string; value: string; hosts: string[] }[]
  missing: { service: string; label: string; where: string }[]
}

export async function getTenantRules(orgId: string | null) {
  return unwrap(await apiClient.get<TenantRules>(shadowPath('tenant-rules', orgId)))
}

export interface EdgeModel {
  runtime: 'ollama' | 'lm_studio' | 'huggingface'
  name: string
  size: number
  laptop: string
  source: string
}

export interface AgentStatus {
  connected: boolean
  hasSecret: boolean
  laptops: number
  quiet: { name: string; lastSeen: string }[]
  problems: { name: string; problem: string }[]
  events: AgentEvent[]
  rules: Record<AgentRule, AgentAction>
  domains: string[]
  notifiers: number
  hasNotifierSecret: boolean
}

export type AgentRule = 'personal_account' | 'not_allowed_app' | 'unregistered_mcp' | 'model_added'
export type AgentAction = 'log' | 'tell_you' | 'tell_person' | 'tell_both'

export interface AgentEvent {
  laptop: string
  kind: 'app_started' | 'account' | 'mcp_started' | 'model_added'
  service: string | null
  user?: string | null
  app?: string
  server?: string
  name?: string
  rule?: AgentRule | null
  action?: AgentAction
  forPerson?: string
  shownAt?: string | null
  at: string
}

export async function setAgentRules(rules: Partial<Record<AgentRule, AgentAction>>, orgId: string | null) {
  return unwrap(await apiClient.put<AgentStatus>(shadowPath('agent/rules', orgId), { rules }))
}

export async function getAgent(orgId: string | null) {
  return unwrap(await apiClient.get<AgentStatus>(shadowPath('agent', orgId)))
}

export async function createAgent(orgId: string | null) {
  return unwrap(await apiClient.put<AgentStatus>(shadowPath('agent', orgId), {}))
}

export async function newAgentSecret(orgId: string | null) {
  return unwrap(await apiClient.post<{ secret: string }>(shadowPath('agent/secret', orgId), {}))
}

export async function agentSettings(os: 'macos' | 'windows', orgId: string | null) {
  return unwrap(await apiClient.get<{ filename: string; flags: string }>(shadowPath(`agent/settings?os=${os}`, orgId)))
}

export async function newNotifierSecret(orgId: string | null) {
  return unwrap(await apiClient.post<{ secret: string; config: string }>(shadowPath('agent/notifier-secret', orgId), {}))
}

/** The browser extension: whether it can be set up, browsers reporting, and the banner on AI sites. */
export type BrowserStatus = { ready: boolean; hasToken: boolean; banner: boolean; domains: string[]; browsers: number; lastReportAt: string | null }
export type BrowserSettings = { token: string; policy: Record<string, unknown>; googleAdmin: Record<string, unknown> }

export async function getBrowserStatus(orgId: string | null) {
  return unwrap(await apiClient.get<BrowserStatus>(shadowPath('browser-extension', orgId)))
}

export async function setBrowserBanner(banner: boolean, orgId: string | null) {
  return unwrap(await apiClient.put<BrowserStatus>(shadowPath('browser-extension', orgId), { banner }))
}

export async function newBrowserSettings(orgId: string | null) {
  return unwrap(await apiClient.post<BrowserSettings>(shadowPath('browser-extension/token', orgId), {}))
}
