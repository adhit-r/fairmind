import { expect, test, type Page, type Route } from '@playwright/test'

const organization = {
  id: 'org-1',
  name: 'Acme Assurance',
  slug: 'acme-assurance',
  owner_id: 'user-1',
  created_at: '2026-07-19T08:00:00Z',
  role: 'admin',
  permissions: ['model:read', 'model:write'],
}

const governedSystem = {
  id: 'system-1',
  workspaceId: 'workspace-1',
  name: 'Decisioning Agent',
  owner: 'agent-team@acme.test',
  riskTier: 'high',
  lifecycleStage: 'assess',
  readiness: 42,
  metadata: { source: 'registry' },
}

const basePlan = {
  id: 'plan-external',
  contractVersion: '1.0.0',
  orgId: 'org-1',
  workspaceId: 'workspace-1',
  systemId: 'system-1',
  name: 'Agent release assurance',
  targetKind: 'agent',
  lifecyclePhases: ['pre_deploy', 'realtime'],
  executionDepth: 'hybrid',
  enforcementMode: 'human_approval',
  deliveryMode: 'external_provider',
  suiteRefs: ['fairmind/agent-safety@2026.07'],
  status: 'active',
  createdBy: 'user-1',
  updatedBy: 'user-1',
  createdAt: '2026-07-19T08:10:00Z',
  updatedAt: '2026-07-19T08:15:00Z',
} as const

const awaitingRun = {
  id: 'run-awaiting',
  contractVersion: '1.0.0',
  orgId: 'org-1',
  workspaceId: 'workspace-1',
  systemId: 'system-1',
  planId: 'plan-external',
  trigger: 'manual',
  technicalStatus: 'awaiting_evidence',
  overallVerdict: 'insufficient',
  layerVerdicts: {},
  linkedEvidenceRunId: null,
  linkedPassportRevisionId: null,
  linkedBy: null,
  linkedAt: null,
  requestedBy: 'user-1',
  startedAt: null,
  completedAt: null,
  failureCode: null,
  failureMessage: null,
  createdAt: '2026-07-19T08:20:00Z',
  updatedAt: '2026-07-19T08:20:00Z',
} as const

const reviewedRun = {
  ...awaitingRun,
  id: 'run-reviewed',
  technicalStatus: 'succeeded',
  overallVerdict: 'review',
  layerVerdicts: {
    components: { model: 'review', tools: 'conditional' },
    dimensions: { security: 'conditional', governance: 'review' },
  },
  linkedEvidenceRunId: 'evidence-run-418',
  linkedPassportRevisionId: 'passport-revision-7',
  linkedBy: 'reviewer-1',
  linkedAt: '2026-07-19T08:30:00Z',
  startedAt: '2026-07-19T08:21:00Z',
  completedAt: '2026-07-19T08:29:00Z',
  createdAt: '2026-07-19T08:21:00Z',
  updatedAt: '2026-07-19T08:30:00Z',
} as const

type MockOptions = {
  organizations?: Array<Record<string, unknown>>
  systems?: Array<Record<string, unknown>>
  plans?: Array<Record<string, unknown>>
  runs?: Array<Record<string, unknown>>
  detailRun?: Record<string, unknown>
  listDelayMs?: number
  listError?: boolean
  secondaryScope?: {
    systemId: string
    plans: Array<Record<string, unknown>>
    runs?: Array<Record<string, unknown>>
    listDelayMs?: number
  }
}

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

async function mockEvaluationWorkbench(page: Page, options: MockOptions = {}) {
  const plans = structuredClone(options.plans ?? [])
  const runs = structuredClone(options.runs ?? [])
  const evaluationRequestPaths: string[] = []
  const evaluationMutationPaths: string[] = []
  let currentSessionRequestCount = 0

  await page.addInitScript(() => {
    window.localStorage.setItem('access_token', 'playwright-token')
    window.localStorage.setItem('selected_org_id', 'org-1')
    window.localStorage.setItem('fairmind:selected-ai-system', 'system-1')
  })

  await page.route('**/api/proxy/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname.replace('/api/proxy', '')

    if (path === '/api/v1/auth/me') {
      currentSessionRequestCount += 1
      return fulfillJson(route, { id: 'user-1', username: 'reviewer', email: 'reviewer@acme.test' })
    }
    if (path === '/api/v1/organizations') {
      return fulfillJson(route, { organizations: options.organizations ?? [organization] })
    }
    if (path === '/api/v1/ai-governance/systems') {
      return fulfillJson(route, options.systems ?? [governedSystem])
    }

    if (/\/evaluation-(?:plans|runs)(?:\/|$)/.test(path)) {
      evaluationRequestPaths.push(path)
      if (request.method() !== 'GET') evaluationMutationPaths.push(path)
    }

    const evaluationPrefix = '/api/v1/ai-governance/organizations/org-1/systems/system-1'
    const secondaryPrefix = options.secondaryScope
      ? `/api/v1/ai-governance/organizations/org-1/systems/${options.secondaryScope.systemId}`
      : null
    if (secondaryPrefix && path.startsWith(secondaryPrefix)) {
      if (options.secondaryScope?.listDelayMs && request.method() === 'GET' && (
        path === `${secondaryPrefix}/evaluation-plans`
        || path === `${secondaryPrefix}/evaluation-runs`
      )) {
        await new Promise((resolve) => setTimeout(resolve, options.secondaryScope?.listDelayMs))
      }
      if (path === `${secondaryPrefix}/evaluation-plans` && request.method() === 'GET') {
        return fulfillJson(route, options.secondaryScope?.plans ?? [])
      }
      if (path === `${secondaryPrefix}/evaluation-runs` && request.method() === 'GET') {
        return fulfillJson(route, options.secondaryScope?.runs ?? [])
      }
      return fulfillJson(route, [])
    }
    if (!path.startsWith(evaluationPrefix)) {
      return fulfillJson(route, [])
    }

    if (options.listDelayMs && request.method() === 'GET' && (
      path === `${evaluationPrefix}/evaluation-plans`
      || path === `${evaluationPrefix}/evaluation-runs`
    )) {
      await new Promise((resolve) => setTimeout(resolve, options.listDelayMs))
    }

    if (path === `${evaluationPrefix}/evaluation-plans`) {
      if (options.listError) {
        return fulfillJson(route, { detail: 'Evaluation plan service unavailable' }, 422)
      }
      return fulfillJson(route, plans)
    }

    if (path === `${evaluationPrefix}/evaluation-runs` && request.method() === 'GET') {
      if (options.listError) {
        return fulfillJson(route, { detail: 'Evaluation run service unavailable' }, 422)
      }
      return fulfillJson(route, runs)
    }

    const detailMatch = path.match(/\/evaluation-runs\/([^/]+)$/)
    if (detailMatch && request.method() === 'GET') {
      const detail = options.detailRun ?? runs.find((run) => run.id === detailMatch[1])
      return detail
        ? fulfillJson(route, detail)
        : fulfillJson(route, { detail: 'Evaluation run not found' }, 404)
    }

    return fulfillJson(route, [])
  })

  return {
    getEvaluationRequestCount: () => evaluationRequestPaths.length,
    getEvaluationRequestPaths: () => [...evaluationRequestPaths],
    getEvaluationMutationPaths: () => [...evaluationMutationPaths],
    getCurrentSessionRequestCount: () => currentSessionRequestCount,
  }
}

test('keeps Evaluation Runs inside the app shell with labelled identity and controls', async ({ page }) => {
  const mocks = await mockEvaluationWorkbench(page)
  await page.goto('/runs?tab=evaluations')

  await expect(page.getByRole('navigation', { name: 'Sections' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Runs', level: 1 })).toBeVisible()
  await expect(page.getByText('Acme Assurance', { exact: true })).toBeVisible()
  await expect(page.getByRole('img', { name: 'reviewer' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible()
  expect(mocks.getCurrentSessionRequestCount()).toBe(1)

  await expect(page.getByText('Test History', { exact: true })).toHaveCount(0)
  await expect(page.getByText('Total Tests', { exact: true })).toHaveCount(0)
  await expect(page.getByText('Passed', { exact: true })).toHaveCount(0)

  await page.screenshot({ path: '/tmp/fairmind-evaluation-runs-fallback.png', fullPage: true })
})

test('keeps the workbench usable in the mobile shell', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await mockEvaluationWorkbench(page, { plans: [basePlan], runs: [awaitingRun] })
  await page.goto('/runs?tab=evaluations')

  await expect(page.getByRole('heading', { name: 'Runs', level: 1 })).toBeVisible()
  await expect(page.getByRole('region', { name: 'New evaluation' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Open run run-awaiting' })).toBeVisible()
  const layout = await page.evaluate(() => ({
    innerWidth: window.innerWidth,
    documentScrollWidth: document.documentElement.scrollWidth,
  }))
  expect(layout.documentScrollWidth).toBeLessThanOrEqual(layout.innerWidth)
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.screenshot({ path: '/tmp/fairmind-evaluation-runs-mobile.png', fullPage: true })
})

test('treats the synthetic fallback system as missing and makes no evaluation request', async ({ page }) => {
  const mocks = await mockEvaluationWorkbench(page, { systems: [] })
  await page.goto('/runs?tab=evaluations')

  await expect(page.getByRole('heading', { name: 'Choose an AI system' })).toBeVisible()
  await expect(page.getByText('Acme Pricing Lab', { exact: true })).toHaveCount(0)
  await page.waitForTimeout(300)
  expect(mocks.getEvaluationRequestCount()).toBe(0)
  expect(mocks.getEvaluationRequestPaths()).toEqual([])
})

test('requires an organization before rendering the scoped workbench', async ({ page }) => {
  const mocks = await mockEvaluationWorkbench(page, { organizations: [] })
  await page.goto('/runs?tab=evaluations')

  await expect(page.getByRole('heading', { name: 'You are not in an organisation yet' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Evaluation plan' })).toHaveCount(0)
  await page.waitForTimeout(300)
  expect(mocks.getEvaluationRequestPaths()).toEqual([])
})

test('sandboxed run entry pins the default system and offers only enabled actions', async ({ page }) => {
  const mocks = await mockEvaluationWorkbench(page)
  await page.goto('/runs?tab=evaluations#history')
  await expect(page).toHaveURL(/\/runs\?tab=evaluations&system=system-1#history$/)
  await expect(page.getByRole('link', { name: 'Choose an evaluation' })).toHaveAttribute('href', '/evaluations?system=system-1')
  const destination = '/systems/system-1?stage=assess'
  const actions = page.getByRole('region', { name: 'New evaluation' })
  const prepare = actions.getByRole('link', { name: 'Prepare a sandboxed run' })
  const inputs = actions.getByRole('link', { name: 'Review sandbox inputs' })
  if (process.env.NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED !== 'true') {
    await expect(actions.getByRole('link', { name: 'Open system assessment' })).toHaveAttribute('href', destination)
    await expect(actions).toContainText('Sandboxed runs are disabled')
    await expect(prepare).toHaveCount(0)
    await expect(inputs).toHaveCount(0)
  } else if (process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED !== 'true') {
    await expect(inputs).toHaveAttribute('href', destination + '#sandboxed-tests')
    await expect(actions).toContainText('Only input setup is available')
    await expect(prepare).toHaveCount(0)
  } else {
    await expect(prepare).toHaveAttribute('href', destination + '#sandboxed-tests')
    await expect(inputs).toHaveCount(0)
  }
  await expect(page.getByRole('form', { name: 'Create evaluation plan' })).toHaveCount(0)
  expect(mocks.getEvaluationMutationPaths()).toEqual([])
})

test('keeps historical plans and evidence readable without legacy preflight or mutation controls', async ({ page }) => {
  const mocks = await mockEvaluationWorkbench(page, {
    plans: [basePlan, { ...basePlan, id: 'old', name: 'Automatic plan', status: 'draft', enforcementMode: 'automatic', deliveryMode: 'fairmind_worker' }],
    runs: [reviewedRun],
  })
  await page.goto('/runs?tab=evaluations')
  await expect(page.getByText('External provider')).toBeVisible()
  await page.getByLabel('Selected plan').selectOption('old')
  await expect(page.getByText('Automatic', { exact: true })).toBeVisible()
  await expect(page.getByText('FairMind worker')).toBeVisible()
  await expect(page.getByRole('button', { name: /New plan|Activate plan|Prepare evidence run/ })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Open run run-reviewed' })).toHaveAttribute('href', '/tests/run-reviewed?system=system-1')
  expect(mocks.getEvaluationRequestPaths().some((path) => path.includes('/preflight'))).toBe(false)
  expect(mocks.getEvaluationMutationPaths()).toEqual([])
})

test('rejects unknown and ambiguous system links instead of selecting a different system', async ({ page }) => {
  const mocks = await mockEvaluationWorkbench(page)
  for (const query of ['system=missing', 'system=', 'system=%20system-1', 'system=system-1&system=system-2']) {
    await page.goto('/runs?tab=evaluations&' + query)
    await expect(page.getByText('Evaluation link unavailable')).toBeVisible()
    await expect(page.getByRole('region', { name: 'New evaluation' })).toHaveCount(0)
  }
  expect(mocks.getEvaluationRequestPaths()).toEqual([])
})

test('shows truthful run detail, distinct layer axes, and exact Passport identifiers', async ({ page }) => {
  await mockEvaluationWorkbench(page, {
    plans: [basePlan],
    runs: [reviewedRun],
    detailRun: reviewedRun,
  })
  await page.goto('/tests/run-reviewed')

  await expect(page.getByRole('heading', { name: 'Evaluation run', exact: true })).toBeVisible()
  await expect(page.getByText('Technical status', { exact: true })).toBeVisible()
  await expect(page.getByText('Governance verdict', { exact: true })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Component layer verdicts' })).toContainText('Model')
  await expect(page.getByRole('region', { name: 'Component layer verdicts' })).toContainText('Tools')
  await expect(page.getByRole('region', { name: 'Risk dimension verdicts' })).toContainText('Security')
  await expect(page.getByRole('region', { name: 'Risk dimension verdicts' })).toContainText('Governance')
  await expect(page.getByText('evidence-run-418', { exact: true })).toBeVisible()
  await expect(page.getByText('passport-revision-7', { exact: true })).toBeVisible()
  await expect(page.getByText(/import \{MlopsRunLinks\}/)).toHaveCount(0)
  await expect(page.getByText('// ...', { exact: true })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Back to Evaluation runs' })).toHaveAttribute('href', '/runs?tab=evaluations&system=system-1')
})

test('labels absent layer axes as not assessed and never invents evidence', async ({ page }) => {
  await mockEvaluationWorkbench(page, {
    plans: [basePlan],
    runs: [awaitingRun],
    detailRun: awaitingRun,
  })
  await page.goto('/tests/run-awaiting')

  await expect(page.getByRole('region', { name: 'Component layer verdicts' }).getByText('Not assessed')).toBeVisible()
  await expect(page.getByRole('region', { name: 'Risk dimension verdicts' }).getByText('Not assessed')).toBeVisible()
  await expect(page.getByRole('region', { name: 'Evidence Passport linkage' }).getByText('Awaiting evidence', { exact: true })).toBeVisible()
  await expect(page.getByText('Synthetic artifact', { exact: true })).toHaveCount(0)
})

test('separates loading, failed history and empty history', async ({ page }) => {
  await mockEvaluationWorkbench(page, { listDelayMs: 500 })
  await page.goto('/runs?tab=evaluations')
  await expect(page.getByLabel('Loading evaluation workspace')).toBeVisible()
  await expect(page.getByText('No past plan runs', { exact: true })).toBeVisible()

  await page.unroute('**/api/proxy/**')
  await mockEvaluationWorkbench(page, { listError: true })
  await page.reload()
  const serverAlert = page.getByRole('alert').filter({ hasText: 'Evaluation data unavailable' })
  await expect(serverAlert).toContainText('Evaluation plan service unavailable')
  await expect(serverAlert.getByRole('button', { name: 'Retry loading evaluations' })).toBeVisible()
  await expect(page.getByRole('form', { name: 'Create evaluation plan' })).toHaveCount(0)
  await expect(page.getByText('No past plan runs')).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Choose an evaluation' })).toBeVisible()
})

const secondSystem = { ...governedSystem, id: 'system-2', name: 'Claims Triage Model' }

test('names the system in a For system picker and switches it in place', async ({ page }) => {
  await mockEvaluationWorkbench(page, {
    systems: [governedSystem, secondSystem],
    plans: [basePlan],
    secondaryScope: { systemId: 'system-2', plans: [{ ...basePlan, id: 'plan-claims', systemId: 'system-2', name: 'Claims release check' }] },
  })
  await page.goto('/runs?tab=evaluations&system=system-1')

  const picker = page.getByRole('combobox', { name: 'For system' })
  await expect(picker).toContainText('Decisioning Agent')
  await expect(page.getByLabel('Selected plan')).toContainText('Agent release assurance')

  await picker.click()
  await page.getByRole('option', { name: 'Claims Triage Model' }).click()
  await expect(picker).toContainText('Claims Triage Model')
  await expect(page).toHaveURL(/[?&]system=system-2/)
  await expect(page.getByLabel('Selected plan')).toContainText('Claims release check')
  // The fixture resets the remembered system on reload. The explicit link must win.
  await page.reload()
  await expect(picker).toContainText('Claims Triage Model')
  await expect(page.getByRole('link', { name: 'Choose an evaluation' })).toHaveAttribute('href', '/evaluations?system=system-2')
  const assessment = page.getByRole('region', { name: 'New evaluation' }).getByRole('link', { name: /sandbox|assessment/i })
  const anchor = process.env.NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED === 'true' ? '#sandboxed-tests' : ''
  await expect(assessment).toHaveAttribute('href', '/systems/system-2?stage=assess' + anchor)
})

test('opens the system a link names', async ({ page }) => {
  await mockEvaluationWorkbench(page, {
    systems: [governedSystem, secondSystem],
    secondaryScope: { systemId: 'system-2', plans: [{ ...basePlan, id: 'plan-claims', systemId: 'system-2', name: 'Claims release check' }] },
  })
  await page.goto('/runs?tab=evaluations&system=system-2')

  await expect(page.getByRole('combobox', { name: 'For system' })).toContainText('Claims Triage Model')
  await expect(page.getByLabel('Selected plan')).toContainText('Claims release check')
})

test('names the run system as a link on run detail', async ({ page }) => {
  await mockEvaluationWorkbench(page, { plans: [basePlan], runs: [reviewedRun], detailRun: reviewedRun })
  await page.goto('/tests/run-reviewed?system=system-1')

  await expect(page.getByRole('link', { name: 'System: Decisioning Agent' })).toHaveAttribute('href', '/systems/system-1')
  await expect(page.getByRole('combobox', { name: 'For system' })).toHaveCount(0)
})
