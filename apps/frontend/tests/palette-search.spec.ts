import { expect, test, type Page, type Route } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

const hit = (id: string, label: string, status: string | null, systemId = 'sys-a', systemName = 'Grid system A') => ({ id, label, systemId, systemName, status })
const empty = { systems: [], checks: [], findings: [], evidence: [], reports: [] }
const records = {
  systems: [hit('sys-a', 'Acme lending', 'govern')],
  checks: [hit('run-1', 'Acme release check', 'blocked')],
  findings: [hit('risk-1', 'Acme bias gap', 'open')],
  evidence: [hit('ev-1', 'Acme audit log', 'collected')],
  reports: [hit('rep-1', 'Acme assurance report', 'approved')],
}

async function openPalette(page: Page, search: (route: Route) => Promise<void> | void, seen: string[] = []) {
  await installGridFixtures(page)
  await page.route('**/api/v1/search**', async (route) => {
    seen.push(new URL(route.request().url()).searchParams.get('q') ?? '')
    await search(route)
  })
  await page.goto('/policies')
  await page.getByRole('button', { name: 'Search or ask' }).click()
  return page.getByRole('combobox', { name: /search/i }).or(page.getByRole('dialog').getByRole('textbox')).first()
}

const json = (route: Route, body: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })

test.describe('Search or ask palette', () => {
  test('groups records, names the system on each row and puts pages last', async ({ page }) => {
    const seen: string[] = []
    const input = await openPalette(page, (r) => json(r, records), seen)
    await input.fill('evidence') // also matches the Evidence page, so the Pages group shows
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByText('Acme release check')).toBeVisible({ timeout: 30_000 })
    const text = (await dialog.innerText()).replace(/\s+/g, ' ')
    const order = ['Systems', 'Checks', 'Findings', 'Evidence', 'Reports', 'Pages'].map((g) => text.indexOf(g))
    expect(order.every((i) => i >= 0)).toBe(true)
    expect([...order].sort((a, b) => a - b)).toEqual(order)
    await expect(dialog.getByText('Grid system A - Blocked')).toBeVisible()
    await expect(dialog.getByText('Grid system A - Open')).toBeVisible()
    await expect(dialog.getByText('Grid system A - Approved')).toBeVisible()
    expect(seen).toEqual(['evidence']) // one request for the finished word, not one per key
  })

  test('typing is debounced into one request', async ({ page }) => {
    const seen: string[] = []
    const input = await openPalette(page, (r) => json(r, empty), seen)
    await input.pressSequentially('acme', { delay: 30 })
    await expect.poll(() => seen, { timeout: 30_000 }).toEqual(['acme'])
    await page.waitForTimeout(600) // a late second request would show here
    expect(seen).toEqual(['acme'])
  })

  test('a pasted record id jumps to that record first and opens its page', async ({ page }) => {
    const input = await openPalette(page, (r) => json(r, { ...empty, findings: [hit('risk-1', 'Acme bias gap', 'open')], evidence: [hit('risk-1x', 'Mentions risk-1', 'collected')] }))
    await input.fill('risk-1')
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByText('Acme bias gap')).toBeVisible({ timeout: 30_000 })
    const text = await dialog.innerText()
    expect(text.indexOf('Findings')).toBeLessThan(text.indexOf('Evidence'))
    await input.press('ArrowDown')
    await input.press('Enter')
    await expect(page).toHaveURL(/\/findings\?system=sys-a&finding=risk-1$/, { timeout: 30_000 })
  })

  test('a failed search says search is unavailable, not no results', async ({ page }) => {
    const input = await openPalette(page, (r) => r.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"down"}' }))
    await input.fill('acme')
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByText(/Search is unavailable/)).toBeVisible({ timeout: 60_000 })
    await expect(dialog.getByText('No results')).toHaveCount(0)
  })
})
