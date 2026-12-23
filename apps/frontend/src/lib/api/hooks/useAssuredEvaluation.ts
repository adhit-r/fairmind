'use client'

import { z } from 'zod'

import { apiClient, type ApiError } from '../api-client'
import { API_ENDPOINTS } from '../endpoints'

const technicalStatus = z.enum([
  'awaiting_evidence', 'queued', 'leased', 'running', 'succeeded', 'failed', 'timed_out', 'cancelled',
])

const attemptSchema = z.strictObject({
  attemptNumber: z.number(),
  technicalStatus,
  workerType: z.string().nullable(),
  leasedAt: z.string(),
  lastHeartbeatAt: z.string(),
  leaseExpiresAt: z.string(),
  startedAt: z.string().nullable(),
  completedAt: z.string().nullable(),
  failureCode: z.string().nullable(),
})

const runJobsSchema = z.strictObject({
  runId: z.string(),
  serverTime: z.string(),
  suites: z.array(z.strictObject({
    suiteExecutionId: z.string(),
    attemptCount: z.number(),
    maxAttempts: z.number(),
    attempts: z.array(attemptSchema),
  })),
  cancellations: z.array(z.strictObject({
    scopeKind: z.enum(['run', 'suite']),
    suiteExecutionId: z.string().nullable(),
    requestedBy: z.string(),
    requestedAt: z.string(),
  })),
})

const targetVersionSchema = z.object({
  id: z.string(),
  targetKey: z.string(),
  version: z.string(),
  systemVersion: z.string(),
  status: z.enum(['active', 'superseded', 'retired']),
  createdAt: z.string(),
  manifest: z.object({
    inputs: z.record(z.string(), z.object({
      kind: z.literal('content_digest'),
      sha256: z.string(),
      mediaType: z.string().nullable().optional(),
      sizeBytes: z.number().nullable().optional(),
    })),
  }),
})

const lifecyclePhase = z.enum(['pre_deploy', 'realtime', 'post_deploy'])

const planSchema = z.object({
  id: z.string(),
  name: z.string(),
  targetVersionId: z.string(),
  status: z.enum(['draft', 'active', 'archived']),
  lifecyclePhases: z.array(lifecyclePhase).optional(),
  deliveryMode: z.string().optional(),
  suites: z.array(z.object({ suiteVersionId: z.string() })).optional(),
})

const planPreflightSchema = z.strictObject({
  planId: z.string().min(1),
  lifecyclePhase,
  canCreateRun: z.boolean(),
  blockers: z.array(z.strictObject({
    code: z.string().trim().min(1),
    message: z.string().trim().min(1),
    suiteVersionId: z.string().trim().min(1).nullable(),
    suiteOrdinal: z.number().int().nonnegative().nullable(),
  }).refine((blocker) => (blocker.suiteVersionId === null) === (blocker.suiteOrdinal === null))),
}).refine((result) => result.canCreateRun === (result.blockers.length === 0))

const suiteVersionSchema = z.object({
  id: z.string(),
  workerType: z.enum(['fairmind_worker', 'external_provider', 'imported_report']),
  requiredInputRoles: z.array(z.string()),
})

const runSummarySchema = z.object({
  id: z.string(),
  planId: z.string(),
  technicalStatus: technicalStatus,
  evidenceOutcome: z.string(),
  createdAt: z.string(),
})

const artifactStateSchema = z.strictObject({
  sha256: z.string(),
  mediaType: z.string(),
  sizeBytes: z.number(),
  state: z.enum(['quarantined', 'available', 'rejected']),
  rejectionReason: z.string().nullable(),
  createdAt: z.string(),
  availableAt: z.string().nullable(),
})

export type RunJobs = z.infer<typeof runJobsSchema>
export type SuiteAttempt = z.infer<typeof attemptSchema>
export type TargetVersion = z.infer<typeof targetVersionSchema>
export type SuiteInputs = z.infer<typeof suiteVersionSchema>
export type EvaluationPlanSummary = z.infer<typeof planSchema>
export type PlanPreflight = z.infer<typeof planPreflightSchema>
export type LifecyclePhase = z.infer<typeof lifecyclePhase>
export type EvaluationRunSummary = z.infer<typeof runSummarySchema>
export type ArtifactState = z.infer<typeof artifactStateSchema>

export class AssuredRequestError extends Error {
  constructor(readonly apiError: ApiError | undefined, fallback: string) {
    super(apiError?.message || fallback)
    this.name = 'AssuredRequestError'
  }
  get status() { return this.apiError?.status }
  get code() { return this.apiError?.code ?? this.apiError?.detailCode }
  get reasonCode() { return this.apiError?.reasonCode }
}

async function read<T>(endpoint: string, schema: z.ZodType<T>, fallback: string, options?: { enableRetry: boolean }): Promise<T> {
  const response = await apiClient.get<unknown>(endpoint, options)
  if (!response.success) throw new AssuredRequestError(response.apiError, fallback)
  return schema.parse(response.data)
}

export function fetchRunJobs(orgId: string, systemId: string, runId: string) {
  return read(API_ENDPOINTS.aiGovernance.evaluationV2RunJobs(orgId, systemId, runId), runJobsSchema,
    'Unable to load the run jobs.')
}

export function fetchTargetVersions(orgId: string, systemId: string) {
  return read(API_ENDPOINTS.aiGovernance.evaluationV2TargetVersions(orgId, systemId), z.array(targetVersionSchema),
    'Unable to load the system inputs.')
}

export function fetchPlans(orgId: string, systemId: string) {
  return read(API_ENDPOINTS.aiGovernance.evaluationV2Plans(orgId, systemId), z.array(planSchema),
    'Unable to load the evaluation plans.')
}

/** A plan's delivery mode alone does not identify which suites use the sandbox. */
export async function fetchSuiteInputs(orgId: string) {
  const suites = await read(API_ENDPOINTS.aiGovernance.evaluationV2SuiteVersions(orgId), z.array(suiteVersionSchema),
    'Unable to load the evaluation suites.')
  return new Map(suites.map((suite) => [suite.id, suite]))
}

/** Check the same plan and phase the server will revalidate when starting the run. */
export async function fetchPlanPreflight(orgId: string, systemId: string, planId: string, phase: LifecyclePhase): Promise<PlanPreflight> {
  const endpoint = API_ENDPOINTS.aiGovernance.evaluationV2PlanPreflight(orgId, systemId, planId)
  const response = await apiClient.get<unknown>(`${endpoint}?lifecyclePhase=${phase}`, { enableRetry: false })
  if (!response.success) throw new AssuredRequestError(response.apiError, 'Unable to check the evaluation plan.')
  const result = planPreflightSchema.safeParse(response.data)
  if (!result.success || result.data.planId !== planId || result.data.lifecyclePhase !== phase) {
    throw new AssuredRequestError(undefined, 'Could not verify the preflight result for this plan and phase.')
  }
  return result.data
}

/** Start a manual run of one plan; the server's preflight decides whether it may start. */
export async function startPlanRun(orgId: string, systemId: string, planId: string, phase: LifecyclePhase, idempotencyKey: string) {
  const response = await apiClient.post<unknown>(
    API_ENDPOINTS.aiGovernance.evaluationV2PlanRuns(orgId, systemId, planId),
    { trigger: 'manual', lifecyclePhase: phase },
    { headers: { 'Idempotency-Key': idempotencyKey } },
  )
  if (!response.success) throw new AssuredRequestError(response.apiError, 'The run did not start.')
  // The same checks apply to a 201 and an idempotent replay. Do not link
  // to a different run if the response cannot confirm this submission.
  return z.object({
    id: z.string().trim().min(1),
    organizationId: z.literal(orgId),
    systemId: z.literal(systemId),
    planId: z.literal(planId),
    lifecyclePhase: z.literal(phase),
    trigger: z.literal('manual'),
  }).parse(response.data)
}

export function fetchRunSummaries(orgId: string, systemId: string) {
  return read(API_ENDPOINTS.aiGovernance.evaluationV2Runs(orgId, systemId), z.array(runSummarySchema),
    'Unable to load the evaluation runs.')
}

export function lookupArtifacts(orgId: string, digests: string[]) {
  // The panel offers an explicit retry. Report scan failures immediately while plans load independently.
  const query = digests.map((digest) => `sha256=${encodeURIComponent(digest)}`).join('&')
  return read(`${API_ENDPOINTS.aiGovernance.evaluationV2Artifacts(orgId)}?${query}`, z.array(artifactStateSchema),
    'Unable to read the input scan state.', { enableRetry: false })
}

export async function cancelEvaluation(
  scope: { orgId: string; workspaceId: string; systemId: string; runId: string },
  body: { scopeKind: 'run' | 'suite'; suiteExecutionId?: string; reason: string },
) {
  const response = await apiClient.post<unknown>(
    API_ENDPOINTS.aiGovernance.evaluationV2Cancellations(scope.orgId, scope.workspaceId, scope.systemId, scope.runId),
    body,
    { headers: { 'Idempotency-Key': crypto.randomUUID() } },
  )
  if (!response.success) throw new AssuredRequestError(response.apiError, 'The cancellation was not recorded.')
}

const uploadSchema = z.object({
  sha256: z.string(),
  state: z.enum(['quarantined', 'available']),
})

export function isUploadMediaType(value: string) {
  return value === 'text/csv' || value === 'application/json'
}

/** Each digest is stored once per organization. A retry cannot change its media type. */
export async function uploadArtifact(orgId: string, file: File, declaredType: string | null) {
  const name = file.name.toLowerCase()
  const mediaType = name.endsWith('.json') ? 'application/json' : name.endsWith('.csv') ? 'text/csv' : file.type
  if (!isUploadMediaType(mediaType)) throw new Error('Choose a CSV or JSON file.')
  if (declaredType !== null && mediaType !== declaredType) {
    throw new Error(`This input requires ${declaredType}. Check the file format before uploading.`)
  }
  const response = await apiClient.post<unknown>(
    API_ENDPOINTS.aiGovernance.evaluationV2Artifacts(orgId),
    file,
    { headers: { 'Content-Type': mediaType }, timeout: 60_000 },
  )
  if (!response.success) throw new AssuredRequestError(response.apiError, 'The upload did not finish.')
  return uploadSchema.parse(response.data)
}

export async function sha256Hex(file: Blob): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer())
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('')
}
