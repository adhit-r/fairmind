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
  await expect(page.getByRole('rowheader', { name: 'System not recorded' })).toBeVisible()
  const button = page.getByRole('button', { name: 'Download' })
  await button.click()
  await expect(page.getByText('Report unavailable', { exact: true })).toBeVisible()
  allowed = true
  const download = page.waitForEvent('download')
  await button.click()
  expect((await download).suggestedFilename()).toBe('compliance-report-a.pdf')
})

const report = {
  framework: 'ISO_IEC_42001', status: 'Partial evidence', overall_score: 21,
  report_type: 'pdf', generated_at: '2026-01-01T00:00:00Z',
}

test('refresh fetches new reports and downloads the chosen system when names match', async ({ page }) => {
  await installGridFixtures(page)
  await page.route('**/compliance/status?**', route => route.fulfill({ json: {
    scheduler_running: true, active_schedules: 1, pending_jobs: 0, total_violations: 0,
    critical_violations: 0, reports_generated_today: 2,
  } }))
  let ready = false
  await page.route('**/compliance/reports?**', route => {
    const reports = ready ? ['a', 'b'].map(id => ({
      ...report, id: 'report-' + id, system_name: 'Credit assessment', system_id: 'system-' + id,
    })) : []
    return route.fulfill({ json: { reports, total: reports.length } })
  })
  await page.route('**/compliance/reports/*/download?**', route => {
    const url = new URL(route.request().url())
    expect(url.pathname).toMatch(/report-b\/download$/)
    expect(url.searchParams.get('org_id')).toBe('org-1')
    return route.fulfill({ contentType: 'application/pdf', body: '%PDF-1.4\n%%EOF' })
  })
  await page.goto('/compliance-automation?tab=reports')
  await expect(page.getByText('No reports recorded.')).toBeVisible()
  await expect(page.locator('.fm-card').filter({ hasText: 'Reports Generated Today' })).toContainText('2')
  ready = true
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(page.getByRole('rowheader').filter({ hasText: 'Credit assessment' })).toHaveCount(2)
  const row = page.getByRole('row').filter({ hasText: 'system-b' })
  await expect(row).toContainText('00:00 UTC')
  const download = page.waitForEvent('download')
  await row.getByRole('button', { name: /Download.*Credit assessment.*system-b/ }).click()
  expect((await download).suggestedFilename()).toBe('compliance-report-b.pdf')
})

test('mobile history reaches older systems and distinguishes IDs from missing metadata', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await installGridFixtures(page)
  const reports = Array.from({ length: 22 }, (_, i) => ({
    ...report, id: 'report-' + i, system_id: 'system-' + i,
    system_name: i === 20 ? null : 'Risk model ' + i,
  }))
  await page.route('**/compliance/reports?**', route => {
    const params = new URL(route.request().url()).searchParams
    const offset = Number(params.get('offset'))
    const limit = Number(params.get('limit'))
    return route.fulfill({ json: { reports: reports.slice(offset, offset + limit), total: reports.length } })
  })
  await page.goto('/compliance-automation?tab=reports')
  await page.getByRole('link', { name: 'Next', exact: true }).click()
  const idOnly = page.getByRole('rowheader', { name: 'system-20', exact: true })
  await expect(idOnly).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: 'Risk model 21' })).toContainText('system-21')
  await expect(page.getByRole('rowheader')).toHaveCount(2)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.getByRole('link', { name: 'Previous', exact: true }).click()
  await expect(page.getByRole('rowheader')).toHaveCount(20)
  await expect(idOnly).toHaveCount(0)
})

for (const field of ['reports', 'schedules'] as const) {
  test(`${field} reset to the first available page when switching organisations`, async ({ page }) => {
    await installGridFixtures(page, undefined, { preserveOrg: true })
    await page.route('**/api/v1/organizations', route => route.fulfill({ json: { organizations: [
      { id: 'org-1', name: 'Review', slug: 'review', role: 'admin' },
      { id: 'org-2', name: 'Other', slug: 'other', role: 'admin' },
    ] } }))
    const size = field === 'schedules' ? 25 : 20
    await page.route(`**/compliance/${field}?**`, route => {
      const query = new URL(route.request().url()).searchParams
      const offset = Number(query.get('offset'))
      const org = query.get('org_id')
      expect(Number(query.get('limit'))).toBe(size)
      const total = org === 'org-1' ? size + 1 : 1
      const rows = Array.from({ length: total }, (_, i) => ({
        ...report, id: org + '-' + i, system_name: 'Model ' + i,
        frequency: 'weekly', is_active: false, framework: i === size ? 'GDPR' : 'EU_AI_ACT',
      }))
      return route.fulfill({ json: {
        [field]: rows.slice(offset, offset + size), offset, limit: size, total, mapped_frameworks: ['EU_AI_ACT'],
      } })
    })
    await page.goto('/compliance-automation?tab=' + field)
    await page.getByRole('link', { name: 'Next', exact: true }).click()
    await expect(page.getByText('GDPR', { exact: true })).toBeVisible()
    await page.getByRole('combobox', { name: 'Organisation' }).selectOption('org-2')
    await expect(page.getByText('EU AI Act', { exact: true })).toBeVisible()
    await expect(page.getByText('GDPR', { exact: true })).toHaveCount(0)
    await expect(page.getByText(/response was incomplete/)).toHaveCount(0)
    await expect(page).toHaveURL(new RegExp('tab=' + field + '$'))
  })
}
