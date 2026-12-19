import { expect, test } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

test('unresolved compliance violations direct reviewers to Findings without substituting a model for a system', async ({ page }) => {
  await installGridFixtures(page)
  const open = { id: 'violation-1', model_id: 'model-1', framework: 'GDPR', violation_type: 'Missing record', severity: 'high', status: 'open', resolved: false }
  const resolved = { ...open, id: 'violation-2', status: 'resolved', resolved: true }
  await page.route('**/compliance/violations?**', (route) => route.fulfill({ json: { violations: [open, resolved], total: 2 } }))
  await page.goto('/compliance-automation')
  await expect(page.getByRole('button', { name: 'Remediation' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Violations' }).click()
  await expect(page.getByText('Violation violation-1 · Model model-1')).toBeVisible()
  await expect(page.getByText(/Changes in Findings do not close this violation/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'Open Findings' })).toHaveAttribute('href', '/findings')
  await expect(page.getByText(/coming soon/i)).toHaveCount(0)
})
