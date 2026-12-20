import { expect, test } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

test.beforeEach(async ({ page }) => {
  await installGridFixtures(page)
  // installGridFixtures restores org-1. Its membership is deliberately second.
  await page.route('**/api/v1/organizations', route => route.fulfill({ json: { organizations: [
    { id: 'other', name: 'Other organisation', role: 'admin' },
    { id: 'org-1', name: 'Selected organisation', role: 'admin' },
  ] } }))
  await page.route('**/api/v1/ai-governance/applicability/suggest**', route => {
    const { use, decidesAboutPeople } = route.request().postDataJSON()
    return route.fulfill({ json: {
      rulesVersion: '2026-12', tier: use && typeof decidesAboutPeople === 'boolean' ? 'low' : null,
      uses: [{ key: 'internal', label: 'Internal operations' }], tierRules: [], frameworks: [], rules: [],
    } })
  })
})

test('registration explains missing answers and jumps to each field, including an override reason', async ({ page }) => {
  await page.goto('/onboard')
  const register = page.getByRole('button', { name: 'Register system', exact: true })
  await expect(register).toBeDisabled()
  await page.getByLabel('Name', { exact: true }).fill('Ticket routing')
  await page.getByLabel('Owner', { exact: true }).fill('Support')
  await page.getByLabel('Workspace name', { exact: true }).fill('Operations')
  await page.getByLabel('Workspace owner', { exact: true }).fill('Ops')
  const jump = page.getByRole('link', { name: 'Choose what the system does' })
  await expect(jump).toBeVisible()
  await jump.click()
  const use = page.getByLabel('What does it decide or do?')
  await expect(use).toBeFocused()
  await use.selectOption('internal')
  await page.getByRole('link', { name: 'Answer the question about decisions affecting people' }).click()
  const people = page.getByRole('group', { name: /decisions about individual people/ })
  await expect(people.getByRole('button', { name: 'Yes' })).toBeFocused()
  await people.getByRole('button', { name: 'No', exact: true }).click()
  await expect(register).toBeEnabled()
  await page.getByLabel('Risk tier', { exact: true }).selectOption('high')
  await expect(register).toBeDisabled()
  await page.getByRole('link', { name: 'Explain the change in at least 12 characters' }).click()
  const reason = page.getByLabel('Why you are changing the suggestion')
  await expect(reason).toBeFocused()
  await reason.fill('Independent review required')
  await expect(register).toBeEnabled()

  // A failed tier confirmation must retry on the same system and organisation.
  const writes: string[] = []
  await page.route('**/api/v1/ai-governance/**', async route => {
    const req = route.request()
    if (!['POST', 'PUT'].includes(req.method())) return route.fallback()
    const url = new URL(req.url())
    const path = url.pathname.split('/ai-governance/')[1]
    if (path === 'applicability/suggest') return route.fallback()
    expect(url.searchParams.get('org_id')).toBe('org-1')
    writes.push(path)
    if (path === 'workspaces') return route.fulfill({ json: { id: 'ws-1' } })
    if (path === 'systems') return route.fulfill({ json: {
      id: 'sys-a', workspaceId: 'ws-1', name: 'Ticket routing', riskTier: 'high', owner: 'Support', lifecycleStage: 'onboard',
    } })
    if (writes.length === 3) return route.fulfill({ status: 422, json: { detail: 'Retry the confirmation' } })
    return route.fulfill({ json: {} })
  })
  await register.click()
  await page.getByRole('button', { name: 'Record tier and rules' }).click()
  await page.waitForURL('**/systems/sys-a')
  expect(writes).toEqual(['workspaces', 'systems', 'systems/sys-a/applicability', 'systems/sys-a/applicability'])
})

test('CSV import pins the selected organisation, explains confirmation and retries only failed rows', async ({ page }) => {
  const writes: Array<{ org: string | null, name: string, id: string }> = []
  await page.route('**/api/v1/ai-governance/{systems,workspaces}**', async route => {
    const req = route.request()
    if (req.method() !== 'POST') return route.fallback()
    const { name, id } = req.postDataJSON()
    writes.push({ org: new URL(req.url()).searchParams.get('org_id'), name, id })
    if (name === 'Second' && writes.length === 3) return route.fulfill({ status: 422, json: { detail: 'Try this row again' } })
    return route.fulfill({ json: { id } })
  })
  await page.goto('/onboard#import')
  await page.getByLabel('CSV file').setInputFiles({
    name: 'systems.csv', mimeType: 'text/csv', buffer: Buffer.from('name,risk_tier\nFirst,medium\nSecond,low\n'),
  })
  const form = page.locator('#import')
  await expect(form.getByText('Selected organisation', { exact: true })).toBeVisible()
  await expect(form.getByText(/confirm the tier and rules on each system file/i)).toBeVisible()
  await form.getByLabel('Workspace for these systems').fill('Support')
  await form.getByLabel('Owner when a row names none').fill('Owner')
  await form.getByRole('button', { name: 'Register 2 systems' }).click()
  await form.getByRole('button', { name: 'Retry 1 failed' }).click()
  await expect(form.getByRole('link', { name: 'Second' })).toHaveAttribute('href', /^\/systems\//)
  expect(writes.map(w => w.name)).toEqual(['Support', 'First', 'Second', 'Support', 'Second'])
  expect(writes.every(w => w.org === 'org-1')).toBe(true)
  expect(writes[3].id).toBe(writes[0].id)
  expect(writes[4].id).toBe(writes[2].id)
})

test('registration cannot write without an organisation', async ({ page }) => {
  await page.route('**/api/v1/organizations', route => route.fulfill({ json: { organizations: [] } }))
  await page.goto('/onboard')
  await expect(page.getByRole('heading', { name: 'You are not in an organisation yet' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Register system', exact: true })).toHaveCount(0)
  await expect(page.getByLabel('CSV file')).toHaveCount(0)
})
