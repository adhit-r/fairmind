import { expect, test } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

test('a report notice opens the matching history row and only downloads an authorised PDF', async ({ page }) => {
  await installGridFixtures(page)
  await page.route('**/compliance/reports?**', route => {
    const query = new URL(route.request().url()).searchParams
    expect(query.get('org_id')).toBe('org-1')
    expect(query.get('report_id')).toBe('report-a')
    return route.fulfill({ json: {
      reports: [{ id: 'report-a', framework: 'EU_AI_ACT', status: 'Partial evidence',
        overall_score: 21, report_type: 'pdf', generated_at: '2026-01-01T00:00:00Z' }],
      total: 1,
    } })
  })
  let allowed = false
  await page.route('**/compliance/reports/report-a/download?**', route => {
    expect(new URL(route.request().url()).searchParams.get('org_id')).toBe('org-1')
    return allowed
      ? route.fulfill({ contentType: 'application/pdf', body: '%PDF-1.4\n%%EOF' })
      : route.fulfill({ status: 404, json: { detail: 'Report unavailable' } })
  })
  await page.goto('/compliance-automation?report=report-a')
  await expect(page.getByText('Partial evidence', { exact: true })).toBeVisible({ timeout: 15_000 })
  const button = page.getByRole('button', { name: 'Download' })
  await button.click()
  await expect(page.getByText('Report unavailable', { exact: true })).toBeVisible()
  allowed = true
  const download = page.waitForEvent('download')
  await button.click()
  expect((await download).suggestedFilename()).toBe('compliance-report-a.pdf')
})
