import { expect, test, type Page } from '@playwright/test'
import { installGridFixtures, workflowEvent } from './grid-fixtures'

const check = 'EV-OVS-04'
const path = `/compliance/evaluations/${check}`
const definition = {
  id: check, name: 'Explanation quality', pillar: 'EVALUATE', measures: 'Compare explanations with recorded behaviour.',
  runnable: true, tests: [], pack: { id: 'PK-OVERSIGHT', name: 'Oversight' }, results: null,
}
const record = {
  id: 'run-reviewed', systemId: 'sys-b', evaluationId: check, systemName: 'Grid system B',
  status: 'passed', source: 'traces', partialRead: true, summary: 'Only part of the week was read.',
  createdAt: '2026-10-01T08:00:00Z', files: {}, metrics: {}, detail: [],
}

test('a legacy named-check bookmark preserves its requested system through the catalogue redirect', async ({ page }) => {
  await installGridFixtures(page)
  await page.route(`**/packs/evaluations/${check}?**`, (route) => route.fulfill({ json: definition }))
  await page.goto(`/compliance/evaluations?system=sys-b#${check}`)
  await expect(page).toHaveURL(path + '?system=sys-b')
  await expect(page.getByRole('heading', { name: definition.name })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Grid system B', exact: true })).toHaveAttribute('href', '/systems/sys-b')
  await page.reload()
  await expect(page.getByRole('heading', { name: definition.name })).toBeVisible()
})

test('invalid system and ambiguous run links never load another record', async ({ page }) => {
  await installGridFixtures(page)
  const reads: string[] = []
  page.on('request', (request) => { if (request.url().includes('/packs/evaluation-runs/')) reads.push(request.url()) })
  for (const query of ['run=abc', 'system=sys-b&run=x&run=y', 'system=sys-a&system=sys-b&run=x', 'system=%20&run=x']) {
    await page.goto(path + '?' + query)
    await expect(page.getByText(/Evaluation link unavailable/).first()).toBeVisible()
  }
  await page.goto(path + '?system=unknown&run=x')
  await expect(page.getByText('This AI system is unavailable in this organisation.')).toBeVisible()
  expect(reads).toEqual([])
})

test('denied, wrong and incomplete results stay unavailable until the exact run can be read', async ({ page }) => {
  await installGridFixtures(page)
  await page.route(`**/packs/evaluations/${check}?**`, (route) => route.fulfill({ json: definition }))
  let response: 'denied' | 'other' | 'partial' | 'ok' = 'denied'
  await page.route('**/packs/evaluation-runs/run-reviewed?**', (route) => {
    const query = new URL(route.request().url()).searchParams
    expect([query.get('system_id'), query.get('evaluation_id'), query.get('org_id')]).toEqual(['sys-b', check, 'org-1'])
    if (response === 'denied') return route.fulfill({ status: 403, json: { detail: 'Read denied' } })
    if (response === 'other') return route.fulfill({ json: { ...record, systemId: 'sys-a', summary: 'Another system result' } })
    if (response === 'partial') return route.fulfill({ json: { id: record.id, evaluationId: check, systemId: 'sys-b' } })
    return route.fulfill({ json: record })
  })
  await page.goto(path + '?system=sys-b&run=run-reviewed')
  const unavailable = page.getByText(/Recorded result unavailable/).first()
  await expect(unavailable).toBeVisible()
  for (const variant of ['other', 'partial'] as const) {
    response = variant
    await page.reload()
    await expect(unavailable).toBeVisible()
    await expect(page.getByRole('region', { name: 'Recorded result' })).toHaveCount(0)
    await expect(page.getByText('Another system result')).toHaveCount(0)
  }
  response = 'ok'
  await page.getByRole('button', { name: /retry|try again/i }).click()
  const result = page.getByRole('region', { name: 'Recorded result' })
  await expect(result.getByText(record.id, { exact: true })).toBeVisible()
  await expect(result.getByText(/Partial live-run coverage/)).toBeVisible()
})

test('a historical run opens its own dated evidence even when a newer result is on file', async ({ page }) => {
  await installGridFixtures(page)
  const latest = { systemId: record.systemId, systemName: record.systemName, status: 'failed', evidenceId: 'run-latest', at: '2026-12-01T12:00:00Z' }
  await page.route(`**/packs/evaluations/${check}?**`, (route) => route.fulfill({ json: {
    ...definition, results: { status: latest.status, systems: [latest] },
  } }))
  await page.route('**/packs/evaluation-runs/run-reviewed?**', (route) => route.fulfill({ json: record }))
  const evidence = [
    { id: latest.evidenceId, title: 'Latest evaluation', timestamp: latest.at },
    { id: record.id, title: 'Historical evaluation', timestamp: record.createdAt },
  ].map((item) => ({
    ...item, systemId: record.systemId, type: 'evaluation_run', source: 'fairmind.eval_engines', status: 'collected',
    uploadedBy: 'reviewer', capturedAt: item.timestamp, confidence: 1, tags: [], metadata: {}, linkedEntities: [],
    metadataSummary: {}, linkedEntityCount: 0, stale: false,
    content: { evaluationId: check, status: item.id === record.id ? record.status : latest.status },
  }))
  await page.route('**/evidence-v2/sys-b?**', (route) => route.fulfill({ json: evidence }))
  await page.route('**/evidence/sys-b/summary?**', (route) => route.fulfill({ json: {
    systemId: record.systemId, totalEvidence: evidence.length, missingSignals: [],
  } }))
  await page.goto(path + '?system=sys-b&run=run-reviewed')
  const link = page.getByRole('link', { name: /Evidence run-reviewed/ })
  await expect(link.locator('time')).toHaveAttribute('datetime', record.createdAt)
  await expect(page.getByRole('link', { name: /Evidence run-latest/ })).toHaveCount(0)
  await link.click()
  await expect(page).toHaveURL('/evidence?system=sys-b&evidence=run-reviewed')
  await expect(page.getByRole('dialog', { name: 'Historical evaluation' }).getByText(record.id, { exact: true })).toBeVisible()
})

const derived = {
  ...definition, id: 'EV-FAI-01', name: 'Selection-rate parity', pillar: 'EVALUATE',
  runnable: false, engine: 'Engine exists', derivedFrom: 'fairness_test', ways: [],
  results: { status: 'passed', systems: [
    { systemId: 'sys-b', systemName: 'Grid system B', status: 'passed', evidenceId: 'ev-42', at: '2026-12-01T12:00:00Z', detail: 'Impact ratio 0.92' },
  ] },
}

test('derived results stay visible without a standalone engine and link to their system evidence', async ({ page }) => {
  await installGridFixtures(page)
  await page.route('**/packs/evaluations?**', (route) => route.fulfill({ json: [derived, { ...definition, pillar: 'GOVERN' }] }))
  await page.route('**/packs/evaluations/EV-FAI-01?**', (route) => route.fulfill({ json: derived }))
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/evaluations')
  await expect(page.getByText(/2 evaluations. 1 with a run engine, 1 derived/)).toBeVisible()
  await page.getByText('Derived', { exact: true }).click()
  const row = page.getByRole('row').filter({ hasText: derived.name })
  await expect(row.getByText('Passed')).toBeInViewport()
  await expect(row.getByText('Derived from evidence')).toBeInViewport()
  await expect(page.getByText('Not built yet')).toHaveCount(0)
  const checkButton = row.getByRole('button', { name: derived.name })
  await checkButton.click()
  const panel = page.getByRole('complementary', { name: 'Evaluation details' })
  await expect(panel).toBeFocused()
  await expect(panel).toBeInViewport()
  await panel.getByRole('button', { name: 'Close' }).click()
  await expect(checkButton).toBeFocused()
  await page.goto('/evaluations?system=sys-b')
  await page.getByRole('link', { name: /Selection-rate parity/ }).click()
  await expect(page).toHaveURL('/compliance/evaluations/EV-FAI-01?system=sys-b')
  await expect(page.getByText('Impact ratio 0.92')).toBeVisible()
  await expect(page.getByRole('link', { name: /ev-42/ })).toHaveAttribute('href', '/evidence?system=sys-b&evidence=ev-42')
  await expect(page.getByRole('link', { name: 'Open fairness tests' })).toHaveAttribute('href', '/systems/sys-b?stage=assess')
})

test('the installed filter counts checks on the selected system, including two results from one fairness record', async ({ page }) => {
  await installGridFixtures(page)
  const fairness = { ...derived, readiness: 'derived', installed: true }
  const otherSystem = { ...derived.results.systems[0], systemId: 'sys-a', systemName: 'Grid system A', evidenceId: 'ev-foreign' }
  const rows = [
    fairness,
    { ...fairness, id: 'EV-FAI-02', name: 'Error-rate parity' },
    { ...definition, id: 'EV-FAI-03', name: 'Intersectional slices', readiness: 'input', installed: true,
      results: { status: 'passed', systems: [otherSystem] } },
    { ...definition, id: 'EV-FAI-05', name: 'Language model bias', readiness: 'other', installed: true },
    { ...definition, id: 'EV-DEV-02', name: 'Credential hygiene', readiness: 'ready', installed: false },
    { ...definition, id: 'EV-SEC-01', name: 'Prompt injection', readiness: 'connection', installed: false,
      ways: [{ way: 'calls_system', ready: true }], readinessReason: 'Set a judge model in AI provider settings.' },
  ]
  await page.route('**/packs/evaluations?**', (route) => {
    expect(new URL(route.request().url()).searchParams.get('system')).toBe('sys-b')
    return route.fulfill({ json: rows })
  })
  await page.goto('/evaluations?system=sys-b')
  const coverage = page.getByRole('region', { name: 'Coverage for this system' })
  for (const count of ['1 Ready here', '1 Needs input', '1 Needs connection', '2 Derived', '1 Does not apply']) {
    await expect(coverage).toContainText(count)
  }
  await expect(page.getByRole('region', { name: 'Needs connection' })).toContainText('Set a judge model')
  await page.getByRole('radio', { name: 'Installed' }).click()
  await expect(page.getByText(/4 evaluations\. 2 with a run engine, 2 derived from evidence\. 4 in installed packs, 2 with results on this system/)).toBeVisible()
  for (const count of ['0 Ready here', '1 Needs input', '0 Needs connection', '2 Derived', '1 Does not apply']) {
    await expect(coverage).toContainText(count)
  }
  await expect(page.getByRole('link', { name: /ev-foreign/ })).toHaveCount(0)
  await expect(page.getByRole('link', { name: /Credential hygiene|Prompt injection|Language model bias/ })).toHaveCount(0)
  await coverage.getByRole('button', { name: 'Show other checks' }).click()
  await expect(page.getByRole('link', { name: /Language model bias/ })).toBeVisible()
  const sources = page.getByRole('region', { name: 'Derived' }).getByRole('link', { name: /Evidence ev-42/ })
  await expect(sources).toHaveCount(2)
  for (const link of await sources.all()) {
    await expect(link).toHaveAttribute('href', '/evidence?system=sys-b&evidence=ev-42')
    await expect(link.locator('time')).toHaveAttribute('datetime', derived.results.systems[0].at)
    await expect(link).toContainText('2026')
  }
})

test('a scoped check bookmark keeps the selected system in the panel and its dated evidence links', async ({ page }) => {
  await installGridFixtures(page)
  const mine = derived.results.systems[0]
  const foreign = { ...mine, systemId: 'sys-a', systemName: 'Grid system A', detail: 'Another system', evidenceId: 'ev-other' }
  await page.route('**/packs/evaluations?**', (route) => route.fulfill({ json: [
    { ...derived, readiness: 'derived', results: { status: 'passed', systems: [foreign, mine] } },
  ] }))
  await page.route('**/packs/evaluations/EV-FAI-01?**', (route) => route.fulfill({ json: derived }))
  await page.goto('/evaluations?system=sys-b&check=EV-FAI-01')
  const panel = page.getByRole('complementary', { name: 'Evaluation details' })
  await expect(panel.getByRole('heading', { name: derived.name })).toBeVisible()
  await expect(panel.getByText(mine.detail)).toBeVisible()
  await expect(page.getByText(foreign.detail)).toHaveCount(0)
  await expect(page.getByRole('link', { name: /ev-other/ })).toHaveCount(0)
  const evidence = panel.getByRole('link', { name: /Evidence ev-42/ })
  await expect(evidence).toHaveAttribute('href', '/evidence?system=sys-b&evidence=ev-42')
  await expect(evidence.locator('time')).toHaveAttribute('datetime', mine.at)
  await panel.getByRole('link', { name: 'Open details' }).click()
  await expect(page).toHaveURL('/compliance/evaluations/EV-FAI-01?system=sys-b')
  await expect(page.getByRole('link', { name: /Evidence ev-42/ }).locator('time')).toHaveAttribute('datetime', mine.at)
})

test('a viewer sees applicable checks and dated results without being offered a run', async ({ page }) => {
  await installGridFixtures(page)
  const viewer = {
    ...definition, canRun: false, readiness: 'other', readinessReason: 'Your role cannot run evaluations.', fit: 'applies',
    results: { status: 'passed', systems: [{ ...derived.results.systems[0], evidenceId: record.id, at: record.createdAt }] },
  }
  await page.route('**/packs/evaluations?**', (route) => route.fulfill({ json: [viewer] }))
  await page.route(`**/packs/evaluations/${check}?**`, (route) => route.fulfill({ json: viewer }))
  await page.route(`**/packs/evaluations/${check}/engine?**`, (route) => route.fulfill({ json: { ...viewer, slots: [], params: [] } }))
  await page.goto('/evaluations?system=sys-b')
  const group = page.getByRole('region', { name: 'View only' })
  await expect(group.getByRole('link', { name: /Evidence run-reviewed/ })).toHaveAttribute('href', '/evidence?system=sys-b&evidence=run-reviewed')
  await group.getByRole('link', { name: /Explanation quality/ }).click()
  await expect(page.getByText(/View only\. Ask an editor/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Run evaluation' })).toHaveCount(0)
  await expect(page.getByRole('link', { name: /Evidence run-reviewed/ }).locator('time')).toHaveAttribute('datetime', record.createdAt)
})

test('agent audits keep the selected system for results, actions and return navigation', async ({ page }) => {
  await installGridFixtures(page)
  const reads: Array<string | null> = []
  await page.route('**/packs/evaluations?**', (route) => {
    reads.push(new URL(route.request().url()).searchParams.get('system'))
    return route.fulfill({ json: [
      { ...definition, id: 'EV-SEC-18', name: 'Shadow agents', pillar: 'SECURE', preferredWay: 'files', readiness: 'input' },
      { ...definition, id: 'EV-DEV-02', name: 'Credential hygiene', preferredWay: 'fairmind_data', readiness: 'ready',
        results: { status: 'passed', systems: [{ ...derived.results.systems[0], evidenceId: 'ev-prompt' }] } },
    ] })
  })
  await page.goto('/evaluations?system=sys-b')
  await page.getByRole('link', { name: 'Agent audits' }).click()
  const shadow = page.getByRole('row').filter({ hasText: 'Shadow agents' })
  await expect(shadow).toContainText('An uploaded file')
  await expect(shadow.getByRole('link', { name: 'Run', exact: true })).toHaveAttribute('href', '/compliance/evaluations/EV-SEC-18?system=sys-b')
  const hygiene = page.getByRole('row').filter({ hasText: 'Credential hygiene' })
  await expect(hygiene).toContainText('The saved system prompt')
  await hygiene.getByRole('button', { name: 'Credential hygiene' }).click()
  const evidence = page.getByRole('link', { name: /Evidence ev-prompt/ })
  await expect(evidence).toHaveAttribute('href', '/evidence?system=sys-b&evidence=ev-prompt')
  await expect(evidence.locator('time')).toHaveAttribute('datetime', derived.results.systems[0].at)
  await expect(page.getByRole('link', { name: 'All evaluations' })).toHaveAttribute('href', '/evaluations?system=sys-b')
  expect(reads.length).toBeGreaterThan(0)
  expect(reads.every((id) => id === 'sys-b')).toBe(true)
  await page.goto('/evaluations?category=agent-audits&system=sys-a&system=sys-b')
  await expect(page.getByRole('heading', { name: 'Evaluation link unavailable' })).toBeVisible()
})

test('workflow drafts remain editable until an explicit acceptance records the step', async ({ page }) => {
  await installGridFixtures(page)
  const run = {
    id: 'w1', status: 'waiting', waitingFor: 'input', currentStep: 'collect',
    workflowName: 'Release review', version: '1', chainValid: true,
    events: [workflowEvent(1, 'run.created', null), workflowEvent(2, 'step.started', 'collect')],
    steps: [{ id: 'collect', title: 'Collect records', kind: 'collect', next: [] }],
  }
  const writes: unknown[] = []
  await page.route('**/packs/runs**', (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^\/api\/proxy/, '')
    if (path.endsWith('/steps/collect/draft')) {
      expect(route.request().postDataJSON()).toEqual({ expected_event_seq: 2 })
      return route.fulfill({ json: { summary: 'Proposed input', mode: 'rules', route: null } })
    }
    if (route.request().method() === 'POST') writes.push({ path, payload: route.request().postDataJSON() })
    return route.fulfill({ json: path.endsWith('/runs') ? [run] : run })
  })
  await page.goto('/runs?run=w1')
  await expect(page.getByText(/1 workflow run,/)).toBeVisible()
  const generate = page.getByRole('button', { name: 'Generate draft' })
  const output = page.getByRole('textbox', { name: 'Step output' })
  await generate.click()
  await expect(output).toHaveValue('Proposed input')
  await page.getByRole('button', { name: 'Discard draft' }).click()
  await expect(output).toHaveValue('')
  await generate.click()
  await expect(output).toHaveValue('Proposed input')
  await output.fill('Reviewed input')
  await page.getByRole('checkbox', { name: 'I completed an action outside FairMind' }).check()
  const accept = page.getByRole('button', { name: 'Accept and record step' })
  await expect(accept).toBeDisabled()
  expect(writes).toHaveLength(0)
  await page.getByRole('textbox', { name: 'External record or ticket reference' }).fill('CASE-42')
  await accept.click()
  await expect.poll(() => writes).toEqual([{
    path: '/api/v1/packs/runs/w1/steps/collect/output',
    payload: { expected_event_seq: 2, summary: 'Reviewed input', draft_mode: 'rules', external_completed: true, external_reference: 'CASE-42' },
  }])
})

// The same run can return to both the same input step and the same approval step.
async function reviewRounds(page: Page, waitingFor: 'input' | 'approval', mismatchedGate = false) {
  await installGridFixtures(page)
  await page.route('**/packs/workflows/wf-1?**', route => route.fulfill({ json: { stage: 'govern' } }))
  const events = [
    workflowEvent(1, 'run.created', null),
    workflowEvent(2, 'step.started', 'revise'),
    workflowEvent(3, 'step.completed', 'revise', { summary: 'Initial proposal', submittedBy: 'author' }),
    workflowEvent(4, 'gate.opened', 'ask', { approvalRequestId: 'gate-1' }),
    workflowEvent(5, 'gate.decided', 'ask', { decision: 'request_changes', notes: 'Name the reviewer.' }),
    workflowEvent(6, 'step.started', 'revise'),
    workflowEvent(7, 'step.completed', 'revise', { summary: 'Revised proposal', submittedBy: 'author' }),
    workflowEvent(8, 'gate.opened', 'ask', { approvalRequestId: 'gate-2' }),
  ]
  const posts: unknown[] = []
  await page.route('**/packs/runs**', route => {
    const request = route.request()
    const url = new URL(request.url())
    if (request.method() === 'POST') {
      expect(url.searchParams.get('org_id')).toBe('org-1')
      posts.push({ action: url.pathname.split('/runs/w1/')[1], body: request.postDataJSON() })
      if (posts.length === 1) return route.fulfill({ status: 409, json: { detail: 'This round has changed.' } })
    }
    const gate = waitingFor === 'approval'
    const run = {
      id: 'w1', workflowId: 'wf-1', workflowName: 'Release review', version: '1',
      createdAt: record.createdAt, updatedAt: record.createdAt, status: 'waiting', waitingFor,
      currentStep: gate ? 'ask' : 'revise', chainValid: true,
      events: events.slice(0, (gate ? 4 : 2) + (posts.length ? 4 : 0)),
      approvalRequestId: gate ? (mismatchedGate || posts.length ? 'gate-2' : 'gate-1') : null,
      approval: gate ? { status: 'pending', decisionNotes: '' } : null,
      steps: [
        { id: 'revise', title: 'Revise evidence', kind: 'suggest', systems: [], next: [{ to: 'ask', label: null }] },
        { id: 'ask', title: 'Review evidence', kind: 'ask', systems: [], next: [{ to: 'record', label: 'approved' }, { to: 'revise', label: 'changes asked' }] },
      ],
    }
    return route.fulfill({ json: url.pathname.endsWith('/runs') ? [run] : run })
  })
  return posts
}

for (const url of ['/runs?run=w1', '/compliance/runs/w1']) {
  test(`reloads a repeated input step without carrying over stale output on ${url}`, async ({ page }) => {
    const posts = await reviewRounds(page, 'input')
    await page.goto(url)
    const output = page.getByRole('textbox', { name: 'Step output' })
    const accept = page.getByRole('button', { name: 'Accept and record step' })
    await output.fill('Original input')
    await accept.click()
    await page.getByRole('button', { name: 'Reload run' }).click()
    await expect(output).toHaveValue('')
    await expect(accept).toBeDisabled()
    expect(posts).toEqual([{ action: 'steps/revise/output', body: { expected_event_seq: 2, summary: 'Original input' } }])
    await output.fill('New input')
    await accept.click()
    await expect.poll(() => posts.slice(1)).toEqual([{ action: 'steps/revise/output', body: { expected_event_seq: 6, summary: 'New input' } }])
  })

  test(`requires a fresh review and notes after the gate reopens on ${url}`, async ({ page }) => {
    const posts = await reviewRounds(page, 'approval')
    await page.goto(url)
    const panel = url.startsWith('/compliance/') ? page.getByRole('region', { name: 'Run overview' }) : page
    const notes = panel.getByRole('textbox', { name: 'Notes (optional)' })
    const approve = panel.getByRole('button', { name: 'Approve', exact: true })
    await expect(panel.getByText('Initial proposal')).toBeVisible()
    await notes.fill('First review')
    await approve.click()
    await page.getByRole('button', { name: 'Reload run' }).click()
    await expect(panel.getByText('Revised proposal')).toBeVisible()
    await expect(notes).toHaveValue('')
    expect(posts).toEqual([{ action: 'decision', body: { approval_request_id: 'gate-1', decision: 'approve', notes: 'First review' } }])
    await notes.fill('Reviewed revision')
    await approve.click()
    await expect.poll(() => posts.slice(1)).toEqual([{ action: 'decision', body: { approval_request_id: 'gate-2', decision: 'approve', notes: 'Reviewed revision' } }])
  })

  test(`withholds decisions when the run and gate event disagree on ${url}`, async ({ page }) => {
    const posts = await reviewRounds(page, 'approval', true)
    await page.goto(url)
    await expect(page.getByRole('button', { name: 'Reload run' })).toBeVisible()
    await expect(page.getByRole('button', { name: /^(Approve|Request changes|Reject)$/ })).toHaveCount(0)
    await expect(page.getByRole('textbox', { name: 'Notes (optional)' })).toHaveCount(0)
    expect(posts).toEqual([])
  })
}

test('the workflow ledger keeps review details visible and long output readable by keyboard', async ({ page }) => {
  await installGridFixtures(page)
  const summary = 'Checked each input against the release record. '.repeat(30) + 'Final check complete.'
  const run = {
    id: 'w1', status: 'done', waitingFor: null, currentStep: null, createdAt: record.createdAt,
    workflowName: 'Release review', version: '1', chainValid: true,
    steps: [{ id: 'collect', title: 'Collect records', kind: 'collect', systems: [], next: [] }],
    events: [{
      seq: 1, kind: 'step.completed', stepId: 'collect', createdAt: record.createdAt, prevHash: null, hash: 'a'.repeat(64),
      payload: { summary, reportedDraftMode: 'rules', externalReference: 'CASE-42' },
    }],
  }
  await page.route('**/packs/runs**', (route) => route.fulfill({
    json: new URL(route.request().url()).pathname.endsWith('/runs/w1') ? run : [],
  }))
  await page.goto('/compliance/runs/w1')
  const ledger = page.getByRole('region', { name: 'On the ledger' })
  await expect(ledger.getByText('Draft reviewed by a person', { exact: true })).toBeVisible()
  await expect(ledger.getByText(/External record supplied by reviewer · CASE-42/)).toBeVisible()
  const output = ledger.getByText(summary, { exact: true })
  const toggle = ledger.getByText('Full record for event 1')
  await expect(output).toBeHidden()
  await toggle.press('Enter')
  await expect(output).toBeVisible()
  await toggle.press('Space')
  await expect(output).toBeHidden()
})

test('a scored upload opens ahead of a live alternate with a target but no judge', async ({ page }) => {
  await installGridFixtures(page)
  const accuracy = {
    ...definition, id: 'EV-TST-01', name: 'Accuracy', judgeNotValidated: true, judgeStatus: 'missing',
    fit: 'applies', readiness: 'input', preferredWay: 'files', readinessReason: 'Upload Predictions.',
    ways: [{ way: 'calls_system', ready: true }, { way: 'files', ready: true }],
    methodReadiness: {
      calls_system: { state: 'connection', reason: 'Set a judge model in AI provider settings.', judge: 'required' },
      files: { state: 'input', reason: 'Upload Predictions.', judge: null },
    },
  }
  await page.route('**/packs/evaluations?**', (route) => route.fulfill({ json: [accuracy] }))
  await page.route('**/packs/evaluations/EV-TST-01?**', (route) => route.fulfill({ json: accuracy }))
  await page.route('**/packs/evaluations/EV-TST-01/engine?**', (route) => route.fulfill({ json: {
    ...accuracy, kind: 'llm_app', live: '', params: [], slots: [{ name: 'predictions', label: 'Predictions', required: true, kind: 'csv' }],
    alternate: { id: accuracy.id, live: 'target', params: [], slots: [] },
  } }))
  await page.route('**/packs/ai-provider?**', (route) => route.fulfill({ json: { config: null } }))
  await page.route('**/packs/ai-systems/sys-b/target?**', (route) => route.fulfill({ json: { target: { authReadable: true, testedOk: true } } }))
  await page.goto('/evaluations?system=sys-b')
  await page.getByRole('region', { name: 'Needs input' }).getByRole('link', { name: /Accuracy/ }).click()
  await expect(page.getByRole('radio', { name: 'Upload files' })).toBeChecked()
  await expect(page.getByText('Judge not validated')).toHaveCount(0)
  const launch = page.getByRole('button', { name: 'Run evaluation' })
  await expect(launch).toBeDisabled()
  await page.getByRole('region', { name: 'Run', exact: true }).locator('input[type=file]').setInputFiles({
    name: 'predictions.csv', mimeType: 'text/csv', buffer: Buffer.from('y_true,y_pred\n1,1\n'),
  })
  await expect(launch).toBeEnabled()
  await page.getByRole('radio', { name: 'Call the system' }).click()
  await expect(page.getByText('Needs connection', { exact: true })).toBeVisible()
  await expect(page.getByText('Set a judge model', { exact: true })).toBeVisible()
  await expect(launch).toBeDisabled()
})

test('live behaviour checks distinguish the target, runner, judge setup and judge validation', async ({ page }) => {
  await installGridFixtures(page)
  const id = 'EV-SEC-01'
  let mode: 'missing' | 'runner' | 'failedTarget' | 'untested' | 'failed' | 'direct' = 'missing'
  let launches = 0
  await page.route('**/api/v1/packs/**', (route) => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/evaluations/' + id)) return route.fulfill({ json: { ...definition, id, judgeNotValidated: true } })
    if (url.pathname.endsWith('/evaluations/' + id + '/engine')) return route.fulfill({ json: {
      id, live: 'target', kind: 'llm', fit: 'applies', ways: [{ way: 'calls_system', ready: mode !== 'missing' }], slots: [],
      params: [{ name: 'context', label: 'Test context', kind: 'text', required: true }],
    } })
    if (url.pathname.endsWith('/ai-systems/sys-b/target')) return route.fulfill({ json: {
      target: mode === 'missing' ? null : { via: mode === 'runner' ? 'runner' : undefined, authReadable: true, testedOk: mode !== 'failedTarget' },
    } })
    if (url.pathname.endsWith('/ai-provider')) return route.fulfill({ json: {
      config: mode === 'missing' ? null : { enabled: true, keyReadable: true, providerName: 'Test judge', testedOk: mode === 'untested' ? null : mode !== 'failed' },
    } })
    if (url.pathname.endsWith('/runs') && route.request().method() === 'POST') launches++
    return route.fallback()
  })
  await page.goto('/compliance/evaluations/' + id + '?system=sys-b')
  const launch = page.getByRole('button', { name: 'Run evaluation' })
  await expect(page.getByText('Still required · Test context')).toBeVisible()
  await page.getByLabel('Test context').fill('Review sample answers')
  await expect(page.getByText('Set a judge model')).toBeVisible()
  await expect(page.getByText('Connect Grid system B')).toBeVisible()
  await expect(launch).toBeDisabled()

  mode = 'runner'
  await page.reload()
  await expect(page.getByText('fairmind eval run EV-SEC-01 --system sys-b --live --local')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Runner setup' })).toHaveAttribute('href', '/systems/sys-b#target')
  await page.getByLabel('Test context').fill('Review sample answers')
  await expect(launch).toBeDisabled()

  mode = 'failedTarget'
  await page.reload()
  await expect(page.getByText(/The last target test failed/)).toBeVisible()
  await page.getByLabel('Test context').fill('Review sample answers')
  await expect(launch).toBeDisabled()

  mode = 'untested'
  await page.reload()
  await expect(page.getByText(/The saved judge connection is untested/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'Test the judge provider' })).toHaveAttribute('href', '/settings?section=ai-provider')
  await page.getByLabel('Test context').fill('Review sample answers')
  await expect(launch).toBeDisabled()

  mode = 'failed'
  await page.reload()
  await expect(page.getByText(/The last provider test failed/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'Retest the judge provider' })).toHaveAttribute('href', '/settings?section=ai-provider')
  await page.getByLabel('Test context').fill('Review sample answers')
  await expect(launch).toBeDisabled()

  mode = 'direct'
  await page.reload()
  await expect(page.getByText('Judge not validated')).toBeVisible()
  await expect(page.getByText(/Validate its agreement with human reviewers/)).toBeVisible()
  await expect(launch).toBeDisabled()
  await page.getByLabel('Test context').fill('Review sample answers')
  await expect(launch).toBeEnabled()
  expect(launches).toBe(0)
})

test('selecting a waiting run keeps its request in the shared URL across revisions', async ({ page }) => {
  const posts = await reviewRounds(page, 'approval')
  await page.goto('/runs')
  const row = page.getByRole('button', { name: /Release review/ })
  await row.click()
  await expect(page).toHaveURL('/runs?run=w1&approval=gate-1')
  await row.click()
  await expect(page).toHaveURL('/runs?run=w1&approval=gate-1')
  await page.getByRole('button', { name: 'Approve', exact: true }).click()
  await page.getByRole('button', { name: 'Reload run' }).click()
  await expect(page.getByText('This workflow request is no longer pending.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Approve', exact: true })).toHaveCount(0)
  await row.click()
  await expect(page).toHaveURL('/runs?run=w1&approval=gate-2')
  await expect(page.getByText('Revised proposal', { exact: true })).toBeVisible()
  expect(posts).toHaveLength(1)
})

test('an ambiguous workflow run link cannot offer a decision on the first run', async ({ page }) => {
  await reviewRounds(page, 'approval')
  await page.goto('/runs?run=w1&run=w2&approval=gate-1')
  await expect(page.getByText('Invalid workflow run link')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Approve', exact: true })).toHaveCount(0)
})

test('a stale draft conflict requires a reload before more editing', async ({ page }) => {
  const posts = await reviewRounds(page, 'input')
  await page.goto('/runs?run=w1')
  await page.getByRole('button', { name: 'Generate draft' }).click()
  await expect(page.getByText('Review the latest workflow step')).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Step output' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Reload run' }).click()
  await expect(page.getByText('Name the reviewer.', { exact: false })).toBeVisible()
  await expect(page.getByRole('listitem').filter({ hasText: 'Revise evidence' })).toContainText('Current step')
  await expect(page.getByRole('textbox', { name: 'Step output' })).toHaveValue('')
  expect(posts).toEqual([{ action: 'steps/revise/draft', body: { expected_event_seq: 2 } }])
})

test('a provider conflict on the same step still allows manual drafting', async ({ page }) => {
  await reviewRounds(page, 'input')
  await page.route('**/packs/runs/w1/steps/revise/draft?**', route =>
    route.fulfill({ status: 409, json: { detail: 'Configure your provider' } }))
  await page.goto('/runs?run=w1')
  await page.getByRole('button', { name: 'Generate draft' }).click()
  await expect(page.getByText('Configure your provider')).toBeVisible()
  await page.getByRole('textbox', { name: 'Step output' }).fill('Handwritten proposal')
  await expect(page.getByRole('button', { name: 'Accept and record step' })).toBeEnabled()
})

test('an uncertain step write must be checked before retrying', async ({ page }) => {
  await reviewRounds(page, 'input')
  let writes = 0
  await page.route('**/packs/runs/w1/steps/revise/output?**', route => {
    writes++
    return route.fulfill({ status: 504, json: { detail: 'Gateway timeout' } })
  })
  await page.goto('/compliance/runs/w1')
  await page.getByRole('textbox', { name: 'Step output' }).fill('Do not repeat')
  const accept = page.getByRole('button', { name: 'Accept and record step' })
  await accept.click()
  await expect(page.getByText('Could not confirm the result')).toBeVisible()
  await expect(accept).toHaveCount(0)
  await page.getByRole('button', { name: 'Reload run' }).click()
  await expect(page.getByRole('textbox', { name: 'Step output' })).toHaveValue('')
  expect(writes).toBe(1)
})

test('a trace run needs usable current data and a reference when no baseline exists', async ({ page }) => {
  await installGridFixtures(page)
  const id = 'EV-DAT-01'
  const url = '/compliance/evaluations/' + id + '?system=sys-b&source=traces'
  const drift = { ...definition, id, name: 'Data drift', fit: 'applies', kind: 'llm_app' }
  const launch = page.getByRole('button', { name: 'Run evaluation' })
  let gap: 'current' | 'reference' | 'none' = 'current'
  await page.route('**/packs/evaluations/EV-DAT-01?**', route => route.fulfill({ json: drift }))
  await page.route('**/packs/evaluations/EV-DAT-01/engine?**', route => route.fulfill({ json: {
    ...drift, live: '', params: [], preferredWay: 'files',
    slots: [{ name: 'reference', label: 'Reference set', help: 'Supply reference prompts.', kind: 'csv', required: true }],
    liveRunsUploads: [{ name: 'reference', help: 'Leave blank for the stored baseline.' }],
    ways: [{ way: 'live_runs', ready: true }, { way: 'files', ready: true }],
    methodReadiness: {
      live_runs: gap === 'current' ? { state: 'input', missingTraceData: true, reason: 'Send a live run with a prompt.' }
        : gap === 'reference' ? { state: 'input', requiredUpload: 'reference', reason: 'Upload reference prompts.' }
          : { state: 'ready', reason: null },
    },
  } }))
  await page.goto(url)
  await expect(page.getByText(/Send a live run with a prompt/)).toBeVisible()
  await expect(launch).toBeDisabled()
  const upload = page.locator('input[type=file]').first()
  const reference = { name: 'reference.csv', mimeType: 'text/csv', buffer: Buffer.from('prompt\nOrder status') }
  await upload.setInputFiles(reference)
  await expect(launch).toBeDisabled()
  gap = 'reference'
  await page.reload()
  await expect(page.getByText('Still required · Reference set')).toBeVisible()
  await expect(launch).toBeDisabled()
  await upload.setInputFiles(reference)
  await expect(launch).toBeEnabled()
  gap = 'none'
  await page.reload()
  await expect(page.getByText('Leave blank for the stored baseline.')).toBeVisible()
  await expect(launch).toBeEnabled()
})
