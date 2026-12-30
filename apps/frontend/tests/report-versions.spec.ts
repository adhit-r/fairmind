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
  await expect(page.getByRole('button', { name: 'Send as auditor pack' })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Manage auditor link' })).toHaveAttribute('href', '/evidence/packs/pack-1')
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

test('an auditor sees the approved snapshot without live system actions or a misleading empty ledger', async ({ page }) => {
  const snapshot = report(currentId, '2026-07-31')
  snapshot.narrative = 'These findings reflect the July inspection.'
  await page.route('**/api/v1/public/packs/july?*', (route) => json(route, {
    id: 'july', manifestHash: 'b'.repeat(64), manifest: {
      version: 2, title: 'July inspection', frameworks: ['AIUC1'], systems: [], createdAt: snapshot.approvedAt,
      approvedReport: snapshot,
    },
  }))
  await page.goto('/verify/july?t=test')
  await expect(page.getByRole('heading', { name: 'Approved report', exact: true })).toBeVisible()
  await expect(page.getByText(snapshot.narrative)).toBeVisible()
  await expect(page.getByText('2026-07-01 to 2026-07-31 UTC')).toBeVisible()
  await expect(page.getByText(/0 AI systems|Systems in scope 0/)).toHaveCount(0)
  await expect(page.getByRole('button', { name: /Download PDF|Approve version|DOCX/ })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Open evidence' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Save pack.json' })).toBeVisible()
})

const reviewedTask = {
  id: 'task-25', source: 'compliance_violation', task_id: 'task-25', task_number: 25, title: 'Correct the distribution',
  owner: 'agent:autopilot', priority: 'high', status: 'done', due_date: '2026-07-31',
  violation_id: 'violation-25', violation_status: 'resolved', finding_id: 'finding-25', finding_status: 'mitigated',
  evaluation_id: 'EV-DAT-01', retest_evidence_id: 'retest-' + 'f'.repeat(64), retest_status: 'passed',
  verified_by: 'reviewer-25', verified_at: '2026-07-31T23:45:00Z', verification_note: 'Checked the corrected sample against the baseline.',
}

function remediationPack() {
  const remediation = [
    { id: 'older', title: 'Review training data', status: 'open', owner: 'Quality team', priority: 'medium' },
    reviewedTask,
    {
      ...reviewedTask, id: 'task-26', task_id: 'task-26', task_number: 26, title: 'Review the second sample',
      violation_id: 'violation-26', violation_status: 'in_remediation', finding_id: 'finding-26', finding_status: 'open',
      retest_evidence_id: null, retest_status: 'pending', verified_by: null, verified_at: null, verification_note: null,
    },
    {
      ...reviewedTask, id: 'task-27', task_id: 'task-27', task_number: 27, title: 'Review the policy',
      violation_id: 'violation-27', finding_id: 'finding-27', evaluation_id: null, retest_evidence_id: null, retest_status: 'not_applicable',
      verification_note: 'Reviewed policy ' + 'P'.repeat(130),
    },
  ]
  const run = { type: 'evaluation_run', title: 'EV-DAT-01 Data drift: passed', content: JSON.stringify({ status: 'passed', evaluationId: reviewedTask.evaluation_id }) }
  const evidence = [
    { ...run, id: reviewedTask.retest_evidence_id, createdAt: '2026-07-31T23:30:00Z' },
    { ...run, id: 'later-run', createdAt: '2026-07-31T23:55:00Z' },
  ]
  const risks = [{
    id: reviewedTask.finding_id, title: 'Distribution shift', status: reviewedTask.finding_status,
    severity: 'high', likelihood: 'possible', mitigation: 'Updated the input sample.', created_at: '2026-07-28T10:00:00Z',
  }]
  const entry = { system, gate: {}, evidence, risks, seals: [], chainHead: '', clauseMap: { frameworks: [] }, remediation }
  return {
    id: 'work', title: 'Remediation review', manifestHash: 'a'.repeat(64),
    manifest: { version: 3, title: 'Remediation review', frameworks: ['AIUC1'], systems: [entry], ledger: [], createdAt: '2026-08-01T12:00:00Z' },
  }
}

test('standalone pack discloses violation records before sharing and shows the same review in preview', async ({ page }) => {
  await install(page)
  await page.route('**/api/v1/ai-governance/packs/work?*', route => json(route, { ...remediationPack(), share: { shared: false } }))
  await page.goto('/evidence/packs/work')
  await expect(page.getByText(/reviewer IDs, verification notes and retest evidence IDs/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Create auditor link' })).toBeVisible()
  const review = page.getByRole('article', { name: 'Plan task #25' })
  await page.getByText('Remediation: 4', { exact: true }).click()
  await expect(review.getByText(reviewedTask.verification_note)).toBeVisible()
  await page.getByRole('link', { name: 'Preview as auditor' }).click()
  await page.getByText('Full record', { exact: true }).click()
  await page.getByText('Remediation: 4', { exact: true }).click()
  await expect(review.getByText(reviewedTask.verification_note)).toBeVisible()
  await expect(review.getByText(reviewedTask.retest_evidence_id)).toBeVisible()
})

test('auditor can match the finding and reviewed retest across sections after another same-day pass', async ({ page }) => {
  await page.route('**/api/v1/public/packs/work?*', route => json(route, remediationPack()))
  await page.goto('/verify/work?t=test')
  for (const title of ['Full record', 'Remediation: 4', 'Evidence records: 2', 'Risk register: 1']) {
    await page.getByText(title, { exact: true }).click()
  }
  const review = page.getByRole('article', { name: 'Plan task #25' })
  await expect(review.getByText(reviewedTask.retest_evidence_id, { exact: true })).toBeVisible()
  await expect(review.getByText(reviewedTask.finding_id, { exact: true })).toBeVisible()
  const runs = page.getByRole('row').filter({ hasText: 'EV-DAT-01 Data drift: passed' })
  await expect(runs).toHaveCount(2)
  await expect(runs.first().getByText(reviewedTask.retest_evidence_id, { exact: true })).toBeVisible()
  await expect(runs.last()).not.toContainText('Retest evidence ID')
  const finding = page.getByRole('row').filter({ hasText: 'Distribution shift' })
  await expect(finding.getByText(reviewedTask.finding_id, { exact: true })).toBeVisible()
})

test('mobile auditor separates pending, manual and retested violations alongside older tasks', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('**/api/v1/public/packs/work?*', route => json(route, remediationPack()))
  await page.goto('/verify/work?t=test')
  await page.getByText('Full record', { exact: true }).click()
  await page.getByText('Remediation: 4', { exact: true }).click()
  await expect(page.getByRole('cell', { name: 'Review training data' })).toBeVisible()
  const review = page.getByRole('article', { name: 'Plan task #25' })
  for (const value of [reviewedTask.task_id, reviewedTask.violation_id, reviewedTask.finding_id, reviewedTask.evaluation_id,
    reviewedTask.retest_evidence_id, reviewedTask.verified_by, reviewedTask.verification_note, 'Resolved', 'Mitigated']) {
    await expect(review.getByText(value, { exact: true })).toBeVisible()
  }
  await expect(review.getByText(/agent:autopilot.*Due 2026-07-31/)).toBeVisible()
  await expect(review.locator('time')).toHaveAttribute('datetime', reviewedTask.verified_at)
  const pending = page.getByRole('article', { name: 'Plan task #26' })
  for (const value of ['Done', 'In remediation', 'Open', 'Verification pending', 'No retest verified yet']) {
    await expect(pending.getByText(value, { exact: true })).toBeVisible()
  }
  await expect(pending.getByText(/Reviewer ID|Verified at|Verification note|Passed/)).toHaveCount(0)
  const manual = page.getByRole('article', { name: 'Plan task #27' })
  await expect(manual.getByText('Manual review')).toBeVisible()
  await expect(manual.getByText(/Retest|Passed/)).toHaveCount(0)
  const tasks = page.getByRole('article', { name: /Plan task #/ })
  await expect(tasks.getByRole('link')).toHaveCount(0)
  expect(await tasks.evaluateAll(nodes => nodes.every(node => node.scrollWidth <= node.clientWidth && node.getBoundingClientRect().right <= innerWidth))).toBe(true)
})

test('a standalone pack shows frozen release reviews and keeps missing historical decisions unknown', async ({ page }) => {
  const systems = [
    { verdict: 'go', approvalStatus: 'pending', checks: [
      { key: 'oversight', label: 'Oversight', state: 'attested', evidenceClass: 'manual' },
      { key: 'monitoring', label: 'Monitoring', state: 'attested' },
    ] },
    { verdict: 'go', checks: [] },
    { verdict: 'no_go', approvalStatus: 'approved', retired: true, checks: [] },
  ].map((gate, i) => ({
    system: { id: String(i), name: 'Claims model ' + i, riskTier: 'low' }, gate, evidence: [], seals: [], chainHead: '', clauseMap: { frameworks: [] },
  }))
  await page.route('**/api/v1/public/packs/review?*', route => json(route, {
    id: 'review', manifestHash: 'a'.repeat(64), manifest: {
      version: 4, title: 'Gate review', frameworks: ['ISO42001'], systems, ledger: [], createdAt: '2026-08-01T12:00:00Z',
    },
  }))
  await page.goto('/verify/review?t=test')
  await page.getByText('Full record', { exact: true }).click()
  for (const text of ['Evidence ready · Awaiting reviewer', 'Oversight · Attested', 'Monitoring · Source unavailable', 'Evidence ready · Approval status unavailable', 'Retired · Release blocked · Historical approval']) {
    await expect(page.getByText(text, { exact: true })).toBeVisible()
  }
  await expect(page.getByText(/Approval not requested/)).toHaveCount(0)
})

test('auditor sees both systems’ outcomes from the same published policy run', async ({ page }) => {
  const keyWarnings: string[] = []
  page.on('console', (message) => {
    if (message.text().includes('two children with the same key')) keyWarnings.push(message.text())
  })
  const systems = [
    { id: 'sys-a', name: 'Claims triage', riskTier: 'high' },
    { id: 'sys-b', name: 'Invoice review', riskTier: 'medium' },
  ].map(system => ({ system, gate: {}, evidence: [], seals: [], chainHead: '', clauseMap: { frameworks: [] } }))
  const rule = { run_id: 'run-1', rule_id: 'named-owner', severity: 'high', enforcement: 'block', evaluated_at: '2026-07-22T14:00:00Z' }
  await page.route('**/api/v1/public/packs/policy?*', (route) => json(route, {
    id: 'policy', manifestHash: 'a'.repeat(64), manifest: {
      version: 3, title: 'Policy inspection', frameworks: ['AIUC1'], systems, ledger: [], createdAt: '2026-08-01T12:00:00Z',
      organisation: { attestations: [], policies: [{
        id: 'policy-1', source: 'policy_centre', name: 'Named owner policy', version: 3, status: 'published',
        approved_at: null, published_at: '2026-07-21T14:00:00Z', approver: 'Reviewer', acknowledged_count: 7,
        rule_results: [{ ...rule, system_id: 'sys-a', outcome: 'fail' }, { ...rule, system_id: 'sys-b', outcome: 'pass' }],
        versions: [],
      }] },
    },
  }))
  await page.goto('/verify/policy?t=test')
  await expect(page.getByText(/1 approved policy/)).toBeVisible()
  await page.getByText('Full record', { exact: true }).click()
  await page.getByText('AI policies: 1', { exact: true }).click()
  await expect(page.getByText('Named owner policy')).toBeVisible()
  await expect(page.getByText('v3, published')).toBeVisible()
  await expect(page.getByText('7', { exact: true })).toBeVisible()
  await expect(page.getByText('Claims triage · fail')).toBeVisible()
  await expect(page.getByText('Invoice review · pass')).toBeVisible()
  await expect(page.getByText(/named-owner · high · block/)).toHaveCount(2)
  expect(keyWarnings).toEqual([])
})

test('a system exclusion is visible in the pack without masking another system’s proof', async ({ page }) => {
  const systems = ['proven', 'excluded'].map((state) => ({
    system: { id: state, name: state === 'proven' ? 'Claims triage' : 'Invoice review', riskTier: 'medium' },
    gate: {}, evidence: [], seals: [], chainHead: '',
    clauseMap: { frameworks: [{
      key: 'ISO42001', name: 'ISO 42001',
      counts: { proven: 0, partial: 0, attested: 0, open: 0, excluded: 0, [state]: 1, total: 1 },
      clauses: [{ key: 'ISO42001|A.6.2.4', control: 'A.6.2.4', title: 'Verification and validation', state, cell: state, checks: [] }],
    }] },
  }))
  await page.route('**/api/v1/public/packs/controls?*', (route) => json(route, {
    id: 'controls', manifestHash: 'a'.repeat(64), manifest: {
      version: 3, title: 'Controls inspection', frameworks: ['ISO42001'], systems, ledger: [], createdAt: '2026-08-01T12:00:00Z',
    },
  }))
  await page.goto('/verify/controls?t=test')
  await expect(page.getByRole('img', { name: /1 of 1 met, 1 proven, 0 attested, 0 excluded/ })).toBeVisible()
  await page.getByText('Full record', { exact: true }).click()
  const summaries = page.getByRole('table').filter({ has: page.getByRole('columnheader', { name: 'Excluded' }) })
  await expect(summaries).toHaveCount(2)
  await expect(summaries.nth(1).getByRole('cell')).toHaveText(['ISO 42001', '0', '0', '0', '0', '1', '1'])
})

test('clause evidence counts distinct records in the pack, including the records behind failures', async ({ page }) => {
  const createdAt = '2026-08-01T12:00:00Z'
  const check = { check: 'fairness', label: 'Fairness', state: 'open', relation: 'Supports', evidenceId: null }
  const measured = { ...check, state: 'proven', evidenceId: 'ev-1' }
  const clauses = [
    { key: 'a', control: 'A', title: 'Unmeasured', state: 'open', cell: 'open', checks: [check] },
    { key: 'b', control: 'B', title: 'Two references', state: 'partial', cell: 'partial',
      checks: [measured, { ...measured, check: 'mapping:ev-1', label: 'Accepted mapping' }] },
    { key: 'c', control: 'C', title: 'Failed measurements', state: 'open', cell: 'fails',
      checks: [{ ...check, fails: true, failureEvidenceIds: ['ev-1', 'ev-2', 'ev-1', 'absent'] }] },
  ]
  const entry = {
    system, gate: {}, seals: [], chainHead: '',
    evidence: ['ev-1', 'ev-2'].map(id => ({ id, type: 'evaluation_run', title: id, createdAt })),
    clauseMap: { frameworks: [{ key: 'AIUC1', name: 'AIUC-1', counts: { proven: 0, partial: 1, attested: 0, open: 2, total: 3 }, clauses }] },
  }
  await page.route('**/api/v1/public/packs/records?*', (route) => json(route, {
    id: 'records', manifestHash: 'a'.repeat(64), manifest: {
      version: 3, title: 'Evidence inspection', frameworks: ['AIUC1'], systems: [entry], ledger: [], createdAt,
    },
  }))
  await page.goto('/verify/records?t=test')
  const table = page.getByRole('region', { name: /AIUC-1: where each requirement stands/ })
  await expect(table.getByRole('row').filter({ hasText: 'Unmeasured' }).getByRole('cell').last()).toHaveText('None')
  await expect(table.getByRole('row').filter({ hasText: 'Two references' }).getByRole('cell').last()).toHaveText('1 record')
  await expect(table.getByRole('row').filter({ hasText: 'Failed measurements' }).getByRole('cell').last()).toHaveText('2 records')
})

test('the pack review shows scope before sharing and pins every action to the selected organisation', async ({ page }) => {
  await install(page)
  const actions: string[] = []
  let shared = false
  const snapshot = report(currentId, '2026-07-31')
  await page.route('**/api/v1/ai-governance/packs/july**', async route => {
    const req = route.request()
    const url = new URL(req.url())
    expect(url.searchParams.get('org_id')).toBe('org-1')
    if (url.pathname.endsWith('/share')) {
      actions.push(req.method())
      shared = req.method() === 'POST'
      return json(route, { packId: 'july', token: 'one-time', shared, expiresAt: '2027-01-01T00:00:00Z' })
    }
    return json(route, {
      id: 'july', title: 'July pack', manifestHash: 'a'.repeat(64), share: { shared, expiresAt: shared ? '2027-01-01T00:00:00Z' : null },
      manifest: { version: 2, title: 'July pack', systems: [], frameworks: ['AIUC1'], createdAt: snapshot.approvedAt, approvedReport: snapshot },
    })
  })
  await page.goto('/evidence/packs/july')
  await expect(page.getByText(/Approved report only.*2026-07-31 UTC/)).toBeVisible()
  await expect(page.getByText(/Anyone with the link can read and download/)).toBeVisible()
  await page.getByRole('link', { name: 'Preview as auditor' }).click()
  await expect(page.getByRole('heading', { name: 'Approved report', exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'Review and share' }).click()
  expect(actions).toEqual([])
  await page.getByRole('button', { name: 'Create auditor link' }).click()
  await expect(page.getByRole('textbox', { name: 'Auditor link' })).toHaveValue(/verify\/july\?t=one-time$/)
  await page.getByRole('button', { name: 'Revoke link' }).click()
  await expect(page.getByRole('button', { name: 'Create auditor link' })).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Auditor link' })).toHaveCount(0)
  expect(actions).toEqual(['POST', 'DELETE'])
})
