import { expect, test, type Page } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

const task = {
  id: 't1', number: 7, title: 'Attach the bias test report', description: '', status: 'open', priority: 'high',
  assigneeUserId: 'user-1', assigneeAgent: null, agentAction: null, createdBy: 'user-1', dueDate: '2026-12-12',
  subject: { type: 'system', id: 'sys-a', label: 'Acme loan scoring' }, systemId: 'sys-a',
  createdAt: '2026-12-01T00:00:00Z', updatedAt: '2026-12-01T00:00:00Z', completedAt: null,
}

async function install(page: Page) {
  await installGridFixtures(page)
  // Registered after the shared fixtures, so these answers win for the task addresses.
  await page.route('**/api/proxy/api/v1/tasks**', (route) => {
    const path = new URL(route.request().url()).pathname
    const body = path.endsWith('/tasks') ? { tasks: [task] } : path.endsWith('/t1') ? { ...task, comments: [], events: [] } : []
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
  })
  // An active plan with no controls, no audits and no stored thresholds: the shared fixtures answer both with a bare list.
  await page.route('**/api/proxy/api/v1/plan**', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ exists: true, status: 'active', tasks: [], summary: {}, changes: [], discovery: { suggested: [], map: { frameworks: [] } } }) }),
  )
  await page.route(/\/internal-audits(\?|$)/, (route) => route.fulfill({ status: 200, contentType: 'application/json', body: '{"audits":[]}' }))
  await page.route('**/api/proxy/api/v1/environment/**', (route) => route.fulfill({ status: 404, contentType: 'application/json', body: '{"detail":"Not found"}' }))
}

test('the pack builder waits for the organisation before accepting a draft', async ({ page }) => {
  await install(page)
  let release!: () => void
  const ready = new Promise<void>((resolve) => { release = resolve })
  await page.route('**/api/v1/organizations', async route => {
    await ready
    await route.fallback()
  })
  const build = page.getByRole('button', { name: 'Build a pack' })
  try {
    await page.goto('/audits')
    await expect(page.getByRole('heading', { name: 'Audits', exact: true })).toBeVisible({ timeout: 30_000 })
    await expect(build).toHaveCount(0)
  } finally {
    release()
  }
  await build.first().click()
  const title = page.getByPlaceholder(/For example, release review/)
  await title.fill('Evidence for the reviewer')
  await expect(title).toHaveValue('Evidence for the reviewer')
})

test('auditor packs and internal audit are two tabs of Audits', async ({ page }) => {
  await install(page)
  await page.goto('/auditor-packs')
  await expect(page).toHaveURL(/\/audits$/)
  await expect(page.getByRole('heading', { name: 'Audits', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Build a pack' }).first()).toBeVisible()
  await page.getByRole('navigation', { name: 'Audits' }).getByRole('link', { name: 'Internal audit' }).click()
  await expect(page).toHaveURL(/\/audits\?tab=internal$/)
  await expect(page.getByRole('heading', { name: 'Start an audit' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'No internal audit yet' })).toBeVisible()
  await page.goto('/internal-audit')
  await expect(page).toHaveURL(/\/audits\?tab=internal$/)
})

test('agent audits and environment are categories of Evaluations', async ({ page }) => {
  await install(page)
  await page.goto('/agent-audits')
  await expect(page).toHaveURL(/\/evaluations\?category=agent-audits$/)
  await expect(page.getByRole('heading', { name: 'Evaluations', exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Audit checks', exact: true })).toBeVisible()
  await page.goto('/environment?system=sys-a')
  await expect(page).toHaveURL(/\/evaluations\?system=sys-a&category=environment$/)
  const categories = page.getByRole('navigation', { name: 'Category' })
  await expect(categories.getByRole('link', { name: 'Environment' })).toHaveAttribute('aria-current', 'true')
  await categories.getByRole('link', { name: 'All evaluations' }).click()
  await expect(page).toHaveURL(/\/evaluations\?system=sys-a$/)
})

test('my tasks are rows in the Review queue and the team view is on the Plan', async ({ page }) => {
  await install(page)
  await page.goto('/tasks')
  await expect(page).toHaveURL(/\/needs-you\?type=task$/)
  await expect(page.getByRole('link', { name: 'Tasks', exact: true })).toHaveCount(0)
  const row = page.locator('.fm-inbox-row', { hasText: 'Attach the bias test report' })
  await row.getByRole('button', { name: 'Open' }).click()
  await expect(page.getByRole('combobox', { name: 'Status' })).toHaveValue('open')
  await page.getByRole('link', { name: 'Open in Plan' }).click()
  await expect(page).toHaveURL(/\/plan\?task=t1$/)
  await expect(page.getByRole('heading', { name: 'Tasks', exact: true })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Open tasks by person' })).toBeVisible()
  await expect(page.getByRole('combobox', { name: 'Status' })).toHaveValue('open')
  await page.goto('/tasks?view=team&task=t1')
  await expect(page).toHaveURL(/\/plan\?view=team&task=t1$/)
})
