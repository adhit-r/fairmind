import { expect, test, type Page } from '@playwright/test'

async function installMemberships(page: Page, saved?: string) {
  const rotations: unknown[] = []
  const systems: { id: string | null, token: string }[] = []
  let deny = false
  await page.addInitScript(saved => {
    if (localStorage.getItem('access_token')) return
    localStorage.setItem('access_token', 'access-B')
    if (saved) localStorage.setItem('selected_org_id', saved)
  }, saved)
  await page.route('**/api/v1/**', async route => {
    const request = route.request()
    const url = new URL(request.url())
    const token = request.headers().authorization
    if (url.pathname.endsWith('/auth/me')) {
      return route.fulfill({ json: { id: 'member', username: 'member', email: 'member@example.test' } })
    }
    if (url.pathname.endsWith('/organizations')) {
      return route.fulfill({ json: {
        active_org_id: token === 'Bearer access-A' ? 'A' : 'B',
        organizations: [
          { id: 'A', name: 'First', role: 'admin' },
          { id: 'B', name: 'Second', role: 'viewer' },
        ],
      } })
    }
    if (url.pathname.endsWith('/auth/refresh')) {
      const body = request.postDataJSON()
      rotations.push(body)
      if (deny) return route.fulfill({ status: 403, json: { detail: 'Unavailable' } })
      return route.fulfill({ json: { access_token: `access-${body.org_id}` } })
    }
    if (url.pathname.endsWith('/applicability/suggest')) {
      return route.fulfill({ json: { rulesVersion: '1', tier: null, uses: [], tierRules: [], frameworks: [], rules: [] } })
    }
    if (url.pathname.endsWith('/ai-governance/systems')) systems.push({ id: url.searchParams.get('org_id'), token })
    return route.fulfill({ json: [] })
  })
  return {
    rotations, systems,
    deny: (value: boolean) => { deny = value },
    switcher: page.getByRole('combobox', { name: 'Organisation', exact: true }),
    preference: () => page.evaluate(() => localStorage.getItem('selected_org_id')),
  }
}

test('starts in the active organisation even when it is second, then switches and reloads once', async ({ page }) => {
  const scope = await installMemberships(page)
  await page.goto('/onboard')
  await expect(scope.switcher).toHaveValue('B')
  await expect.poll(() => scope.systems).toContainEqual({ id: 'B', token: 'Bearer access-B' })
  expect(scope.rotations).toEqual([])
  await Promise.all([
    page.waitForEvent('load'),
    scope.switcher.selectOption('A'),
  ])
  await expect(scope.switcher).toHaveValue('A')
  await expect.poll(() => scope.systems).toContainEqual({ id: 'A', token: 'Bearer access-A' })
  expect(scope.rotations).toEqual([{ org_id: 'A' }])
  expect(await scope.preference()).toBe('A')
})

test('aligns a saved membership before mounting the system registry', async ({ page }) => {
  const scope = await installMemberships(page, 'A')
  await page.goto('/onboard')
  await expect(scope.switcher).toHaveValue('A')
  await expect.poll(() => scope.systems.length).toBeGreaterThan(0)
  expect(scope.systems.every(({ id, token }) => id === 'A' && token === 'Bearer access-A')).toBe(true)
  expect(scope.rotations).toEqual([{ org_id: 'A' }])
})

test('an unavailable choice hides stale records and can be retried without changing the saved membership', async ({ page }) => {
  const scope = await installMemberships(page, 'former-org')
  scope.deny(true)
  await page.goto('/onboard')
  await expect(scope.switcher).toHaveValue('B')
  await scope.switcher.selectOption('A')
  await expect(page.getByRole('alert').filter({ hasText: 'Could not switch to First' })).toBeVisible()
  await expect(scope.switcher).toHaveCount(0)
  expect(await scope.preference()).toBe('B')
  scope.deny(false)
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(scope.switcher).toHaveValue('A')
  expect(scope.rotations).toEqual([{ org_id: 'A' }, { org_id: 'A' }])
})

test('can recover from a rejected saved choice without loading data in the wrong organisation', async ({ page }) => {
  const scope = await installMemberships(page, 'A')
  scope.deny(true)
  await page.goto('/onboard')
  await expect(page.getByRole('alert').filter({ hasText: 'Could not switch to First' })).toBeVisible()
  expect(scope.systems).toEqual([])
  await page.getByRole('button', { name: 'Use current organisation' }).click()
  await expect(scope.switcher).toHaveValue('B')
  expect(scope.rotations).toEqual([{ org_id: 'A' }])
  expect(await scope.preference()).toBe('B')
})

test('retrying a failed membership lookup on Discovery uses the confirmed organisation', async ({ page }) => {
  const scope = await installMemberships(page)
  await page.route('**/api/v1/organizations', route => route.fulfill({
    status: 403, json: { detail: 'Membership check failed' },
  }), { times: 1 })
  await page.goto('/discovery')
  await expect(page.getByRole('heading', { name: 'Your organisations could not load', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(scope.switcher).toHaveValue('B')
  await expect.poll(() => scope.systems).toContainEqual({ id: 'B', token: 'Bearer access-B' })
  expect(scope.rotations).toEqual([])
})
