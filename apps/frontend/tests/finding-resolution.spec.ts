import { expect, test, type Page } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

const version = '2026-12-23T12:32:47.000123+00:00'
const title = 'Lending threshold'
const review = {
  id: 'finding-a', title, proposalId: 'proposal-a', updatedAt: version, proposedById: 'user-2',
}
const finding = {
  id: review.id, systemId: 'sys-a', title, severity: 'high', status: 'acceptance_pending',
  description: 'The threshold was missed.', updatedAt: version, source: 'manual_assessment',
  metadata: { pendingAcceptance: { ...review, proposedBy: 'Avery', proposedAt: version, rationale: 'Quarterly exception' } },
}
const path = '/findings?system=sys-a&finding=finding-a'
const pinned = path + '&proposal=proposal-a&org=org-1&version=' + encodeURIComponent(version)
const queue = '/needs-you?type=risk'

async function setup(page: Page) {
  await installGridFixtures(page)
  let current: Record<string, unknown> = finding
  const requests: string[] = []
  await page.route('**/api/v1/ai-governance/**', async route => {
    const req = route.request()
    const url = new URL(req.url())
    const reply = (json: unknown) => route.fulfill({ json })
    const resource = url.pathname.split('/ai-governance/')[1]
    if (req.method() !== 'GET') requests.push(resource)
    if (resource === 'systems') return reply([{
      id: 'sys-a', name: 'Credit', lifecycleStage: 'assess', riskTier: 'medium', metadata: {},
      lifecycleSummary: { stage: 'assess', openRisks: current.status === 'accepted' ? 0 : 1 },
      pendingRiskReviews: current.status === 'acceptance_pending'
        ? [review, { ...review, id: 'mine', proposedById: 'user-1' }] : [],
    }])
    if (resource === 'dashboard/risk') {
      expect(url.searchParams.get('org_id')).toBe('org-1')
      return reply({ risks: [current] })
    }
    if (resource === 'remediation' && req.method() === 'GET') {
      expect(url.searchParams.get('org_id')).toBe('org-1')
      return reply({ tasks: [] })
    }
    return route.fallback()
  })
  return { requests, update: (row: Record<string, unknown>) => { current = row } }
}

test('queue binds reviewer, organisation and version, records who accepted and returns to the filter', async ({ page }) => {
  const model = await setup(page)
  await page.route('**/risks/finding-a/acceptance/approve?**', async route => {
    expect(new URL(route.request().url()).searchParams.get('org_id')).toBe('org-1')
    expect(route.request().postDataJSON()).toEqual({ proposalId: review.proposalId, expectedUpdatedAt: version })
    model.update({ ...finding, status: 'accepted', metadata: { resolution: {
      method: 'acceptance', evidenceId: 'receipt-a', proposalId: review.proposalId,
      proposedBy: 'Avery', decidedBy: 'Jo', owner: 'Finance', rationale: 'Quarterly exception', at: version,
    } } })
    await route.fulfill({ json: { decision: 'accepted' } })
  })
  await page.goto(queue)
  const link = page.getByRole('link', { name: 'Review risk' })
  await expect(link).toHaveCount(1)
  await expect(link).toHaveAttribute('href', pinned + '&from=queue&type=risk')
  await link.click()
  await expect(page.getByText('Quarterly exception')).toBeVisible()
  await page.getByRole('button', { name: 'Approve acceptance' }).click()
  await expect(page.getByText('Approved by Jo')).toBeVisible()
  await expect(page.locator('.fm-panel a[href="/findings"]').locator('..')).toHaveText('Findings0')
  await expect(page.getByText('Proposed by Avery')).toBeVisible()
  await expect(page.getByRole('link', { name: 'View decision evidence' })).toHaveAttribute('href', '/evidence?system=sys-a&evidence=receipt-a')
  await page.getByRole('link', { name: 'Back to review queue' }).click()
  await expect(page).toHaveURL(queue)
  await expect(link).toHaveCount(0)
})

test('copied, replaced, malformed and wrong-organisation requests never offer a decision on a different review', async ({ page }) => {
  const model = await setup(page)
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  await page.goto(path)
  await page.getByRole('button', { name: 'Copy review link' }).click()
  await expect(page.getByText('Review link copied.')).toBeVisible()
  const copied = new URL(await page.evaluate(() => navigator.clipboard.readText()))
  expect(copied.pathname + copied.search).toBe(pinned)
  model.update({ ...finding, metadata: { pendingAcceptance: {
    ...finding.metadata.pendingAcceptance, proposalId: 'replacement', rationale: 'Different assessment',
  } } })
  await page.goto(copied.href)
  await expect(page.getByText('This risk review has changed')).toBeVisible()
  await expect(page.getByText('Different assessment')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Approve acceptance' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Open current finding' }).click()
  await expect(page.getByText('Different assessment')).toBeVisible()
  await expect(page).toHaveURL(/proposal=replacement/)
  for (const [url, message] of [
    [pinned + '&proposal=replacement', 'Finding unavailable'],
    [pinned.split('&version')[0], 'Finding unavailable'],
    [pinned.replace('org-1', 'wrong-org'), 'Different organisation'],
    [pinned.replace('proposal-a', 'replacement').replace('000123', '999999'), 'This risk review has changed'],
  ]) {
    await page.goto(url)
    await expect(page.getByText(message)).toBeVisible()
    await expect(page.getByRole('button', { name: /Approve acceptance|Withdraw request|Add a remediation task/ })).toHaveCount(0)
  }
  expect(model.requests).toEqual([])
})

test('a conflict is visible until a person reviews fresh data, with no automatic decision retry', async ({ page }) => {
  const model = await setup(page)
  let attempts = 0
  await page.route('**/risks/finding-a/acceptance/approve?**', async route => {
    attempts++
    model.update({ ...finding, status: 'open', metadata: {} })
    await route.fulfill({ status: 409, json: { detail: 'The proposal has changed.' } })
  })
  await page.goto(pinned)
  await page.getByRole('button', { name: 'Approve acceptance' }).click()
  await expect(page.getByText('This risk review has changed')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Approve acceptance' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Reload finding' }).click()
  await expect(page.getByRole('button', { name: 'Propose acceptance' })).toBeVisible()
  expect(attempts).toBe(1)
})

test('task completion is distinct from a retest and adding more work refreshes the finding', async ({ page }) => {
  const model = await setup(page)
  model.update({ ...finding, status: 'resolved', metadata: { resolution: { method: 'tasks', taskIds: ['t-1'], at: version } } })
  await page.route('**/ai-governance/remediation?**', async route => {
    if (route.request().method() !== 'POST') return route.fallback()
    expect(new URL(route.request().url()).searchParams.get('org_id')).toBe('org-1')
    expect(route.request().postDataJSON()).toMatchObject({ system_id: 'sys-a', linked_risk_ids: ['finding-a'], description: 'Review changed threshold', expectedFinding: { id: 'finding-a', updatedAt: version } })
    model.update({ ...finding, status: 'open', metadata: {} })
    return route.fulfill({ json: { systemId: 'sys-a', id: 't-2', title: 'Recheck', status: 'open' } })
  })
  await page.goto(path)
  await expect(page.getByText('All linked remediation tasks were completed')).toBeVisible()
  await expect(page.getByRole('link', { name: 'View passing evidence' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Add a remediation task' }).click()
  await page.getByRole('textbox', { name: 'Task Required', exact: true }).fill('Recheck')
  const add = page.getByRole('button', { name: 'Add task', exact: true })
  await expect(add).toBeDisabled()
  await page.getByLabel('What needs to change').fill('Review changed threshold')
  await add.click()
  await expect(page.getByRole('button', { name: 'Propose acceptance' })).toBeVisible()
  await expect(page.getByText('How this finding closed')).toHaveCount(0)
})

test('focus rechecks risk requests made on another device without a release approval change', async ({ page }) => {
  const model = await setup(page)
  model.update({ ...finding, status: 'open', metadata: {} })
  await page.goto(queue)
  await expect(page.getByRole('link', { name: 'Review risk' })).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'Review queue' })).toBeVisible()
  model.update(finding)
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(page.getByRole('link', { name: 'Review risk' })).toHaveCount(1)
})

test('missing finding version and legacy closure stay readable without inventing proof', async ({ page }) => {
  const model = await setup(page)
  model.update({ ...finding, updatedAt: undefined })
  await page.goto(path)
  await expect(page.getByText('Finding version unavailable')).toBeVisible()
  await expect(page.getByRole('button', { name: /Approve acceptance|Withdraw request|Add a remediation task/ })).toHaveCount(0)
  model.update({ ...finding, status: 'resolved', metadata: { retestEvidenceId: 'old-attempt' } })
  await page.reload()
  await expect(page.getByText(/does not identify the closing action/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'View passing evidence' })).toHaveCount(0)
})

test('submitting a proposal does not silently switch to a replacement on refresh', async ({ page }) => {
  const model = await setup(page)
  model.update({ ...finding, status: 'open', metadata: {} })
  await page.route('**/risks/finding-a?**', route => {
    model.update({ ...finding, updatedAt: '2026-12-23T12:35:00Z', metadata: {
      pendingAcceptance: { ...finding.metadata.pendingAcceptance, proposalId: 'proposal-b' },
    } })
    return route.fulfill({ json: { status: 'acceptance_pending', proposalId: 'proposal-a', proposedAt: version } })
  })
  await page.goto(path)
  await page.getByRole('button', { name: 'Propose acceptance' }).click()
  await page.getByLabel('Decision reason').fill('First proposal')
  await page.getByRole('button', { name: 'Request independent approval' }).click()
  await expect(page.getByText('This risk review has changed')).toBeVisible()
  const query = new URL(page.url()).searchParams
  expect(query.get('proposal')).toBe('proposal-a')
  expect(query.get('version')).toBe(version)
  await expect(page.getByRole('button', { name: /Copy review link|Approve acceptance/ })).toHaveCount(0)
  await expect(page.getByText(/Acceptance requested/)).toHaveCount(0)
})
