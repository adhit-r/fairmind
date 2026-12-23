import { expect, test, type BrowserContext, type Page, type Route } from '@playwright/test'

const currentUser = {
  id: 'session-user-1',
  username: 'verified-reviewer',
  email: 'verified-reviewer@acme.test',
}

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
}

async function installSessionShell(
  context: BrowserContext,
  { delayLogout = false }: { delayLogout?: boolean } = {},
) {
  let currentSessionRequests = 0
  let currentSessionAuthorization: string | undefined
  let logoutRequests = 0
  let releaseLogout = () => {}
  const logoutGate = new Promise<void>((resolve) => {
    releaseLogout = resolve
  })

  await context.addInitScript(() => {
    window.localStorage.setItem('access_token', 'session-access-token')
    window.localStorage.setItem('refresh_token', 'session-refresh-token')
    window.localStorage.setItem('selected_org_id', 'org-1')
    window.sessionStorage.setItem('oauth_state', 'oauth-state')
    window.sessionStorage.setItem('code_verifier', 'code-verifier')
  })

  await context.route('**/api/proxy/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname.replace('/api/proxy', '')

    if (path === '/api/v1/auth/me') {
      currentSessionRequests += 1
      currentSessionAuthorization = request.headers().authorization
      return fulfillJson(route, currentUser)
    }
    if (path === '/api/v1/auth/logout') {
      logoutRequests += 1
      if (delayLogout) await logoutGate
      return fulfillJson(route, { detail: 'Revocation unavailable' }, 500)
    }
    if (path === '/api/v1/organizations') {
      return fulfillJson(route, { organizations: [] })
    }
    if (path === '/api/v1/ai-governance/systems') {
      return fulfillJson(route, [])
    }
    return fulfillJson(route, [])
  })

  return {
    releaseLogout,
    getCurrentSessionRequests: () => currentSessionRequests,
    getCurrentSessionAuthorization: () => currentSessionAuthorization,
    getLogoutRequests: () => logoutRequests,
  }
}

async function expectSessionStorageCleared(page: Page) {
  await expect.poll(() => page.evaluate(() => ({
    accessToken: window.localStorage.getItem('access_token'),
    refreshToken: window.localStorage.getItem('refresh_token'),
    selectedOrgId: window.localStorage.getItem('selected_org_id'),
    oauthState: window.sessionStorage.getItem('oauth_state'),
    codeVerifier: window.sessionStorage.getItem('code_verifier'),
  }))).toEqual({
    accessToken: null,
    refreshToken: null,
    selectedOrgId: null,
    oauthState: null,
    codeVerifier: null,
  })
}

test('shares one verified session across the dashboard shell', async ({ context, page }) => {
  const session = await installSessionShell(context)

  await page.goto('/runs?tab=evaluations')

  await expect(page.getByText(currentUser.username, { exact: true }).locator('visible=true').first()).toBeVisible()
  await expect(page.getByText(currentUser.email, { exact: true }).locator('visible=true').first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible()
  expect(session.getCurrentSessionRequests()).toBe(1)
  expect(session.getCurrentSessionAuthorization()).toBe('Bearer session-access-token')
})

test('sign out clears the browser session when revocation fails', async ({ context, page }) => {
  const session = await installSessionShell(context)
  await page.goto('/runs?tab=evaluations')
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible()

  await page.getByRole('button', { name: 'Sign out' }).click()

  await expect(page).toHaveURL(/\/login$/)
  await expectSessionStorageCleared(page)
  expect(session.getLogoutRequests()).toBe(1)
})

test('sign out clears sibling tabs before slow revocation settles', async ({ context, page }) => {
  const session = await installSessionShell(context, { delayLogout: true })
  const sibling = await context.newPage()
  await Promise.all([page.goto('/runs?tab=evaluations'), sibling.goto('/runs?tab=evaluations')])
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible()
  await expect(sibling.getByRole('button', { name: 'Sign out' })).toBeVisible()

  await page.getByRole('button', { name: 'Sign out' }).click()

  // The sibling is sent to sign in and keeps the page it was on as the return address.
  await expect(sibling).toHaveURL(/\/login(\?next=%2Fruns%3Ftab%3Devaluations)?$/)
  await expectSessionStorageCleared(sibling)
  expect(session.getLogoutRequests()).toBe(1)

  session.releaseLogout()
  await expect(page).toHaveURL(/\/login$/)
  await sibling.close()
})

test('signup explains domain routing and separates a pilot from an app request', async ({ page }) => {
  await page.route('**/api/v1/register', route => route.fulfill({ status: 201, json: { status: 'pending' } }))
  await page.goto('/register')
  await expect(page.getByText(/An existing team that owns your email domain/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'contact FairMind' })).toHaveAttribute('href', 'https://fairmind.xyz/request-access/')
  await page.getByLabel('Full name').fill('First Reviewer')
  await page.getByLabel('Work email').fill('reviewer@grid.test')
  await page.getByLabel('Organization name').fill('Grid team')
  await page.getByRole('button', { name: 'Request access' }).click()
  await expect(page.getByRole('heading', { name: 'Request saved for review' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'support@fairmind.xyz' })).toBeVisible()
})

test('invited signups keep the email locked and preserve the invitation on sign-in', async ({ page }) => {
  await page.route('**/api/v1/organizations/invitations/grid-invite', route => route.fulfill({ json: {
    email: 'invited@grid.test', org_id: 'org-1', org_name: 'Grid team',
  } }))
  await page.goto('/register?invite=grid-invite')
  await expect(page.getByRole('heading', { name: 'Join Grid team' })).toBeVisible()
  await expect(page.getByLabel('Work email')).toHaveValue('invited@grid.test')
  await expect(page.getByLabel('Work email')).not.toBeEditable()
  await expect(page.getByRole('link', { name: 'Sign in', exact: true })).toHaveAttribute('href', '/login?next=%2Finvitations%2Fgrid-invite')
  await expect(page.getByRole('button', { name: 'Request access' })).toHaveCount(0)
})
