import { expect, test, type Page } from '@playwright/test'
import { installGridFixtures, installReviewFeeds, workflowEvent } from './grid-fixtures'

async function workflowQueue(page: Page, { replaced = false, viewer = false, lostResponse = false } = {}) {
  await installGridFixtures(page)
  await installReviewFeeds(page)
  if (viewer) await page.route('**/api/v1/organizations', route => route.fulfill({ json: {
    organizations: [{ id: 'org-1', name: 'Grid org', role: 'viewer', permissions: [] }],
  } }))
  let waiting = true
  let current = 'request-A'
  const decisions: unknown[] = []
  const summary = () => ({
    id: 'workflow-1', version: '1', systemId: 'sys-a', workflowName: 'Review rollout', currentStep: 'ask', status: 'waiting',
    waitingFor: 'approval', approvalRequestId: current,
  })
  await page.route('**/packs/runs?org_id=**', route => route.fulfill({ json: [summary()] }))
  await page.route('**/packs/runs?status=waiting**', route => route.fulfill({ json: waiting ? [summary()] : [] }))
  await page.route('**/packs/runs/workflow-1?**', route => {
    if (replaced) current = 'request-B'
    return route.fulfill({ json: {
      ...summary(), proposalBy: 'user-1', approval: { status: 'pending' }, chainValid: true,
      steps: [{ id: 'ask', systems: [], title: 'Review the proposal', kind: 'ask', next: [{ label: 'approved', to: 'record' }] }],
      events: [
        workflowEvent(4, 'step.completed', 'suggest', { summary: 'Approve the pilot only.', externalReference: 'TICKET-12' }),
        workflowEvent(5, 'gate.opened', 'ask', { approvalRequestId: current }),
      ],
    } })
  })
  await page.route('**/packs/runs/workflow-1/decision?**', route => {
    decisions.push(route.request().postDataJSON())
    waiting = false
    if (lostResponse) return route.abort('connectionreset')
    return route.fulfill({ json: { ...summary(), status: 'done', waitingFor: null } })
  })
  await page.goto('/needs-you?type=run')
  await page.getByRole('button', { name: 'Decide', exact: true }).click()
  return { drawer: page.getByRole('dialog', { name: 'Review rollout' }), decisions }
}

test('the queue shows the submitted output and offers only branches available for this request', async ({ page }) => {
  const { drawer, decisions } = await workflowQueue(page)
  await expect(drawer).toContainText('Approve the pilot only.')
  await expect(drawer).toContainText('Grid system A')
  await expect(drawer).toContainText('TICKET-12')
  await expect(drawer).toContainText('You recorded this proposal.')
  await expect(drawer).toContainText('self-review')
  await expect(drawer.getByRole('button', { name: /Reject|Request changes/ })).toHaveCount(0)
  await drawer.getByRole('textbox', { name: /Notes/ }).fill('Limited rollout')
  await drawer.getByRole('button', { name: 'Approve', exact: true }).click()
  await expect(drawer).toBeHidden()
  expect(decisions).toEqual([{ approval_request_id: 'request-A', decision: 'approve', notes: 'Limited rollout' }])
  await expect(page.getByRole('button', { name: 'Decide', exact: true })).toHaveCount(0)
})

test('the queue cannot silently switch a selected workflow approval to a later request', async ({ page }) => {
  const { drawer, decisions } = await workflowQueue(page, { replaced: true })
  const refresh = drawer.getByRole('button', { name: 'Refresh queue' })
  await expect(refresh).toBeVisible()
  await expect(drawer.getByRole('button', { name: /Approve|Reject|Request changes/ })).toHaveCount(0)
  await refresh.click()
  await expect(drawer).toBeHidden()
  expect(decisions).toEqual([])
  await page.getByRole('button', { name: 'Decide', exact: true }).click()
  await expect(drawer.getByRole('button', { name: 'Approve', exact: true })).toBeVisible()
})

test('a request stays pinned from the queue through Runs to the full page after revision', async ({ page }) => {
  const { drawer, decisions } = await workflowQueue(page)
  const open = drawer.getByRole('link', { name: 'Open run' })
  await expect(open).toHaveAttribute('href', '/runs?run=workflow-1&approval=request-A')
  await open.click()
  await expect(page.getByText('Approve the pilot only.')).toBeVisible()
  const full = page.getByRole('link', { name: 'Open the full run page' })
  await expect(full).toHaveAttribute('href', '/compliance/runs/workflow-1?approval=request-A')
  await page.route('**/packs/runs/workflow-1?**', route => route.fulfill({ json: {
    id: 'workflow-1', workflowName: 'Review rollout', status: 'waiting', waitingFor: 'approval', currentStep: 'ask',
    approvalRequestId: 'request-B', approval: { status: 'pending' }, chainValid: true, systemId: 'sys-b', version: '1',
    steps: [{ id: 'ask', title: 'Check again', systems: [], kind: 'ask', next: [{ label: 'approved', to: 'record' }] }],
    events: [workflowEvent(8, 'gate.opened', 'ask', { approvalRequestId: 'request-B' })],
  } }))
  await full.click()
  await expect(page.getByText('This workflow request is no longer pending.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Approve', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: 'Open current run' }).click()
  await expect(page).toHaveURL('/compliance/runs/workflow-1')
  const overview = page.getByRole('region', { name: 'Run overview' })
  await expect(overview).toContainText('Grid system B')
  await expect(overview.getByRole('button', { name: 'Approve', exact: true })).toBeVisible()
  expect(decisions).toEqual([])
})

test('viewers can inspect the proposal but cannot decide, generate drafts or record input', async ({ page }) => {
  const { drawer, decisions } = await workflowQueue(page, { viewer: true })
  await expect(drawer).toContainText('Approve the pilot only.')
  await expect(drawer.getByRole('button', { name: /Approve|Reject|Request changes/ })).toHaveCount(0)
  await page.route('**/packs/runs/workflow-1?**', route => route.fulfill({ json: {
    id: 'workflow-1', workflowName: 'Review rollout', status: 'waiting', waitingFor: 'input', currentStep: 'revise',
    version: '1', systemId: 'sys-a', chainValid: true,
    steps: [{ id: 'revise', title: 'Revise the proposal', systems: [], kind: 'suggest', next: [] }],
    events: [workflowEvent(6, 'step.started', 'revise', {})],
  } }))
  await page.goto('/runs?run=workflow-1')
  await expect(page.getByText('You have read-only access to this step.')).toBeVisible()
  await expect(page.getByRole('button', { name: /Generate draft|Accept and record/ })).toHaveCount(0)
  expect(decisions).toEqual([])
})

test('the queue reconciles a decision when the response is lost after recording', async ({ page }) => {
  const { drawer, decisions } = await workflowQueue(page, { lostResponse: true })
  await drawer.getByRole('button', { name: 'Approve', exact: true }).click()
  await expect(drawer).toContainText('Could not confirm the result')
  await expect(drawer.getByRole('button', { name: 'Approve', exact: true })).toHaveCount(0)
  await drawer.getByRole('button', { name: 'Refresh queue' }).click()
  await expect(drawer).toBeHidden()
  await expect(page.getByRole('button', { name: 'Decide', exact: true })).toHaveCount(0)
  expect(decisions).toHaveLength(1)
})
