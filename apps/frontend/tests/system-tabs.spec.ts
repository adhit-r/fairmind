import { expect, test, type Route } from '@playwright/test'
import { GRID_FW, installGridFixtures, layoutFacts } from './grid-fixtures'

// The system file for sys-a, answered here on top of the grid fixtures; nothing reaches a database.
const GOV = '/api/v1/ai-governance'
const json = (route: Route, body: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
const systemId = 'sys-a'
const systemName = 'COMPAS recidivism risk score'
const originalEvidence = 'ev-failed-fairness'
const laterEvidence = 'ev-later-fairness'
const evidenceTitle = 'Fairness test on race, sex, age_cat (6172 rows)'
const date = '2026-11-01T00:00:00Z'
const evaluationId = 'EV-FAI-01'
const retestId = 'run-retest'
const system = { id: systemId, workspaceId: 'ws-1', name: systemName, owner: 'owner-a', riskTier: 'high', lifecycleStage: 'govern', metadata: {}, createdAt: date, updatedAt: date }
const otherSystem = { ...system, id: 'sys-b', name: 'Grid system B', owner: 'owner-b' }
const evidence = {
  id: originalEvidence, systemId, type: 'fairness_test', title: evidenceTitle, source: 'test', status: 'collected', uploadedBy: 'reviewer',
  capturedAt: date, timestamp: date, confidence: 0.9, metadata: {}, tags: ['fairness'], folder: 'tests', linkedEntityCount: 0, linkedEntities: [],
  content: { attributes: [{ attribute: 'race', checks: { disparate_impact: false }, disparate_impact: { value: 0.63, threshold: 0.8 } }] },
}
const checks = [
  { key: 'fairness', label: 'Fairness', state: 'proven', confidence: 0.9, evidenceId: laterEvidence, failureEvidenceIds: [originalEvidence], evidenceClass: 'measured', fails: true, detail: null },
  { key: 'monitoring', label: 'Monitoring', state: 'open', confidence: 0, evidenceId: null, evidenceClass: null, detail: null },
]
const passingFairness = { key: 'fairness', label: 'Fairness', state: 'proven', confidence: 0.9, evidenceId: laterEvidence, evidenceClass: 'measured', detail: null }
const gate = { systemId, verdict: 'no_go', confidence: 0.72, band: 'measured', checks, reasons: ['Fairness has a threshold failure.', 'Monitoring is open.'], proven: 0, attested: 0, open: 1, failing: 1 }
const clauseMap = {
  verdict: 'no_go', confidence: 0.72, scoped: true, confirmed: [{ key: GRID_FW, name: 'ISO/IEC 42001:2023' }],
  frameworks: [{ key: GRID_FW, name: 'ISO/IEC 42001:2023', counts: { proven: 1, attested: 0, open: 0, total: 1 }, clauses: [{ key: `${GRID_FW}|4.1`, control: '4.1', title: 'Organisation and its context', group: 'Clause 4 Context', state: 'proven', cell: 'proven', checks: [] }] }],
}
const seal = { id: 'seal-1', requestId: 'req-1', decision: 'approved', chainHead: 'abcdef0123456789', evidenceCount: 3, gate: {}, sealedBy: 'approver', createdAt: '2026-11-02T00:00:00Z', verification: { status: 'intact', changed: [], missing: [], addedSince: 0 } }
const finding = { id: 'finding-fairness', systemId, source: 'fairmind.eval_engines', metadata: { evaluationId, evidenceId: originalEvidence, retestEvidenceId: retestId }, title: 'Disparate impact failure', severity: 'high', status: 'open', description: 'The observed ratio fell below the minimum.', mitigation: '', timestamp: date }
const unrelatedFindings = [
  { ...finding, id: 'wrong-system', systemId: otherSystem.id },
  { ...finding, id: 'wrong-evidence', metadata: { ...finding.metadata, evidenceId: laterEvidence, retestEvidenceId: 'unrelated-retest' } },
]
const riskStatus = (risks: (typeof finding)[]) => ({ risks, suggested: [], summary: { total: risks.length, open: risks.length, automated: risks.length, suggested: 0, bySeverity: { low: 0, medium: 0, high: risks.length, critical: 0 } } })

test.describe('System page tabs', () => {
  test.beforeEach(async ({ page }) => {
    await installGridFixtures(page)
    await page.route('**/api/v1/**', async (route) => {
      const path = new URL(route.request().url()).pathname.replace('/api/proxy', '')
      if (path === `${GOV}/systems`) return json(route, [system, otherSystem])
      if (path === `${GOV}/systems/sys-a`) return json(route, system)
      if (path === `${GOV}/systems/sys-a/gate`) return json(route, gate)
      if (path === `${GOV}/systems/sys-a/clause-map`) return json(route, clauseMap)
      if (path === `${GOV}/systems/sys-a/seals`) return json(route, [seal])
      if (path === `${GOV}/approval/system/sys-a`) return json(route, { systemId: 'sys-a', request: { id: 'req-1', status: 'approved' }, decisions: [{ id: 'd-1', decision: 'approved', decided_by: 'approver', createdAt: '2026-11-02T00:00:00Z' }] })
      if (path === `${GOV}/evidence-item/${originalEvidence}`) return json(route, evidence)
      if (path === `${GOV}/evidence-v2/sys-a`) return json(route, [{ ...evidence, id: laterEvidence, title: 'Later passing fairness test', content: {} }, evidence])
      if (path === `${GOV}/dashboard/risk`) return json(route, riskStatus(unrelatedFindings))
      if (path === `/api/v1/packs/ai-systems/${systemId}/traces/summary`) return json(route, null)
      // The rest of the system file is absent, as it is for a system with nothing recorded.
      if (path.startsWith(`${GOV}/systems/sys-a/`) || [`${GOV}/evidence/`, `${GOV}/remediation`, `${GOV}/reports`].some((p) => path.startsWith(p))) return route.fulfill({ status: 404, contentType: 'application/json', body: '{"detail":"Not found"}' })
      return route.fallback()
    })
  })

  test('CSV imports have a searchable source in the register and the same source on the file', async ({ page }) => {
    const imported = { ...system, metadata: { created_from: 'csv_import' } }
    await page.route('**/api/v1/ai-governance/systems**', route => {
      const path = new URL(route.request().url()).pathname
      if (path.endsWith('/systems')) return json(route, [imported, otherSystem])
      if (path.endsWith('/systems/sys-a')) return json(route, imported)
      return route.fallback()
    })
    await page.route('**/api/v1/integrations/discovered**', route => json(route, []))
    await page.goto('/systems')
    await page.getByPlaceholder('Search systems').fill('csv')
    await expect(page.getByText('Imported from CSV', { exact: true })).toBeVisible()
    await expect(page.getByText(systemName, { exact: true }).first()).toBeVisible()
    await page.goto('/systems/sys-a?stage=onboard')
    await expect(page.getByText(/Imported from CSV · Created/)).toBeVisible()
  })

  test('an imported system confirms in the selected organisation and refreshes the import register', async ({ page }) => {
    // The grid fixture selects org-1, which is deliberately the second membership.
    await page.route('**/api/v1/organizations', (route) => json(route, { organizations: [
      { id: 'other', name: 'First membership', role: 'admin' },
      { id: 'org-1', name: 'Selected membership', role: 'admin' },
    ] }))
    let writes = 0
    let refreshed = false
    let suggestions = 0
    await page.route('**/api/v1/ai-governance/**', (route) => {
      const request = route.request()
      const url = new URL(request.url())
      const path = url.pathname.split('/ai-governance/')[1]
      if (path === 'applicability/suggest') {
        expect(url.searchParams.getAll('org_id')).toEqual(['org-1'])
        suggestions++
        const answers = request.postDataJSON()
        return json(route, {
          rulesVersion: '2026-12', tier: answers.use && answers.decidesAboutPeople !== null ? 'low' : null,
          uses: [{ key: 'internal', label: 'Internal operations' }], tierRules: [], frameworks: [], rules: [],
        })
      }
      if (path === 'systems/sys-a/applicability') {
        expect(url.searchParams.getAll('org_id')).toEqual(['org-1'])
        expect(request.method()).toBe('PUT')
        expect(request.postDataJSON()).toMatchObject({ answers: { use: 'internal', decidesAboutPeople: false }, tier: 'low' })
        if (++writes === 1) return route.fulfill({ status: 409, json: { detail: 'Retry this confirmation' } })
        return json(route, { applicability: {}, gate })
      }
      if (writes === 2 && (path === 'systems' || path === 'systems/sys-a')) {
        expect(url.searchParams.getAll('org_id')).toEqual(['org-1'])
        const record = { ...system, riskTier: 'low', applicability: { tier: 'low', suggestedTier: 'low', frameworks: [], tierRules: [] } }
        if (path === 'systems') refreshed = true
        return json(route, path === 'systems' ? [record] : record)
      }
      return route.fallback()
    })
    await page.goto('/systems/sys-a?stage=onboard&from=csv-import')
    const back = page.getByRole('link', { name: 'Back to CSV import' })
    await expect(back).toHaveAttribute('href', '/onboard#import')
    await page.getByRole('button', { name: 'Confirm tier and rules', exact: true }).click()
    await page.getByLabel('What does it decide or do?').selectOption('internal')
    await page.getByRole('group', { name: /decisions about individual people/ }).getByRole('button', { name: 'No', exact: true }).click()
    const confirm = page.getByRole('button', { name: 'Confirm', exact: true })
    await confirm.click()
    await expect(page.getByRole('alert').filter({ hasText: 'Retry this confirmation' })).toBeVisible()
    await confirm.click()
    await expect(page.getByRole('button', { name: 'Change tier or rules' })).toBeVisible()
    await expect.poll(() => refreshed).toBe(true)
    expect(suggestions).toBeGreaterThan(0)
    expect(writes).toBe(2)
    await expect(back).toHaveAttribute('href', '/onboard#import')
    await page.goto('/systems/sys-a?stage=onboard&from=csv-import&from=another')
    await expect(page.locator('.fm-sf-crumb')).toHaveAttribute('href', '/systems')
    await expect(back).toHaveCount(0)
  })

  for (const example of [
    { zone: 'Asia/Kolkata', at: '2026-12-19T19:00:00Z', day: '2026-12-20', label: '20 Dec 2026', until: '2029-12-20', through: '20 Dec 2029' },
    { zone: 'America/Los_Angeles', at: '2028-03-01T00:30:00Z', day: '2028-02-29', label: '29 Feb 2028', until: '2031-02-28', through: '28 Feb 2031' },
  ]) {
    test.describe(`Retirement dates in ${example.zone}`, () => {
      test.use({ timezoneId: example.zone })
      test('previews, submits and reopens the local last day and retention date', async ({ page }) => {
        await page.clock.setFixedTime(new Date(example.at))
        const tasks = [{ key: 'stopped', label: 'Stopped serving decisions', who: 'person', column: 'wind_down' }]
        let submissions = 0
        const record = {
          reason: 'not_needed', lastDay: example.day, retainUntil: example.until, retiredAt: example.at,
          tasks, retiredBy: 'owner', seal: '1234567890', gateSnapshot: [],
        }
        await page.route('**/systems/sys-a/retirement**', (route) => json(route, {
          retired: submissions ? record : null, tasks: submissions ? [] : tasks, retention: null, chain: { status: 'intact' },
        }))
        await page.route('**/api/v1/ai-governance/systems/sys-a/retire**', (route) => {
          if (route.request().method() !== 'POST') return route.fallback()
          submissions++
          // Simulate losing the response after the server committed the record.
          if (example.zone === 'Asia/Kolkata') return route.fulfill({ status: 502, body: 'Bad Gateway' })
          return json(route, { retired: record })
        })
        await page.goto('/systems/sys-a/retire')
        await page.getByRole('button', { name: 'No longer needed' }).click()
        await page.getByRole('button', { name: /Stopped serving decisions/ }).click()
        const years = page.getByLabel('Keep records for (years)')
        await years.fill('3')
        await years.blur()
        await expect(page.getByText(`In use to ${example.label}`)).toBeVisible()
        await expect(page.getByText(`Records kept to ${example.through}`)).toBeVisible()
        const submitted = page.waitForRequest((r) => r.method() === 'POST' && r.url().includes('/systems/sys-a/retire'))
        await page.getByRole('button', { name: 'Retire system' }).click()
        expect((await submitted).postDataJSON()).toMatchObject({ lastDay: example.day, retainYears: 3 })
        await page.waitForURL('**/systems/sys-a')
        expect(submissions).toBe(1)
        await expect(page.getByText(`Last day in use ${example.label}`, { exact: false })).toBeVisible()
        await expect(page.getByText(`Retired ${example.label}`, { exact: true })).toBeVisible()
        await expect(page.getByText(`Records kept to ${example.through}`)).toBeVisible()
        await expect(page.getByText(`Signed off by owner, ${example.label}`)).toBeVisible()
      })
    })
  }

  test('keeps a retired file read-only if the retirement record is temporarily unavailable', async ({ page }) => {
    await page.route('**/systems/sys-a/gate**', route => json(route, { ...gate, retired: true, verdict: 'no_go' }))
    await page.goto('/systems/sys-a')
    await expect(page.getByRole('button', { name: 'Retry retirement record' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Manage' })).toHaveCount(0)
    await page.route('**/systems/sys-a/retirement**', route => json(route, {
      retired: {
        reason: 'not_needed', lastDay: '2026-11-02', retainUntil: '2029-11-02', retiredAt: '2026-11-05T12:00:00Z',
        tasks: [], retiredBy: 'owner', seal: '1234567890', gateSnapshot: [],
      },
      chain: { status: 'intact' },
    }))
    await page.getByRole('button', { name: 'Retry retirement record' }).click()
    await expect(page.getByText('Retired 5 Nov 2026', { exact: true })).toBeVisible()
    await expect(page.getByText(/Last day in use 2 Nov 2026/)).toBeVisible()
  })

  test('opens the system once the organisation is known without duplicating lifecycle or automation reads', async ({ page }) => {
    const reads: string[] = []
    let release!: () => void
    const ready = new Promise<void>((resolve) => { release = resolve })
    await page.route('**/api/v1/organizations', async (route) => {
      await ready
      return route.fallback()
    })
    page.on('request', (request) => {
      const match = new URL(request.url()).pathname.match(/\/systems\/sys-a\/(changes|retirement|autopilot)$/)
      if (match) reads.push(match[1])
    })
    const loadingOrg = page.waitForRequest((r) => new URL(r.url()).pathname.endsWith('/api/v1/organizations'))
    await page.goto('/systems/sys-a', { waitUntil: 'domcontentloaded' })
    await loadingOrg
    release()
    await expect(page.getByRole('region', { name: 'Release overview' })).toBeVisible()
    await expect.poll(() => reads.slice().sort()).toEqual(['autopilot', 'changes', 'retirement'])
  })

  test('trace history loads scoped metadata only on request and filters locally', async ({ page }) => {
    const requests: URL[] = []
    const entry = { receivedAt: date, stepCount: 2, rationaleCoverage: 0.5, truncated: false }
    await page.route('**/packs/ai-systems/*/traces?**', (route) => {
      requests.push(new URL(route.request().url()))
      return json(route, {
        systemId: requests.length === 1 ? 'another-system' : systemId,
        traces: [
          { ...entry, traceId: 'case-a', status: 'error', truncated: true, input: 'Hidden prompt', output: 'Hidden answer' },
          { ...entry, traceId: 'case-b', status: 'ok' },
          { ...entry, traceId: 'case-c', status: 'error' },
        ],
      })
    })
    await page.goto('/systems/sys-a?stage=operate')
    await page.getByRole('button', { name: 'Monitoring and live runs' }).click()
    const history = page.getByRole('region', { name: 'Trace history' })
    await expect(history).toBeVisible()
    expect(requests).toHaveLength(0)
    await history.getByRole('button', { name: 'Show trace history' }).click()
    await expect(history.getByRole('alert')).toContainText('Trace history unavailable')
    await expect(history.getByText('case-a')).toHaveCount(0)
    await history.getByRole('button', { name: 'Try again' }).click()
    await expect(history.getByText('case-b')).toBeVisible()
    await expect(history).not.toContainText('Hidden')
    await history.getByLabel('Trace status').selectOption('error')
    await expect(history.getByText('case-b')).toHaveCount(0)
    await history.getByLabel('Truncated only').check()
    await expect(history.getByText('case-c')).toHaveCount(0)
    await expect(history.getByText('case-a')).toBeVisible()
    await history.getByLabel('Search trace ID').fill('case-c')
    await expect(history.getByRole('status')).toContainText('0 of 3')
    await expect(history.getByRole('link', { name: 'Review system evaluations' })).toHaveAttribute('href', '/evaluations?system=sys-a')
    expect(requests).toHaveLength(2)
    for (const request of requests) {
      expect(request.pathname).toMatch(/ai-systems\/sys-a\/traces$/)
      expect(Object.fromEntries(request.searchParams)).toMatchObject({ org_id: 'org-1', metadata_only: 'true', limit: '50' })
    }
  })

  test('the system file, Requirements grid and Record retain their views through browser navigation', async ({ page }) => {
    await page.goto('/systems/sys-a')
    await expect(page.getByRole('heading', { level: 1, name: systemName })).toBeVisible({ timeout: 30_000 })
    const tabs = page.getByRole('navigation', { name: 'Tabs' })
    await expect(tabs.getByRole('button')).toHaveCount(3)
    for (const name of ['System file', 'Requirements', 'Record']) await expect(tabs.getByRole('button', { name })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Journey' })).toHaveCount(0)
    const stages = page.getByRole('navigation', { name: 'Lifecycle stages' })
    await expect(stages.getByRole('button')).toHaveCount(5)
    await stages.getByRole('button', { name: /Assess/ }).click()
    await expect(page.getByRole('heading', { level: 2, name: 'Release checks' })).toBeVisible()
    await stages.getByRole('button', { name: /Onboard/ }).click()
    await expect(page.getByRole('heading', { level: 2, name: 'Release checks' })).toBeHidden()
    await expect(page.getByRole('heading', { level: 2, name: 'About this system' })).toBeVisible()
    await expect(page.locator('[data-mx="sysreq"]')).toHaveCount(0)

    await tabs.getByRole('button', { name: 'Requirements' }).click()
    await expect(page).toHaveURL('/systems/sys-a?tab=requirements')
    const grid = page.locator('[data-mx="sysreq"]')
    await expect(grid).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Release checks' })).toBeHidden()
    await expect(grid.locator('tbody .fm-cel.proven')).toHaveCount(1)
    expect((await layoutFacts(page)).legends).toBe(1)

    await tabs.getByRole('button', { name: 'Record' }).click()
    await expect(page).toHaveURL('/systems/sys-a?tab=record')
    await expect(grid).toBeHidden()
    await expect(page.getByRole('region', { name: 'Sealed decisions' }).getByText('abcdef012345', { exact: true })).toBeVisible()
    await expect(page.getByRole('region', { name: 'Approval decisions' }).getByText('Approved')).toBeVisible()
    await page.reload()
    await expect(page.getByRole('region', { name: 'Approval decisions' }).getByText('· approver')).toBeVisible()
    await page.goBack()
    await expect(page).toHaveURL('/systems/sys-a?tab=requirements')
    await expect(grid).toBeVisible()
  })

  test('the release blocker opens its originating evidence and exposes no unrelated finding', async ({ page }) => {
    await page.goto('/systems/sys-a?stage=assess')
    const overview = page.getByRole('region', { name: 'Release overview' })
    const reviewTrail = page.getByRole('region', { name: 'Review trail' })
    const source = `/evidence?system=${systemId}&evidence=${originalEvidence}`
    const openEvidence = overview.getByRole('link', { name: /Open evidence/i })
    await expect(openEvidence).toHaveAttribute('href', source, { timeout: 30_000 })
    await expect(overview.getByText('Observed 0.63, minimum 0.8.')).toBeVisible()
    await expect(page.getByRole('region', { name: 'Release checks' }).getByRole('link', { name: /Open the evidence/ })).toHaveAttribute('href', source)
    await expect(reviewTrail.getByText('No linked finding')).toBeVisible()
    await expect(reviewTrail.getByText('No linked retest')).toBeVisible()

    await openEvidence.click()
    await expect(page).toHaveURL(source)
    const record = page.getByRole('dialog', { name: evidenceTitle })
    await expect(record.getByText(originalEvidence, { exact: true })).toBeVisible()
    await page.reload()
    await expect(record.getByRole('link', { name: 'View current fairness check' })).toHaveAttribute('href', '/systems/sys-a?stage=assess#check-fairness')
    await expect(record.getByRole('link', { name: 'View system requirements' })).toHaveAttribute('href', '/systems/sys-a?tab=requirements')
    await expect(record.getByRole('link', { name: systemName })).toHaveAttribute('href', `/systems/${systemId}`)
    await page.goBack()
    await expect(openEvidence).toHaveAttribute('href', source)
  })

  test('the review trail opens the scoped finding and names its exact recorded retest', async ({ page }) => {
    await page.route('**/api/v1/ai-governance/dashboard/risk?**', (route) => json(route, riskStatus([unrelatedFindings[1], finding])))
    await page.route(`**/api/v1/packs/evaluations/${evaluationId}?**`, (route) => json(route, {
      id: evaluationId, name: 'Disparate impact ratio', measures: 'Checks selection rates across groups.', engine: 'Engine exists', runnable: true,
      installed: true, tests: [], pack: { id: 'fairness', name: 'Fairness' }, pattern: {}, results: null,
    }))
    const retestSummary = 'The retest ratio met the minimum.'
    await page.route(`**/api/v1/packs/evaluation-runs/${retestId}?**`, (route) => json(route, {
      id: retestId, evaluationId, systemId, systemName, status: 'passed', summary: retestSummary, createdAt: date, detail: [], files: {}, metrics: {},
    }))
    await page.goto('/systems/sys-a')
    const reviewTrail = page.getByRole('region', { name: 'Review trail' })
    const findingUrl = `/findings?system=${systemId}&finding=${finding.id}`
    const retestUrl = `/compliance/evaluations/${evaluationId}?system=${systemId}&run=${retestId}&finding=${finding.id}`
    const findingLink = reviewTrail.getByRole('link', { name: finding.title })
    await expect(findingLink).toHaveAttribute('href', findingUrl, { timeout: 30_000 })
    await expect(reviewTrail.getByRole('link', { name: 'View recorded retest' })).toHaveAttribute('href', retestUrl)
    await findingLink.click()
    await expect(page).toHaveURL(findingUrl)
    const retestLink = page.getByRole('dialog', { name: `Finding: ${finding.title}` }).getByRole('link', { name: 'View recorded retest' })
    await expect(retestLink).toHaveAttribute('href', retestUrl)
    await retestLink.click()
    await expect(page).toHaveURL(retestUrl)
    await expect(page.getByRole('region', { name: 'Recorded result' }).getByText(retestSummary)).toBeVisible()
  })

  test('the record distinguishes later additions from changes to sealed evidence', async ({ page }) => {
    await page.route('**/api/v1/ai-governance/systems/sys-a/seals**', route => json(route, [
      { ...seal, decisionId: 'decision-1', gate: { systemVersion: 'v1' }, evidenceIds: ['ev-1', 'ev-2', 'ev-3'], verification: { ...seal.verification, addedSince: 2 } },
      { ...seal, id: 'broken', verification: { status: 'broken', addedSince: 1, changed: ['ev-changed'], missing: ['ev-removed'] } },
    ]))
    await page.goto('/systems/sys-a?tab=record')
    const records = page.getByRole('region', { name: 'Sealed decisions' })
    const intact = records.getByRole('listitem').filter({ hasText: 'Intact' })
    await expect(intact).toContainText('3 sealed · 2 added later')
    await intact.getByText('Decision identifiers and evidence hash').click()
    await expect(intact.getByText('Request req-1 · Decision decision-1')).toBeVisible()
    await expect(intact.getByText('System version · v1')).toBeVisible()
    await expect(intact.getByText('Sealed evidence · ev-1, ev-2, ev-3')).toBeVisible()
    const broken = records.getByRole('listitem').filter({ hasText: 'Broken' })
    await expect(broken).toContainText('3 sealed · 1 added later · 1 changed, 1 missing')
    await broken.getByText('Decision identifiers and evidence hash').click()
    await expect(broken.getByText('System version · Not recorded')).toBeVisible()
    await expect(broken.getByText('Changed records · ev-changed')).toBeVisible()
    await expect(broken.getByText('Missing records · ev-removed')).toBeVisible()
  })

  test('a green gate still shows a pending decision and separates attestations from proof', async ({ page }) => {
    await page.route('**/api/v1/ai-governance/systems/sys-a/gate**', (route) => json(route, {
      ...gate, verdict: 'go', checks: [
        passingFairness, { ...checks[1], state: 'attested', evidenceClass: 'manual', evidenceId: 'statement-1', confidence: 0.3 },
      ], reasons: [],
      proven: 1, attested: 1, failing: 0, open: 0, approvalStatus: 'pending',
    }))
    await page.route('**/api/v1/ai-governance/approval/system/sys-a**', route => json(route, {
      systemId, request: { id: 'req-2', status: 'pending' }, decisions: [],
    }))
    await page.goto('/systems/sys-a')
    const overview = page.getByRole('region', { name: 'Release overview' })
    await expect(overview.getByText('Evidence ready · Awaiting reviewer')).toBeVisible()
    await expect(overview.getByText(/1 measured · 1 attested/)).toBeVisible()
    await expect(overview.getByText('Approval recorded')).toHaveCount(0)
  })

  test('a gate with no failed check shows passing and unrecorded checks separately', async ({ page }) => {
    await page.route('**/api/v1/ai-governance/dashboard/risk?**', (route) => json(route, riskStatus([finding])))
    await page.route('**/api/v1/ai-governance/systems/sys-a/gate**', (route) => json(route, {
      ...gate, verdict: 'conditional_go', checks: [passingFairness, checks[1]], reasons: ['Monitoring is open.'], proven: 1, failing: 0,
    }))
    await page.goto('/systems/sys-a')
    const overview = page.getByRole('region', { name: 'Release overview' })
    await expect(overview.getByRole('heading', { name: 'Check status' })).toBeVisible({ timeout: 30_000 })
    await expect(overview.getByRole('listitem').filter({ hasText: 'Fairness' }).getByText('Passes')).toBeVisible()
    await expect(overview.getByRole('listitem').filter({ hasText: 'Monitoring' }).getByText('Nothing on file')).toBeVisible()
    await expect(overview.getByRole('region', { name: 'Review trail' })).toHaveCount(0)
    await overview.getByRole('button', { name: 'View release checks' }).click()
    await expect(page.getByRole('heading', { name: 'Release checks' })).toBeFocused()

    await page.getByRole('navigation', { name: 'Tabs' }).getByRole('button', { name: 'Record' }).click()
    const history = page.getByRole('region', { name: 'Review history' })
    await expect(history.getByRole('link', { name: 'Original evidence' })).toHaveAttribute('href', `/evidence?system=${systemId}&evidence=${originalEvidence}`)
    await expect(history.getByRole('link', { name: 'View finding' })).toHaveAttribute('href', `/findings?system=${systemId}&finding=${finding.id}`)
    await expect(history.getByRole('link', { name: 'Latest recorded retest' })).toHaveAttribute('href', `/compliance/evaluations/${evaluationId}?system=${systemId}&run=${retestId}&finding=${finding.id}`)
  })

  test('no horizontal scroll at 375px on the Requirements tab', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 812 })
    await page.goto('/systems/sys-a')
    await expect(page.getByRole('heading', { level: 1, name: systemName })).toBeVisible({ timeout: 30_000 })
    await expect(page.getByRole('region', { name: 'Review trail' })).toBeVisible()
    expect((await layoutFacts(page)).overflow).toBeLessThanOrEqual(0)
    await page.getByRole('navigation', { name: 'Tabs' }).getByRole('button', { name: 'Requirements' }).click()
    await expect(page.locator('[data-mx="sysreq"]')).toBeVisible()
    expect((await layoutFacts(page)).overflow).toBeLessThanOrEqual(0)
  })
})
