import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { setTimeout as sleep } from 'node:timers/promises'
import { chromium } from '@playwright/test'

// Standalone, fixture-free Chromium check for the disposable release images.
// Only use the owner seeded by release_journey.py, never a shared workspace.
const proxyWindowMs = 61_000
const baseURL = process.env.E2E_BASE_URL
assert.equal(new URL(baseURL).hostname, '127.0.0.1')
const fixture = JSON.parse(process.env.BROWSER_FIXTURE)
const browser = await chromium.launch()
let step = 'login'
try {
  const owner = await browser.newPage({ baseURL })
  const reader = await browser.newPage({ viewport: { width: 390, height: 844 }, hasTouch: true })
  const button = (page, name) => page.getByRole('button', { name, exact: true })
  await owner.goto('/login?next=' + encodeURIComponent(fixture.report))
  await owner.getByLabel('Email', { exact: true }).fill(process.env.CHECK_EMAIL)
  await owner.getByLabel('Password', { exact: true }).fill(process.env.CHECK_PASSWORD)
  await button(owner, 'Sign in to FairMind').click()
  await owner.waitForURL(new URL(fixture.report, baseURL).href)

  async function readAndRevoke(link, packId, verify) {
    const url = new URL(link)
    assert.equal(url.origin, baseURL)
    assert.equal(url.pathname, '/verify/' + packId)
    step = 'independent mobile download'
    await reader.goto(url.href)
    const [file] = await Promise.all([reader.waitForEvent('download'), button(reader, 'Save pack.json').click()])
    assert.equal(file.suggestedFilename(), 'pack.json')
    const document = JSON.parse(await readFile(await file.path(), 'utf8'))
    await verify(document.manifest)
    step = 'revoke the shared link'
    if (new URL(owner.url()).pathname !== '/evidence/packs/' + packId) await management.click()
    const revoke = owner.waitForResponse((r) => r.request().method() === 'DELETE' && r.url().includes('/packs/' + packId + '/share'))
    await button(owner, 'Revoke link').click()
    assert.equal((await revoke).ok(), true)
    await button(owner, 'Create auditor link').waitFor()
    await reader.reload()
    await reader.getByText('This pack cannot be shown', { exact: true }).waitFor()
    await reader.getByText(/This link is not valid/).waitFor()
    assert.equal(await button(reader, 'Save pack.json').count(), 0)
  }

  step = 'send approved version'
  await button(owner, 'Send as auditor pack').click()
  const management = owner.getByRole('link', { name: 'Manage auditor link' })
  await management.waitFor()
  const reportPack = (await management.getAttribute('href')).split('/').at(-1)
  const address = await owner.getByText(/\/verify\/[^ ]+\?t=/).first().textContent()
  await readAndRevoke(address.match(/https?:\/\/\S+/)[0], reportPack, (manifest) => {
    assert.equal(manifest.approvedReport.id, fixture.reportId)
    assert.deepEqual(manifest.frameworks, ['OECDAI'])
    assert.equal(manifest.organisation, undefined)
  })
  console.log('Approved report shared, verified in mobile download and revoked')

  step = 'share standalone policy pack'
  await owner.goto('/evidence/packs/' + fixture.packId)
  await button(owner, 'Create auditor link').click()
  const link = await owner.getByLabel('Auditor link', { exact: true }).inputValue()
  await readAndRevoke(link, fixture.packId, (manifest) => {
    const policy = manifest.organisation.policies.find((p) => p.id === fixture.policyId)
    assert.equal(policy.version, 1)
    assert.equal(policy.acknowledged_count, 1)
    const [rule] = policy.rule_results
    assert.equal(rule.system_id, fixture.systemId)
    assert.equal(rule.rule_id, 'named-owner')
    assert.equal(rule.outcome, 'pass')
  })
  console.log('Policy evidence shared, verified in mobile download and revoked')

  step = 'create a separate drift system'
  const api = '/api/proxy/api/v1'
  const headers = { Authorization: 'Bearer ' + await owner.evaluate(() => localStorage.getItem('access_token')) }
  const created = await owner.request.post(api + '/ai-governance/systems', {
    headers, failOnStatusCode: true,
    data: { workspace_id: fixture.workspaceId, name: 'Drift check', owner: 'Test', risk_tier: 'low', lifecycle_stage: 'govern', metadata: { asset_kind: 'ml_model' } },
  })
  const { id: systemId } = await created.json()
  // The report, task list and compliance pages share one proxy IP and a rolling minute of requests.
  await sleep(proxyWindowMs)

  async function initialDrift() {
    const csv = (name, offset) => ({
      name, mimeType: 'text/csv',
      buffer: Buffer.from('x\n' + Array.from({ length: 20 }, (_, i) => i + 1 + offset).join('\n') + '\n'),
    })
    const response = await owner.request.post(api + '/packs/evaluations/EV-DAT-01/runs?org_id=' + fixture.orgId, {
      headers, failOnStatusCode: true,
      multipart: { system_id: systemId, reference: csv('reference.csv', 0), current: csv('current.csv', 5) },
    })
    return response.json()
  }

  async function get(path) {
    const response = await owner.request.get(api + path, { headers, failOnStatusCode: true })
    return response.json()
  }

  async function submit(label, method, path) {
    const [response] = await Promise.all([
      owner.waitForResponse((r) => r.request().method() === method && new URL(r.url()).pathname === api + path),
      button(owner, label).click(),
    ])
    assert.ok(response.ok())
    if (path.startsWith('/shadow-ai/')) assert.equal(new URL(response.url()).searchParams.get('org_id'), fixture.orgId)
    return response.json()
  }

  step = 'open the catalogue finding'
  const failed = await initialDrift()
  assert.equal(failed.status, 'failed')
  const { risks } = await get('/ai-governance/dashboard/risk?system_id=' + systemId)
  const finding = risks.find((r) => r.metadata.evidenceId === failed.id)
  assert.equal(finding.status, 'open')

  step = 'assign the violation to the owner and existing finding'
  const violation = '/compliance/violations/' + fixture.violationId
  const page = '/compliance-automation?violation=' + fixture.violationId
  await owner.goto(page)
  await button(owner, 'Assign remediation').click()
  const select = (name, value) => owner.getByRole('combobox', { name, exact: true }).selectOption({ value })
  await select('System', systemId)
  await select('Assignee', fixture.ownerId)
  await select('Finding', finding.id)
  await owner.getByText(/No email will be sent/).waitFor()
  const assigned = await submit('Create task', 'POST', violation + '/remediation')
  assert.equal(assigned.status, 'in_remediation')
  const work = assigned.remediation
  assert.equal(work.system_id, systemId)
  assert.equal(work.finding_id, finding.id)
  assert.equal(work.assignee_user_id, fixture.ownerId)
  assert.equal(work.evaluation_id, 'EV-DAT-01')
  const retest = owner.getByRole('link', { name: 'Retest finding' })
  assert.equal(await retest.getAttribute('href'), `/compliance/evaluations/EV-DAT-01?system=${systemId}&finding=${finding.id}`)

  step = 'find the assigned task from Findings'
  await owner.getByRole('link', { name: work.finding_title, exact: true }).click()
  const drawer = owner.getByRole('dialog', { name: 'Finding: ' + work.finding_title })
  await drawer.getByRole('link', { name: 'Task #' + work.task_number, exact: true }).waitFor()
  assert.equal(await drawer.getByText(/No task is linked/).count(), 0)
  assert.equal(await drawer.getByRole('button', { name: 'Propose acceptance' }).count(), 0)
  await drawer.getByRole('link', { name: 'Violation ' + fixture.violationId }).click()
  step = 'complete the linked task on the plan'
  await owner.getByRole('link', { name: 'Task #' + work.task_number, exact: true }).click()
  await owner.getByRole('link', { name: 'View violation', exact: true }).waitFor()
  const task = await submit('Mark done', 'PATCH', '/tasks/' + work.task_id)
  assert.equal(task.status, 'done')
  assert.equal(task.assigneeUserId, fixture.ownerId)
  assert.equal(task.subject.id, finding.id)
  step = 'reject verification without a passing retest'
  const premature = await owner.request.post(api + violation + '/verify', {
    headers, data: { task_id: work.task_id, note: 'Reviewed the original run.', retest_evidence_id: failed.id },
  })
  assert.equal(premature.status(), 409)
  const pending = await get(violation)
  assert.equal(pending.status, 'in_remediation')
  assert.equal(pending.remediation.task_status, 'done')
  assert.equal(pending.remediation.retest_evidence_id, null)

  step = 'retest the same catalogue finding'
  await owner.getByRole('link', { name: 'View violation', exact: true }).click()
  await retest.click()
  await owner.getByText(/Retest for finding/).waitFor()
  const inputs = owner.locator('input[type=file]')
  const sample = Buffer.from('x\n' + Array.from({ length: 20 }, (_, i) => i + 1).join('\n') + '\n')
  for (const [index, name] of ['reference.csv', 'current.csv'].entries()) {
    await inputs.nth(index).setInputFiles({ name, mimeType: 'text/csv', buffer: sample })
  }
  const passed = await submit('Run evaluation', 'POST', '/packs/evaluations/EV-DAT-01/runs')
  assert.equal(passed.status, 'passed')
  assert.notEqual(passed.id, failed.id)
  await owner.goto(page)
  await owner.getByRole('link', { name: 'View retest ' + passed.id }).waitFor()

  step = 'verify and persist resolution'
  const note = 'Reviewed the passing drift retest against the reference distribution.'
  await owner.getByLabel('Verification note', { exact: true }).fill(note)
  const verified = await submit('Verify and resolve', 'POST', violation + '/verify')
  assert.equal(verified.status, 'resolved')
  await owner.getByText('Verified by ' + process.env.CHECK_EMAIL, { exact: true }).waitFor()
  await owner.getByText(note, { exact: true }).waitFor()
  const saved = await get(violation)
  assert.equal(saved.resolved, true)
  assert.equal(saved.remediation.task_id, work.task_id)
  assert.equal(saved.remediation.finding_id, finding.id)
  assert.equal(saved.remediation.finding_status, 'resolved')
  assert.equal(saved.remediation.retest_evidence_id, passed.id)
  assert.equal(saved.remediation.verified_by, fixture.ownerId)
  assert.equal(saved.remediation.verification_note, note)
  console.log('Compliance violation assigned, task completed, drift retested and resolution verified')

  // Let the proxy's rolling request window reset before starting the auditor journey.
  await sleep(proxyWindowMs)
  step = 'build a standalone remediation pack'
  await owner.goto('/audits')
  await owner.getByText('Owner record', { exact: true }).first().waitFor()
  await button(owner, 'Build a pack').first().click()
  const title = 'Drift remediation record'
  await owner.getByPlaceholder(/For example, release review/).fill(title)
  const builder = owner.locator('.fm-pk-body').filter({ hasText: 'Frameworks filter' })
  await builder.getByRole('checkbox', { name: /ISO.*42001/ }).first().check()
  await builder.getByRole('checkbox', { name: 'Drift check' }).check()
  const pack = await submit('Build pack', 'POST', '/ai-governance/packs')
  await owner.getByRole('heading', { name: title, exact: true }).waitFor()
  const path = '/evidence/packs/' + pack.id
  await owner.goto(path)
  step = 'download remediation CSV'
  const [csv] = await Promise.all([owner.waitForEvent('download'), button(owner, 'Download CSV').click()])
  const contents = await readFile(await csv.path(), 'utf8')
  const row = contents.split(/\r?\n/).find((line) => line.includes('compliance_violation') && line.includes(work.task_id))
  assert.ok(row)
  for (const value of [fixture.violationId, finding.id, passed.id, fixture.ownerId, note]) assert.ok(row.includes(value))

  async function inspectReview(page) {
    await page.getByText('Full record', { exact: true }).click()
    await page.getByText('Remediation: 1', { exact: true }).click()
    const review = page.getByRole('article', { name: 'Plan task #' + work.task_number })
    for (const value of [work.task_id, fixture.violationId, finding.id, passed.id, note]) {
      await review.getByText(value, { exact: true }).waitFor()
    }
    await page.getByText('Evidence records: 2', { exact: true }).click()
    await page.getByRole('row').getByText(passed.id, { exact: true }).waitFor()
    await page.getByText('Risk register: 1', { exact: true }).click()
    await page.getByRole('row').getByText(finding.id, { exact: true }).waitFor()
  }

  step = 'preview the reviewed retest'
  await owner.getByRole('link', { name: 'Preview as auditor' }).click()
  await inspectReview(owner)
  await owner.goto(path)
  step = 'share remediation and inspect the mobile record'
  await button(owner, 'Create auditor link').click()
  const publicLink = await owner.getByLabel('Auditor link', { exact: true }).inputValue()
  await readAndRevoke(publicLink, pack.id, async (manifest) => {
    assert.equal(manifest.systems.length, 1)
    const [item] = manifest.systems
    assert.equal(item.system.id, systemId)
    assert.equal(item.remediation.length, 1)
    const [record] = item.remediation
    assert.equal(record.source, 'compliance_violation')
    assert.equal(record.violation_id, fixture.violationId)
    assert.equal(record.violation_status, 'resolved')
    assert.equal(record.task_id, work.task_id)
    assert.equal(record.status, 'done')
    assert.equal(record.finding_id, finding.id)
    assert.equal(record.finding_status, 'resolved')
    assert.equal(record.evaluation_id, 'EV-DAT-01')
    assert.equal(record.retest_evidence_id, passed.id)
    assert.ok(item.evidence.some((entry) => entry.id === record.retest_evidence_id))
    assert.equal(record.verified_by, fixture.ownerId)
    assert.equal(record.verification_note, note)
    assert.ok(record.verified_at)
    await inspectReview(reader)
  })
  console.log('Remediation verified in CSV, preview, mobile auditor view and downloaded JSON, then revoked')

  // The system file loads every evidence panel through the same rate-limited proxy.
  await sleep(proxyWindowMs)
  step = 'approve a release before retirement'
  async function governance(path, data) {
    const response = await owner.request.post(api + '/ai-governance/' + path, { headers, data, failOnStatusCode: true })
    return response.json()
  }
  const candidate = await governance('systems', {
    workspace_id: fixture.workspaceId, name: 'Release candidate', owner: 'Test', risk_tier: 'low', lifecycle_stage: 'govern',
  })
  const systemPath = '/ai-governance/systems/' + candidate.id
  await governance('systems/' + candidate.id + '/attestations', {
    check: 'human_oversight', statement: 'A person reviews each declined application.',
  })
  const { request } = await governance('approval/system/' + candidate.id + '/request', {})
  await governance('approval-requests/' + request.id + '/decision', { decision: 'approved', notes: 'Review decisions monthly.' })
  const active = await get(systemPath + '/gate')
  assert.equal(active.verdict, 'conditional_go')
  assert.equal(active.approvalStatus, 'approved')

  step = 'retire the approved system and refresh the register'
  await owner.goto('/systems/' + candidate.id + '/retire')
  await button(owner, 'No longer needed').click()
  await owner.getByLabel('Keep records for (years)').fill('3')
  await owner.getByLabel('Keep records for (years)').blur()
  for (const task of await owner.getByRole('button', { name: /You confirm/ }).all()) await task.click()
  const [register, retirement] = await Promise.all([
    owner.waitForResponse((r) => new URL(r.url()).pathname === api + '/ai-governance/systems'),
    submit('Retire system', 'POST', systemPath + '/retire'),
  ])
  await owner.waitForURL('**/systems/' + candidate.id)
  await owner.getByText(/No longer needed. This file is read only/).waitFor()
  const { lastDay, retainUntil } = retirement.retired
  const calendarDay = (day) => new Date(day).toLocaleDateString('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'short', year: 'numeric' })
  await owner.getByText('Last day in use ' + calendarDay(lastDay), { exact: false }).waitFor()
  await owner.getByText('Records kept to ' + calendarDay(retainUntil)).waitFor()
  const updated = (await register.json()).find((s) => s.id === candidate.id)
  assert.equal(updated.lifecycleStage, 'retired')
  assert.equal(updated.lifecycleSummary.releaseRecommendation, 'No-Go')
  const closed = await get(systemPath + '/gate')
  assert.equal(closed.verdict, 'no_go')
  assert.equal(closed.approvalStatus, 'approved')
  assert.equal(closed.retired, true)
  assert.deepEqual(closed.path.options, [])
  const automation = await get(systemPath + '/autopilot')
  assert.equal(automation.mode, 'off')
  assert.deepEqual(automation.steps, [])
  assert.equal((await get(systemPath + '/seals'))[0].verification.status, 'intact')

  step = 'check CI setup for a retired system'
  await owner.goto('/settings?section=developers')
  await owner.getByRole('combobox', { name: 'System', exact: true }).click()
  await owner.getByRole('option', { name: candidate.name + ' (retired)', exact: true }).click()
  await owner.getByText('Retired systems always block CI').waitFor()
  assert.equal(await owner.locator('pre code').filter({ hasText: 'fairmind-gate' }).count(), 0)
  await owner.getByRole('combobox', { name: 'System', exact: true }).click()
  await owner.getByRole('option', { name: 'Drift check', exact: true }).click()
  await owner.getByText(systemId, { exact: true }).waitFor()
  await owner.getByText(baseURL + '/api/proxy', { exact: true }).waitFor()
  await owner.getByRole('combobox', { name: 'CI policy' }).click()
  await owner.getByRole('option', { name: 'Require human approval' }).click()
  await owner.locator('pre code').filter({ hasText: 'require-approval: "true"' }).waitFor()
  console.log('Retirement blocks release in the register, API and CI setup while preserving the approved decision')

  // Start outside the system file's rolling request window. Use the existing
  // catalogue-test system, which has never had a CSV fairness baseline.
  await sleep(proxyWindowMs)
  step = 'check monitoring before a baseline exists'
  const monitored = '/ai-governance/systems/' + systemId
  async function decisions(kind, positives) {
    const rows = ['gender,label,prediction']
    for (const group of ['A', 'B']) {
      for (let i = 0; i < 100; i++) rows.push(`${group},${i % 2},${Number(i < positives)}`)
    }
    const response = await owner.request.post(api + monitored + '/' + kind + '-runs', {
      headers, failOnStatusCode: true, multipart: {
        file: { name: 'decisions.csv', mimeType: 'text/csv', buffer: Buffer.from(rows.join('\n')) },
        attributes: 'gender', prediction: 'prediction', ...(kind === 'fairness' ? { outcome: 'label' } : {}),
      },
    })
    return response.json()
  }

  const cold = await decisions('monitoring', 50)
  assert.equal(cold.gate.monitoringSnapshot.comparisonStatus, 'no_baseline')
  await owner.goto('/monitoring')
  const monitoredRow = owner.getByRole('listitem').filter({ has: owner.getByRole('link', { name: 'Drift check', exact: true }) })
  await monitoredRow.getByText('Drift unknown · No baseline', { exact: true }).waitFor()
  step = 'compare a fresh snapshot and invalidate it with a replacement baseline'
  const initial = await decisions('fairness', 50)
  const stable = await decisions('monitoring', 50)
  assert.equal(stable.gate.monitoringSnapshot.baselineEvidenceId, initial.evidenceId)
  assert.equal(stable.gate.monitoringSnapshot.driftStatus, 'stable')
  await owner.reload()
  await monitoredRow.getByText('Stable against the baseline', { exact: true }).waitFor()
  const latest = await decisions('fairness', 50)
  await owner.goto('/reports?role=engineering&system=' + systemId)
  await owner.getByRole('listitem').filter({ hasText: 'Drift check · Drift unknown · Baseline changed' }).waitFor()
  await owner.locator('a[href*="evidence=' + initial.evidenceId + '"]').first().waitFor()
  step = 'detect an exactly five-point drop through the proxy'
  const shifted = await decisions('monitoring', 45)
  assert.equal(shifted.result.all_checks_pass, false)
  assert.equal(shifted.gate.monitoringSnapshot.driftStatus, 'drifting')
  assert.equal(shifted.gate.monitoringSnapshot.baselineEvidenceId, latest.evidenceId)
  assert.equal(shifted.watch.consecutiveDrifting, 1)
  const catalogue = await get('/packs/evaluations/EV-FAI-07?org_id=' + fixture.orgId + '&system=' + systemId)
  const [ratio] = catalogue.results.systems
  assert.equal(ratio.evidenceId, shifted.evidenceId)
  assert.equal(ratio.status, 'passed') // Both rates changed by the same amount.
  assert.match(ratio.detail, /Monitoring detected drift in selection rates/)
  await owner.reload()
  await owner.getByRole('listitem').filter({ hasText: 'Drift check · Drift detected' }).waitFor()
  await owner.locator('a[href*="evidence=' + shifted.evidenceId + '"]').first().waitFor()
  console.log('Monitoring and technical report verified without a baseline, after replacement and at the five-point drift boundary')

  // Use a fresh proxy window for the scheduler poll and the report downloads.
  await sleep(proxyWindowMs)
  step = 'create a compliance schedule and replay the same request'
  const scope = '?org_id=' + fixture.orgId
  const schedules = '/compliance/schedules'
  const systems = await get('/ai-governance/systems' + scope)
  assert.ok(systems.length > 0)
  await owner.goto('/compliance-automation')
  await button(owner, 'New Schedule').click()
  const framework = owner.getByRole('combobox', { name: 'Framework' })
  assert.equal(await framework.locator('option[value="GDPR"]').isDisabled(), true)
  await framework.selectOption('ISO_IEC_42001')
  const [creationRequest, schedule] = await Promise.all([
    owner.waitForRequest((r) => r.method() === 'POST' && new URL(r.url()).pathname === api + schedules),
    submit('Create schedule', 'POST', schedules),
  ])
  assert.deepEqual(schedule.recipients, [])
  assert.equal(schedule.framework, 'ISO_IEC_42001')
  const key = creationRequest.headers()['idempotency-key']
  assert.ok(key)
  const replay = await owner.request.post(api + schedules + scope, {
    headers: { ...headers, 'Idempotency-Key': key }, data: creationRequest.postDataJSON(), failOnStatusCode: true,
  })
  assert.equal((await replay.json()).id, schedule.id)
  const list = await get(schedules + scope + '&framework=' + schedule.framework)
  assert.equal(list.total, 1)
  assert.equal(list.schedules[0].id, schedule.id)

  step = 'queue a compliance review and download its PDF'
  await owner.getByRole('heading', { name: 'ISO/IEC 42001' }).waitFor()
  const run = await submit('Run Now', 'POST', schedules + '/' + schedule.id + '/run')
  assert.equal(run.schedule_id, schedule.id)
  await button(owner, 'Reports').click()
  await owner.getByRole('heading', { name: 'Generated Reports' }).waitFor()
  const deadline = Date.now() + 120_000
  let reports = []
  while (Date.now() < deadline) {
    const history = await get('/compliance/reports' + scope + '&framework=' + schedule.framework)
    reports = history.reports.filter((r) => r.schedule_id === schedule.id)
    if (reports.length) break
    await sleep(5000)
  }
  assert.deepEqual(reports.map((r) => r.system_id).sort(), systems.map((s) => s.id).sort())
  step = 'refresh report history and match each system to its PDF'
  await button(owner, 'Refresh').click()
  for (const system of systems) {
    const report = reports.find((r) => r.system_id === system.id)
    assert.equal(report.system_name, system.name)
    const row = owner.getByRole('row').filter({ hasText: system.id })
    await row.getByRole('rowheader').filter({ hasText: system.name }).waitFor()
    await row.getByText('ISO/IEC 42001', { exact: true }).waitFor()
  }
  const selectedReport = reports.find((r) => r.system_id === fixture.systemId)
  const download = owner.getByRole('row').filter({ hasText: fixture.systemId }).getByRole('button', { name: /Download/ })
  const [pdf, response] = await Promise.all([
    owner.waitForEvent('download'),
    owner.waitForResponse((r) => new URL(r.url()).pathname === api + '/compliance/reports/' + selectedReport.id + '/download'),
    download.click(),
  ])
  assert.equal(response.status(), 200)
  assert.equal(new URL(response.url()).searchParams.get('org_id'), fixture.orgId)
  assert.equal(pdf.suggestedFilename(), 'compliance-' + selectedReport.id + '.pdf')
  const bytes = await readFile(await pdf.path())
  assert.equal(bytes.subarray(0, 5).toString(), '%PDF-')
  assert.ok(bytes.equals(await response.body()))
  console.log('Compliance schedule replay, history refresh, system names and exact PDF download verified')

  // Keep the page loads and repeat reads outside the scheduler's proxy window.
  await sleep(proxyWindowMs)
  step = 'check Shadow AI before the first manual upload'
  const shadow = '/shadow-ai'
  const inventory = owner.getByRole('navigation', { name: 'Inventory', exact: true })
  const sourceName = 'Release proxy logs'
  const connector = await owner.request.post(api + '/integrations' + scope, {
    headers, failOnStatusCode: true, data: { kind: 'proxy_logs', name: sourceName, config: {} },
  })
  const { id: connectorId } = await connector.json()
  const beforeUpload = await get(shadow + scope)
  const source = beforeUpload.coverage.sources.find((s) => s.name === sourceName)
  assert.equal(source.kind, 'proxy_logs')
  assert.equal(source.status, 'never')
  assert.equal(source.lastSyncedAt, null)
  assert.equal(source.lastObservedAt, null)
  assert.equal(beforeUpload.coverage.proxyLogs, false)
  await owner.goto(shadow)
  await owner.getByRole('button', { name: /^What it reads/ }).click()
  await owner.getByText('Source freshness', { exact: true }).waitFor()
  await owner.getByText('Never scanned', { exact: true }).waitFor()

  step = 'verify the manual snapshot and repeated reads of its finding'
  await owner.request.put(api + shadow + '/tools/deepseek' + scope, {
    headers, failOnStatusCode: true, data: { status: 'not_allowed' },
  })
  const upload = await owner.request.post(api + '/integrations/' + connectorId + '/upload' + scope, {
    headers, failOnStatusCode: true, data: { text: 'user,url\nrelease-user,https://deepseek.com/\n' },
  })
  const { at, created: discoveries } = await upload.json()
  assert.equal(discoveries, 1)
  assert.ok(Number.isFinite(Date.parse(at)))
  async function readFinding(status) {
    const { coverage, findings } = await get(shadow + scope)
    const snapshot = coverage.sources.find((s) => s.name === sourceName)
    assert.equal(coverage.proxyLogs, true)
    assert.equal(coverage.current.proxyLogs, false)
    assert.equal(snapshot.status, 'snapshot')
    assert.equal(snapshot.lastSyncedAt, at)
    assert.equal(snapshot.lastObservedAt, at)
    const item = findings.find((f) => f.key === 'not_allowed:deepseek')
    assert.equal(item.status, status)
    assert.equal(item.firstSeen, at)
    assert.equal(item.lastSeen, at)
    return item
  }
  assert.equal((await readFinding('open')).reviewedAt, null)
  for (let reload = 0; reload < 2; reload++) {
    await owner.reload()
    await owner.getByText('Manual snapshot', { exact: true }).waitFor()
    assert.equal((await readFinding('open')).reviewedAt, null)
  }

  step = 'mark the Shadow AI finding as expected and reopen it'
  await button(owner, 'Open 1').click()
  assert.match(await inventory.innerText(), /Shadow AI\s*1/)
  await owner.getByText(/No review recorded/).waitFor()
  await owner.getByText('1 request by 1 person', { exact: true }).waitFor()
  const reason = 'Approved for this isolated evaluation'
  await owner.getByLabel('Why it is expected').fill(reason)
  await submit('Mark as expected', 'POST', shadow + '/findings/expected')
  await button(owner, 'Expected 1').click()
  assert.match(await inventory.innerText(), /Shadow AI\s*0/)
  await owner.getByText(reason, { exact: true }).waitFor()
  const reviewed = await readFinding('expected')
  assert.equal(reviewed.reason, reason)
  assert.ok(Date.parse(reviewed.reviewedAt) > Date.parse(at))
  const utc = (time) => new Date(time).toISOString().slice(0, 19).replace('T', ' ') + ' UTC'
  await owner.getByText('Last reviewed ' + utc(reviewed.reviewedAt)).waitFor()
  await owner.getByText('Last seen ' + utc(at)).waitFor()
  await submit('Reopen', 'POST', shadow + '/findings/reopen')
  await button(owner, 'Open 1').click()
  await button(owner, 'Mark as expected').waitFor()
  const reopened = await readFinding('open')
  assert.equal(reopened.reason, null)
  assert.ok(Date.parse(reopened.reviewedAt) > Date.parse(reviewed.reviewedAt))
  console.log('Shadow AI source freshness, observation dates and review timestamps verified')
} catch (error) {
  // Browser errors can include the one-time address. Keep it out of CI output.
  console.error('Browser check failed during ' + step + ' (' + error.name + ')')
  process.exitCode = 1
} finally {
  await browser.close()
}
