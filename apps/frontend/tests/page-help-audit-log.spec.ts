import { expect, test, type Page, type Route } from '@playwright/test'

const json = (route: Route, body: unknown) =>
  route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })

const organization = {
  id: 'org-1',
  name: 'Acme Assurance',
  slug: 'acme-assurance',
  owner_id: 'user-1',
  created_at: '2026-07-19T08:00:00Z',
  role: 'admin',
  permissions: ['model:read', 'model:write'],
}
const systems = [
  { id: 'system-1', workspaceId: 'workspace-1', name: 'Decisioning Agent', owner: 'team@acme.test', riskTier: 'high', lifecycleStage: 'assess', readiness: 42, metadata: {} },
  { id: 'system-2', workspaceId: 'workspace-1', name: 'Support Bot', owner: 'team@acme.test', riskTier: 'low', lifecycleStage: 'assess', readiness: 10, metadata: {} },
]
const members = [
  { id: 'm1', user_id: 'user-1', email: 'reviewer@acme.test', name: 'Reviewer', role: 'admin', status: 'active', joined_at: null },
  { id: 'm2', user_id: 'user-2', email: 'analyst@acme.test', name: 'Analyst', role: 'member', status: 'active', joined_at: null },
]

async function mock(page: Page, auditRequests: URL[] = []) {
  await page.addInitScript(() => {
    window.localStorage.setItem('access_token', 'playwright-token')
    window.localStorage.setItem('selected_org_id', 'org-1')
  })
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname.slice(url.pathname.indexOf('/api/v1/'))
    if (path === '/api/v1/auth/me') return json(route, { id: 'user-1', username: 'reviewer', email: 'reviewer@acme.test' })
    if (path === '/api/v1/organizations') return json(route, { organizations: [organization] })
    if (path === '/api/v1/ai-governance/systems') return json(route, systems)
    if (path === '/api/v1/organizations/org-1/members') return json(route, { members, total: 2 })
    if (path === '/api/v1/organizations/org-1/audit-logs') {
      auditRequests.push(url)
      const logs = [
        { id: '1', user_id: 'user-1', action: 'GET /api/v1/systems', resource_type: 'systems', resource_id: 'system-1', changes: {}, status: 'success', error_message: null, created_at: new Date().toISOString() },
        { id: '2', user_id: 'user-2', action: 'PUT /api/v1/systems', resource_type: 'systems', resource_id: 'system-2', changes: {}, status: 'success', error_message: null, created_at: new Date().toISOString() },
      ]
      // The server applies the filters; unfiltered, the log is longer than one page.
      const who = url.searchParams.get('user_id')
      const system = url.searchParams.get('system_id')
      if (!who && !system) return json(route, { logs, total: 41 })
      const hits = logs.filter((e) => (!who || e.user_id === who) && (!system || e.resource_id === system))
      return json(route, { logs: hits, total: hits.length })
    }
    return json(route, [])
  })
}

test.describe('page help', () => {
  test('the ? opens the page text, Escape closes it and focus returns', async ({ page }) => {
    await mock(page)
    await page.goto('/runs')
    const button = page.getByRole('button', { name: 'About this page' })
    await button.click()
    const panel = page.getByRole('dialog', { name: 'About this page' })
    await expect(panel).toContainText('Follow each workflow run')
    await expect(panel).toContainText('Terms on this page')
    await expect(panel.getByRole('link', { name: 'Open the docs page for Runs' })).toHaveAttribute('href', 'https://docs.fairmind.xyz/docs/app/testing/runs')
    await page.keyboard.press('Escape')
    await expect(panel).toBeHidden()
    await expect(button).toBeFocused()
  })

  test('a page without help has no ? button', async ({ page }) => {
    await mock(page)
    await page.goto('/status')
    await expect(page.getByRole('button', { name: 'Search or ask' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'About this page' })).toHaveCount(0)
  })
})

test('platform workspace counts exclude requests to join an existing team', async ({ page }) => {
  await mock(page)
  await page.route('**/api/v1/auth/me', route => json(route, { id: 'user-1', username: 'reviewer', email: 'reviewer@acme.test', role: 'admin' }))
  await page.route('**/api/v1/registrations?**', route => json(route, { requests: [{ id: 'new', join: false }, { id: 'team', join: true }] }))
  await page.goto('/settings?section=access-requests')
  await expect(page.getByText(/1 new workspace request is waiting/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'Review platform requests' })).toHaveAttribute('href', '/admin/registrations')
  await page.getByRole('link', { name: 'Team join requests' }).click()
  await expect(page.getByRole('heading', { name: 'Team join requests' })).toBeVisible()
  await expect(page.getByText('No team join requests are waiting.')).toBeVisible()
  await expect(page.getByText('POST /api/v1/organizations/org-1/roles')).toBeVisible()
})

test('CI setup generates the chosen approval policy and keeps fresh evidence opt-in', async ({ page }) => {
  await mock(page)
  // CI must use the same base the dashboard used to fetch the register, including any proxy prefix.
  const register = page.waitForRequest('**/api/v1/ai-governance/systems*')
  await page.goto('/settings?section=developers')
  const base = (await register).url().split('/api/v1/')[0].replace(/\/+$/, '')
  await expect(page.getByText(base, { exact: true })).toBeVisible()
  const policy = page.getByRole('combobox', { name: 'CI policy' })
  const yaml = page.locator('pre code').filter({ hasText: 'fairmind-gate' })
  await expect(page.getByText(/Only a go passes, even if approval is pending/)).toBeVisible()
  await expect(page.getByText(/read-only by default.*upload fails.*even after an earlier go/)).toBeVisible()
  await expect(page.getByText(/Your team controls deployment.*needs: release-gate/)).toBeVisible()
  await expect(yaml).toContainText('# predictions: artifacts/predictions.csv')
  await expect(yaml).toContainText('require-approval: "false"')
  await expect(yaml).toContainText('allow-conditional: "false"')

  await policy.click()
  await page.getByRole('option', { name: 'Require human approval' }).click()
  await expect(page.getByText(/conditional go passes only after a reviewer approves.*no go always blocks/)).toBeVisible()
  await expect(yaml).toContainText('require-approval: "true"')
  await expect(yaml).toContainText('allow-conditional: "false"')

  await policy.click()
  await page.getByRole('option', { name: 'Allow conditional go' }).click()
  await expect(page.getByText(/conditional go passes even if approval is pending/)).toBeVisible()
  await expect(yaml).toContainText('require-approval: "false"')
  await expect(yaml).toContainText('allow-conditional: "true"')
})

test('CI setup keeps past approvals separate from eligibility to release a retired system', async ({ page }) => {
  await mock(page)
  await page.route('**/api/v1/ai-governance/systems*', route => json(route, [
    { ...systems[0], lifecycleStage: 'retired' }, systems[1],
  ]))
  await page.goto('/settings?section=developers')
  await expect(page.getByText('Retired systems always block CI')).toBeVisible()
  await expect(page.getByText(/Past approvals remain in the decision history/)).toBeVisible()
  await expect(page.locator('pre code').filter({ hasText: 'fairmind-gate' })).toHaveCount(0)
  await page.getByRole('combobox', { name: 'System', exact: true }).click()
  await page.getByRole('option', { name: 'Support Bot' }).click()
  await expect(page.getByText('system-2', { exact: true })).toBeVisible()
  await expect(page.locator('pre code').filter({ hasText: 'fairmind-gate' })).toBeVisible()
})

test.describe('audit log filters', () => {
  test('the server applies the filters and the export reads every match', async ({ page }) => {
    const requests: URL[] = []
    await mock(page, requests)
    await page.goto('/settings?section=audit-log')
    await page.getByText('Additional audit report formats').click()
    await expect(page.getByText('GET /api/v1/organizations/org-1/compliance/audit-report')).toBeVisible()
    await expect(page.getByRole('status').filter({ hasText: /entries$/ })).toHaveText('Page 1 of 2, 41 entries')

    await page.getByRole('combobox', { name: 'Who' }).click()
    await page.getByRole('option', { name: 'Analyst' }).click()
    await expect(page.getByRole('status').filter({ hasText: /entries$/ })).toHaveText('Page 1 of 1, 1 entries')
    expect(requests[requests.length - 1].searchParams.get('user_id')).toBe('user-2')

    const download = page.waitForEvent('download')
    await page.getByRole('button', { name: 'Export CSV' }).click()
    expect((await download).suggestedFilename()).toMatch(/^audit-log-.*\.csv$/)
    const exported = requests[requests.length - 1]
    expect([exported.searchParams.get('user_id'), exported.searchParams.get('limit')]).toEqual(['user-2', '500'])

    await page.getByRole('combobox', { name: 'System' }).click()
    await page.getByRole('option', { name: 'Decisioning Agent' }).click()
    await expect(page.getByText('No entries match these filters.')).toBeVisible()
  })
})
