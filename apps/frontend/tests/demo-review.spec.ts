import { expect, test } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

test('a regular session does not offer simulated reviews', async ({ page }) => {
  await installGridFixtures(page)
  await page.goto('/monitoring')
  await expect(page.getByRole('heading', { name: 'Monitoring', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Practice a review' })).toHaveCount(0)
})

test('the demo simulates both outcomes locally, clears them, and links to the pilot form', async ({ page }) => {
  await installGridFixtures(page)
  await page.addInitScript(() => localStorage.setItem('fm_demo', '1'))
  await page.goto('/monitoring')
  const start = page.getByRole('button', { name: 'Practice a review' })
  await expect(start).toBeVisible()
  const writes: string[] = []
  page.on('request', (request) => {
    if (request.url().includes('/api/') && !['GET', 'HEAD', 'OPTIONS'].includes(request.method())) writes.push(request.url())
  })
  await start.click()
  const practice = page.getByRole('region', { name: 'Simulated release review' })
  await expect(practice).toContainText('fictional example')
  await practice.getByRole('button', { name: 'Reject example' }).click()
  const record = practice.locator(':scope > [role="status"]')
  await expect(record).toContainText('Example decision record')
  await expect(record).toContainText('Rejected · Support ticket router')
  await expect(practice.getByRole('link', { name: 'Request a pilot' })).toHaveAttribute('href', 'https://fairmind.xyz/request-access/')
  await practice.getByRole('button', { name: 'Try another decision' }).click()
  await practice.getByRole('button', { name: 'Approve example' }).click()
  await expect(record).toContainText('Approved · Support ticket router')
  await page.getByRole('button', { name: 'Close practice review' }).click()
  await start.click()
  await expect(record).toBeEmpty()
  await practice.getByRole('button', { name: 'Approve example' }).click()
  await expect(record).toContainText('Approved · Support ticket router')
  expect(writes).toEqual([])
  await page.reload()
  await start.click()
  await expect(record).toBeEmpty()
})
