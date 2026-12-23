import { expect, test } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

test('Connections waits for the saved organisation before reading sources and new sightings', async ({ page }) => {
  // The grid fixture remembers org-1, but the initial session belongs to org-2.
  await installGridFixtures(page)
  await page.route('**/api/v1/organizations', route => route.fulfill({ json: {
    active_org_id: 'org-2',
    organizations: [
      { id: 'org-2', name: 'Default', role: 'admin' },
      { id: 'org-1', name: 'Saved', role: 'admin' },
    ],
  } }))
  let confirm!: () => void
  const confirmation = new Promise<void>(resolve => { confirm = resolve })
  await page.route('**/api/v1/auth/refresh', async route => {
    await confirmation
    return route.fulfill({ json: { access_token: 'saved-session' } })
  })
  const reads: { path: string, token: string, org: string | null, status: string | null }[] = []
  await page.route('**/api/v1/integrations**', route => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname.split('/api/v1/')[1]
    const token = request.headers().authorization
    reads.push({ path, token, org: url.searchParams.get('org_id'), status: url.searchParams.get('status') })
    const name = token === 'Bearer saved-session' ? 'Saved source' : 'Default source'
    return route.fulfill({ json: path === 'integrations' ? [{ id: 'source', name, kind: 'okta' }] : [] })
  })

  const refresh = page.waitForRequest('**/api/v1/auth/refresh')
  await page.goto('/settings?section=connections', { waitUntil: 'domcontentloaded' })
  expect((await refresh).postDataJSON()).toMatchObject({ org_id: 'org-1' })
  expect(reads).toEqual([])
  confirm()
  await expect(page.getByText('Saved source', { exact: true })).toBeVisible()
  await expect(page.getByText('Default source', { exact: true })).toHaveCount(0)
  const scope = { token: 'Bearer saved-session', org: 'org-1' }
  expect(reads).toHaveLength(2)
  expect(reads).toContainEqual({ ...scope, path: 'integrations', status: null })
  expect(reads).toContainEqual({ ...scope, path: 'integrations/discovered', status: 'new' })
})
