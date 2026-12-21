import { expect, test, type Page } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

test.beforeEach(async ({ page }) => {
  await installGridFixtures(page, undefined, { preserveOrg: true })
  // Start with the second membership and let the real organisation switcher persist changes.
  await page.addInitScript(() => {
    if (!localStorage.getItem('selected_org_id')) localStorage.setItem('selected_org_id', 'org-1')
  })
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
  let workspaceId = ''
  let systemId = ''
  await page.route('**/api/v1/ai-governance/**', async route => {
    const req = route.request()
    if (!['POST', 'PUT'].includes(req.method())) return route.fallback()
    const url = new URL(req.url())
    const path = url.pathname.split('/ai-governance/')[1]
    if (path === 'applicability/suggest') return route.fallback()
    expect(url.searchParams.get('org_id')).toBe('org-1')
    writes.push(path)
    if (path === 'workspaces') {
      workspaceId = req.postDataJSON().id
      expect(workspaceId).toBeTruthy()
      return route.fulfill({ json: { id: workspaceId } })
    }
    if (path === 'systems') {
      const body = req.postDataJSON()
      systemId = body.id
      expect(systemId).toBeTruthy()
      expect(body.workspace_id).toBe(workspaceId)
      return route.fulfill({ json: {
        id: systemId, workspaceId, name: body.name, riskTier: body.risk_tier, owner: body.owner, lifecycleStage: body.lifecycle_stage,
      } })
    }
    if (writes.length === 3) return route.fulfill({ status: 422, json: { detail: 'Retry the confirmation' } })
    return route.fulfill({ json: {} })
  })
  await register.click()
  await page.getByRole('button', { name: 'Record tier and rules' }).click()
  await page.waitForURL(`**/systems/${systemId}`)
  expect(writes).toEqual(['workspaces', 'systems', `systems/${systemId}/applicability`, `systems/${systemId}/applicability`])
})

test('CSV retry survives reload and organisation switches without duplicating successful rows', async ({ page }) => {
  type Write = { id: string; name: string; owner: string; workspace_id?: string; metadata?: Record<string, string> }
  const writes: Write[] = []
  const systems = new Map<string, Record<string, unknown>>()
  let firstConfirmed = false
  await page.route('**/api/v1/ai-governance/{systems,workspaces}**', async route => {
    const req = route.request()
    const url = new URL(req.url())
    const org = url.searchParams.get('org_id')
    if (req.method() === 'GET' && url.pathname.endsWith('/systems')) {
      const rows = [...systems.values()].map(row => ({
        ...row, applicability: firstConfirmed && row.name === 'First' ? { tier: 'medium', evidenceId: 'ev-first' } : null,
      }))
      return route.fulfill({ json: org === 'org-1' ? rows : [] })
    }
    if (req.method() !== 'POST') return route.fallback()
    expect(org).toBe('org-1')
    const body = req.postDataJSON()
    writes.push(body)
    expect(body.id).toBeTruthy()
    if (url.pathname.endsWith('/workspaces')) return route.fulfill({ json: body })
    if (body.name === 'Second' && writes.length === 3) {
      return route.fulfill({ status: 422, json: { detail: 'Try this row again' } })
    }
    const row = {
      id: body.id, workspaceId: body.workspace_id, name: body.name, owner: body.owner,
      riskTier: body.risk_tier, lifecycleStage: body.lifecycle_stage, metadata: body.metadata,
    }
    systems.set(row.id, row)
    return route.fulfill({ json: row })
  })
  await page.goto('/onboard#import')
  const form = page.locator('#import')
  const organisation = page.getByRole('combobox', { name: 'Organisation' })
  const retry = form.getByRole('button', { name: 'Retry 1 system' })
  const pending = form.getByRole('link', { name: 'Confirm tier and rules' })
  const row = (name: string) => form.getByRole('listitem').filter({ hasText: name })
  const url = (id: string) => `/systems/${encodeURIComponent(id)}?stage=onboard&from=csv-import`
  await expect(form).toContainText('Selected organisation')
  await page.getByLabel('CSV file').setInputFiles({
    name: 'systems.csv', mimeType: 'text/csv',
    buffer: Buffer.from('name,risk_tier,owner,version\nFirst,medium,,1.10\nBad,unknown,,\nSecond,low,Reviewer,2\n'),
  })
  await expect(form).toContainText('1 row excluded')
  await expect(form).toContainText('Line 3')
  await expect(form).toContainText(/risk tier/i)
  await form.getByLabel('Workspace for these systems').fill('Support')
  await form.getByLabel('Owner when a row names none').fill('Owner')
  await form.getByRole('button', { name: 'Register 2 systems' }).click()
  await expect(retry).toBeEnabled()
  expect(writes.map(w => w.name)).toEqual(['Support', 'First', 'Second'])
  expect(writes[1]).toMatchObject({
    workspace_id: writes[0].id, owner: 'Owner', metadata: { created_from: 'csv_import', system_version: '1.10' },
  })
  expect(writes[2]).toMatchObject({ workspace_id: writes[0].id, owner: 'Reviewer' })
  await expect(pending).toHaveAttribute('href', url(writes[1].id))

  await page.reload()
  await expect(retry).toBeEnabled()
  await expect(form.getByLabel('Workspace for these systems')).toHaveCount(0)
  await expect(form).toContainText('Support')
  await expect(pending).toHaveAttribute('href', url(writes[1].id))
  await organisation.selectOption('other')
  await expect(form).toContainText('Other organisation')
  await expect(form).not.toContainText('systems.csv')
  await expect(pending).toHaveCount(0)
  await expect(retry).toHaveCount(0)
  await organisation.selectOption('org-1')
  await expect(form).toContainText('Selected organisation')
  await expect(retry).toBeEnabled()
  expect(writes).toHaveLength(3)
  await retry.click()
  await expect(form).toContainText('2 of 2 registered')
  expect(writes).toHaveLength(4)
  expect(writes[3]).toEqual(writes[2])
  await expect(pending).toHaveCount(2)
  await expect(row('First').getByRole('link', { name: 'Confirm tier and rules' })).toHaveAttribute('href', url(writes[1].id))
  await expect(row('Second').getByRole('link', { name: 'Confirm tier and rules' })).toHaveAttribute('href', url(writes[2].id))

  // The register, rather than the saved batch, determines which systems still need confirmation.
  firstConfirmed = true
  await page.reload()
  await expect(row('First')).toContainText('Confirmed')
  await expect(pending).toHaveAttribute('href', url(writes[2].id))
  await form.getByRole('button', { name: 'Start another import' }).click()
  await expect(form).toContainText(/can create duplicates/)
  await page.getByRole('button', { name: 'Clear import progress' }).click()
  await expect(form.getByLabel('CSV file')).toBeEnabled()
  await page.reload()
  await expect(form.getByLabel('CSV file')).toBeEnabled()
  await expect(pending).toHaveCount(0)
  await expect(form).not.toContainText('systems.csv')
  expect(writes).toHaveLength(4)
})

test('a workspace retry retains its ID and rate limiting pauses the batch at the affected row', async ({ page }) => {
  const writes: { name: string, id: string }[] = []
  await page.route('**/api/v1/ai-governance/{systems,workspaces}**', async route => {
    const req = route.request()
    if (req.method() !== 'POST') return route.fallback()
    const body = req.postDataJSON()
    writes.push({ name: body.name, id: body.id })
    if (writes.length === 1) return route.abort('failed')
    if (writes.length === 4) return route.fulfill({ status: 429, json: { detail: 'Limit reached' } })
    return route.fulfill({ json: { id: body.id, workspaceId: body.workspace_id } })
  })
  await page.goto('/onboard#import')
  const form = page.locator('#import')
  await form.getByLabel('CSV file').setInputFiles({
    name: 'systems.csv', mimeType: 'text/csv',
    buffer: Buffer.from('name,risk_tier\nFirst,medium\nSecond,low\nThird,low\n'),
  })
  await form.getByLabel('Workspace for these systems').fill('Support')
  await form.getByLabel('Owner when a row names none').fill('Owner')
  await form.getByRole('button', { name: 'Register 3 systems' }).click()
  await expect(form.getByRole('alert')).toContainText('did not confirm')
  await page.reload()
  await form.getByRole('button', { name: 'Retry 3 systems' }).click()
  await expect(form).toContainText('Request limit reached')
  await expect(form.getByRole('button', { name: 'Retry 2 systems' })).toBeEnabled()
  expect(writes.map(w => w.name)).toEqual(['Support', 'Support', 'First', 'Second'])
  expect(writes[0]).toEqual(writes[1])
  await page.reload()
  await form.getByRole('button', { name: 'Retry 2 systems' }).click()
  await expect(form).toContainText('3 of 3 registered')
  expect(writes.map(w => w.name)).toEqual(['Support', 'Support', 'First', 'Second', 'Second', 'Third'])
  expect(writes[3]).toEqual(writes[4])
})

async function startCsvBatch(page: Page, interruptSecondRow?: 401 | 502) {
  const writes: { name: string; id: string; token: string }[] = []
  const systems = new Map<string, Record<string, unknown>>()
  await page.route('**/api/v1/ai-governance/{systems,workspaces}**', route => {
    const request = route.request()
    const url = new URL(request.url())
    if (request.method() === 'GET' && url.pathname.endsWith('/systems')) {
      expect(url.searchParams.get('org_id')).toBe('org-1')
      return route.fulfill({ json: [...systems.values()] })
    }
    if (request.method() !== 'POST') return route.fallback()
    expect(url.searchParams.get('org_id')).toBe('org-1')
    const body = request.postDataJSON()
    expect(body.id).toBeTruthy()
    writes.push({ name: body.name, id: body.id, token: request.headers().authorization })
    if (url.pathname.endsWith('/workspaces')) return route.fulfill({ json: body })
    if (interruptSecondRow && body.name === 'Second' && writes.length === 3) {
      return route.fulfill({ status: interruptSecondRow, json: { detail: 'Interrupted' } })
    }
    const record = {
      id: body.id, workspaceId: body.workspace_id, name: body.name, owner: body.owner,
      riskTier: body.risk_tier, lifecycleStage: body.lifecycle_stage, metadata: body.metadata,
    }
    systems.set(body.id, record)
    return route.fulfill({ json: record })
  })
  await page.goto('/onboard#import')
  const form = page.locator('#import')
  await form.getByLabel('CSV file').setInputFiles({
    name: 'systems.csv', mimeType: 'text/csv',
    buffer: Buffer.from('name,risk_tier\nFirst,medium\nSecond,low\nThird,low\n'),
  })
  await form.getByLabel('Workspace for these systems').fill('Support')
  await form.getByLabel('Owner when a row names none').fill('Owner')
  await form.getByRole('button', { name: 'Register 3 systems' }).click()
  return { form, writes, systems }
}

test('an initially unscoped token refreshes in the selected organisation when it expires during CSV import', async ({ page }) => {
  const refreshes: unknown[] = []
  await page.route('**/api/v1/auth/refresh', route => {
    refreshes.push(route.request().postDataJSON())
    return route.fulfill({ json: { access_token: 'renewed-org-1' } })
  })
  const { form, writes } = await startCsvBatch(page, 401)
  await expect(form).toContainText('3 of 3 registered')
  expect(refreshes).toEqual([{ org_id: 'org-1' }])
  expect(writes.map(w => w.name)).toEqual(['Support', 'First', 'Second', 'Second', 'Third'])
  expect(writes[2].token).toBe('Bearer playwright-token')
  expect(writes[3]).toEqual({ ...writes[2], token: 'Bearer renewed-org-1' })
  expect(writes[4].token).toBe('Bearer renewed-org-1')
})

test('a gateway failure pauses CSV registration until the unfinished rows are retried', async ({ page }) => {
  const { form, writes } = await startCsvBatch(page, 502)
  const retry = form.getByRole('button', { name: 'Retry 2 systems' })
  await expect(form).toContainText('The server did not confirm the save')
  await expect(retry).toBeEnabled()
  expect(writes.map(w => w.name)).toEqual(['Support', 'First', 'Second'])
  await page.reload()
  await retry.click()
  await expect(form).toContainText('3 of 3 registered')
  expect(writes.map(w => w.name)).toEqual(['Support', 'First', 'Second', 'Second', 'Third'])
  expect(writes[3]).toEqual(writes[2])
})

test('the restored CSV checklist refreshes a second review without registering again', async ({ page }) => {
  const { form, systems, writes } = await startCsvBatch(page)
  const row = form.getByRole('listitem').filter({ hasText: 'Second' })
  await expect(form.getByRole('link', { name: 'Confirm tier and rules' })).toHaveCount(3)
  const id = writes[2].id
  const review = { tier: 'low', suggestedTier: 'high', tierBelowSuggestion: true, evidenceId: 'ev-second' }
  systems.set(id, { ...systems.get(id), applicability: { ...review, overrideAcceptedBy: null } })
  await page.reload()
  await expect(row).toContainText('Awaiting second review')

  systems.set(id, { ...systems.get(id), applicability: { ...review, overrideAcceptedBy: 'reviewer-2' } })
  await form.getByRole('button', { name: 'Refresh confirmations' }).click()
  await expect(row).toContainText('Confirmed')
  await expect(form.getByRole('link', { name: 'Confirm tier and rules' })).toHaveCount(2)

  // A colleague confirms another row while the importer is viewing the inventory.
  await page.getByRole('link', { name: 'AI systems', exact: true }).last().click()
  await expect(page.getByRole('heading', { name: 'AI systems', exact: true })).toBeVisible()
  const first = writes[1].id
  systems.set(first, { ...systems.get(first), applicability: { tier: 'medium', evidenceId: 'ev-first' } })
  await page.getByRole('link', { name: 'Register systems', exact: true }).click()
  await expect(form.getByRole('listitem').filter({ hasText: 'First' })).toContainText('Confirmed')
  await expect(form.getByRole('link', { name: 'Confirm tier and rules' })).toHaveCount(1)
  expect(writes).toHaveLength(4)
})

test('CSV files above the batch limit cannot register a partial inventory', async ({ page }) => {
  const writes: string[] = []
  page.on('request', request => {
    if (request.method() === 'POST' && /\/ai-governance\/(systems|workspaces)$/.test(new URL(request.url()).pathname)) {
      writes.push(request.url())
    }
  })
  await page.goto('/onboard#import')
  const form = page.locator('#import')
  const rows = Array.from({ length: 1001 }, (_, i) => `System ${i},low`)
  await form.getByLabel('CSV file').setInputFiles({
    name: 'overflow.csv', mimeType: 'text/csv', buffer: Buffer.from(['name,risk_tier', ...rows].join('\n')),
  })
  await expect(form).toContainText(/split.*1,000 data rows/i)
  await expect(form.getByRole('button', { name: /^Register/, disabled: false })).toHaveCount(0)
  expect(writes).toEqual([])
})

test('registration cannot write without an organisation', async ({ page }) => {
  await page.route('**/api/v1/organizations', route => route.fulfill({ json: { organizations: [] } }))
  await page.goto('/onboard')
  await expect(page.getByRole('heading', { name: 'You are not in an organisation yet' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Register system', exact: true })).toHaveCount(0)
  await expect(page.getByLabel('CSV file')).toHaveCount(0)
})
