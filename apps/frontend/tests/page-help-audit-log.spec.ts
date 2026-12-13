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
  await page.route('**/api/proxy/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname.replace('/api/proxy', '')
    if (path === '/api/v1/auth/me') return json(route, { id: 'user-1', username: 'reviewer', email: 'reviewer@acme.test' })
    if (path === '/api/v1/organizations') return json(route, { organizations: [organization] })
    if (path === '/api/v1/ai-governance/systems') return json(route, systems)
    if (path === '/api/v1/organizations/org-1/members') return json(route, { members, total: 2 })
    if (path === '/api/v1/audit-logs') {
      auditRequests.push(url)
      const filtered = url.searchParams.has('actor') || url.searchParams.has('system_id')
      const logs = filtered ? [] : [{ id: '1', user_id: 'user-1', action: 'GET /api/v1/systems', resource_type: 'systems', resource_id: null, status: 'success', timestamp: '2026-07-19T08:00:00Z', ip_address: '10.0.0.1', user_agent: 'x', details: {} }]
      return json(route, { logs, total: filtered ? 0 : 41 })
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

test.describe('audit log filters', () => {
  test('filters are kept in the URL, sent to the API and survive a reload', async ({ page }) => {
    const requests: URL[] = []
    await mock(page, requests)
    await page.goto('/admin/audit-log')
    await expect(page.locator('#fm-main').getByRole('status')).toHaveText('41 entries')

    await page.getByLabel('System').selectOption('system-2')
    await page.getByLabel('Who').selectOption('user-2')
    await page.getByLabel('When').selectOption('30')
    await expect(page).toHaveURL(/system=system-2/)
    await expect(page).toHaveURL(/who=user-2/)
    await expect(page).toHaveURL(/days=30/)
    await expect(page.locator('#fm-main').getByRole('status')).toHaveText('0 entries')

    const last = requests[requests.length - 1].searchParams
    expect(last.get('system_id')).toBe('system-2')
    expect(last.get('actor')).toBe('user-2')
    expect(last.get('since')).toBeTruthy()

    await page.reload()
    await expect(page.getByLabel('System')).toHaveValue('system-2')
    await expect(page.getByLabel('Who')).toHaveValue('user-2')
    await expect(page.getByLabel('When')).toHaveValue('30')

    await page.goBack()
    await expect(page.getByLabel('When')).toHaveValue('')
  })
})
