import { expect, test } from '@playwright/test'
import { GRID_FW, installGridFixtures, layoutFacts, ONE_PER_TIER } from './grid-fixtures'

test.describe('Frameworks grid', () => {
  test.beforeEach(async ({ page }) => installGridFixtures(page))

  test('/frameworks lists the frameworks and links to each grid', async ({ page }) => {
    await page.route('**/api/v1/ai-governance/packs/frameworks?**', route => route.fulfill({ json: [{ key: GRID_FW, name: 'ISO/IEC 42001' }] }))
    await page.route('**/api/v1/ai-governance/organizations/org-1/frameworks', route => route.fulfill({ json: [{ framework_key: 'iso-42001', name: 'ISO/IEC 42001' }] }))
    await page.goto('/frameworks')
    await expect(page).toHaveURL(/\/frameworks$/)
    const followed = page.getByRole('region', { name: 'You follow 1' })
    await expect(followed.getByRole('link', { name: 'ISO/IEC 42001:2023' })).toHaveAttribute('href', `/frameworks/${GRID_FW}`, { timeout: 30_000 })
    await expect(followed.getByRole('img', { name: /1 of 2 met/ })).toBeVisible()
    await expect(followed.getByText('Scope review · Clause mapping and audit export · System reports after assignment')).toBeVisible()
  })

  test('the framework page maps every requirement and opens its trace', async ({ page }) => {
    await page.goto(`/frameworks/${GRID_FW}`)
    const map = page.getByRole('region', { name: 'Requirement map' })
    const square = map.getByRole('link', { name: /^9\.1 .*: Open$/ })
    await expect(square).toBeVisible({ timeout: 30_000 })
    await expect(page.getByRole('complementary', { name: 'Needs work' }).getByText('9.1')).toBeVisible()
    await square.click()
    await expect(page).toHaveURL(new RegExp(`/frameworks/${GRID_FW}/9\\.1`))
    await expect(page.getByRole('heading', { name: 'Choose a system' })).toBeVisible()
    await page.getByRole('navigation', { name: 'AI system' }).getByRole('link', { name: 'Grid system A' }).click()
    await expect(page.getByRole('region', { name: /^Trace/ })).toBeVisible({ timeout: 30_000 })
    await expect(page.getByText('FMC-MON-01 Monitoring')).toBeVisible()
  })

  test('by system renders one grid, one legend, at most three cards', async ({ page }) => {
    await page.goto(`/frameworks/${GRID_FW}?view=matrix`)
    const grid = page.locator('[data-mx="fwsys"]')
    await expect(grid).toBeVisible({ timeout: 30_000 })
    await expect(page.getByRole('heading', { level: 1 })).toContainText('requirement')
    await expect(grid.getByRole('link', { name: 'Grid system A' })).toBeVisible()
    await expect(grid.getByText('Interested parties')).toHaveCount(0)
    await page.getByRole('button', { name: /Show all/ }).click()
    await expect(grid.getByText('Interested parties')).toBeVisible()
    const facts = await layoutFacts(page)
    expect(facts.cards).toBeLessThanOrEqual(3)
    expect(facts.legends).toBe(1)
  })

  test('a cell is focusable and Enter opens its drawer', async ({ page }) => {
    await page.goto(`/frameworks/${GRID_FW}?view=matrix`)
    const cell = page.locator('[data-mx="fwsys"] button.fm-cel').first()
    await expect(cell).toBeVisible({ timeout: 30_000 })
    await cell.focus()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('dialog')).toBeVisible()
  })

  test('by control shows the crosswalk relation', async ({ page }) => {
    await page.goto(`/frameworks/${GRID_FW}?view=controls`)
    const grid = page.locator('[data-mx="fwctl"]')
    await expect(grid.locator('tbody .fm-cel.r3')).toHaveCount(1, { timeout: 30_000 })
    expect((await layoutFacts(page)).legends).toBe(1)
  })

  test('adjacent one-system tiers keep their group labels apart', async ({ page }) => {
    await page.unrouteAll({ behavior: 'ignoreErrors' })
    await installGridFixtures(page, ONE_PER_TIER)
    await page.goto(`/frameworks/${GRID_FW}?view=matrix`)
    const grid = page.locator('[data-mx="fwsys"]')
    await expect(grid.getByRole('link', { name: 'Grid system D' })).toBeVisible({ timeout: 30_000 })
    const rects = await grid.locator('.mx-gl span').evaluateAll((els) =>
      els.map((el) => {
        const r = document.createRange()
        r.selectNodeContents(el)
        const b = r.getBoundingClientRect()
        return { text: el.textContent, left: b.left, right: b.right, top: b.top, bottom: b.bottom }
      }),
    )
    expect(rects.map((r) => r.text)).toEqual(['Org', 'Critical', 'High', 'Medium'])
    for (let i = 1; i < rects.length; i++) {
      const a = rects[i - 1]
      const b = rects[i]
      expect(a.right <= b.left + 0.5 || a.bottom <= b.top + 0.5 || b.bottom <= a.top + 0.5, `${a.text} and ${b.text} overlap`).toBe(true)
    }
  })

  test('no page horizontal scroll at 375px', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 812 })
    await page.goto(`/frameworks/${GRID_FW}?view=matrix`)
    await expect(page.locator('[data-mx="fwsys"]')).toBeVisible({ timeout: 30_000 })
    expect((await layoutFacts(page)).overflow).toBeLessThanOrEqual(0)
    for (const path of [`/frameworks/${GRID_FW}`, `/frameworks/${GRID_FW}/9.1`]) {
      await page.goto(path)
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible({ timeout: 30_000 })
      expect((await layoutFacts(page)).overflow, path).toBeLessThanOrEqual(0)
    }
  })
})
