import { expect, test } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

test('the register links to the exact violation and only offers assignment on unresolved records', async ({ page }) => {
  await installGridFixtures(page)
  const open = { id: 'violation-1', model_id: 'model-1', framework: 'GDPR', violation_type: 'Missing record', severity: 'high', status: 'open', resolved: false, remediation: null }
  const resolved = { ...open, id: 'violation-2', status: 'resolved', resolved: true }
  await page.route('**/compliance/violations?**', (route) => route.fulfill({ json: { violations: [open, resolved], total: 2 } }))
  await page.route('**/compliance/violations/violation-1?**', (route) => route.fulfill({ json: open }))
  await page.goto('/compliance-automation')
  await page.getByRole('button', { name: 'Violations' }).click()
  await expect(page.getByRole('button', { name: 'Assign remediation' })).toHaveCount(1)
  await page.getByRole('link', { name: 'Violation violation-1', exact: true }).click()
  await expect(page).toHaveURL('/compliance-automation?violation=violation-1')
  await expect(page.getByRole('link', { name: 'View recent violations' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Violation violation-2' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Assign remediation' }).click()
  await expect(page.getByRole('combobox', { name: 'System', exact: true })).toHaveValue('')
  await expect(page.getByRole('button', { name: 'Create task' })).toBeDisabled()
})
