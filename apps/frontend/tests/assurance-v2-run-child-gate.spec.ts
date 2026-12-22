import { expect, test, type Page, type Route } from '@playwright/test'
import type { EvaluationRunV2 } from '../src/lib/api/hooks/useEvaluationWorkbenchV2'

async function fulfillJson(route: Route, body: unknown) {
  await route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
}

const scopedRun: EvaluationRunV2 = {
  id: 'run-1',
  organizationId: 'org-1',
  workspaceId: 'workspace-1',
  systemId: 'system-1',
  planId: 'plan-1',
  contractVersion: '2.0.0',
  trigger: 'manual',
  lifecyclePhase: 'pre_deploy',
  technicalStatus: 'succeeded',
  evidenceOutcome: 'passed_with_limitations',
  overallVerdict: 'review',
  layerVerdictsSchemaVersion: '1.0.0',
  layerVerdicts: {
    suites: { 'suite-execution-1': 'review' },
    modalities: {},
    components: {},
    riskDimensions: {},
  },
  suiteExecutions: [{
    id: 'suite-execution-1',
    suiteVersionId: 'suite-version-1',
    ownerScope: 'organization',
    ordinal: 1,
    technicalStatus: 'succeeded',
    evidenceResultStatus: 'passed_with_limitations',
    admissionStatus: 'verified',
    reviewStatus: 'accepted',
    freshnessStatus: 'stale',
    recordedFreshnessStatus: 'current',
    freshnessContractVersion: '1.0.0',
    freshnessEvaluatedAt: '2026-08-30T00:00:00Z',
    freshnessEffectiveAt: '2026-08-29T00:00:00Z',
    expiringAt: '2026-09-30T00:00:00Z',
    freshnessReasonCodes: ['signing_key_revoked'],
    decisionEvidenceEligible: false,
    evidenceTrust: {
      sourceType: 'external_provider',
      issuerKey: 'issuer:assurance-lab',
      signingKeyId: 'signing-key-1',
      signerKeyId: 'signer-key-1',
      signerAlgorithm: 'Ed25519',
      effectiveExpiresAt: '2026-09-30T00:00:00Z',
      reviewedBy: 'reviewer-1',
      reviewedAt: '2026-08-30T00:00:00Z',
      admissionReasons: ['signature verified'],
    },
    limitations: ['Protected-group coverage is incomplete.'],
    failureCode: null,
    failureMessage: null,
  }],
  decisionEvidenceCurrentlyEligible: false,
  envelopeId: 'envelope-1',
  envelope: {
    schemaVersion: '2.0.0',
    envelopeId: 'envelope-1',
    runId: 'run-1',
    organizationId: 'org-1',
    workspaceId: 'workspace-1',
    systemId: 'system-1',
    planId: 'plan-1',
    suites: [{
      suiteExecutionId: 'suite-execution-1',
      suiteVersionId: 'suite-version-1',
      ownerScope: 'organization',
    }],
  },
  envelopeHash: 'd'.repeat(64),
  verdictVersion: 0,
  requestedBy: 'user-1',
  startedAt: '2026-08-30T00:01:00Z',
  completedAt: '2026-08-30T00:02:00Z',
  failureCode: null,
  failureMessage: null,
  createdAt: '2026-08-30T00:00:00Z',
  updatedAt: '2026-08-30T00:02:00Z',
}

const longSuiteExecutionId = `suite-execution-${'a'.repeat(160)}`
const decidedLayeredRun: EvaluationRunV2 = {
  ...scopedRun,
  layerVerdicts: {
    suites: { [longSuiteExecutionId]: 'conditional' },
    modalities: { vision: 'blocked' },
    components: { model: 'approved' },
    riskDimensions: { security: 'review' },
  },
  suiteExecutions: [{
    ...scopedRun.suiteExecutions[0],
    id: longSuiteExecutionId,
    freshnessStatus: 'current',
    freshnessReasonCodes: [],
    decisionEvidenceEligible: true,
  }],
  decisionEvidenceCurrentlyEligible: true,
  envelope: {
    ...scopedRun.envelope,
    suites: [{
      ...scopedRun.envelope.suites[0],
      suiteExecutionId: longSuiteExecutionId,
    }],
  },
  verdictVersion: 1,
}

async function mockDashboardContext(
  page: Page,
  options: {
    run?: EvaluationRunV2
    v2Requests?: string[]
    jobs?: unknown
    permissions?: string[]
    posts?: { path: string; body: unknown; idempotencyKey?: string }[]
  } = {},
) {
  let resolveSystemResponse: (() => void) | undefined
  const systemResponseCompleted = new Promise<void>((resolve) => {
    resolveSystemResponse = resolve
  })

  await page.addInitScript(() => {
    window.localStorage.setItem('access_token', 'playwright-token')
    window.localStorage.setItem('selected_org_id', 'org-1')
    window.localStorage.setItem('fairmind:selected-ai-system', 'system-1')
  })
  await page.route('**/api/proxy/**', async (route) => {
    const path = new URL(route.request().url()).pathname.replace('/api/proxy', '')
    if (path.includes('/evaluation-v2/')) {
      options.v2Requests?.push(path)
      if (route.request().method() === 'POST') {
        options.posts?.push({
          path,
          body: route.request().postDataJSON(),
          idempotencyKey: route.request().headers()['idempotency-key'],
        })
        return route.fulfill({ status: 201, contentType: 'application/json', body: '{}' })
      }
      if (options.jobs && path.endsWith(`/runs/${options.run?.id}/jobs`)) {
        return fulfillJson(route, options.jobs)
      }
      if (options.run && path.endsWith(`/runs/${options.run.id}`)) {
        return fulfillJson(route, options.run)
      }
      if (options.run && path.endsWith('/runs')) {
        return fulfillJson(route, [options.run])
      }
      return fulfillJson(route, [])
    }
    if (path === '/api/v1/auth/me') {
      return fulfillJson(route, {
        id: 'user-1',
        username: 'reviewer',
        email: 'reviewer@acme.test',
      })
    }
    if (path === '/api/v1/organizations') {
      return fulfillJson(route, {
        organizations: [{
          id: 'org-1',
          name: 'Acme Assurance',
          slug: 'acme-assurance',
          owner_id: 'user-1',
          created_at: '2026-08-28T08:00:00Z',
          role: 'admin',
          permissions: options.permissions ?? [],
        }],
      })
    }
    if (path === '/api/v1/ai-governance/systems') {
      await fulfillJson(route, [{
        id: 'system-1',
        workspaceId: 'workspace-1',
        name: 'Decisioning Agent',
        owner: 'agent-team@acme.test',
        riskTier: 'high',
        lifecycleStage: 'assess',
        readiness: 42,
        metadata: { source: 'registry' },
      }])
      resolveSystemResponse?.()
      return
    }
    return fulfillJson(route, [])
  })

  return { systemResponseCompleted }
}

test('disabled run child gate renders no preview data and makes no v2 request', async ({ page }) => {
  test.skip(
    process.env.NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED !== 'true'
      || process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED === 'true',
    'requires the dev server with the assurance master enabled and run child disabled',
  )

  const v2Requests: string[] = []
  const { systemResponseCompleted } = await mockDashboardContext(page, { v2Requests })

  await page.goto('/assurance/evaluations/run-1')

  await expect(page.getByRole('heading', { name: 'Assurance run preview disabled' })).toBeVisible()
  await systemResponseCompleted
  // The run header names the active system even when the preview is disabled.
  await expect(page.getByRole('link', { name: 'System: Decisioning Agent' })).toHaveAttribute('href', '/systems/system-1')
  await expect(page.getByRole('region', { name: 'Evidence trust state' })).toHaveCount(0)
  expect(v2Requests).toEqual([])
})

test('a sandboxed run link never reads the default system for an invalid or ambiguous selection', async ({ page }) => {
  test.skip(
    process.env.NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED !== 'true'
      || process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED !== 'true',
    'requires the dev server with both assurance run preview gates enabled',
  )

  const v2Requests: string[] = []
  await mockDashboardContext(page, { run: scopedRun, v2Requests })
  const path = '/assurance/evaluations/run-1?system='
  for (const id of ['missing', '', '%20system-1', 'system-1&system=missing']) {
    await page.goto(path + id)
    await expect(page.getByText(/Evaluation link unavailable/)).toBeVisible()
    await expect(page.getByRole('link', { name: 'Back to Evaluation runs' })).toHaveAttribute('href', '/runs?tab=evaluations')
    await expect(page.getByRole('region', { name: 'Evidence trust state' })).toHaveCount(0)
  }
  expect(v2Requests).toEqual([])
  await page.goto(path + 'system-1')
  await expect(page.getByRole('region', { name: 'Evidence trust state' })).toBeVisible()
  expect(v2Requests).toContain('/api/v1/ai-governance/organizations/org-1/systems/system-1/evaluation-v2/runs/run-1')
})

test('enabled run child gate renders execution, evidence, and governance as separate axes', async ({ page }) => {
  test.skip(
    process.env.NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED !== 'true'
      || process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED !== 'true',
    'requires the dev server with both assurance run preview gates enabled',
  )

  await mockDashboardContext(page, { run: scopedRun })
  await page.goto('/assurance/evaluations/run-1')
  await expect(page.getByRole('link', { name: 'Back to Assess' })).toHaveAttribute('href', '/systems/system-1?stage=assess#sandboxed-tests')

  const panel = page.getByRole('region', { name: 'Evidence trust state' })
  await expect(panel.getByText('Execution status', { exact: true })).toBeVisible()
  await expect(panel.getByText('Succeeded', { exact: true })).toBeVisible()
  const evidenceAxis = panel.getByText('Evaluator evidence result', { exact: true }).locator('..')
  await expect(evidenceAxis).toBeVisible()
  await expect(evidenceAxis.getByText('Passed with limitations', { exact: true })).toBeVisible()
  const governanceAxis = panel.getByText('Governance verdict', { exact: true }).locator('..')
  await expect(governanceAxis).toBeVisible()
  await expect(governanceAxis.getByText('Review', { exact: true })).toBeVisible()

  await expect(panel).toContainText('The governance verdict above is the current run-level value; no reviewer decision version is recorded.')

  const metadata = panel.getByRole('table', { name: 'Suite evidence trust metadata' })
  const suiteRow = metadata.getByRole('row').nth(1)
  await expect(metadata.getByRole('columnheader', { name: 'Source', exact: true })).toBeVisible()
  await expect(suiteRow.getByRole('cell').nth(1).getByText('external_provider', { exact: true })).toBeVisible()
  await expect(metadata.getByRole('columnheader', { name: 'Evidence signer', exact: true })).toBeVisible()
  await expect(suiteRow.getByRole('cell').nth(3).getByText('signer-key-1 (Ed25519)', { exact: true })).toBeVisible()
  await expect(metadata.getByRole('columnheader', { name: 'Effective expiry', exact: true })).toBeVisible()
  await expect(suiteRow.getByRole('cell').nth(4)).toContainText('Sep 30, 2026')
  await expect(metadata.getByRole('columnheader', { name: 'Admission reasons', exact: true })).toBeVisible()
  await expect(suiteRow.getByRole('cell').nth(6).getByText('signature verified', { exact: true })).toBeVisible()
  await expect(metadata.getByRole('columnheader', { name: 'Freshness / invalidation reasons', exact: true })).toBeVisible()
  await expect(suiteRow.getByRole('cell').nth(7).getByText('Signing key revoked', { exact: true })).toBeVisible()
  await expect(metadata.getByRole('columnheader', { name: 'Admission', exact: true })).toBeVisible()
  await expect(suiteRow.getByRole('cell').nth(13).getByText('Verified', { exact: true })).toBeVisible()
  await expect(metadata.getByRole('columnheader', { name: 'Freshness', exact: true })).toBeVisible()
  await expect(suiteRow.getByRole('cell').nth(14).getByText('Stale', { exact: true })).toBeVisible()
  await expect(metadata.getByRole('columnheader', { name: 'Review', exact: true })).toBeVisible()
  await expect(suiteRow.getByRole('cell').nth(15).getByText('Accepted', { exact: true })).toBeVisible()
  await expect(metadata.getByRole('columnheader', { name: 'Limitations', exact: true })).toBeVisible()
  await expect(suiteRow.getByRole('cell').nth(16).getByText('Protected-group coverage is incomplete.', { exact: true })).toBeVisible()
})

test('enabled run child gate preserves every layered verdict and one overall reviewer verdict', async ({ page }) => {
  test.skip(
    process.env.NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED !== 'true'
      || process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED !== 'true',
    'requires the dev server with both assurance run preview gates enabled',
  )

  await page.setViewportSize({ width: 390, height: 844 })
  await mockDashboardContext(page, { run: decidedLayeredRun })
  await page.goto('/assurance/evaluations/run-1')

  const panel = page.getByRole('region', { name: 'Evidence trust state' })
  const layeredVerdicts = panel.getByRole('region', { name: 'Layered governance verdicts' })
  await expect(layeredVerdicts.getByRole('region', { name: 'Suite verdicts' }).getByText(longSuiteExecutionId, { exact: true })).toBeVisible()
  await expect(layeredVerdicts.getByRole('region', { name: 'Suite verdicts' })).toContainText('Conditional')
  await expect(layeredVerdicts.getByRole('region', { name: 'Modality verdicts' })).toContainText('Vision')
  await expect(layeredVerdicts.getByRole('region', { name: 'Modality verdicts' })).toContainText('Blocked')
  await expect(layeredVerdicts.getByRole('region', { name: 'Component verdicts' })).toContainText('Model')
  await expect(layeredVerdicts.getByRole('region', { name: 'Component verdicts' })).toContainText('Approved')
  await expect(layeredVerdicts.getByRole('region', { name: 'Risk dimension verdicts' })).toContainText('Security')
  await expect(layeredVerdicts.getByRole('region', { name: 'Risk dimension verdicts' })).toContainText('Review')
  await expect(layeredVerdicts).toContainText('The governance verdict above is the single overall reviewer verdict.')
  await expect(panel.getByText('Governance verdict', { exact: true })).toHaveCount(1)
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true)
})

const liveRun: EvaluationRunV2 = {
  ...scopedRun,
  technicalStatus: 'running',
  evidenceOutcome: 'pending',
  completedAt: null,
  suiteExecutions: [
    {
      ...scopedRun.suiteExecutions[0],
      ordinal: 0,
      technicalStatus: 'running',
      evidenceResultStatus: 'pending',
      admissionStatus: 'pending',
      evidenceTrust: null,
    },
    {
      ...scopedRun.suiteExecutions[0],
      id: 'suite-execution-2',
      ordinal: 1,
      technicalStatus: 'timed_out',
      evidenceResultStatus: 'unavailable',
      admissionStatus: 'pending',
      evidenceTrust: null,
      failureCode: 'worker_lease_expired',
      failureMessage: 'The evaluation worker lease expired.',
    },
  ],
  envelope: {
    ...scopedRun.envelope,
    suites: [
      { ...scopedRun.envelope.suites[0], suiteRef: 'fairmind/task-accuracy@1.0.0', inputRoles: ['predictions'] },
      { suiteExecutionId: 'suite-execution-2', suiteVersionId: 'suite-version-1', ownerScope: 'organization', suiteRef: 'fairmind/answer-consistency@1.0.0', inputRoles: [] },
    ],
  },
}

const now = Date.now()
const liveJobs = {
  runId: 'run-1',
  serverTime: new Date(now).toISOString(),
  suites: [
    {
      suiteExecutionId: 'suite-execution-1',
      attemptCount: 1,
      maxAttempts: 3,
      attempts: [{
        attemptNumber: 1,
        technicalStatus: 'running',
        workerType: 'fairmind_worker',
        leasedAt: new Date(now - 30_000).toISOString(),
        lastHeartbeatAt: new Date(now - 8_000).toISOString(),
        leaseExpiresAt: new Date(now + 47_000).toISOString(),
        startedAt: new Date(now - 25_000).toISOString(),
        completedAt: null,
        failureCode: null,
      }],
    },
    {
      suiteExecutionId: 'suite-execution-2',
      attemptCount: 1,
      maxAttempts: 3,
      attempts: [{
        attemptNumber: 1,
        technicalStatus: 'timed_out',
        workerType: 'fairmind_worker',
        leasedAt: new Date(now - 300_000).toISOString(),
        lastHeartbeatAt: new Date(now - 240_000).toISOString(),
        leaseExpiresAt: new Date(now - 180_000).toISOString(),
        startedAt: new Date(now - 290_000).toISOString(),
        completedAt: new Date(now - 170_000).toISOString(),
        failureCode: 'worker_lease_expired',
      }],
    },
  ],
  cancellations: [],
}

test('a live run shows each suite job, its attempts and lease, and cancels with a reason', async ({ page }) => {
  test.skip(
    process.env.NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED !== 'true'
      || process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED !== 'true',
    'requires the dev server with both assurance run preview gates enabled',
  )

  const posts: { path: string; body: unknown; idempotencyKey?: string }[] = []
  await mockDashboardContext(page, { run: liveRun, jobs: liveJobs, permissions: ['evaluation:run:cancel'], posts })
  await page.goto('/assurance/evaluations/run-1')

  const running = page.getByRole('region', { name: 'fairmind/task-accuracy@1.0.0' })
  await expect(running.getByLabel('1 of 3 attempts used')).toBeVisible()
  await expect(running).toContainText('s left')
  await expect(running).toContainText('predictions')
  const timedOut = page.getByRole('region', { name: 'fairmind/answer-consistency@1.0.0' })
  await expect(timedOut.getByText('Timed out', { exact: true })).toBeVisible()
  await expect(timedOut).toContainText('The evaluation worker lease expired.')
  await expect(timedOut.getByRole('button', { name: 'Cancel this suite' })).toHaveCount(0)

  await page.getByRole('button', { name: 'Cancel run' }).click()
  const dialog = page.getByRole('dialog', { name: 'Cancel' })
  await expect(dialog.getByRole('button', { name: 'Cancel run' })).toBeDisabled()
  await dialog.getByLabel('Reason, kept on the record').fill('Wrong system version picked')
  await dialog.getByRole('button', { name: 'Cancel run' }).click()
  await expect(dialog).toBeHidden()
  expect(posts).toHaveLength(1)
  expect(posts[0].path).toBe('/api/v1/ai-governance/organizations/org-1/workspaces/workspace-1/systems/system-1/evaluation-v2/runs/run-1/cancellations')
  expect(posts[0].body).toEqual({ scopeKind: 'run', reason: 'Wrong system version picked' })
  expect(posts[0].idempotencyKey).toBeTruthy()
})

test('without the cancel permission a live run offers no cancel control', async ({ page }) => {
  test.skip(
    process.env.NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED !== 'true'
      || process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED !== 'true',
    'requires the dev server with both assurance run preview gates enabled',
  )

  await mockDashboardContext(page, { run: liveRun, jobs: liveJobs })
  await page.goto('/assurance/evaluations/run-1')
  await expect(page.getByRole('region', { name: 'fairmind/task-accuracy@1.0.0' })).toBeVisible()
  await expect(page.getByRole('button', { name: /Cancel/ })).toHaveCount(0)
})

test.describe('live evaluation results', () => {
  test.skip(
    process.env.NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED !== 'true'
      || process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED !== 'true',
    'requires both assurance run preview gates',
  )

  test('distinguishes submission and a worker claim from the actual start', async ({ page }) => {
    await page.clock.install()
    const suite = liveRun.suiteExecutions[0]
    const job = liveJobs.suites[0]
    const run = {
      ...liveRun,
      suiteExecutions: [suite],
      envelope: { ...liveRun.envelope, suites: [liveRun.envelope.suites[0]] },
    }
    const options: Parameters<typeof mockDashboardContext>[1] = {
      run: { ...run, technicalStatus: 'queued', startedAt: null, suiteExecutions: [{ ...suite, technicalStatus: 'queued' }] },
      jobs: { ...liveJobs, suites: [{ ...job, attemptCount: 0, attempts: [] }] },
    }
    await mockDashboardContext(page, options)
    await page.goto('/assurance/evaluations/run-1?system=system-1')
    const status = page.getByRole('status', { name: 'Run status' })
    const started = page.getByText('Started', { exact: true })
    await expect(page.getByLabel('0 of 3 attempts used')).toBeVisible()
    await expect(status).toHaveText('Queued')
    await expect(page.getByText('Submitted', { exact: true })).toBeVisible()
    await expect(started).toHaveCount(0)

    options.run = { ...run, technicalStatus: 'leased', startedAt: null, suiteExecutions: [{ ...suite, technicalStatus: 'leased' }] }
    options.jobs = { ...liveJobs, suites: [{ ...job, attempts: [{ ...job.attempts[0], technicalStatus: 'leased', startedAt: null }] }] }
    await page.clock.fastForward(5_000)
    await expect(page.getByLabel('1 of 3 attempts used')).toBeVisible()
    await expect(status).toHaveText('Claimed')
    await expect(started).toHaveCount(0)

    options.run = run
    options.jobs = { ...liveJobs, suites: [job] }
    await page.clock.fastForward(5_000)
    await expect(status).toHaveText('Running')
    await expect(started).toBeVisible()
  })

  test('never switches a cancellation to a different suite when the selected suite finishes', async ({ page }) => {
    await page.clock.install()
    const posts: { path: string; body: unknown }[] = []
    const options = {
      run: {
        ...liveRun,
        suiteExecutions: [liveRun.suiteExecutions[0], { ...liveRun.suiteExecutions[0], id: 'suite-execution-2', ordinal: 1 }],
      },
      jobs: { ...liveJobs, suites: [liveJobs.suites[0], { ...liveJobs.suites[0], suiteExecutionId: 'suite-execution-2' }] },
      permissions: ['evaluation:run:cancel'],
      posts,
    }
    await mockDashboardContext(page, options)
    await page.goto('/assurance/evaluations/run-1?system=system-1')
    const second = page.getByRole('region', { name: 'fairmind/answer-consistency@1.0.0' })
    await expect(second.getByLabel('1 of 3 attempts used')).toBeVisible()
    await second.getByRole('button', { name: 'Cancel this suite' }).click()
    const dialog = page.getByRole('dialog', { name: 'Cancel' })
    const selected = dialog.getByRole('combobox', { name: 'Suite' })
    const submit = dialog.getByRole('button', { name: 'Cancel suite' })
    await expect(selected).toHaveValue('suite-execution-2')
    await dialog.getByLabel('Reason, kept on the record').fill('Wrong system version picked')
    await expect(submit).toBeEnabled()

    options.run = liveRun
    options.jobs = liveJobs
    await page.clock.fastForward(5_000)
    await expect(dialog.getByRole('status')).toContainText('The selected suite has finished')
    await expect(selected).toHaveValue('')
    await expect(submit).toBeDisabled()
    await dialog.locator('form').evaluate((form: HTMLFormElement) => form.requestSubmit())
    expect(posts).toHaveLength(0)
    await selected.selectOption('suite-execution-1')
    await submit.click()
    await expect(dialog).toBeHidden()
    expect(posts).toHaveLength(1)
    expect(posts[0].body).toEqual({ scopeKind: 'suite', suiteExecutionId: 'suite-execution-1', reason: 'Wrong system version picked' })
  })

  test('a slow run refresh finishes before another poll starts', async ({ page }) => {
    await page.clock.install()
    await mockDashboardContext(page, { run: liveRun, jobs: liveJobs })
    await page.goto('/assurance/evaluations/run-1?system=system-1')
    const suite = page.getByRole('region', { name: 'fairmind/task-accuracy@1.0.0' })
    await expect(suite.getByLabel('1 of 3 attempts used')).toBeVisible()

    let reads = 0
    let release!: () => void
    const pending = new Promise<void>((resolve) => { release = resolve })
    await page.route('**/evaluation-v2/runs/run-1', async (route) => {
      reads++
      await pending
      return fulfillJson(route, scopedRun)
    })
    try {
      await page.clock.fastForward(5_000)
      await expect.poll(() => reads).toBe(1)
      // Beyond the 5s poll interval, inside the 10s HTTP timeout.
      await page.clock.fastForward(6_000)
    } finally {
      release()
    }
    const evidence = page.getByRole('region', { name: 'Evidence trust state' })
    await expect(evidence.getByText('Succeeded', { exact: true })).toBeVisible()
    // The job endpoint still describes the previous active attempt.
    await expect(page.getByText('Heartbeat', { exact: true })).toHaveCount(0)
    await page.clock.fastForward(10_000)
    expect(reads).toBe(1)
  })

  test('rejects jobs from another run, retries and clears the result when access is lost', async ({ page }) => {
    await page.clock.install()
    await mockDashboardContext(page, { run: liveRun, jobs: liveJobs })
    await page.route('**/evaluation-v2/runs/run-1/jobs', (route) =>
      fulfillJson(route, { ...liveJobs, runId: 'another-run' }))
    await page.goto('/assurance/evaluations/run-1?system=system-1')
    const suite = page.getByRole('region', { name: 'fairmind/task-accuracy@1.0.0' })
    await expect(page.getByText(/Job details unavailable/)).toBeVisible()
    await expect(suite.getByLabel('1 of 3 attempts used')).toHaveCount(0)
    await page.unroute('**/evaluation-v2/runs/run-1/jobs')
    await page.getByRole('button', { name: 'Retry job details' }).click()
    await expect(suite.getByLabel('1 of 3 attempts used')).toBeVisible()
    await page.route('**/evaluation-v2/runs/run-1', (route) =>
      route.fulfill({ status: 403, json: { detail: 'Access denied' } }))
    await page.clock.fastForward(5_000)
    await expect(page.getByRole('heading', { name: 'Evaluation access denied' })).toBeVisible()
    await expect(suite).toHaveCount(0)
    await expect(page.getByRole('region', { name: 'Evidence trust state' })).toHaveCount(0)
  })
})
