import { expect, test } from '@playwright/test'
import type { AIProviderConfig } from '../src/lib/api/hooks/usePacks'
import { installGridFixtures } from './grid-fixtures'

const settings = '/settings?section=ai-provider'
const provider = {
  id: 'openai_compatible', name: 'OpenAI compatible', kind: 'openai', needs: ['baseUrl'],
  key: 'required', default_model: '', lists_models: true,
}
const connection = { provider: provider.id, model: 'judge-a', enabled: true, baseUrl: 'https://judge.test/v1' }
const saved: AIProviderConfig = {
  ...connection, providerName: provider.name, hasKey: true, keyHint: '1234', keyReadable: true,
  testedOk: null, testedAt: null, testMessage: null, updatedAt: '2026-12-01T09:00:00Z',
}

test.beforeEach(async ({ page }) => {
  await installGridFixtures(page)
  await page.route('**/packs/ai-providers?**', route => route.fulfill({ json: [provider] }))
})

test('a saved judge starts untested, records a failed test and can be retested successfully', async ({ page }) => {
  let config: AIProviderConfig | null = null
  let release!: () => void
  const pending = new Promise<void>(resolve => { release = resolve })
  await page.route('**/packs/ai-provider?**', route => {
    if (route.request().method() === 'PUT') {
      expect(route.request().postDataJSON()).toEqual({ ...connection, apiKey: 'test-key-1234' })
      config = saved
    }
    return route.fulfill({ json: { config } })
  })
  await page.route('**/packs/ai-provider/test?**', async route => {
    expect(route.request().postDataJSON()).toEqual(connection)
    await pending
    const ok = config?.testedOk === false
    const message = ok ? 'Judge answered' : 'Provider refused the connection'
    config = { ...saved, testedOk: ok, testedAt: '2026-12-01T10:00:00Z', testMessage: message }
    return route.fulfill({ json: { ok, message, models: [], latencyMs: null } })
  })

  await page.goto(settings)
  const form = page.locator('#ai-provider')
  const model = form.getByLabel('Model', { exact: true })
  const key = form.getByLabel('API key')
  const base = form.getByLabel('Base URL')
  const save = form.getByRole('button', { name: 'Save' })
  const check = form.getByRole('button', { name: 'Test connection' })
  await base.fill(connection.baseUrl)
  await key.fill('test-key-1234')
  await expect(save).toBeDisabled()
  await model.fill(connection.model)
  await save.click()
  await expect(form.getByText('The saved judge connection is untested.')).toBeVisible()
  await expect(key).toHaveValue('')

  await check.click()
  try {
    await expect(form.getByRole('button', { name: 'Testing' })).toBeDisabled()
    for (const field of [form.getByLabel('Provider', { exact: true }), base, key, model, form.getByRole('checkbox'), save]) {
      await expect(field).toBeDisabled()
    }
  } finally {
    release()
  }
  await expect(form.getByRole('status')).toContainText('Connection failed. Provider refused the connection')
  await page.reload()
  await expect(form.getByText(/Last tested .*failed.*Provider refused/)).toBeVisible()
  await check.click()
  await expect(form.getByRole('status')).toContainText('Connection works. Judge answered')
  await page.reload()
  await expect(form.getByText(/Last tested .*worked.*Judge answered/)).toBeVisible()
})

test('testing a different judge keeps the draft and clears outdated feedback when fields change', async ({ page }) => {
  await page.route('**/packs/ai-provider?**', route => {
    expect(route.request().method()).toBe('GET')
    return route.fulfill({ json: { config: saved } })
  })
  await page.route('**/packs/ai-provider/test?**', route => {
    const body = route.request().postDataJSON()
    if (body.model === connection.model) return route.fulfill({
      status: 409, json: { detail: 'The saved provider changed during the test. Reload and test the new settings.' },
    })
    expect(body).toEqual({ ...connection, model: 'judge-b' })
    return route.fulfill({ json: { ok: true, message: 'Draft answered', models: [], latencyMs: null } })
  })

  await page.goto(settings)
  const form = page.locator('#ai-provider')
  const model = form.getByLabel('Model', { exact: true })
  const check = form.getByRole('button', { name: 'Test connection' })
  await expect(model).toHaveValue(connection.model)
  await model.fill('judge-b')
  await check.click()
  await expect(form.getByRole('status')).toContainText('Draft answered')
  await expect(form.getByText(/This test used unsaved settings/)).toBeVisible()
  await expect(model).toHaveValue('judge-b')
  await model.fill(connection.model)
  await expect(form.getByRole('status')).toHaveCount(0)
  await expect(form.getByText(/This test used unsaved settings/)).toHaveCount(0)
  await expect(form.getByText('The saved judge connection is untested.')).toBeVisible()
  await check.click()
  await expect(form.getByRole('alert')).toContainText('The saved provider changed during the test.')
  await expect(form.getByText('The saved judge connection is untested.')).toHaveCount(0)
  await form.getByLabel('API key').fill('replacement-key')
  await expect(form.getByRole('alert')).toHaveCount(0)
})
