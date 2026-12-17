import { expect, test, type Page } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

const journey = (key: string, name: string, workflows: Array<{ id: string; name: string; stage: string; status: string | null }>) => ({
  key, name, pillar: 'GOVERN', active: 4, coveredAll: 2, coveredInstalled: 1, contributingPacks: [], type: null, binding: null, workflows,
  waiting: workflows.filter((w) => w.status === 'waiting').length,
})
const review = { id: 'wf-review', name: 'Access review', stage: 'operate', status: 'done' }
const drill = { id: 'wf-drill', name: 'Incident drill', stage: 'operate', status: 'waiting' }

async function fixtures(page: Page) {
  await installGridFixtures(page, {
    framework: { key: 'ISO42001', name: 'ISO 42001' },
    systems: [{ id: 'sys-a', name: 'Grid system A', riskTier: 'low' }],
    requirements: [{ key: 'ISO42001|4.1', cells: [{ state: 'open', checks: [] }] }],
    unconfirmed: 0, notInScope: 0,
  })
  await page.route(/\/api\/v1\/packs\/journeys(?:\?|$)/, (route) =>
    route.fulfill({ json: [journey('ISO42001', 'ISO 42001', [review, drill]), journey('NIST', 'NIST AI RMF', [review])] }),
  )
}

test('Runs lists each workflow once, waiting first, with every framework it counts toward', async ({ page }) => {
  await fixtures(page)
  await page.goto('/runs?tab=workflows')
  const rows = page.getByRole('table', { name: 'Workflows' }).locator('tbody tr')
  await expect(rows).toHaveCount(2)
  await expect(rows.nth(0)).toContainText('Incident drill')
  await expect(rows.nth(0)).toContainText('Waiting')
  await expect(rows.nth(1)).toContainText('ISO 42001, NIST AI RMF')
  await expect(page.getByRole('link', { name: 'Access review' })).toHaveAttribute('href', '/compliance/workflows/wf-review')
})

test('the retired /compliance addresses open the tab that took each view', async ({ page }) => {
  await fixtures(page)
  await page.goto('/compliance?view=workflows')
  await expect(page).toHaveURL(/\/runs\?.*tab=workflows/)
  await page.goto('/compliance?view=packs&system=sys-a')
  await expect(page).toHaveURL(/\/frameworks\?.*tab=packs/)
  await expect(page).toHaveURL(/[?&]system=sys-a/)
  await expect(page.getByRole('combobox', { name: 'Pillar' })).toBeVisible()
  await page.goto('/compliance')
  await expect(page).toHaveURL(/\/frameworks$/)
})
