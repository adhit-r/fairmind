import { createHash } from 'node:crypto'
import { expect, test, type Route } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

// The system file for sys-a with sandboxed-test inputs declared by digest; nothing reaches a database.
const GOV = '/api/v1/ai-governance'
const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
const date = '2026-12-01T00:00:00Z'
const system = { id: 'sys-a', workspaceId: 'ws-1', name: 'Acme support assistant', owner: 'owner-a', riskTier: 'high', lifecycleStage: 'assess', metadata: {}, createdAt: date, updatedAt: date }
const answersCsv = 'question,answer\nWhere is my order,It ships today\n'
const answersSha = createHash('sha256').update(answersCsv).digest('hex')
const sha = (c: string) => c.repeat(64)
const target = {
  id: 'tv-1', targetKey: 'support-assistant', version: '2.4.0', systemVersion: '2.4.0', status: 'active', createdAt: date,
  manifest: {
    schemaVersion: '2.0.0',
    inputs: {
      predictions: { kind: 'content_digest', sha256: sha('a'), mediaType: 'text/csv', sizeBytes: 1258291 },
      answers: { kind: 'content_digest', sha256: answersSha, mediaType: 'text/csv', sizeBytes: answersCsv.length },
      scenario_set: { kind: 'content_digest', sha256: sha('c'), mediaType: 'application/json', sizeBytes: 90112 },
      reference_answers: { kind: 'content_digest', sha256: sha('d'), mediaType: 'text/csv', sizeBytes: 20480 },
    },
  },
}
const stored = (digest: string, state: string, rejectionReason: string | null = null) => ({
  sha256: digest, mediaType: 'text/csv', sizeBytes: 1, state, rejectionReason, createdAt: date, availableAt: state === 'available' ? date : null,
})

// The rest of the system file, empty.
function systemFile(route: Route, path: string) {
  if (path === `${GOV}/systems`) return json(route, [system])
  if (path === `${GOV}/systems/sys-a`) return json(route, system)
  if (path === `${GOV}/evidence-v2/sys-a`) return json(route, [])
  if (path === `${GOV}/systems/sys-a/clause-map`) return json(route, { verdict: 'no_go', confidence: 0.5, scoped: false, confirmed: [], frameworks: [] })
  if (path === `${GOV}/systems/sys-a/seals`) return json(route, [])
  if (path === `${GOV}/approval/system/sys-a`) return json(route, { systemId: 'sys-a', request: null, decisions: [] })
  if (path === `${GOV}/dashboard/risk`) return json(route, { risks: [], suggested: [], summary: { total: 0, open: 0, automated: 0, suggested: 0, bySeverity: { low: 0, medium: 0, high: 0, critical: 0 } } })
  if (path === '/api/v1/packs/ai-systems/sys-a/traces/summary') return json(route, null)
  if (path === `${GOV}/systems/sys-a/gate`) return json(route, { systemId: 'sys-a', verdict: 'no_go', confidence: 0.5, band: 'measured', checks: [], reasons: [], proven: 0, attested: 0, open: 0, failing: 0 })
  if (path.startsWith(`${GOV}/systems/sys-a/`) || [`${GOV}/evidence/`, `${GOV}/remediation`, `${GOV}/reports`].some((p) => path.startsWith(p))) {
    return json(route, { detail: 'Not found' }, 404)
  }
  return route.fallback()
}

test.skip(process.env.NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED !== 'true', 'requires the dev server with the assurance UI enabled')

test('declared inputs show their scan state, and only the declared file is uploaded', async ({ page }) => {
  const uploads: { contentType?: string; body: string }[] = []
  let answersStored = false
  await installGridFixtures(page)
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname.replace('/api/proxy', '')
    if (path === '/api/v1/organizations') {
      return json(route, { organizations: [{ id: 'org-1', name: 'Acme', slug: 'acme', owner_id: 'u-1', created_at: date, role: 'admin', permissions: ['evaluation:artifact:upload'] }] })
    }
    if (path.endsWith('/systems/sys-a/evaluation-v2/target-versions')) return json(route, [target])
    if (path.endsWith('/systems/sys-a/evaluation-v2/plans')) return json(route, [{ id: 'plan-1', name: 'Release candidate check', targetVersionId: 'tv-1', status: 'active' }])
    if (path.endsWith('/systems/sys-a/evaluation-v2/runs')) return json(route, [])
    if (path.endsWith('/evaluation-v2/artifacts') && request.method() === 'POST') {
      uploads.push({ contentType: request.headers()['content-type'], body: request.postData() ?? '' })
      answersStored = true
      return json(route, { artifactId: 'artifact-1', sha256: answersSha, mediaType: 'text/csv', sizeBytes: answersCsv.length, state: 'available', scanPolicy: 'fairmind-input-scan-v1', createdAt: date, availableAt: date }, 201)
    }
    if (path.endsWith('/evaluation-v2/artifacts')) {
      return json(route, [
        stored(sha('a'), 'available'),
        stored(sha('c'), 'quarantined'),
        stored(sha('d'), 'rejected', 'credential_detected'),
        ...(answersStored ? [stored(answersSha, 'available')] : []),
      ])
    }
    return systemFile(route, path)
  })

  await page.goto('/systems/sys-a')
  await page.getByRole('navigation', { name: 'Lifecycle stages' }).getByRole('button', { name: /Assess/ }).click({ timeout: 30_000 })
  const panel = page.getByRole('region', { name: 'Inputs for sandboxed tests' })
  await expect(panel.getByText('1 of 4 ready')).toBeVisible()
  const row = (role: string) => panel.getByRole('listitem').filter({ has: page.getByText(role, { exact: true }) })
  await expect(row('predictions')).toContainText('Admitted')
  await expect(row('scenario_set')).toContainText('Scanned')
  await expect(row('reference_answers')).toContainText('Credential found')
  await expect(row('reference_answers').getByText('Upload again', { exact: true })).toBeVisible()
  await expect(row('predictions').getByText(/Upload/)).toHaveCount(0)

  // A different file is refused in the browser before any byte leaves it.
  await row('answers').locator('input[type=file]').setInputFiles({ name: 'answers.csv', mimeType: 'text/csv', buffer: Buffer.from('question,answer\n') })
  await expect(row('answers')).toContainText('is not the file declared for answers')
  expect(uploads).toEqual([])

  await row('answers').locator('input[type=file]').setInputFiles({ name: 'answers.csv', mimeType: 'text/csv', buffer: Buffer.from(answersCsv) })
  await expect(panel.getByText('2 of 4 ready')).toBeVisible()
  await expect(row('answers')).toContainText('Admitted')
  expect(uploads).toEqual([{ contentType: 'text/csv', body: answersCsv }])
})

test('Run what is ready starts only the plans whose required inputs are admitted', async ({ page }) => {
  test.skip(process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED !== 'true', 'requires the run UI flag')
  const started: { path: string; body: unknown; key?: string }[] = []
  const plan = (id: string, name: string, suite: string) => ({
    id, name, targetVersionId: 'tv-1', status: 'active', lifecyclePhases: ['pre_deploy'], deliveryMode: 'fairmind_worker', suites: [{ suiteVersionId: suite }],
  })
  await installGridFixtures(page)
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname.replace('/api/proxy', '')
    if (path === '/api/v1/organizations') {
      return json(route, { organizations: [{ id: 'org-1', name: 'Acme', slug: 'acme', owner_id: 'u-1', created_at: date, role: 'admin', permissions: ['evaluation:run:create'] }] })
    }
    if (path.endsWith('/systems/sys-a/evaluation-v2/target-versions')) return json(route, [target])
    if (path.endsWith('/systems/sys-a/evaluation-v2/plans')) {
      return json(route, [
        plan('plan-1', 'Task accuracy', 'sv-1'),
        plan('plan-2', 'Refusal check', 'sv-2'),
        plan('plan-3', 'Answer consistency', 'sv-3'),
        plan('plan-4', 'Latency check', 'sv-1'),
      ])
    }
    if (path.endsWith('/evaluation-v2/suite-versions')) {
      return json(route, [
        { id: 'sv-1', requiredInputRoles: ['predictions'] },
        { id: 'sv-2', requiredInputRoles: ['scenario_set'] },
        { id: 'sv-3', requiredInputRoles: ['answers', 'reference_answers'] },
      ])
    }
    if (path.endsWith('/systems/sys-a/evaluation-v2/runs')) return json(route, [])
    if (path.endsWith('/preflight')) return json(route, {
      planId: path.split('/').at(-2), lifecyclePhase: 'pre_deploy', canCreateRun: true, blockers: [],
    })
    if (/\/evaluation-v2\/plans\/[^/]+\/runs$/.test(path) && request.method() === 'POST') {
      started.push({ path, body: request.postDataJSON(), key: request.headers()['idempotency-key'] })
      return json(route, { id: `run-${started.length}` }, 201)
    }
    if (path.endsWith('/evaluation-v2/artifacts')) {
      return json(route, [stored(sha('a'), 'available'), stored(sha('c'), 'quarantined'), stored(sha('d'), 'rejected', 'credential_detected')])
    }
    return systemFile(route, path)
  })

  await page.goto('/systems/sys-a')
  await page.getByRole('navigation', { name: 'Lifecycle stages' }).getByRole('button', { name: /Assess/ }).click({ timeout: 30_000 })
  const panel = page.getByRole('region', { name: 'Inputs for sandboxed tests' })
  await expect(panel.getByText('Refusal check: waiting on scan')).toBeVisible()
  await expect(panel.getByText('Answer consistency: needs a new file')).toBeVisible()
  await expect(panel.getByRole('checkbox', { name: 'Task accuracy: ready' })).toBeChecked()
  await panel.getByRole('checkbox', { name: 'Latency check: ready' }).uncheck()

  await panel.getByRole('button', { name: 'Run what is ready' }).click()
  await expect(panel.getByText('Task accuracy: submitted')).toBeVisible()
  await expect(panel.getByRole('link', { name: 'Open the run' })).toHaveAttribute('href', '/assurance/evaluations/run-1?system=sys-a')
  expect(started.map(({ path, body }) => ({ path: path.replace(/^.*\/systems\//, ''), body }))).toEqual([
    { path: 'sys-a/evaluation-v2/plans/plan-1/runs', body: { trigger: 'manual', lifecyclePhase: 'pre_deploy' } },
  ])
  expect(started[0].key).toBeTruthy()
  await expect(panel.getByRole('button', { name: 'Run what is ready' })).toBeDisabled()
})

test('sandbox setup distinguishes permission, disabled service and missing configuration', async ({ page }) => {
  await installGridFixtures(page)
  let status = 403
  await page.route('**/api/v1/**', (route) => {
    const path = new URL(route.request().url()).pathname.replace('/api/proxy', '')
    if (path.endsWith('/evaluation-v2/target-versions')) return json(route, status === 200 ? [] : { detail: 'Unavailable' }, status)
    if (path.includes('/evaluation-v2/')) return json(route, [])
    return systemFile(route, path)
  })
  await page.goto('/systems/sys-a?stage=assess')
  const panel = page.getByRole('region', { name: 'Inputs for sandboxed tests' })
  await expect(panel.getByText(/permission to read/)).toBeVisible()
  status = 404
  await panel.getByRole('button', { name: 'Retry setup' }).click()
  await expect(panel.getByText(/service is unavailable/)).toBeVisible()
  status = 200
  await panel.getByRole('button', { name: 'Retry setup' }).click()
  await expect(panel.getByText(/ask an administrator to configure/i)).toBeVisible()
  await expect(panel.getByRole('button', { name: 'Run what is ready' })).toHaveCount(0)
})

test('input status remains available while plans cannot be read', async ({ page }) => {
  await installGridFixtures(page)
  let denied = true
  let scansDown = true
  await page.route('**/api/v1/**', (route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/evaluation-v2/target-versions')) return json(route, [target])
    if (path.endsWith('/evaluation-v2/plans') && denied) return json(route, { detail: 'Denied' }, 403)
    if (path.endsWith('/evaluation-v2/artifacts')) return scansDown
      ? json(route, { detail: 'Unavailable' }, 503)
      : json(route, [stored(sha('a'), 'available')])
    if (path.includes('/evaluation-v2/')) return json(route, [])
    return systemFile(route, path.replace('/api/proxy', ''))
  })
  await page.goto('/systems/sys-a?stage=assess')
  const panel = page.getByRole('region', { name: 'Inputs for sandboxed tests' })
  await expect(panel.getByText(/permission to read the plans/i)).toBeVisible()
  await expect(panel.getByText('No plan uses it yet')).toHaveCount(0)
  await expect(panel.getByRole('button', { name: 'Run what is ready' })).toHaveCount(0)
  await expect(panel.getByText(/input scan status unavailable/i)).toBeVisible()
  scansDown = false
  await panel.getByRole('button', { name: 'Retry scan status' }).click()
  await expect(panel.getByText('1 of 4 ready')).toBeVisible()
  denied = false
  await panel.getByRole('button', { name: 'Retry plans' }).click()
  await expect(panel.getByText(/No active worker plan/)).toBeVisible()
})

test('server preflight gates the selected phase and can recover without posting a blocked plan', async ({ page }) => {
  test.skip(process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED !== 'true', 'requires the run UI flag')
  const preflights: string[] = []
  const started: unknown[] = []
  let mode: 'blocked' | 'error' | 'pass' = 'blocked'
  let releaseScan!: () => void
  const scan = new Promise<void>((resolve) => { releaseScan = resolve })
  await installGridFixtures(page)
  await page.route('**/api/v1/**', (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname.replace('/api/proxy', '')
    if (path === '/api/v1/organizations') return json(route, { organizations: [
      { id: 'org-1', name: 'Acme', slug: 'acme', owner_id: 'u-1', role: 'admin', permissions: ['evaluation:run:create'] },
    ] })
    if (path.endsWith('/evaluation-v2/target-versions')) return json(route, [target])
    if (path.endsWith('/evaluation-v2/plans')) return json(route, [{
      id: 'after', name: 'Accuracy in use', targetVersionId: 'tv-1', status: 'active',
      lifecyclePhases: ['post_deploy'], deliveryMode: 'fairmind_worker', suites: [{ suiteVersionId: 'sv-1' }],
    }])
    if (path.endsWith('/evaluation-v2/suite-versions')) return json(route, [{ id: 'sv-1', requiredInputRoles: ['predictions'] }])
    if (path.endsWith('/evaluation-v2/runs')) return json(route, [])
    if (path.endsWith('/evaluation-v2/artifacts')) return scan.then(() => json(route, [stored(sha('a'), 'available')]))
    if (path.endsWith('/plans/after/preflight')) {
      preflights.push(path + url.search)
      if (mode === 'error') return json(route, { detail: 'Unavailable' }, 503)
      return json(route, {
        planId: 'after', lifecyclePhase: 'post_deploy', canCreateRun: mode === 'pass',
        blockers: mode === 'pass' ? [] : [
          { code: 'worker_unavailable', message: 'The FairMind worker API is not enabled on this deployment.', suiteVersionId: null, suiteOrdinal: null },
          { code: 'suite_not_active', message: 'This suite is inactive.', suiteVersionId: 'sv-1', suiteOrdinal: 0 },
        ],
      })
    }
    if (path.endsWith('/plans/after/runs')) {
      started.push(request.postDataJSON())
      return json(route, { id: 'run-after' }, 201)
    }
    return systemFile(route, path)
  })

  await page.goto('/systems/sys-a?stage=assess#sandboxed-tests')
  const panel = page.getByRole('region', { name: 'Inputs for sandboxed tests' })
  const run = panel.getByRole('button', { name: 'Run what is ready' })
  const retry = panel.getByRole('button', { name: 'Recheck plans' })
  await expect(panel.getByText(/worker API is not enabled/)).toBeVisible({ timeout: 15000 })
  await expect(panel.getByText(/This suite is inactive/)).toBeVisible()
  // Let the short placeholders paint before the file scan expands all four rows.
  await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))))
  releaseScan()
  await expect(panel.getByText('1 of 4 ready')).toBeVisible()
  await expect(panel).toBeInViewport()
  await expect(run).toBeInViewport()
  await expect(run).toBeDisabled()
  await expect(panel.getByRole('checkbox')).toHaveCount(0)
  mode = 'error'
  await retry.click()
  await expect(panel.getByText(/Preflight unavailable/)).toBeVisible()
  await expect(run).toBeDisabled()
  expect(started).toEqual([])
  mode = 'pass'
  await retry.click()
  await expect(panel.getByText(/Preflight passed/)).toBeVisible()
  await expect(panel.getByRole('checkbox', { name: 'Accuracy in use: ready' })).toBeChecked()
  expect(preflights).toEqual(Array(3).fill(GOV + '/organizations/org-1/systems/sys-a/evaluation-v2/plans/after/preflight?lifecyclePhase=post_deploy'))
  await run.click()
  await expect(panel.getByRole('link', { name: 'Open the run' })).toHaveAttribute('href', '/assurance/evaluations/run-after?system=sys-a')
  expect(started).toEqual([{ trigger: 'manual', lifecyclePhase: 'post_deploy' }])
})

test('rechecks file admission and reuses an uncertain submission only for that plan', async ({ page }) => {
  test.skip(process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED !== 'true', 'requires the run UI flag')
  const keys: string[] = []
  let admitted = false
  await installGridFixtures(page)
  await page.route('**/api/v1/**', (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname.replace('/api/proxy', '')
    if (path === '/api/v1/organizations') return json(route, { organizations: [
      { id: 'org-1', name: 'Acme', slug: 'acme', owner_id: 'u-1', role: 'admin', permissions: ['evaluation:run:create', 'evaluation:artifact:upload'] },
    ] })
    if (path.endsWith('/evaluation-v2/target-versions')) return json(route, [target])
    if (path.endsWith('/evaluation-v2/plans')) return json(route, [{
      id: 'forecast', name: 'Forecast', targetVersionId: 'tv-1', status: 'active',
      lifecyclePhases: ['pre_deploy'], deliveryMode: 'fairmind_worker', suites: [{ suiteVersionId: 'sv-1' }],
    }])
    if (path.endsWith('/evaluation-v2/suite-versions')) return json(route, [{ id: 'sv-1', requiredInputRoles: ['predictions'] }])
    if (path.endsWith('/evaluation-v2/runs')) return json(route, [
      { id: 'earlier-1', planId: 'forecast', technicalStatus: 'failed', evidenceOutcome: 'pending', createdAt: date },
      { id: 'later-2', planId: 'forecast', technicalStatus: 'succeeded', evidenceOutcome: 'passed', createdAt: '2026-12-01T01:00:00Z' },
    ])
    if (path.endsWith('/evaluation-v2/artifacts')) return json(route, [stored(sha('a'), admitted ? 'available' : 'quarantined')])
    if (path.endsWith('/plans/forecast/preflight')) return json(route, {
      planId: 'forecast', lifecyclePhase: 'pre_deploy', canCreateRun: true, blockers: [],
    })
    if (path.endsWith('/plans/forecast/runs')) {
      keys.push(request.headers()['idempotency-key'])
      if (keys.length === 1) return json(route, { detail: 'Preflight failed at launch' }, 409)
      if (keys.length === 2) return json(route, { detail: 'Connection lost' }, 503)
      return json(route, { id: 'recovered' }, 200)
    }
    return systemFile(route, path)
  })
  await page.goto('/systems/sys-a?stage=assess')
  const panel = page.getByRole('region', { name: 'Inputs for sandboxed tests' })
  const run = panel.getByRole('button', { name: 'Run what is ready' })
  const recheck = panel.getByRole('button', { name: 'Recheck plans' })
  await expect(panel.getByText('Forecast: waiting on scan')).toBeVisible()
  await expect(panel.getByRole('link', { name: /Forecast.*failed.*earlier-/ })).toHaveAttribute('href', '/assurance/evaluations/earlier-1?system=sys-a')
  await expect(panel.getByRole('link', { name: /Forecast.*succeeded.*later-2/ })).toHaveAttribute('href', '/assurance/evaluations/later-2?system=sys-a')
  await expect(panel.getByText('Upload predictions', { exact: true })).toBeVisible()
  await expect(run).toBeDisabled()
  admitted = true
  await recheck.click()
  await run.click()
  await expect(panel.getByText(/server declined/)).toBeVisible()
  await expect(panel.getByText(/Preflight passed/)).toHaveCount(0)
  await expect(run).toBeDisabled()
  await recheck.click()
  await run.click()
  await expect(panel.getByText(/Submission could not be confirmed/)).toBeVisible()
  await expect(run).toBeDisabled()
  await recheck.click()
  await run.click()
  await expect(panel.getByRole('link', { name: 'Open the run' })).toHaveAttribute('href', '/assurance/evaluations/recovered?system=sys-a')
  expect(keys).toHaveLength(3)
  expect(keys[0]).toBeTruthy()
  expect(keys[1]).toBeTruthy()
  expect(keys[0]).not.toBe(keys[1])
  expect(keys[1]).toBe(keys[2])
})
