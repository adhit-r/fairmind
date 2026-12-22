import { expect, test, type Page, type Request, type Route } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

test.beforeEach(async ({ page }) => installGridFixtures(page))

test('violations require a scoped, successful, complete read before showing an empty register', async ({ page }) => {
  let result: 'denied' | 'incomplete' | 'empty' = 'denied'
  await page.route('**/compliance/violations?**', async (route) => {
    expect(new URL(route.request().url()).searchParams.get('org_id')).toBe('org-1')
    if (result === 'denied') return route.fulfill({ status: 403, json: { detail: 'Read denied' } })
    if (result === 'incomplete') return route.fulfill({ json: { violations: [], total: 3 } })
    return route.fulfill({ json: { violations: [], total: 0 } })
  })
  await page.goto('/compliance-automation')
  await page.getByRole('button', { name: 'Violations', exact: true }).click()
  const error = page.getByRole('alert').filter({ hasText: 'Violations unavailable' })
  await expect(error).toContainText('Read denied')
  await expect(page.getByText('No recorded violations')).toHaveCount(0)
  result = 'incomplete'
  await error.getByRole('button', { name: 'Try again' }).click()
  await expect(error).toContainText('incomplete')
  result = 'empty'
  await error.getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByRole('heading', { name: 'No recorded violations' })).toBeVisible()
  await expect(page.getByText(/Grid org contains no records across all dates/)).toBeVisible()
})

test('automation summary drops earlier counts on refresh and unavailable lists offer retry', async ({ page }) => {
  let denied = false
  await page.route('**/compliance/status?**', (route) => denied
    ? route.fulfill({ status: 403, json: { detail: 'Summary denied' } })
    : route.fulfill({ json: { scheduler_running: true, active_schedules: 1, pending_jobs: 3, total_violations: 2, critical_violations: 1, reports_generated_today: 1 } }))
  await page.route('**/compliance/schedules?**', (route) => route.fulfill({ status: 403, json: { detail: 'Schedules denied' } }))
  await page.route('**/compliance/reports?**', (route) => route.fulfill({ status: 501, json: { detail: 'Report history is not stored yet.' } }))
  await page.goto('/compliance-automation')
  await expect(page.getByText('Scheduler Running', { exact: true })).toBeVisible()
  await expect(page.getByRole('alert').filter({ hasText: 'Schedules unavailable' })).toContainText('Schedules denied')
  await expect(page.getByText(/No schedules configured/)).toHaveCount(0)
  denied = true
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(page.getByText('Summary denied', { exact: true })).toBeVisible()
  await expect(page.getByText('Scheduler Running', { exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: 'Reports', exact: true }).click()
  await expect(page.getByRole('alert').filter({ hasText: 'Report history unavailable' })).toContainText('not stored yet', { timeout: 15000 })
  await expect(page.getByText('No reports recorded.')).toHaveCount(0)
})

const mappedFrameworks = ['EU_AI_ACT', 'ISO_IEC_42001', 'NIST_AI_RMF', 'IEEE_7000']
const legacySchedule = {
  id: 'legacy', framework: 'GDPR', frequency: 'weekly', recipients: ['owner@example.org'], is_active: true,
  created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z', next_run: '2026-10-05T00:00:00Z',
}
const unconfirmedFrameworks = 'Framework availability could not be confirmed.'
const noMappedFrameworks = 'No mapped frameworks are available for new schedules.'

function fulfillSchedules(
  route: Route,
  schedules: (typeof legacySchedule)[],
  metadata: { mapped_frameworks?: unknown } = { mapped_frameworks: mappedFrameworks },
) {
  return route.fulfill({ json: { schedules, total: schedules.length, offset: 0, limit: 25, ...metadata } })
}

function creationKey(request: Request) {
  expect(request.method()).toBe('POST')
  const key = request.headers()['idempotency-key']
  expect(key).toBeTruthy()
  return key
}

for (const { reason, metadata } of [
  { reason: 'missing', metadata: {} },
  { reason: 'unknown to this client', metadata: { mapped_frameworks: ['FUTURE_FRAMEWORK'] } },
  { reason: 'a non-array value', metadata: { mapped_frameworks: 'EU_AI_ACT' } },
  { reason: 'an array with invalid entries', metadata: { mapped_frameworks: ['EU_AI_ACT', 42] } },
]) {
  test(`compliance schedules remain visible but creation is disabled when framework metadata is ${reason}`, async ({ page }) => {
    let available = false
    await page.route('**/compliance/schedules?**', (route) => fulfillSchedules(route, [legacySchedule], available ? undefined : metadata))
    await page.goto('/compliance-automation')
    await expect(page.getByRole('heading', { name: 'GDPR' })).toBeVisible()
    const create = page.getByRole('button', { name: /new schedule/i })
    await expect(create).toBeDisabled()
    const warning = page.getByRole('alert').filter({ hasText: unconfirmedFrameworks })
    await expect(warning).toBeVisible()
    await expect(page.getByText(noMappedFrameworks)).toHaveCount(0)
    available = true
    await warning.getByRole('button', { name: 'Try again' }).click()
    await expect(create).toBeEnabled()
    await expect(warning).toHaveCount(0)
  })
}

test('compliance schedules show legacy records and restrict creation to mapped frameworks', async ({ page }) => {
  await page.route('**/compliance/schedules?**', (route) => fulfillSchedules(route, [legacySchedule]))
  await page.goto('/compliance-automation')
  await expect(page.getByRole('heading', { name: /GDPR/ })).toBeVisible()
  await expect(page.locator('a[href="/reports/schedules"]')).toHaveAccessibleName(/assurance/i)
  await expect(page.getByText(/^Not assessed/i).first()).toBeVisible()
  await page.getByRole('button', { name: /new schedule/i }).click()
  const framework = page.getByRole('combobox', { name: /framework/i })
  await expect(framework.locator('option')).toHaveCount(8)
  await expect(framework.locator('option:disabled')).toHaveCount(4)
  for (const value of mappedFrameworks) await expect(framework.locator(`option[value="${value}"]`)).toBeEnabled()
})

test('an empty compliance register does not invite creation without any mapped frameworks', async ({ page }) => {
  await page.route('**/compliance/schedules?**', (route) => fulfillSchedules(route, [], { mapped_frameworks: [] }))
  await page.goto('/compliance-automation')
  await expect(page.getByRole('button', { name: /new schedule/i })).toBeDisabled()
  await expect(page.getByText(noMappedFrameworks, { exact: true })).toBeVisible()
  await expect(page.getByText(unconfirmedFrameworks)).toHaveCount(0)
  await expect(page.getByText('No schedules configured.', { exact: true })).toBeVisible()
  await expect(page.getByText(/Create one to get started/)).toHaveCount(0)
})

test('a compliance schedule retries the same creation after reload and refreshes the list and active count', async ({ page }) => {
  const keys: string[] = []
  const schedules = [legacySchedule]
  await page.route('**/compliance/status?**', (route) => route.fulfill({ json: {
    scheduler_running: true, active_schedules: schedules.length, pending_jobs: 0, total_violations: 0,
    critical_violations: 0, reports_generated_today: 0,
  } }))
  await page.route('**/compliance/schedules?**', (route) => {
    const request = route.request()
    expect(new URL(request.url()).searchParams.get('org_id')).toBe('org-1')
    if (request.method() === 'GET') return fulfillSchedules(route, schedules)
    const key = creationKey(request)
    const body = request.postDataJSON()
    expect(body).toMatchObject({ framework: 'NIST_AI_RMF', frequency: 'weekly', recipients: ['owner@example.org'] })
    if (!keys.includes(key)) schedules.push({ ...legacySchedule, ...body, id: key })
    keys.push(key)
    // The server saved the row, but the first response never reached the browser.
    if (keys.length === 1) return route.fulfill({ status: 503, json: { detail: 'Response unavailable' } })
    return route.fulfill({ status: 201, json: schedules.find((s) => s.id === key) })
  })
  await page.goto('/compliance-automation')
  const active = page.locator('.fm-card').filter({ hasText: 'Active Schedules' })
  await expect(active).toContainText('1')
  const create = page.getByRole('button', { name: /create schedule/i })
  async function submit() {
    await page.getByRole('button', { name: /new schedule/i }).click()
    await page.getByRole('combobox', { name: /framework/i }).selectOption('NIST_AI_RMF')
    await page.getByLabel(/recipients/i).fill('owner@example.org')
    await create.click()
  }
  await submit()
  await expect(page.getByRole('alert').filter({ hasText: 'Retry with the same details' })).toBeVisible()
  expect(keys).toHaveLength(1)
  await page.reload()
  await submit()
  await expect(page.getByRole('button', { name: /new schedule/i })).toBeVisible()
  expect(keys).toHaveLength(2)
  expect(keys[1]).toBe(keys[0])
  await expect(active).toContainText('2')
  await expect(page.getByRole('heading', { name: /NIST/ })).toHaveCount(1)
  await submit()
  await expect(active).toContainText('3')
  await expect(page.getByRole('heading', { name: /NIST/ })).toHaveCount(2)
  expect(keys).toHaveLength(3)
  expect(keys[2]).not.toBe(keys[0])
})

test('a denied schedule request shows the permission error without advising a retry', async ({ page }) => {
  await page.route('**/compliance/schedules?**', (route) => route.request().method() === 'POST'
    ? route.fulfill({ status: 403, json: { detail: 'Editor role required' } })
    : fulfillSchedules(route, []))
  await page.goto('/compliance-automation')
  await page.getByRole('button', { name: /new schedule/i }).click()
  await page.getByRole('button', { name: /create schedule/i }).click()
  await expect(page.getByRole('alert').filter({ hasText: 'Editor role required' })).toBeVisible()
  await expect(page.getByText(/Retry with the same details/)).toHaveCount(0)
})

test('a deleted compliance schedule requires a fresh request and allows saving without email', async ({ page }) => {
  const keys: string[] = []
  const conflict = 'The original schedule was deleted. Start a new schedule.'
  const saved = { ...legacySchedule, id: 'new', framework: 'EU_AI_ACT', recipients: [] }
  await page.route('**/compliance/schedules?**', (route) => {
    const request = route.request()
    if (request.method() === 'GET') return fulfillSchedules(route, keys.length === 2 ? [saved] : [])
    const key = creationKey(request)
    expect(request.postDataJSON()).toMatchObject({ framework: 'EU_AI_ACT', frequency: 'weekly', recipients: [] })
    keys.push(key)
    if (keys.length === 1) return route.fulfill({ status: 409, json: { detail: conflict } })
    return route.fulfill({ status: 201, json: saved })
  })
  await page.goto('/compliance-automation')
  await page.getByRole('button', { name: /new schedule/i }).click()
  await page.getByRole('combobox', { name: /framework/i }).selectOption('EU_AI_ACT')
  const create = page.getByRole('button', { name: /create schedule/i })
  await create.click()
  await expect(page.getByRole('alert').filter({ hasText: conflict })).toBeVisible()
  await expect(page.getByText(/Retry with the same details/)).toHaveCount(0)
  expect(keys).toHaveLength(1)
  await create.click()
  await expect(page.getByRole('heading', { name: 'EU AI Act' })).toBeVisible()
  expect(keys).toHaveLength(2)
  expect(keys[1]).not.toBe(keys[0])
})

for (const path of ['/monitoring', '/environment?system=sys-b']) {
  test(`${path} retains an active registered system when its gate is missing or denied`, async ({ page }) => {
    let denied = false
    await page.route('**/estate/gates?**', (route) => denied
      ? route.fulfill({ status: 403, json: { detail: 'Gate access denied' } })
      : route.fulfill({ json: [{ systemId: 'sys-a', checks: [] }] }))
    await page.goto(path)
    const row = page.getByRole('listitem').filter({ has: page.getByRole('link', { name: 'Grid system B', exact: true }) })
    await expect(row).toContainText('Gate status unknown')
    await expect(row.getByRole('link', { name: 'Grid system B' })).toBeVisible()
    if (path.startsWith('/environment')) {
      await expect(row.getByRole('button', { name: 'Start an assessment' })).toBeVisible()
      await expect(page.getByText('Not counted in release decisions', { exact: true })).toHaveCount(0)
    }
    denied = true
    await page.reload()
    await expect(page.getByText('Gate access denied').first()).toBeVisible()
    await expect(row).toContainText('Gate status unknown')
    const counts = page.getByRole('list', { name: path.startsWith('/environment') ? /Environmental checks/ : /Monitoring across/ })
    await expect(counts.getByRole('listitem').filter({ hasText: path.startsWith('/environment') ? 'Fails' : 'Outside thresholds' })).toContainText('—')
  })
}

test('monitoring distinguishes the first snapshot from a drift comparison and separates scheduling paths', async ({ page }) => {
  const date = '2026-11-12T12:00:00Z'
  const sys = '/ai-governance/systems/sys-b'
  await page.route('**/api/v1/**', (route) => {
    const path = new URL(route.request().url()).pathname.split('/api/v1')[1]
    if (path === sys) return route.fulfill({ json: { id: 'sys-b', workspaceId: 'ws-1', name: 'Grid system B', owner: 'owner-b', riskTier: 'low', lifecycleStage: 'operate', metadata: {}, createdAt: date, updatedAt: date } })
    if (path === '/ai-governance/approval/system/sys-b') return route.fulfill({ json: { request: null, decisions: [] } })
    if (path === '/ai-governance/evidence/sys-b/summary') return route.fulfill({ status: 404, json: { detail: 'No evidence summary' } })
    if (path === '/ai-governance/dashboard/risk') return route.fulfill({ json: { risks: [], suggested: [], summary: { total: 0, open: 0, automated: 0, suggested: 0, bySeverity: { low: 0, medium: 0, high: 0, critical: 0 } } } })
    if (path === '/packs/ai-systems/sys-b/traces/summary') return route.fulfill({ json: null })
    if (path === sys + '/monitoring-runs') return route.fulfill({ json: ['first', 'second', 'third'].map((evidenceId) => ({
      evidenceId, attributes: [], createdAt: date, allChecksPass: true, driftStatus: 'unknown',
    })) })
    if (path === sys + '/monitoring-policy') return route.fulfill({ json: { cadenceHours: 24, driftWindow: 3 } })
    if (path === sys + '/autopilot') return route.fulfill({ json: {
      systemId: 'sys-b', mode: 'off', gate: { verdict: 'no_go', confidence: 0.2 }, steps: [], notes: [], sources: {}, events: [], canConnect: true,
    } })
    if (path.startsWith(sys + '/') || ['/ai-governance/remediation', '/ai-governance/reports'].includes(path)) return route.fulfill({ status: 404, json: { detail: 'No record' } })
    return route.fallback()
  })
  await page.goto('/monitoring')
  const row = page.getByRole('listitem').filter({ has: page.getByRole('link', { name: 'Grid system B', exact: true }) })
  await expect(row).toContainText('Drift unknown')
  await expect(row).not.toContainText('Stable')
  await expect(page.getByRole('link', { name: 'Schedule compliance reports' })).toHaveAttribute('href', '/compliance-automation')
  await row.getByRole('link', { name: 'Cadence and CI' }).click()
  const drawer = page.getByRole('dialog', { name: 'Monitoring and live runs' })
  // The first visit compiles the system page under next dev. Give navigation
  // its own budget while keeping the normal assertions for the fetched data.
  await expect(drawer).toBeVisible({ timeout: 15_000 })
  await expect(drawer.getByText(/Drift unknown/)).toBeVisible()
  await expect(drawer.getByLabel('Expected cadence')).toHaveValue('24')
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(drawer.getByRole('button', { name: 'Copy workflow' })).toBeInViewport()
  await expect(drawer).toBeInViewport({ ratio: 0.99 })
  // History and the workflow code scroll inside their own bounds.
  expect(await drawer.locator('pre').first().evaluate((el) => el.getBoundingClientRect().right)).toBeLessThanOrEqual(390)
  expect(await drawer.locator('.fm-sf-embed').evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
  // Changing the fragment keeps the same system page mounted.
  await page.goto(new URL('#operate', page.url()).href)
  await expect(page.getByRole('dialog', { name: 'Record a monitoring snapshot' })).toBeVisible()
  await page.goBack()
  await expect(drawer.getByLabel('Expected cadence')).toBeVisible()
  await page.setViewportSize({ width: 1280, height: 720 })
  await page.goto('/monitoring')
  await row.getByRole('link', { name: 'Set up Autopilot' }).click()
  await expect(page).toHaveURL(/systems\/sys-b\?stage=assess#autopilot$/)
  await expect(page.getByRole('textbox', { name: 'monitoring data URL' })).toBeVisible()
})

test('monitoring hides obsolete comparisons until a new snapshot uses the current baseline', async ({ page }) => {
  let comparison = 'baseline_changed'
  await page.route('**/systems/sys-b/monitoring-runs**', (route) => route.fulfill({ json: [{
    evidenceId: comparison === 'current' ? 'newer' : 'original',
    createdAt: '2026-11-12T12:00:00Z', allChecksPass: true, recordedDriftStatus: 'stable',
    driftStatus: comparison === 'current' ? 'stable' : 'unknown', comparisonStatus: comparison,
    overallPsi: 0.015, attributes: [{ attribute: 'gender', maxRateDrift: 0.029 }],
  }] }))
  const row = page.getByRole('listitem').filter({ has: page.getByRole('link', { name: 'Grid system B', exact: true }) })
  await page.goto('/monitoring')
  await expect(row).toContainText('Snapshot received')
  await expect(row).toContainText('Drift unknown · Baseline changed')
  await expect(row).toContainText('Record a new snapshot against the latest fairness test.')
  await expect(row).not.toContainText(/Stable|0\.015|0\.029/)
  comparison = 'current'
  await page.reload()
  await expect(row).toContainText('Stable against the baseline')
  await expect(row).toContainText('0.015')
  await expect(row).toContainText('0.029')
  comparison = 'stale'
  await page.reload()
  await expect(row).toContainText('Drift unknown · Snapshot stale')
  await expect(row).not.toContainText(/Stable|0\.015|0\.029/)
})

test('policy alerts only show a scoped empty result after retry succeeds', async ({ page }) => {
  let denied = true
  await page.route('**/policies/alerts', (route) => denied
    ? route.fulfill({ status: 403, json: { detail: 'Alerts denied' } })
    : route.fulfill({ json: [] }))
  await page.goto('/alerts')
  await expect(page.getByText('Alerts Unavailable', { exact: true })).toBeVisible()
  await expect(page.getByText(/No open policy alerts/)).toHaveCount(0)
  denied = false
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(page.getByText('No open policy alerts recorded for this organisation.')).toBeVisible()
})

test('review queue keeps available items, identifies missing feeds and distinguishes a filtered empty list', async ({ page }) => {
  let denied = true
  await page.route('**/plan?**', (route) => route.fulfill({ json: { exists: false, status: 'discovery' } }))
  await page.route('**/internal-audits/mine?**', (route) => route.fulfill({ json: { items: [] } }))
  await page.route('**/api/v1/tasks?**', (route) => route.fulfill({ json: { tasks: [] } }))
  await page.route('**/policies/alerts', (route) => denied
    ? route.fulfill({ status: 403, json: { detail: 'Alerts denied' } })
    : route.fulfill({ json: [] }))
  await page.route('**/runs?status=waiting**', (route) => route.fulfill({ json: [{ id: 'waiting-1', workflowName: 'Review rollout', waitingFor: 'input' }] }))
  await page.goto('/needs-you')
  await expect(page.getByText('Review rollout', { exact: true })).toBeVisible()
  await expect(page.getByText(/Policy alerts: Alerts denied/)).toBeVisible()
  await page.getByText('Policy alert', { exact: true }).click()
  await expect(page.getByText('Review queue incomplete', { exact: true })).toBeVisible()
  await expect(page.getByText('Nothing waits on you')).toHaveCount(0)
  denied = false
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByRole('heading', { name: 'No items match this filter' })).toBeVisible()
  await page.getByRole('button', { name: 'Show all types' }).click()
  await expect(page.getByText('Review rollout', { exact: true })).toBeVisible()
})

function routeShadowAI(page: Page, respond: (route: Route) => Promise<void>) {
  return page.route(/\/api\/v1\/shadow-ai(?:\?.*)?$/, (route) => {
    expect(new URL(route.request().url()).searchParams.get('org_id')).toBe('org-1')
    return respond(route)
  })
}

test('Shadow AI distinguishes a connected source with no data from an active check with no findings', async ({ page }) => {
  let synced = false
  let pendingStep: string | undefined
  let directoryFailed = false
  await routeShadowAI(page, (route) => route.fulfill({ json: {
    findings: [], resolved: [], map: { tools: [], teams: [], cells: {} },
    coverage: {
      sourceKinds: ['entra'], observedKinds: synced ? ['entra'] : [], entra: synced,
      sources: [{ id: 'work', kind: 'entra', name: 'Company directory', status: synced || pendingStep ? 'current' : 'never', pendingStep, directoryFailed }],
      current: { observedKinds: synced ? ['entra'] : [], entra: synced },
      proxyLogs: false, gateway: false, okta: false, mcpRegistry: false, people: 0,
      approvedTools: 0, blockedTools: 0, ssoTools: 0, laptops: 0, seatLists: [],
    },
  } }))
  await page.goto('/shadow-ai')
  await expect(page.getByText('No checks are running', { exact: true })).toBeVisible()
  await expect(page.getByText(/No open findings/)).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Review sources' })).toHaveAttribute('href', '/discovery?view=sources')
  pendingStep = 'apps'
  await page.reload()
  await expect(page.getByText(/Some steps still need a scan/)).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Coverage is incomplete' })).toBeVisible()
  pendingStep = undefined
  synced = true
  directoryFailed = true
  await page.reload()
  await expect(page.getByText(/Directory refresh failed/)).toBeVisible()
  await expect(page.getByText(/No open findings/)).toHaveCount(0)
  directoryFailed = false
  await page.reload()
  await expect(page.getByText('No open findings in active checks', { exact: true })).toBeVisible()
  await expect(page.getByText('This result covers 1 of 7 checks.', { exact: true })).toBeVisible()
})

test('Shadow AI separates overdue, failed, manual and unverified sources from current checks', async ({ page }) => {
  let legacy = false
  const success = '2026-01-02T08:30:00+05:30'
  await routeShadowAI(page, (route) => route.fulfill({ json: {
    findings: [], resolved: [], map: { tools: [], teams: [], cells: {} },
    coverage: {
      sourceKinds: ['entra', 'okta', 'proxy_logs'], observedKinds: ['entra', 'okta', 'proxy_logs'],
      entra: true, okta: true, proxyLogs: true, people: 2, ssoTools: 1, seatLists: [], laptops: 0,
      ...(!legacy && {
        sources: [
          { id: '1', kind: 'entra', name: 'Company directory', status: 'stale', lastSyncedAt: success, nextSyncAt: '2026-01-02T04:00:00Z' },
          { id: '2', kind: 'okta', name: 'SSO', status: 'failed', lastSyncedAt: success, lastAttemptAt: '2026-01-02T05:00:00Z' },
          { id: '3', kind: 'proxy_logs', name: 'Proxy export', status: 'snapshot', lastObservedAt: success },
        ],
        current: { observedKinds: [], entra: false, okta: false, proxyLogs: false, people: 0 },
      }),
    },
  } }))
  await page.goto('/shadow-ai')
  await expect(page.getByText('Coverage is incomplete', { exact: true })).toBeVisible()
  await expect(page.getByText(/No open findings/)).toHaveCount(0)
  await expect(page.getByText(/1 stale .*1 failed/)).toBeVisible()
  await page.getByRole('button', { name: 'Check source freshness' }).click()
  await expect(page.getByText('Stale', { exact: true })).toBeVisible()
  await expect(page.getByText('Last sync failed', { exact: true })).toBeVisible()
  await expect(page.getByText('Manual snapshot', { exact: true })).toBeVisible()
  await expect(page.getByText('Last successful sync 2026-01-02 03:00:00 UTC')).toHaveCount(2)
  await expect(page.getByText('Last observation 2026-01-02 03:00:00 UTC')).toBeVisible()
  await expect(page.getByText('Last attempt 2026-01-02 05:00:00 UTC')).toBeVisible()
  await expect(page.getByText('Next sync due 2026-01-02 04:00:00 UTC')).toBeVisible()
  await expect(page.getByText('Running on scheduled data.')).toHaveCount(0)
  await expect(page.getByText(/Stored evidence only/).first()).toBeVisible()
  await expect(page.getByRole('link', { name: 'Manage sources', exact: true })).toHaveAttribute('href', '/discovery?view=sources')
  await page.getByRole('button', { name: 'No longer seen' }).click()
  await expect(page.getByText(/Expired or missing data/)).toBeVisible()
  legacy = true
  await page.goto('/shadow-ai')
  await expect(page.getByText(/Freshness unavailable/)).toBeVisible()
  await expect(page.getByText(/No open findings/)).toHaveCount(0)
})

test('Shadow AI keeps drafts through failed and reordered polls, hides unverified coverage and clears results on access loss', async ({ page }) => {
  await page.clock.install()
  let status = 200
  let showFinding = false
  let prependUrgent = false
  const finding = {
    key: 'consent:demo', type: 'self_consent', title: 'Unapproved app consent', subject: 'Demo app',
    status: 'open', severity: 'medium', confidence: 'confirmed', evidence: [], verdict: 'Review the consent.',
    firstSeen: '2026-01-02T00:00:00Z', lastSeen: '2026-01-02T00:00:00Z',
  }
  await routeShadowAI(page, (route) => status !== 200
    ? route.fulfill({ status, json: { detail: status === 403 ? 'Access denied' : 'Try later' } })
    : route.fulfill({ json: {
      findings: prependUrgent
        ? [{ ...finding, key: 'consent:urgent', severity: 'high', title: 'New priority consent' }, finding]
        : showFinding ? [finding] : [],
      resolved: [], map: { tools: [], teams: [], cells: {} },
      coverage: {
        sourceKinds: ['entra'], observedKinds: ['entra'], entra: true, blockedTools: 0,
        sources: [{ id: 'work', kind: 'entra', name: 'Company directory', status: 'current' }],
        current: { observedKinds: ['entra'], entra: true },
      },
    } }))
  await page.goto('/shadow-ai')
  const warning = page.getByText('Shadow AI could not refresh', { exact: true })
  const active = page.getByRole('button', { name: /What it reads.*1 active/ })
  const retry = page.getByRole('button', { name: 'Try again', exact: true })
  const reason = page.getByLabel('Why it is expected')
  await expect(page.getByRole('heading', { name: 'No open findings in active checks' })).toBeVisible()
  status = 429
  await page.clock.fastForward(60_000)
  await expect(warning).toBeVisible()
  await expect(page.locator('#fm-main').getByText(/No open findings|current scheduled data|Scheduled coverage/)).toHaveCount(0)
  await expect(active).toHaveCount(0)

  status = 200
  showFinding = true
  await retry.click()
  await expect(active).toBeVisible()
  await reason.fill('Approved for the pilot')
  status = 429
  await page.clock.fastForward(60_000)
  await expect(warning).toBeVisible()
  await expect(reason).toHaveValue('Approved for the pilot')
  status = 200
  await retry.click()
  await expect(active).toBeVisible()
  await expect(reason).toHaveValue('Approved for the pilot')

  // A new high-priority finding must not move the reviewer off their draft.
  prependUrgent = true
  await page.clock.fastForward(60_000)
  await expect(page.getByRole('button', { name: /New priority consent/ })).toBeVisible()
  await expect(reason).toHaveValue('Approved for the pilot')
  await expect(page.getByRole('button', { name: /Unapproved app consent/ })).toHaveAttribute('aria-current', 'true')

  status = 403
  await page.clock.fastForward(60_000)
  await expect(page.getByRole('heading', { name: 'Shadow AI could not load' })).toBeVisible()
  await expect(page.getByText('Unapproved app consent')).toHaveCount(0)
  await expect(reason).toHaveCount(0)
  await expect(active).toHaveCount(0)
})

test('Shadow AI reads and reviews in the selected organisation and updates the navigation count', async ({ page }) => {
  // Grid fixtures save org-1. List it second so the default membership differs.
  await page.route('**/api/v1/organizations', (route) => route.fulfill({ json: {
    organizations: ['org-2', 'org-1'].map((id) => ({ id, name: id, slug: id, role: 'admin', owner_id: 'user-1' })),
  } }))
  let expected = false
  const requests: string[] = []
  await page.route(/\/api\/v1\/shadow-ai(?:[/?].*)?$/, (route) => {
    const request = route.request()
    const url = new URL(request.url())
    expect(url.searchParams.get('org_id')).toBe('org-1')
    requests.push(request.method() + ' ' + url.pathname.split('/shadow-ai')[1])
    if (url.pathname.endsWith('/findings/expected')) {
      expect(request.postDataJSON()).toEqual({ key: 'consent:test', reason: 'Approved exception' })
      expected = true
      return route.fulfill({ json: { status: 'expected' } })
    }
    if (url.pathname.endsWith('/reading')) return route.fulfill({ json: { reading: null, modelConnected: false } })
    return route.fulfill({ json: {
      findings: [{
        key: 'consent:test', type: 'self_consent', title: 'Test consent', subject: 'Test app',
        status: expected ? 'expected' : 'open', severity: 'medium', confidence: 'confirmed', evidence: [],
        verdict: 'Review the consent.', firstSeen: '2026-01-01T00:00:00Z', lastSeen: '2026-01-01T00:00:00Z',
      }],
      resolved: [], map: { tools: [], teams: [], cells: {} }, coverage: { sourceKinds: [], sources: [] },
    } })
  })
  await page.goto('/shadow-ai')
  const inventory = page.getByRole('navigation', { name: 'Inventory', exact: true })
  await expect(inventory).toContainText(/Shadow AI\s*1/)
  await expect(page.getByLabel('Organisation', { exact: true })).toHaveValue('org-1')
  await page.getByLabel('Why it is expected').fill('Approved exception')
  await page.getByRole('button', { name: 'Mark as expected', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Expected 1', exact: true })).toBeVisible()
  await expect(inventory).toContainText(/Shadow AI\s*0/)
  expect(requests).toContain('POST /findings/expected')
  expect(requests.filter((path) => path === 'GET ')).toHaveLength(2)
})

test('entering Shadow AI waits for a new read before showing coverage from the navigation cache', async ({ page }) => {
  let hold = false
  let release!: () => void
  const pending = new Promise<void>((resolve) => { release = resolve })
  await routeShadowAI(page, async (route) => {
    const delayed = hold
    if (delayed) await pending
    return route.fulfill({ json: {
      findings: [], resolved: [], map: { tools: [], teams: [], cells: {} },
      coverage: {
        sourceKinds: ['entra'], observedKinds: ['entra'], entra: true, blockedTools: 0,
        sources: [{ id: 'work', kind: 'entra', name: 'Directory', status: delayed ? 'stale' : 'current' }],
        current: { observedKinds: delayed ? [] : ['entra'], entra: !delayed },
      },
    } })
  })
  await page.goto('/discovery')
  const inventory = page.getByRole('navigation', { name: 'Inventory', exact: true })
  await expect(inventory).toContainText(/Shadow AI\s*0/)
  hold = true
  try {
    const request = page.waitForRequest((r) => new URL(r.url()).pathname.endsWith('/api/v1/shadow-ai'))
    await inventory.getByRole('link', { name: 'Shadow AI', exact: true }).click()
    await request
    await expect(page.getByRole('heading', { name: 'Shadow AI', exact: true })).toBeVisible()
    await expect(page.getByRole('heading', { name: /No open findings/ })).toHaveCount(0)
    await expect(page.getByRole('button', { name: /What it reads.*active/ })).toHaveCount(0)
  } finally {
    release()
  }
  await expect(page.getByRole('heading', { name: 'Coverage is incomplete' })).toBeVisible()
})
