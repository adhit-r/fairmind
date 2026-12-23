import type { Page, Route } from '@playwright/test'

// Network fixtures for the grid specs: the browser's API calls are answered here, nothing reaches a database.
export function workflowEvent(seq: number, kind: string, stepId: string | null, payload: Record<string, unknown> = {}) {
  return { seq, kind, stepId, payload, createdAt: '2026-10-01T08:00:00Z', hash: String(seq).repeat(64), prevHash: seq > 1 ? String(seq - 1).repeat(64) : null }
}

const FW = 'ISO42001'
const confirmed = {
  rulesVersion: '1', answers: {}, suggestedTier: 'high', tier: 'high', tierRules: [], suggestedFrameworks: [FW],
  frameworks: [{ key: FW, name: 'ISO/IEC 42001:2023' }], added: [], removed: [], reason: null, tierBelowSuggestion: false,
  overrideAcceptedBy: null, overrideAcceptedAt: null, confirmedBy: 'reviewer', confirmedAt: '2026-11-01T00:00:00Z', evidenceId: 'ev-app',
}
const systems = [
  { id: 'sys-a', workspaceId: 'ws-1', name: 'Grid system A', owner: 'owner-a', riskTier: 'high', lifecycleStage: 'govern', metadata: { applicability: confirmed }, createdAt: '2026-10-01T00:00:00Z', updatedAt: '2026-10-01T00:00:00Z' },
  { id: 'sys-b', workspaceId: 'ws-1', name: 'Grid system B', owner: 'owner-b', riskTier: 'low', lifecycleStage: 'remediate', metadata: {}, createdAt: '2026-10-02T00:00:00Z', updatedAt: '2026-10-02T00:00:00Z' },
]
const check = (key: string, label: string, state: string, evidenceClass: string | null, extra: Record<string, unknown> = {}) => ({
  key, label, state, confidence: state === 'open' ? 0 : 0.9, evidenceId: state === 'open' ? null : `ev-${key}`, evidenceClass, ...extra,
})
const checks = [
  check('fairness', 'Fairness', 'proven', 'measured', { fails: true, failureEvidenceIds: ['ev-standing-failure'] }),
  check('data_governance', 'Data governance', 'attested', 'manual'),
  check('human_oversight', 'Human oversight', 'proven', 'tool_estimated'),
  check('monitoring', 'Monitoring', 'open', null, { stale: true }),
  check('environmental', 'Environmental', 'open', null),
]
export const gridGates = systems.map((s, i) => ({ systemId: s.id, verdict: i ? 'no_go' : 'conditional_go', confidence: i ? 0.2 : 0.55, band: 'estimated', approvalStatus: 'not_requested', checks }))
const req = (control: string, title: string, status: string) => ({ key: `${FW}|${control}`, control, title, status, workflows: [], evaluations: [] })
const journey = {
  key: FW, name: 'ISO/IEC 42001:2023', pillar: 'governance', version: null, type: null, binding: null, status: null, active: 3, coveredAll: 0, coveredInstalled: 0,
  groups: [
    { name: 'Clause 4 Context', requirements: [req('4.1', 'Organisation and its context', 'covered'), req('4.2', 'Interested parties', 'gap')] },
    { name: 'Clause 9 Performance', requirements: [req('9.1', 'Monitoring and measurement', 'available')] },
  ],
  steps: [],
}
const frameworkSystems = {
  framework: { key: FW, name: 'ISO/IEC 42001:2023' },
  systems: [{ id: 'sys-a', name: 'Grid system A', riskTier: 'high' }],
  unconfirmed: 1,
  notInScope: 0,
  requirements: [
    { key: `${FW}|4.1`, cells: [{ state: 'proven', checks: [{ check: 'fairness', label: 'Fairness', relation: 'Supports', confidence: 0.9, evidenceId: 'ev-fairness', evidenceClass: 'measured' }] }] },
    { key: `${FW}|9.1`, cells: [{ state: 'open', checks: [] }] },
  ],
}
const controls = {
  controls: [{ id: 'FMC-MON-01', name: 'Monitoring', objective: 'Watch the system in production.', workflows: [] }],
  crosswalk: [{ commonControl: 'FMC-MON-01', key: `${FW}|9.1`, relation: 'Satisfies' }],
}

const json = (route: Route, body: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })

export const GRID_FW = FW
/** One system per tier, so every tier is a one-column group beside another. */
export const ONE_PER_TIER = {
  ...frameworkSystems,
  systems: [
    { id: 'sys-a', name: 'Grid system A', riskTier: 'critical' },
    { id: 'sys-c', name: 'Grid system C', riskTier: 'high' },
    { id: 'sys-d', name: 'Grid system D', riskTier: 'medium' },
  ],
  requirements: frameworkSystems.requirements.map((r) => ({ ...r, cells: [r.cells[0], r.cells[0], r.cells[0]] })),
}

export async function installGridFixtures(page: Page, fwSystems: unknown = frameworkSystems, { preserveOrg = false } = {}) {
  await page.addInitScript((preserveOrg) => {
    window.localStorage.setItem('access_token', 'playwright-token')
    if (!preserveOrg) window.localStorage.setItem('selected_org_id', 'org-1')
  }, preserveOrg)
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname.replace('/api/proxy', '')
    if (path === '/api/v1/whats-new') return json(route, { releases: [], seen: null, emails: false })
    if (path === '/api/v1/whats-new') return json(route, { releases: [], seen: null, emails: false })
    if (path === '/api/v1/auth/me') return json(route, { id: 'user-1', username: 'reviewer', email: 'reviewer@grid.test' })
    if (path === '/api/v1/organizations') return json(route, { organizations: [{ id: 'org-1', name: 'Grid org', slug: 'grid-org', owner_id: 'user-1', created_at: '2026-01-01T00:00:00Z', role: 'admin' }] })
    if (path === '/api/v1/plan') return json(route, { discovery: { suggested: [] } })
    if (path === '/api/v1/ai-governance/systems') return json(route, systems)
    // The system exists but has no recorded policy evaluation.
    if (systems.some((s) => path === `/api/v1/ai-governance/organizations/org-1/policies/gate/${s.id}/latest`)) return json(route, null)
    if (path.includes('/policies/gate/')) return route.fulfill({ status: 404, contentType: 'application/json', body: '{"detail":"Not found"}' })
    if (path === '/api/v1/ai-governance/estate/gates') return json(route, gridGates)
    if (path === '/api/v1/ai-governance/estate/frameworks') {
      const fw = fwSystems as typeof frameworkSystems
      return json(route, { unconfirmed: 0, frameworks: [{ key: FW, systems: fw.systems.length, tracked: fw.requirements.length, states: { proven: 1, open: fw.requirements.length - 1 } }] })
    }
    if (path === `/api/v1/ai-governance/frameworks/${FW}/systems`) return json(route, fwSystems)
    if (path === `/api/v1/ai-governance/frameworks/${FW}/scope`) return json(route, { framework: { key: FW, name: journey.name }, items: [], summary: { total: 0, sure: 0, check: 0, waitingOwner: 0, confirmedIn: 0, confirmedOut: 0 } })
    if (path === `/api/v1/packs/journeys/${FW}`) return json(route, journey)
    if (path === '/api/v1/packs/journeys') return json(route, [{ key: FW, name: journey.name, pillar: 'governance', active: 3, coveredAll: 0, coveredInstalled: 0, contributingPacks: [], type: null, binding: null, workflows: [], waiting: 0 }])
    if (path === '/api/v1/packs/controls') return json(route, controls)
    // The shell reads the Shadow AI count on every page; an empty answer, not the [] fallback.
    if (path === '/api/v1/shadow-ai') return json(route, { findings: [], resolved: [], map: { tools: [], teams: [], cells: {} }, coverage: { proxyLogs: false, okta: false, entra: false, gateway: false, mcpRegistry: false, people: 0, approvedTools: 0, ssoTools: 0 } })
    return json(route, [])
  })
}

/** Cards below the command bar, the legend count and page overflow, as the declutter rules state them. */
export async function layoutFacts(page: Page) {
  return page.evaluate(() => ({
    cards: document.querySelectorAll('main .fm-card:not(.fm-cmd)').length,
    legends: document.querySelectorAll('.mx-legend').length,
    overflow: document.documentElement.scrollWidth - window.innerWidth,
  }))
}

/** Complete the non-approval feeds with one workflow, so inbox counts are meaningful. */
export async function installReviewFeeds(page: Page) {
  await page.route('**/plan?**', route => route.fulfill({ json: { exists: false, status: 'discovery' } }))
  await page.route('**/internal-audits/mine?**', route => route.fulfill({ json: { items: [] } }))
  await page.route('**/api/v1/tasks?**', route => route.fulfill({ json: { tasks: [] } }))
  await page.route('**/runs?status=waiting**', route => route.fulfill({ json: [
    { id: 'run-1', workflowName: 'Check rollout', waitingFor: 'input' },
  ] }))
}
