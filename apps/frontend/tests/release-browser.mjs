import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { chromium } from '@playwright/test'

// Standalone, fixture-free Chromium check for the disposable release images.
// Only use the owner seeded by release_journey.py, never a shared workspace.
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
    verify(document.manifest)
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
} catch (error) {
  // Browser errors can include the one-time address. Keep it out of CI output.
  console.error('Browser check failed during ' + step + ' (' + error.name + ')')
  process.exitCode = 1
} finally {
  await browser.close()
}
