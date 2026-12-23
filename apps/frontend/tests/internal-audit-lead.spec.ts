import { expect, test } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

test('lead reviews the submitted area from the queue and accepts that area only', async ({ page }) => {
  await installGridFixtures(page)
  let accepted = false
  const writes: string[] = []
  await page.route('**/internal-audits/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname.split('/internal-audits/')[1]
    if (req.method() === 'POST') {
      writes.push(path)
      expect(url.searchParams.get('org_id')).toBe('org-1')
      accepted = path === 'areas/area-b/accept'
      return route.fulfill({ json: { id: 'area-b', status: 'accepted' } })
    }
    if (path === 'mine') return route.fulfill({ json: {
      items: (accepted ? ['a'] : ['a', 'b']).map((id) => ({
        auditId: 'audit-1', auditTitle: 'Quarterly review', areaId: `area-${id}`, areaName: `Area ${id.toUpperCase()}`, kind: 'accept', open: 0,
      })),
    } })
    if (path !== 'areas/area-b') return route.fallback()
    return route.fulfill({ json: {
      area: {
        id: 'area-b', auditId: 'audit-1', name: 'Area B', leadAuditorId: 'user-1', auditorId: 'user-2',
        auditStatus: 'fieldwork', status: accepted ? 'accepted' : 'sent_to_lead', clauses: ['4.1', '4.2'], systemIds: ['sys-b'],
      },
      checks: ['4.1', '4.2'].map((clause) => ({
        id: clause, clause, systemName: 'Grid system B', question: `Check ${clause}`, grade: 'conformity',
        statement: `Reviewed evidence for ${clause}`, ownerAnswers: [], evidence: [],
      })),
    } })
  })
  await page.goto('/needs-you')
  const area = page.getByRole('link', { name: 'Review area' })
  await expect(area).toHaveCount(2)
  await page.getByRole('region', { name: 'Inbox' }).locator('.fm-inbox-row').filter({ hasText: 'Accept Area B' }).getByRole('link', { name: 'Review area' }).click()
  await expect(page).toHaveURL(/\/internal-audit\/audit-1\/areas\/area-b$/)
  await page.getByRole('navigation', { name: 'Checks in this area' }).getByRole('button', { name: /4\.2/ }).click()
  const statement = page.getByRole('textbox', { name: 'Finding statement' })
  await expect(statement).toHaveValue('Reviewed evidence for 4.2')
  await expect(statement).toBeDisabled()
  await page.getByRole('button', { name: 'Accept area' }).click()
  await expect(page.getByText('Area B accepted.', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Accept area' })).toHaveCount(0)
  expect(writes).toEqual(['areas/area-b/accept'])
})
