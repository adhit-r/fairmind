import { expect, test, type Page } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

const evaluationId = 'EV-DAT-01'
const title = 'Population drift failed'
const original = 'original-failure'
const latest = 'latest-retest'
const earlier = 'earlier-retest'
const date = '2026-11-12T12:00:00Z'

function finding(id: string, systemId: string, metadata: Record<string, unknown>, source = 'fairmind.eval_engines') {
  return { id, systemId, source, metadata, title, severity: 'high', status: 'open', description: 'The observed distribution differed from the reference.', mitigation: '', timestamp: date, updatedAt: date }
}
const rows = [
  finding('finding-a', 'sys-a', { evaluationId, evidenceId: original, retestEvidenceId: latest, retestEvidenceIds: [earlier, latest] }),
  finding('finding-b', 'sys-b', { evaluationId, evidenceId: 'other-system-run' }),
  { ...finding('historical', 'sys-a', { evaluationId, evidenceId: 'old-failure' }), status: 'resolved' },
  finding('manual', 'sys-a', { evaluationId, evidenceId: original }, 'manual_assessment'),
  finding('missing-check', 'sys-a', { evidenceId: original }),
  finding('watch', 'sys-b', { latest_snapshot_id: 'snapshot-b' }, 'fairmind.watch'),
  finding('environment', 'sys-a', { assessment_id: 'assessment-a' }, 'environmental_impact'),
]
const records = [original, earlier, latest, 'later-unrelated', 'other-system-run'].map((id) => ({
  id, evaluationId, systemId: id === 'other-system-run' ? 'sys-b' : 'sys-a', systemName: id === 'other-system-run' ? 'Grid system B' : 'Grid system A',
  status: id === latest ? 'passed' : 'failed', summary: 'Measurement for ' + id, createdAt: date, detail: [], files: {}, metrics: {},
}))
const source = '/findings?system=sys-a&finding=finding-a'
const destination = (run: string) => `/compliance/evaluations/${evaluationId}?system=sys-a&run=${run}&finding=finding-a`

async function fixtures(page: Page) {
  await installGridFixtures(page)
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname.split('/api/v1')[1]
    if (path === '/ai-governance/systems/sys-b') return route.fulfill({ json: { id: 'sys-b', workspaceId: 'ws-1', name: 'Grid system B', owner: 'owner-b', riskTier: 'low', lifecycleStage: 'govern', metadata: {}, createdAt: date, updatedAt: date } })
    if (path === '/ai-governance/evidence/sys-b/summary') return route.fulfill({ status: 404, json: { detail: 'No evidence summary' } })
    if (path === '/packs/ai-systems/sys-b/traces/summary') return route.fulfill({ json: null })
    if (path === '/ai-governance/approval/system/sys-b') return route.fulfill({ json: { request: null, decisions: [] } })
    if (path.startsWith('/ai-governance/systems/sys-b/')) return route.fulfill({ status: 404, json: { detail: 'No record' } })
    if (path === '/ai-governance/dashboard/risk') {
      const system = url.searchParams.get('system_id')
      const risks = rows.filter((row) => !system || row.systemId === system)
      return route.fulfill({ json: { risks, suggested: [], summary: { total: risks.length, open: risks.length - Number(risks.some((r) => r.status === 'resolved')), automated: risks.length, suggested: 0, bySeverity: { low: 0, medium: 0, high: risks.length, critical: 0 } } } })
    }
    if (path === '/ai-governance/remediation') return route.fulfill({ json: { tasks: [], summary: { activeTasks: 0 } } })
    if (path === `/packs/evaluations/${evaluationId}`) return route.fulfill({ json: {
      id: evaluationId, name: 'Population drift', measures: 'Check for distribution changes.', engine: 'Engine exists', runnable: true, installed: true,
      tests: [], pack: { id: 'data', name: 'Data quality' }, pattern: {}, results: null,
    } })
    if (path === `/packs/evaluations/${evaluationId}/engine`) return route.fulfill({ json: { id: evaluationId, slots: [], params: [], ways: [{ way: 'files', ready: true }], fit: 'intended' } })
    if (path === `/packs/evaluations/${evaluationId}/runs`) {
      const system = url.searchParams.get('system_id')
      // A newer, unrelated run is first; selected older records are deliberately outside this list.
      return route.fulfill({ json: records.filter((r) => r.systemId === system && r.id === 'later-unrelated') })
    }
    if (path.startsWith('/packs/evaluation-runs/')) {
      const run = records.find((r) => path.endsWith('/' + r.id))
      return run ? route.fulfill({ json: run }) : route.fulfill({ status: 404, json: { detail: 'Run unavailable' } })
    }
    return route.fallback()
  })
}

test('a finding keeps its original and each recorded retest across reload and browser Back', async ({ page }) => {
  await fixtures(page)
  await page.goto('/findings')
  const row = page.getByRole('row').filter({ hasText: 'Grid system A' }).filter({ hasText: 'Fairmind eval engines' }).first()
  await row.getByRole('button', { name: title }).click()
  const fromTable = '/findings?org=org-1&system=sys-a&finding=finding-a'
  await expect(page).toHaveURL(fromTable)
  const drawer = page.getByRole('dialog', { name: 'Finding: ' + title })
  await expect(drawer.getByText('finding-a', { exact: true })).toBeVisible()
  await page.reload()
  for (const [label, id] of [['View original failed run', original], ['View recorded retest', latest], ['Retest 1', earlier]]) {
    if (id === earlier) await drawer.getByText('Earlier retests (1)').click()
    const link = drawer.getByRole('link', { name: label, exact: true })
    await expect(link).toHaveAttribute('href', destination(id))
    await link.click()
    await expect(page.getByText('Measurement for ' + id, { exact: true })).toBeVisible()
    await page.reload()
    await expect(page.getByText('Measurement for ' + id, { exact: true })).toBeVisible()
    await page.goBack()
    await expect(page).toHaveURL(id === earlier ? fromTable + '&retests=all' : fromTable)
    await expect(link).toBeVisible()
    await expect(drawer.getByText('finding-a', { exact: true })).toBeVisible()
    if (id === earlier) {
      await page.reload()
      await expect(link).toBeVisible()
    }
  }
})

test('unattributed and historical findings do not claim a retest and bad scopes stay unavailable', async ({ page }) => {
  await fixtures(page)
  for (const query of ['system=sys-b&finding=finding-a', 'system=sys-a&finding=missing', 'system=sys-a&system=sys-b&finding=finding-a', 'finding=finding-a']) {
    await page.goto('/findings?' + query)
    await expect(page.getByText('Finding unavailable', { exact: true })).toBeVisible()
    await expect(page.getByRole('dialog')).toHaveCount(0)
  }
  await page.goto('/findings?system=sys-a&finding=historical')
  await expect(page.getByText('No separate retest result is linked to this finding.')).toBeVisible()
  await expect(page.getByText('Prepare a retest', { exact: true })).toHaveCount(0)
  await page.goto('/findings?system=sys-a&finding=manual')
  await expect(page.getByText('No originating check is recorded for a retest.')).toBeVisible()
  await expect(page.getByRole('link', { name: 'View original failed run' })).toHaveCount(0)
  await page.goto('/findings?system=sys-a&finding=missing-check')
  await expect(page.getByRole('link', { name: 'View original evidence' })).toHaveAttribute('href', '/evidence?system=sys-a&evidence=original-failure')
  await expect(page.getByRole('link', { name: 'Prepare a retest' })).toHaveCount(0)
  await page.goto('/findings?system=sys-b&finding=finding-b')
  await expect(page.getByRole('link', { name: 'Prepare a retest' })).toHaveAttribute('href', `/compliance/evaluations/${evaluationId}?system=sys-b&finding=finding-b`)
})

test('a copied result link rejects a different finding, check, system or run even when the titles match', async ({ page }) => {
  await fixtures(page)
  for (const target of [
    destination('later-unrelated'), destination('other-system-run'),
    destination(original).replace('finding-a', 'manual'),
    destination(original).replace('sys-a', 'sys-b'),
    destination(original).replace(evaluationId, 'EV-DAT-02'),
  ]) {
    await page.goto(target)
    await expect(page.getByText('This finding does not identify that check or run on this system.')).toBeVisible()
    await expect(page.getByText(/^Measurement for /)).toHaveCount(0)
  }
  await page.route('**/api/v1/packs/evaluation-runs/**', (route) =>
    route.fulfill({ json: { ...records[0], systemId: 'sys-b', summary: 'Measurement for a different system' } }))
  await page.goto(destination(original))
  await expect(page.getByText(/Recorded result unavailable for this system and check/)).toBeVisible()
  await expect(page.getByText('Measurement for a different system')).toHaveCount(0)
})

test('monitoring and environmental findings offer their own scoped forms', async ({ page }) => {
  await fixtures(page)
  await page.goto('/findings?system=sys-b&finding=watch')
  const drawer = page.getByRole('dialog')
  await expect(drawer.getByRole('link', { name: 'View triggering monitoring snapshot' })).toHaveAttribute('href', '/evidence?system=sys-b&evidence=snapshot-b')
  await expect(drawer.getByRole('link', { name: 'Prepare a monitoring snapshot' })).toHaveAttribute('href', '/systems/sys-b?finding=watch#operate')
  await drawer.getByRole('link', { name: 'Prepare a monitoring snapshot' }).click()
  await expect(page.getByRole('dialog', { name: 'Record a monitoring snapshot' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to finding' })).toHaveAttribute('href', '/findings?system=sys-b&finding=watch')
  await page.reload()
  await page.getByRole('link', { name: 'Back to finding' }).click()
  await expect(drawer.getByRole('link', { name: 'View triggering monitoring snapshot' })).toBeVisible()
  await page.goto('/findings?system=sys-a&finding=environment')
  await drawer.getByRole('link', { name: 'Prepare an environmental assessment' }).click()
  await expect(page.getByRole('dialog', { name: 'Start an assessment on Grid system A' })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('dialog', { name: 'Start an assessment on Grid system A' })).toBeVisible()
  await page.goBack()
  await expect(drawer.getByText(/Original assessment ID: assessment-a/)).toBeVisible()
  await page.goto('/environment?system=sys-a&action=assess&finding=watch')
  await expect(page.getByText('Retest unavailable', { exact: true })).toBeVisible()
  await page.goto('/systems/sys-b?finding=environment#operate')
  await expect(page.getByText('Retest unavailable', { exact: true })).toBeVisible()
})

test('a retired system keeps its source record and cannot prepare a finding retest', async ({ page }) => {
  await fixtures(page)
  await page.route('**/api/v1/ai-governance/systems?**', (route) => route.fulfill({ json: [{
    id: 'sys-b', workspaceId: 'ws-1', name: 'Retired system', owner: 'reviewer', riskTier: 'low', lifecycleStage: 'retired',
    metadata: {}, createdAt: date, updatedAt: date,
  }] }))
  await page.route('**/api/v1/ai-governance/dashboard/risk?**', route => route.fulfill({ json: { risks: [{
    ...rows[1], status: 'acceptance_pending', metadata: { ...rows[1].metadata,
      pendingAcceptance: { proposalId: 'old-request', proposedById: 'user-2', proposedBy: 'Jo', rationale: 'Pre-retirement exception' },
    },
  }] } }))
  await page.goto('/findings?system=sys-b&finding=finding-b')
  const drawer = page.getByRole('dialog')
  await expect(drawer.getByText('Pre-retirement exception')).toBeVisible()
  await expect(drawer.getByRole('button', { name: /Copy review link|Approve acceptance|Withdraw request/ })).toHaveCount(0)
  await expect(drawer.getByText(/must decide it/)).toHaveCount(0)
  await expect(drawer.getByRole('button', { name: 'Add a remediation task' })).toHaveCount(0)
  await expect(drawer.getByText('This system is retired. Only recorded results are available.')).toBeVisible()
  await expect(drawer.getByRole('link', { name: 'View original failed run' })).toBeVisible()
  await expect(drawer.getByRole('link', { name: 'Prepare a retest' })).toHaveCount(0)
  // Direct links must also respect retirement.
  const check = `/compliance/evaluations/${evaluationId}?system=sys-b`
  await page.goto(check + '&run=other-system-run')
  await expect(page.getByText('Measurement for other-system-run', { exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Prepare another run' })).toHaveCount(0)
  await page.goto(check)
  await expect(page.getByText(/This system is retired/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Run evaluation' })).toHaveCount(0)
})

test('closing and reopening the last task refreshes the finding, open count and actions', async ({ page }) => {
  await fixtures(page)
  const task = { id: 'task-a', systemId: 'sys-a', title: 'Correct distribution', linkedRiskIds: ['finding-a'], status: 'open', updatedAt: date }
  await page.route('**/api/v1/ai-governance/remediation?**', route => route.fulfill({ json: { tasks: [task] } }))
  await page.route('**/api/v1/ai-governance/remediation/task-a?**', route => {
    expect(new URL(route.request().url()).searchParams.get('org_id')).toBe('org-1')
    expect(route.request().method()).toBe('PATCH')
    expect(route.request().postDataJSON().expectedUpdatedAt).toBe(task.updatedAt)
    expect(route.request().postDataJSON().expectedFinding).toEqual({ id: 'finding-a', updatedAt: date })
    task.status = route.request().postDataJSON().status
    task.updatedAt = '2026-11-13T09:01:00Z'
    return route.fulfill({ json: task })
  })
  await page.route('**/api/v1/ai-governance/dashboard/risk?**', route => {
    const status = task.status === 'closed' ? 'resolved' : 'open'
    return route.fulfill({ json: { risks: [{ ...rows[0], status }] } })
  })

  await page.goto(source)
  const drawer = page.getByRole('dialog', { name: 'Finding: ' + title })
  const status = drawer.getByRole('combobox', { name: 'Status' })
  const count = page.getByLabel('Findings shown by severity').locator('li').filter({ hasText: 'Open' }).locator('b')
  const retest = drawer.getByRole('link', { name: 'Prepare a retest' })
  const mitigate = drawer.getByRole('button', { name: 'Record mitigation' })
  await expect(retest).toBeVisible()
  await status.click()
  await page.getByRole('option', { name: 'Closed', exact: true }).click()
  await expect(drawer.getByRole('definition').filter({ hasText: /^Resolved$/ })).toBeVisible()
  await expect(count).toHaveText('0')
  await expect(retest).toHaveCount(0)
  await expect(mitigate).toHaveCount(0)

  await status.click()
  await page.getByRole('option', { name: 'Open', exact: true }).click()
  await expect(count).toHaveText('1')
  await expect(retest).toBeVisible()
  await expect(mitigate).toBeVisible()
})

test('a reviewer can propose acceptance, withdraw, and record mitigation in the selected organisation', async ({ page }) => {
  await fixtures(page)
  let status = 'open'
  const actions: string[] = []
  await page.route('**/api/v1/ai-governance/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (url.pathname.endsWith('/dashboard/risk')) {
      const metadata = status === 'acceptance_pending' ? { pendingAcceptance: {
        proposalId: 'proposal-a', rationale: 'Owner reviewed impact', proposedById: 'user-1', proposedBy: 'reviewer@grid.test', owner: 'Claims',
      } } : {}
      return route.fulfill({ json: { risks: [{ ...finding('finding-a', 'sys-a', metadata), status }] } })
    }
    if (!url.pathname.includes('/risks/finding-a')) return route.fallback()
    expect(url.searchParams.get('org_id')).toBe('org-1')
    if (req.method() === 'PATCH') {
      const body = req.postDataJSON()
      actions.push(body.status)
      status = body.status === 'accepted' ? 'acceptance_pending' : 'mitigated'
    } else {
      expect(req.postDataJSON()).toEqual({ proposalId: 'proposal-a', expectedUpdatedAt: date })
      actions.push(url.pathname.split('/').pop()!)
      status = 'open'
    }
    return route.fulfill({ json: status === 'acceptance_pending' ? { status, proposalId: 'proposal-a', proposedAt: date } : { status } })
  })
  await page.goto(source)
  await page.getByRole('button', { name: 'Propose acceptance' }).click()
  await page.getByLabel('Decision reason').fill('Owner reviewed impact')
  await page.getByRole('button', { name: 'Request independent approval' }).click()
  await expect(page.getByRole('button', { name: 'Approve acceptance' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Withdraw request' }).click()
  await page.getByRole('button', { name: 'Record mitigation' }).click()
  await page.getByLabel('Decision reason').fill('Revalidated the revised distribution')
  await page.getByRole('button', { name: 'Confirm mitigation' }).click()
  await expect(page.getByText('Mitigated', { exact: true }).first()).toBeVisible()
  expect(actions).toEqual(['accepted', 'withdraw', 'mitigated'])
})

test('a second reviewer can approve a pending request while a viewer can only read it', async ({ page }) => {
  await fixtures(page)
  let role = 'viewer'
  let approved = false
  await page.route('**/api/v1/organizations', route => route.fulfill({
    json: { organizations: [{ id: 'org-1', name: 'Review', slug: 'review', role }] },
  }))
  await page.route('**/api/v1/ai-governance/dashboard/risk?**', route => route.fulfill({
    json: { risks: [{ ...finding('finding-a', 'sys-a', approved ? {} : {
      pendingAcceptance: { proposedAt: date, proposedById: 'user-2', proposedBy: 'Sam', rationale: 'Approved by the service owner' },
    }), status: approved ? 'accepted' : 'acceptance_pending' }] },
  }))
  await page.route('**/api/v1/ai-governance/risks/finding-a/acceptance/approve?**', route => {
    expect(route.request().method()).toBe('POST')
    expect(new URL(route.request().url()).searchParams.get('org_id')).toBe('org-1')
    expect(route.request().postDataJSON()).toEqual({ proposalId: date, expectedUpdatedAt: date })
    approved = true
    return route.fulfill({ json: { status: 'accepted' } })
  })
  await page.goto(source)
  await expect(page.getByRole('dialog')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Approve acceptance' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Withdraw request' })).toHaveCount(0)
  await expect(page.getByText('Approved by the service owner')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add a remediation task' })).toHaveCount(0)
  role = 'editor'
  await page.reload()
  await expect(page.getByText('Approved by the service owner')).toBeVisible()
  await page.getByRole('button', { name: 'Approve acceptance' }).click()
  await expect(page.getByText('Accepted', { exact: true }).first()).toBeVisible()
  expect(approved).toBe(true)
})

test('returning from recorded evidence keeps the proposal the reviewer opened', async ({ page }) => {
  await fixtures(page)
  let proposalId = 'request-a'
  await page.route('**/api/v1/ai-governance/dashboard/risk?**', route => route.fulfill({ json: { risks: [{
    ...rows[0], status: 'acceptance_pending',
    metadata: { ...rows[0].metadata, pendingAcceptance: { proposalId, proposedById: 'user-2', proposedBy: 'Jo', rationale: 'Pending decision' } },
  }] } }))
  const pin = '&proposal=request-a&org=org-1&version=' + encodeURIComponent(date) + '&from=queue&type=risk'
  await page.goto(source + pin)
  await expect(page.getByRole('button', { name: 'Approve acceptance' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'View original failed run' })).toHaveAttribute('href', destination(original) + pin)
  await page.getByText('Earlier retests (1)').click()
  await page.getByRole('link', { name: 'Retest 1', exact: true }).click()
  await expect(page.getByText('Measurement for ' + earlier, { exact: true })).toBeVisible()
  proposalId = 'request-b'
  await page.reload()
  await page.getByRole('link', { name: 'Back to finding' }).click()
  await expect(page).toHaveURL(source + pin + '&retests=all')
  await expect(page.getByText('This risk review has changed')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Approve acceptance' })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Back to review queue' })).toHaveAttribute('href', '/needs-you?type=risk')
})
