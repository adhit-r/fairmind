import { expect, test, type Page } from '@playwright/test'
import type { ComplianceViolation } from '@/lib/api/compliance-automation-service'
import { installGridFixtures } from './grid-fixtures'

const target = '/compliance-automation?violation=violation-1'
const open: ComplianceViolation = {
  id: 'violation-1', model_id: 'sys-a', framework: 'GDPR', violation_type: 'Missing review',
  severity: 'high', status: 'open', resolved: false, detected_at: '2026-10-01T12:00:00Z', remediation: null,
}
const task = {
  system_id: 'sys-a', finding_id: 'finding-a', finding_title: 'Population drift failed', finding_status: 'open',
  task_id: 'task-a', task_number: 42, task_status: 'open', assignee_user_id: 'user-2', assignee_name: 'Sam Reed',
  evaluation_id: 'EV-DAT-01', retest_evidence_id: null, verification_note: null, verified_by: null,
}

async function fixtures(page: Page, viewer = false) {
  await installGridFixtures(page, undefined, { preserveOrg: viewer })
  if (viewer) {
    await page.route('**/api/v1/organizations', route => route.fulfill({ json: { organizations: [
      { id: 'org-1', name: 'Review', slug: 'review', role: 'viewer' },
      { id: 'org-2', name: 'Other', slug: 'other', role: 'admin' },
    ] } }))
  }
  await page.route('**/api/v1/organizations/org-1/members', route => route.fulfill({ json: { members: [
    { id: 'member-2', user_id: 'user-2', name: 'Sam Reed', role: 'editor', status: 'active' },
    { id: 'member-3', user_id: 'user-3', name: 'Former member', role: 'editor', status: 'inactive' },
  ] } }))
  await page.route('**/api/v1/ai-governance/dashboard/risk?**', route => {
    const query = new URL(route.request().url()).searchParams
    if (!query.has('system_id')) return route.fallback() // Shell count
    expect(query.get('org_id')).toBe('org-1')
    const finding = {
      id: 'finding-a', systemId: 'sys-a', title: task.finding_title, severity: 'high', status: 'open',
      source: 'fairmind.eval_engines', metadata: { evaluationId: task.evaluation_id, evidenceId: 'failure-a' },
    }
    return route.fulfill({ json: { risks: query.get('system_id') === 'sys-a'
      ? [finding, { ...finding, id: 'old', title: 'Settled finding', status: 'resolved' }] : [] } })
  })

  const state = { violation: { ...open }, next: null as ComplianceViolation | null, error: '', writes: [] as unknown[] }
  await page.route(/\/api\/v1\/compliance\/violations\/violation-1(?:\/(?:remediation|verify))?\?/, route => {
    const req = route.request()
    const url = new URL(req.url())
    if (url.searchParams.get('org_id') === 'org-2') return route.fulfill({ status: 404, json: { detail: 'Violation unavailable in Other' } })
    expect(url.searchParams.get('org_id')).toBe('org-1')
    if (req.method() === 'POST') {
      state.writes.push([url.pathname.split('/').pop(), req.postDataJSON()])
      if (state.error) return route.fulfill({ status: 409, json: { detail: state.error } })
      if (!state.next) throw new Error('Unexpected violation update')
      state.violation = state.next
      state.next = null
    }
    return route.fulfill({ json: state.violation })
  })
  return state
}

test('a failed check links its task and scoped retest, then verifies with the current evidence', async ({ page }) => {
  const state = await fixtures(page)
  await page.goto(target)
  await page.getByRole('button', { name: 'Assign remediation' }).click()
  const system = page.getByRole('combobox', { name: 'System', exact: true })
  await expect(system).toHaveValue('sys-a')
  await expect(system).toBeDisabled()
  await page.getByRole('combobox', { name: 'Finding' }).selectOption('finding-a')
  await expect(page.getByRole('option', { name: /Settled finding/ })).toHaveCount(0)
  const create = page.getByRole('button', { name: 'Create task' })
  await expect(create).toBeDisabled()
  await page.getByRole('combobox', { name: 'Assignee' }).selectOption('user-2')
  await expect(page.getByRole('option', { name: /Former member/ })).toHaveCount(0)
  await expect(page.getByText(/No email will be sent/)).toBeVisible()
  state.next = { ...open, status: 'in_remediation', remediation: task }
  await create.click()
  await expect(page.getByRole('link', { name: 'Task #42' })).toHaveAttribute('href', '/plan?task=task-a')
  expect(state.writes).toEqual([['remediation', { system_id: 'sys-a', finding_id: 'finding-a', assignee_user_id: 'user-2' }]])
  await expect(page.getByText(/Assigned to Sam Reed/)).toBeVisible()
  await expect(page.getByRole('link', { name: task.finding_title })).toHaveAttribute('href', '/findings?system=sys-a&finding=finding-a')
  await expect(page.getByRole('link', { name: 'Retest finding' })).toHaveAttribute('href', '/compliance/evaluations/EV-DAT-01?system=sys-a&finding=finding-a')

  const verify = page.getByRole('button', { name: 'Verify and resolve' })
  const settled = { ...task, finding_status: 'resolved', task_status: 'done' }
  state.violation.remediation = settled
  await page.reload()
  await expect(verify).toBeDisabled()
  await expect(page.getByLabel('Verification note')).toHaveCount(0)
  const passed = { ...settled, retest_evidence_id: 'pass-a' }
  state.violation.remediation = passed
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(page.getByRole('link', { name: 'View retest pass-a' })).toHaveAttribute('href', '/compliance/evaluations/EV-DAT-01?system=sys-a&run=pass-a')
  const note = 'Confirmed the passing drift retest.'
  await page.getByLabel('Verification note').fill(note)
  state.error = 'The retest changed. Reload and review the latest result.'
  await verify.click()
  await expect(page.getByText(state.error)).toBeVisible()
  await expect(page.getByText(/Verified by/)).toHaveCount(0)
  expect(state.writes[1]).toEqual(['verify', { task_id: 'task-a', note, retest_evidence_id: 'pass-a' }])

  state.error = ''
  const current = { ...passed, retest_evidence_id: 'pass-b' }
  state.violation.remediation = current
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(page.getByRole('link', { name: 'View retest pass-b' })).toBeVisible()
  await page.getByLabel('Verification note').fill(note)
  state.next = { ...state.violation, status: 'resolved', resolved: true, remediation: { ...current, verification_note: note, verified_by: 'user-1' } }
  await verify.click()
  await expect(page.getByText(/Verified by user-1/)).toBeVisible()
  expect(state.writes[2]).toEqual(['verify', { task_id: 'task-a', note, retest_evidence_id: 'pass-b' }])
})

test('manual remediation clears a previous system’s finding and requires a completed task and evidence note', async ({ page }) => {
  const state = await fixtures(page)
  state.violation.model_id = 'model-only'
  await page.goto(target)
  await page.getByRole('button', { name: 'Assign remediation' }).click()
  const system = page.getByRole('combobox', { name: 'System', exact: true })
  await system.selectOption('sys-a')
  await page.getByRole('combobox', { name: 'Finding' }).selectOption('finding-a')
  await system.selectOption('sys-b')
  await page.getByRole('combobox', { name: 'Assignee' }).selectOption('user-2')
  const manual = { ...task, system_id: 'sys-b', finding_id: 'manual', finding_title: 'GDPR · Missing review', evaluation_id: null }
  state.next = { ...state.violation, status: 'in_remediation', remediation: manual }
  await page.getByRole('button', { name: 'Create task' }).click()
  await expect(page.getByRole('link', { name: manual.finding_title })).toHaveAttribute('href', '/findings?system=sys-b&finding=manual')
  expect(state.writes).toEqual([['remediation', { system_id: 'sys-b', assignee_user_id: 'user-2' }]])
  await expect(page.getByRole('link', { name: 'Retest finding' })).toHaveCount(0)
  const verify = page.getByRole('button', { name: 'Verify and resolve' })
  for (const [task_status, finding_status] of [['open', 'mitigated'], ['done', 'accepted']]) {
    state.violation.remediation = { ...manual, task_status, finding_status }
    await page.reload()
    await expect(verify).toBeDisabled()
    await expect(page.getByLabel('Verification note')).toHaveCount(0)
  }
  const ready = { ...manual, task_status: 'done', finding_status: 'mitigated' }
  state.violation.remediation = ready
  await page.reload()
  const field = page.getByLabel('Verification note')
  await field.fill('   short   ')
  await expect(verify).toBeDisabled()
  const note = 'Reviewed evidence record EV-42 in the sign-off log.'
  await field.fill('  ' + note + '  ')
  state.next = { ...state.violation, status: 'resolved', resolved: true, remediation: { ...ready, verification_note: note, verified_by: 'user-1', verified_by_name: 'Riya Bose' } }
  await verify.click()
  await expect(page.getByText('Verified by Riya Bose')).toBeVisible()
  expect(state.writes[1]).toEqual(['verify', { task_id: 'task-a', note }])
  await page.reload()
  await expect(page.getByText(note)).toBeVisible()
  await expect(verify).toHaveCount(0)
})

test('viewers can inspect linked work and changing organisation discards it when the same link is denied', async ({ page }) => {
  const state = await fixtures(page, true)
  await page.goto(target)
  await expect(page.getByRole('article', { name: open.violation_type })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Assign remediation' })).toHaveCount(0)
  state.violation = { ...open, status: 'in_remediation', remediation: { ...task, task_status: 'done', finding_status: 'resolved', retest_evidence_id: 'pass-a' } }
  await page.reload()
  const link = page.getByRole('link', { name: 'Task #42' })
  await expect(link).toBeVisible()
  await expect(page.getByLabel('Verification note')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Verify and resolve' })).toHaveCount(0)
  await page.getByRole('combobox', { name: 'Organisation' }).selectOption('org-2')
  await expect(page.getByText(/Violation unavailable in Other/)).toBeVisible()
  await expect(link).toHaveCount(0)
  await expect(page.getByText(/Sam Reed/)).toHaveCount(0)
  expect(state.writes).toEqual([])
})

test('a violation on the second page keeps its position and can be assigned beyond the first 50 members', async ({ page }) => {
  await fixtures(page)
  const people = Array.from({ length: 51 }, (_, i) => ({
    id: 'member-' + i, user_id: 'user-' + i, name: 'Reviewer ' + (i + 1), role: 'editor', status: 'active',
  }))
  await page.route('**/api/v1/organizations/org-1/members*', route => {
    const limit = Number(new URL(route.request().url()).searchParams.get('limit') || '50')
    return route.fulfill({ json: { members: people.slice(0, limit), total: people.length } })
  })
  await page.route('**/compliance/violations?**', route => {
    const start = Number(new URL(route.request().url()).searchParams.get('offset'))
    const violations = start === 50 ? [open] : Array.from({ length: 50 }, (_, id) => ({ ...open, id: 'recent-' + id }))
    return route.fulfill({ json: { violations, total: 51 } })
  })
  await page.goto('/compliance-automation?tab=violations')
  await page.getByRole('link', { name: 'Next', exact: true }).click()
  await page.getByRole('link', { name: 'Violation violation-1', exact: true }).click()
  // The list also has an Assign button. Only the detail view has this return link.
  await expect(page).toHaveURL('/compliance-automation?violation=violation-1&offset=50')
  await expect(page.getByRole('link', { name: 'View recent violations' })).toBeVisible()
  await page.getByRole('button', { name: 'Assign remediation' }).click()
  await page.getByRole('combobox', { name: 'Assignee', exact: true }).selectOption('user-50')
  await expect(page.getByRole('button', { name: 'Create task' })).toBeEnabled()
  await page.getByRole('link', { name: 'View recent violations' }).click()
  await expect(page).toHaveURL('/compliance-automation?tab=violations&offset=50')
  await expect(page.getByRole('link', { name: 'Previous' })).toBeVisible()
})
