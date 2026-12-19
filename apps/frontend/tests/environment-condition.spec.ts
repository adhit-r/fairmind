import { expect, test } from '@playwright/test'
import { installGridFixtures } from './grid-fixtures'

test('a documented mitigation stays open and remeasurement references the new baseline version', async ({ page }) => {
  await installGridFixtures(page)
  const root = '/api/v1/ai-governance/organizations/org-1/systems/sys-a/environmental-impact'
  let version = 1
  let measurement: Record<string, unknown> | undefined
  const action = { owner: 'Operations', description: 'Use fewer accelerators', status: 'proposed' }
  await page.route((url) => url.pathname.includes('/environmental-impact'), async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname.replace('/api/proxy', '')
    if (request.method() === 'PUT') {
      expect(path).toBe(root + '/a1/mitigation')
      expect(request.postDataJSON()).toEqual({ mitigation: action })
      version = 2
    } else if (request.method() === 'POST') {
      expect(path).toBe(root + '/assess')
      measurement = request.postDataJSON().assessment
      version = 3
    }
    const latest = {
      assessmentId: 'a' + version, version, recommendation: 'conditional_go',
      lifecyclePhase: 'training', functionalUnit: 'training run', provenanceClass: 'measured',
      metrics: { total_kg_co2e_location: 12000 },
      assessment: { boundary_json: { region: 'eu' }, mitigations_json: version === 2 ? [action] : [] },
    }
    const gate = { assessmentId: latest.assessmentId, blocked: version < 3, code: version < 3 ? 'environmental_mitigation_required' : 'pass' }
    return route.fulfill({ json: { success: true, data: { latest, gate, versionTrail: [latest] } } })
  })
  await page.goto('/evaluations?category=environment&system=sys-a')
  await page.getByRole('button', { name: 'Record mitigation' }).click()
  await page.getByLabel('Owner', { exact: true }).fill(action.owner)
  await page.getByLabel('Planned action').fill(action.description)
  await page.getByRole('button', { name: 'Save mitigation' }).click()
  await expect(page.getByText(/Latest action.*Use fewer accelerators/)).toBeVisible()
  await expect(page.getByText(/Documentation alone/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Request exception' })).toBeVisible()
  await page.getByRole('button', { name: 'Remeasure' }).click()
  await page.getByLabel(/Emissions, location-based/).fill('9000')
  await page.getByLabel('Source of the figures').fill('Power meter')
  await page.getByLabel(/Uncertainty/).fill('8')
  await page.getByRole('button', { name: 'Save remeasurement' }).click()
  await expect(page.getByText('Environmental condition met')).toBeVisible()
  expect(measurement).toMatchObject({
    boundary_json: { region: 'eu' }, functional_unit: 'training run', lifecycle_phase: 'training',
    metrics: { total_kg_co2e_location: 9000 }, uncertainty_pct: 8, provenance_class: 'measured',
    mitigations_json: [{ ...action, status: 'completed', baseline_assessment_id: 'a2' }],
  })
})
