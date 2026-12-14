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
