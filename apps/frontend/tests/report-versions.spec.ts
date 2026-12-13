import { expect, test, type Page, type Route } from '@playwright/test'

const aig = '/api/v1/ai-governance'
const assurance = `${aig}/reports/system-assurance`
const definitionId = 'definition-acme'
const currentId = 'report-v2'
const olderId = 'report-v1'
const system = { id: 'system-1', name: 'Acme claims triage', owner: 'Claims team', riskTier: 'high', lifecycleStage: 'govern', metadata: {} }
const framework = { assignmentId: 'assignment-1', versionId: 'fv-1', key: 'aiuc-1', name: 'AIUC-1', versionLabel: 'April 2026' }

function report(id: string, dateTo: string) {
  return {
    id, systemId: system.id, reportType: 'system-assurance', title: 'Acme monthly assurance', status: 'approved',
    revision: 'a'.repeat(64), sha256: 'a'.repeat(64), narrative: '', createdAt: '2026-08-01T14:00:00Z',
    approvedAt: '2026-08-02T10:00:00Z', approvedBy: 'reviewer@example.test',
    config: { templateVersion: 1, assignmentId: framework.assignmentId, frameworkVersionId: framework.versionId, frameworks: [framework.name], dateFrom: '2026-07-01', dateTo, timeZone: 'UTC', definitionId },
    data: { system, framework, period: { dateFrom: '2026-07-01', dateTo, timeZone: 'UTC' }, controls: [], evidence: [], limitations: [], coverage: { evidenceRuns: 0, controls: 0, excludedUnmappedRuns: 0, excludedUndatedRuns: 0 }, generatedAt: '2026-08-01T14:00:00Z' },
  }
}

const versions = [
  { id: currentId, number: 2, title: 'Acme monthly assurance', dateFrom: '2026-08-01', dateTo: '2026-08-31', evidenceAsOf: '2026-09-01T14:00:00Z', approvedBy: 'reviewer@example.test', approvedAt: '2026-09-02T10:00:00Z', current: true, counts: { controls: 4, evidence: 6, findings: 1 } },
  { id: olderId, number: 1, title: 'Acme monthly assurance', dateFrom: '2026-07-01', dateTo: '2026-07-31', evidenceAsOf: '2026-08-01T14:00:00Z', approvedBy: 'reviewer@example.test', approvedAt: '2026-08-02T10:00:00Z', current: false, counts: { controls: 4, evidence: 3, findings: 1 } },
]

function json(route: Route, data: unknown, status = 200) {
  return route.fulfill({ status, json: data })
}

async function install(page: Page, { viewer = false } = {}) {
  let deliveries = [
    { id: 'd-ok', recipient: 'auditor@acme.test', channel: 'email', status: 'delivered', reason: null, deliveredAt: '2026-09-02T11:00:00Z' },
    { id: 'd-bad', recipient: 'cfo@acme.test', channel: 'email', status: 'failed', reason: 'Email is not configured', deliveredAt: null },
  ]
  const retries: string[] = []
  const added: unknown[] = []
  const packCalls: string[] = []
  await page.addInitScript(() => {
    window.localStorage.setItem('access_token', 'playwright-report-token')
    window.localStorage.setItem('selected_org_id', 'org-1')
  })
  await page.route('**/api/proxy/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname.replace('/api/proxy', '')
    if (path === '/api/v1/auth/me') return json(route, { id: 'user-1', username: 'reviewer', email: 'reviewer@example.test' })
    if (path === '/api/v1/organizations') {
      return json(route, { organizations: [{ id: 'org-1', name: 'Acme', slug: 'acme', owner_id: 'o', created_at: '2026-01-01T00:00:00Z', role: viewer ? 'viewer' : 'admin', permissions: viewer ? ['model:read'] : ['model:read', 'model:write'] }] })
    }
    if (path === '/api/v1/shadow-ai') return json(route, { findings: [] })
    if (path === '/api/v1/whats-new') return json(route, { releases: [], seen: null, emails: false })
    if (path === '/api/v1/plan') return json(route, { status: 'discovery' })
    if (path === `${aig}/internal-audits/mine`) return json(route, { items: [] })
    if (path === `${aig}/systems`) return json(route, [system])
    if (path === `${aig}/reports/${currentId}`) return json(route, report(currentId, '2026-08-31'))
    if (path === `${assurance}/definitions/${definitionId}/versions`) return json(route, versions)
    if (path === `${assurance}/versions/${currentId}/deliveries`) {
      if (request.method() === 'POST') {
        const body = request.postDataJSON() as { email: string }
        added.push(body)
        deliveries = [...deliveries, { id: 'd-new', recipient: body.email, channel: 'email', status: 'delivered', reason: null, deliveredAt: '2026-09-03T09:00:00Z' }]
        return json(route, deliveries[deliveries.length - 1])
      }
      return json(route, deliveries)
    }
    if (path === `${assurance}/deliveries/d-bad/retry`) {
      retries.push('d-bad')
      deliveries = deliveries.map((d) => (d.id === 'd-bad' ? { ...d, status: 'delivered', reason: null, deliveredAt: '2026-09-03T08:00:00Z' } : d))
      return json(route, deliveries[1])
    }
    if (path === `${assurance}/versions/${currentId}/auditor-pack`) {
      packCalls.push(path)
      deliveries = [...deliveries, { id: 'd-pack', recipient: 'Auditor pack link', channel: 'auditor_pack', status: 'shared', reason: null, deliveredAt: null, packId: 'pack-1' } as never]
      return json(route, { delivery: deliveries[deliveries.length - 1], packId: 'pack-1', token: 'one-time-token', expiresAt: '2026-10-03T00:00:00Z' })
    }
    return json(route, { detail: `Unmocked ${path}` }, 404)
  })
  return { retries, added, packCalls }
}

test('shows the versions and each delivery status', async ({ page }) => {
  await install(page)
  await page.goto(`/reports/${definitionId}/versions/${currentId}`)
  await expect(page.getByRole('heading', { name: 'Acme monthly assurance' })).toBeVisible()
  await expect(page.getByText('Approved v2')).toBeVisible()
  await expect(page.getByLabel('Version address')).toContainText(`/reports/${definitionId}/versions/${currentId}`)
  await expect(page.getByText('Current', { exact: true })).toBeVisible()
  await expect(page.getByText('Superseded')).toBeVisible()
  await expect(page.getByText('Since v1: evidence runs 3 to 6.')).toBeVisible()
  await expect(page.getByText('auditor@acme.test')).toBeVisible()
  await expect(page.getByText(/Delivered .*2026/).first()).toBeVisible()
  await expect(page.getByText('Failed: Email is not configured')).toBeVisible()
})

test('retries a failed delivery and adds a recipient', async ({ page }) => {
  const calls = await install(page)
  await page.goto(`/reports/${definitionId}/versions/${currentId}`)
  await page.getByRole('button', { name: 'Retry' }).click()
  await expect(page.getByText('Failed: Email is not configured')).toHaveCount(0)
  expect(calls.retries).toEqual(['d-bad'])
  await page.getByLabel('Add a recipient').fill('legal@acme.test')
  await page.getByRole('button', { name: 'Send PDF' }).click()
  await expect(page.getByText('legal@acme.test')).toBeVisible()
  expect(calls.added).toEqual([{ email: 'legal@acme.test' }])
})

test('sends the version as an auditor pack and shows the link once', async ({ page }) => {
  const calls = await install(page)
  await page.goto(`/reports/${definitionId}/versions/${currentId}`)
  await page.getByRole('button', { name: 'Send as auditor pack' }).click()
  await expect(page.getByText('Auditor pack link', { exact: true }).first()).toBeVisible()
  await expect(page.getByText(/verify\/pack-1\?t=one-time-token/)).toBeVisible()
  await expect(page.getByText('Shared', { exact: true })).toBeVisible()
  expect(calls.packCalls).toHaveLength(1)
})

test('a viewer sees deliveries without send controls', async ({ page }) => {
  await install(page, { viewer: true })
  await page.goto(`/reports/${definitionId}/versions/${currentId}`)
  await expect(page.getByText('Failed: Email is not configured')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Retry' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Send as auditor pack' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Send PDF' })).toHaveCount(0)
})
