import { expect, test, type Page, type Route } from '@playwright/test'

// The browser's API calls are answered here, nothing reaches a database.
const json = (route: Route, body: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })

const base = (role: string) => ({
  role,
  scope: { systemId: null, systemName: null },
  framework: { key: 'ISO42001', name: 'ISO/IEC 42001:2023' },
  followed: ['ISO42001'],
  systemsCount: 2,
  generatedAt: '2026-11-22T10:00:00Z',
  briefing: {
    source: 'template',
    parts: [
      { text: 'Acme meets ' },
      { fact: 'Readiness', value: '62%', note: 'Requirements met across all systems', tone: '' },
      { text: ' of its requirements and ' },
      { fact: 'Acme claims agent', value: 'is blocked', note: 'Fails the security check', tone: 'bad' },
      { text: '.' },
    ],
  },
})

const executive = {
  ...base('executive'),
  readiness: { met: 31, progress: 10, attention: 4, notstarted: 15, total: 60, pct: 62, systems: 2 },
  road: {
    start: 62,
    forecast: 71,
    steps: [
      { systemId: 's1', systemName: 'Acme loan model', check: 'human_oversight', action: 'Run the oversight evaluation', evidenceClass: 'measured', closes: ['A.9.2', 'A.9.3'], gain: 5, owner: 'Acme Owner' },
      { systemId: 's2', systemName: 'Acme claims agent', check: 'security', action: 'Gate the refund tool', evidenceClass: 'attested', closes: ['A.6.2.4'], gain: 4, owner: null },
    ],
  },
  proof: { measured: 24, estimated: 6, attested: 21, none: 9, bySystem: [{ systemId: 's1', name: 'Acme loan model', measured: 12, estimated: 3, attested: 9, none: 4 }], byGroup: [] },
  governed: { found: 9, registered: 6, checked: 4, approved: 2, unregistered: [{ name: 'Acme chat tool', kind: 'saas', source: 'okta' }], unregisteredCount: 1 },
  oversight: { days: [{ date: '2026-11-20', agentSteps: 30, decisions: 2 }, { date: '2026-11-21', agentSteps: 12, decisions: 0 }], agentSteps: 42, decisions: 2, medianWaitHours: null, approvedWithoutPerson: 0 },
  decisions: [{ id: 'd1', systemId: 's1', verdict: 'go', approvalStatus: 'pending', systemName: 'Acme loan model', requestedBy: 'Acme Owner', waitingDays: 3 }],
  risk: { risks: [], heat: [], acceptanceWaiting: [] },
}

const risk = {
  ...base('risk'),
  risk: {
    risks: [
      { id: 'r1', title: 'Acme refund tool misuse', systemName: 'Acme claims agent', severity: 'high', likelihood: 'likely', impact: 4, chance: 4, status: 'open', owner: 'Acme Owner' },
    ],
    heat: [{ chance: 4, impact: 4, count: 1 }],
    acceptanceWaiting: [],
  },
}

const engineering = {
  ...base('engineering'),
  outOfScope: 8,
  briefing: {
    source: 'template',
    parts: [
      { text: 'The release gate blocks ' },
      { fact: 'systems.nogo', value: '2', note: 'Systems whose release gate verdict is No go', tone: 'bad' },
      { text: ' of ' },
      { fact: 'systems.listed', value: '2', note: 'Systems listed in the release gate table', tone: '' },
      { text: ' systems in scope.' },
    ],
  },
  systems: [
    {
      id: 's1', name: 'Acme loan model', tier: 'high', verdict: 'no_go', approvalStatus: null, confidence: 0.2,
      checks: [{ key: 'fairness', label: 'Fairness measured', state: 'proven', fails: false, stale: false }],
      monitoringSnapshot: {
        evidenceId: 'snapshot-1', baselineEvidenceId: 'fairness-1', createdAt: '2026-11-21T11:00:00Z',
        recordedDriftStatus: 'stable', driftStatus: 'unknown', comparisonStatus: 'baseline_changed', allChecksPass: true,
      },
    },
    {
      id: 's2', name: 'Acme claims agent', tier: 'high', verdict: 'no_go', approvalStatus: null, confidence: 0.1,
      checks: [{ key: 'fairness', label: 'Fairness measured', state: 'open', fails: true, stale: false }], monitoringSnapshot: null,
    },
  ],
  engineering: {
    toolExposure: [],
    fairnessDrift: [
      { systemId: 's1', systemName: 'Acme loan model', threshold: 0.8, points: [{ at: '2026-11-20', value: 0.91 }, { at: '2026-11-22', value: 0.99 }] },
      { systemId: 's2', systemName: 'Acme claims agent', threshold: 0.8, points: [{ at: '2026-11-22', value: 0.7 }] },
    ],
    fixes: [{ title: 'EV-SEC-14 Model file and dependency scanning failed', systemName: 'Acme claims agent', priority: 'high', status: 'open', owner: null, kind: 'evaluation', evaluationId: 'EV-SEC-14', summary: '2 unpinned packages' }],
  },
}

const sealed = { id: 'snap-1', title: 'Executive summary', role: 'executive', systemId: null, sha256: 'b84e'.repeat(16), approvedBy: 'reviewer', approvedAt: '2026-11-22T10:05:00Z' }

async function install(page: Page) {
  await page.addInitScript(() => {
    window.localStorage.setItem('access_token', 'playwright-token')
    window.localStorage.setItem('selected_org_id', 'org-1')
  })
  await page.route('**/api/proxy/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname.replace('/api/proxy', '')
    const method = route.request().method()
    if (path === '/api/v1/auth/me') return json(route, { id: 'user-1', username: 'reviewer', email: 'reviewer@acme.test' })
    if (path === '/api/v1/organizations') return json(route, { organizations: [{ id: 'org-1', name: 'Acme org', slug: 'acme-org', owner_id: 'user-1', created_at: '2026-01-01T00:00:00Z', role: 'admin' }] })
    if (path === '/api/v1/ai-governance/reports/overview') {
      const role = url.searchParams.get('role')
      return json(route, role === 'risk' ? risk : role === 'engineering' ? engineering : executive)
    }
    if (path === '/api/v1/whats-new') return json(route, { releases: [], seen: null, emails: false })
    if (path === '/api/v1/ai-governance/reports/briefing') return json(route, { source: 'template', parts: [] })
    if (path === '/api/v1/ai-governance/reports/snapshots') return json(route, method === 'POST' ? sealed : [])
    if (path === '/api/v1/shadow-ai') return json(route, { findings: [], resolved: [], map: { tools: [], teams: [], cells: {} }, coverage: { proxyLogs: false, okta: false, entra: false, gateway: false, mcpRegistry: false, people: 0, approvedTools: 0, ssoTools: 0 } })
    if (path === '/api/v1/whats-new') return json(route, { releases: [], seen: null, emails: false })
    return json(route, [])
  })
}

test.describe('Reports hub', () => {
  test.beforeEach(async ({ page }) => install(page))

  test('executive shows the road to the audit and the briefing chips', async ({ page }) => {
    await page.goto('/reports')
    await expect(page.getByRole('heading', { name: 'Road to the audit' })).toBeVisible({ timeout: 30_000 })
    const waiting = page.getByRole('region', { name: 'Waiting for a decision' })
    await expect(waiting).toContainText('Evidence ready · Awaiting reviewer')
    await expect(waiting.getByRole('link', { name: 'Acme loan model' })).toHaveAttribute('href', '/systems/s1')
    await expect(page.getByText('Run the oversight evaluation')).toBeVisible()
    await expect(page.getByText('Unassigned', { exact: false }).first()).toBeVisible()
    await expect(page.getByText('Written from the record')).toBeVisible()
    const chip = page.locator('.rp-cite', { hasText: '62%' })
    await expect(chip).toHaveAttribute('title', 'Requirements met across all systems')
    await expect(page.locator('.rp-cite.bad')).toHaveText('is blocked')
  })

  test('switching to Risk shows the heat map', async ({ page }) => {
    await page.goto('/reports')
    await expect(page.getByRole('heading', { name: 'Road to the audit' })).toBeVisible({ timeout: 30_000 })
    await page.getByRole('radio', { name: 'Risk' }).click()
    await expect(page).toHaveURL(/role=risk/)
    await expect(page.getByRole('heading', { name: 'Heat map' })).toBeVisible()
    await expect(page.getByLabel(/Likely, critical impact/)).toBeVisible()
  })

  test('risk reviews link to the proposal and finding version shown in the report', async ({ page }) => {
    const version = '2026-11-18T11:05:30+00:00'
    const item = {
      id: 'r2', title: 'Unusual payments', systemId: 's2', systemName: 'Claims', orgId: 'org-1',
      proposedBy: 'Sam', owner: 'Claims lead', waitingDays: 4, proposalId: 'proposal-a', updatedAt: version,
    }
    const acceptanceWaiting = [
      item,
      { ...item, id: 'r3', title: 'Legacy request', proposalId: '2026-11-17T01:00:00+00:00' },
      { ...item, id: 'r4', title: 'Missing request', proposalId: null },
      { ...item, id: 'r5', title: 'Missing scope', orgId: undefined },
    ]
    await page.route('**/ai-governance/reports/overview?**', route =>
      json(route, { ...risk, risk: { ...risk.risk, acceptanceWaiting } }))
    await page.goto('/reports?role=risk')
    const waiting = page.getByRole('region', { name: 'Waiting for acceptance' })
    await expect(waiting.getByRole('link')).toHaveCount(2)
    for (const row of acceptanceWaiting.slice(0, 2)) {
      const query = new URLSearchParams({ system: 's2', finding: row.id, proposal: row.proposalId!, org: 'org-1', version })
      await expect(waiting.getByRole('link', { name: row.title })).toHaveAttribute('href', '/findings?' + query)
    }
    await expect(waiting.getByText('Review link unavailable.')).toHaveCount(2)
  })

  test('engineering lists in-scope systems and shows a failed evaluation as a fix', async ({ page }) => {
    await page.goto('/reports?role=engineering')
    await expect(page.getByRole('heading', { name: 'Release gate checks' })).toBeVisible({ timeout: 30_000 })
    await expect(page.getByText(/8 registered systems are outside its scope and not listed/)).toBeVisible()
    await expect(page.locator('.rp-cite', { hasText: '2' }).first()).toBeVisible()
    await expect(page.getByText('EV-SEC-14 Model file and dependency scanning failed')).toBeVisible()
    await expect(page.getByText('Run it again once fixed')).toBeVisible()
  })

  test('a green gate keeps its human decision and the source of each check visible', async ({ page }) => {
    const systems = [
      { ...engineering.systems[0], verdict: 'go', approvalStatus: 'pending', checks: [
        { key: 'fairness', label: 'Fairness', state: 'proven', evidenceClass: 'measured_live', evidenceId: 'run-1' },
        { key: 'oversight', label: 'Oversight', state: 'attested', evidenceClass: 'manual' },
        { key: 'environment', label: 'Environment', state: 'proven', evidenceClass: 'tool_estimated' },
      ] },
      { ...engineering.systems[1], verdict: 'no_go', approvalStatus: 'approved', checks: [
        { ...engineering.systems[1].checks[0], evidenceId: 'later-pass', failureEvidenceIds: ['fail-1', 'fail-2'] },
      ] },
    ]
    await page.route('**/ai-governance/reports/overview**', route => json(route, { ...engineering, systems }))
    await page.goto('/reports?role=engineering')
    const table = page.getByRole('region', { name: 'Release gate checks' })
    const pending = table.getByRole('row').filter({ hasText: 'Acme loan model' })
    await expect(pending).toContainText('Evidence ready', { timeout: 30_000 })
    await expect(pending).toContainText('Awaiting reviewer')
    await expect(pending.getByRole('link', { name: 'Acme loan model' })).toHaveAttribute('href', '/systems/s1')
    await expect(pending.getByRole('link', { name: 'Measured' })).toHaveAttribute('href', '/evidence?system=s1&evidence=run-1')
    await expect(pending).not.toContainText('Approval recorded')
    for (const text of ['Measured', 'Attested', 'Tool estimate']) await expect(pending.getByText(text, { exact: true })).toBeVisible()
    const blocked = table.getByRole('row').filter({ hasText: 'Acme claims agent' })
    await expect(blocked).toContainText('Release blocked')
    await expect(blocked).toContainText('Approval recorded')
    for (const n of [1, 2]) {
      await expect(blocked.getByRole('link', { name: `Fails ${n}` })).toHaveAttribute('href', `/evidence?system=s2&evidence=fail-${n}`)
    }
    await expect(blocked.locator('a[href*="later-pass"]')).toHaveCount(0)
  })

  test('a changed decision requires fresh review before sealing the engineering report', async ({ page }) => {
    let approved = false
    const pendingRevision = '1'.repeat(64)
    const approvedRevision = '2'.repeat(64)
    const submissions: string[] = []
    await page.route('**/ai-governance/reports/overview**', route => json(route, {
      ...engineering, gateRevision: approved ? approvedRevision : pendingRevision,
      systems: [{ ...engineering.systems[0], verdict: 'go', approvalStatus: approved ? 'approved' : 'pending' }],
    }))
    await page.route('**/ai-governance/reports/snapshots**', route => {
      if (route.request().method() === 'GET') return json(route, [])
      submissions.push(route.request().postDataJSON().expected_gate_revision)
      if (submissions.length === 1) return route.fulfill({ status: 409, json: { detail: 'Release checks or decisions changed.' } })
      return json(route, sealed)
    })
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/reports?role=engineering')
    const gate = page.getByRole('region', { name: 'Release gate checks' })
    await expect(gate).toContainText('Awaiting reviewer')
    expect(await gate.locator('.rp-scroll').evaluate(e => e.scrollWidth - e.clientWidth)).toBe(0)
    const button = (name: string) => page.getByRole('button', { name, exact: true })
    await button('Download report').click()
    await page.getByLabel('Summary on page one').fill('My earlier summary')
    approved = true
    await button('Approve and seal').click()
    await expect(page.getByRole('dialog').getByRole('alert')).toContainText('Release checks or decisions changed')
    await expect(button('Approve and seal')).toHaveCount(0)
    await expect(page.getByText(/Copy any edits/)).toBeVisible()
    await button('Reload report').click()
    await expect(gate).toContainText('Approval recorded')
    await button('Download report').click()
    await button('Approve and seal').click()
    await expect(page.getByRole('dialog').getByText('Sealed', { exact: true })).toBeVisible()
    expect(submissions).toEqual([pendingRevision, approvedRevision])
  })

  test('engineering separates monitoring from the history of fairness tests', async ({ page }) => {
    await page.goto('/reports?role=engineering')
    const monitoring = page.getByRole('region', { name: 'Monitoring drift' })
    await expect(monitoring).toContainText('Drift unknown · Baseline changed')
    await expect(monitoring).toContainText('Record a new snapshot against the latest fairness test')
    await expect(monitoring).not.toContainText('Stable against the baseline')
    await expect(monitoring).toContainText('Acme claims agent · No snapshot recorded')
    const system = monitoring.getByRole('link', { name: 'Acme loan model' })
    const snapshot = monitoring.getByRole('link', { name: 'Snapshot snapshot-1' })
    const baseline = monitoring.getByRole('link', { name: 'Baseline used fairness-1' })
    await expect(system).toHaveAttribute('href', '/systems/s1#watch')
    await expect(snapshot).toHaveAttribute('href', '/evidence?system=s1&evidence=snapshot-1')
    await expect(baseline).toHaveAttribute('href', '/evidence?system=s1&evidence=fairness-1')
    // Reach all three links with the keyboard so :focus-visible applies.
    await snapshot.focus()
    await page.keyboard.press('Shift+Tab')
    for (const link of [system, snapshot, baseline]) {
      await expect(link).toBeFocused()
      await expect(link).toHaveCSS('outline-width', '2px')
      await expect(link).toHaveCSS('outline-offset', '2px')
      expect(await link.evaluate((el) => el.getBoundingClientRect().height)).toBeGreaterThanOrEqual(36)
      await page.keyboard.press('Tab')
    }
    const single = page.getByRole('img', { name: 'Fairness test history for Acme claims agent' })
    await expect(single.locator('circle')).toHaveCount(1)
  })

  test('approving in the drawer shows the seal', async ({ page }) => {
    await page.goto('/reports')
    await expect(page.getByRole('heading', { name: 'Road to the audit' })).toBeVisible({ timeout: 30_000 })
    await page.getByRole('button', { name: 'Download report' }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByText('Nothing is sealed until you approve')).toBeVisible()
    await expect(dialog.getByLabel('Summary on page one')).toContainText('Acme meets 62%')
    await dialog.getByRole('button', { name: 'Approve and seal' }).click()
    await expect(dialog.getByText('Sealed', { exact: true })).toBeVisible()
    await expect(dialog.getByText(sealed.sha256)).toBeVisible()
    await expect(dialog.getByRole('button', { name: /Download Executive summary as PDF/ })).toBeVisible()
  })
})
