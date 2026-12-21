import assert from 'node:assert/strict'
import { describe, test } from 'node:test'

import type { ApiResponse } from '../api-client'
import {
  createSystemFileReader,
  enterSystemFileScope,
  loadSystemFile,
  systemFileAwaitsOrg,
  systemFileScopeKey,
  viewSystemFile,
  type SystemFileState,
} from './useSystemFile'

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => {
    resolve = r
  })
  return { promise, resolve }
}

const SYSTEM_A = systemFileScopeKey('org-1', 'system-a')
const SYSTEM_B = systemFileScopeKey('org-1', 'system-b')
const SYSTEM_A_OTHER_ORG = systemFileScopeKey('org-2', 'system-a')

/** The system record waits until released. Only system A has a recorded policy evaluation. */
function harness(initialKey: string) {
  let state: SystemFileState = enterSystemFileScope({ scopeKey: '', value: null as never }, initialKey)
  const systems = new Map<string, ReturnType<typeof deferred<ApiResponse<unknown>>>>()
  let gatePath = ''
  const get = <T,>(path: string): Promise<ApiResponse<T>> => {
    const bare = path.split('?')[0]
    const match = bare.match(/\/systems\/([^/?]+)$/)
    if (match) {
      const d = deferred<ApiResponse<unknown>>()
      systems.set(match[1], d)
      return d.promise as Promise<ApiResponse<T>>
    }
    const gate = bare.match(/\/gate\/([^/]+)\/latest$/)
    if (gate) {
      gatePath = path
      if (gate[1] === 'system-b') return Promise.resolve({ success: true, data: null as T })
      return Promise.resolve({
        success: true,
        data: {
          systemId: gate[1],
          allowed: false,
          blocking: [{ policyId: 'pol-1', policyName: 'Access policy', ruleId: 'rule-1', ruleTitle: 'MFA required', detail: 'MFA is off' }],
          warnings: [],
          runId: 'run-1',
          evaluatedAt: '2026-11-14T00:00:00Z',
        },
      }) as Promise<ApiResponse<T>>
    }
    return Promise.resolve({ success: false, error: 'not found' })
  }
  const update = (next: (s: SystemFileState) => SystemFileState) => {
    state = next(state)
  }
  return {
    get state() {
      return state
    },
    get gatePath() {
      return gatePath
    },
    enter: (key: string) => update((s) => enterSystemFileScope(s, key)),
    load: (systemId: string, orgId: string, key: string) => loadSystemFile(get, systemId, key, update, orgId),
    release: (systemId: string) =>
      systems.get(systemId)!.resolve({ success: true, data: { id: systemId, name: `System ${systemId}` } }),
  }
}

describe('system file scope', () => {
  test('keeps the review and panel reads within four concurrent requests', async () => {
    let active = 0
    let peak = 0
    const paths = new Set<string>()
    const get = async <T>(path: string): Promise<ApiResponse<T>> => {
      paths.add(path)
      peak = Math.max(peak, ++active)
      await Promise.resolve()
      active--
      return { success: true, data: { id: 'system-a' } as T }
    }
    await loadSystemFile(get, 'system-a', SYSTEM_A, () => {}, 'org-1')
    assert.equal(paths.size, 15)
    assert.ok(peak <= 4)
  })

  test('overlapping invalidations stop obsolete batches and share one fresh, complete file', async () => {
    const held = deferred<void>()
    const release = deferred<void>()
    let active = 0
    let peak = 0
    let version = 0
    const paths: string[] = []
    const get = async <T>(path: string): Promise<ApiResponse<T>> => {
      const { pathname } = new URL(path, 'http://localhost')
      paths.push(pathname)
      if (pathname.endsWith('/systems/system-a')) version++
      peak = Math.max(peak, ++active)
      if (version === 1 && pathname.endsWith('/evidence/system-a/summary')) {
        held.resolve()
        await release.promise
      } else await Promise.resolve()
      active--
      if (pathname.endsWith('/remediation')) throw new Error('Panel unavailable')
      const data = pathname.endsWith('/fairness-runs') ? [{ evidenceId: 'fresh-run' }]
        : pathname.endsWith('/gate') ? { proven: version }
        : { id: 'system-a' }
      return { success: true, data: data as T }
    }
    let state = enterSystemFileScope({ scopeKey: '', value: null as never }, SYSTEM_A)
    const reader = createSystemFileReader(get, 'system-a', 'org-1', next => { state = next(state) })
    const initial = reader.start()
    await held.promise
    const external = reader.refresh()
    const decision = reader.refresh('decision')
    assert.equal(version, 1)
    release.resolve()
    await Promise.all([initial, external, decision])

    assert.equal(peak, 4)
    assert.equal(version, 2)
    assert.equal(paths.filter(path => path.endsWith('/reports')).length, 1)
    assert.equal(state.value.file.gate?.proven, 2)
    assert.equal(state.value.file.fairnessRuns[0]?.evidenceId, 'fresh-run')
    assert.equal(state.value.file.remediation, null)
    assert.equal(state.value.loading, false)
  })

  test('leaving the file drops a queued refresh and late callbacks from an earlier visit', async () => {
    const system = deferred<ApiResponse<unknown>>()
    const paths: string[] = []
    const get = <T>(path: string) => {
      paths.push(path)
      return system.promise as Promise<ApiResponse<T>>
    }
    let writes = 0
    const reader = createSystemFileReader(get, 'system-a', 'org-1', () => { writes++ })
    const initial = reader.start()
    const queued = reader.refresh()
    reader.stop()
    system.resolve({ success: true, data: { id: 'system-a' } })
    await Promise.all([initial, queued])
    await reader.refresh('decision')
    assert.equal(paths.length, 1)
    assert.equal(writes, 1) // Initial loading state only.
  })

  test('masks the previous system in the same render once the organisation or system changes', async () => {
    const h = harness(SYSTEM_A)
    const loading = h.load('system-a', 'org-1', SYSTEM_A)
    h.release('system-a')
    await loading
    assert.equal(viewSystemFile(h.state, SYSTEM_A).file.system?.id, 'system-a')

    for (const key of [SYSTEM_B, SYSTEM_A_OTHER_ORG]) {
      const view = viewSystemFile(h.state, key)
      assert.equal(view.file.system, null)
      assert.equal(view.loading, true)
      assert.equal(view.error, null)
    }
  })

  test('drops a late response for a system the page has left', async () => {
    const h = harness(SYSTEM_A)
    const first = h.load('system-a', 'org-1', SYSTEM_A)

    h.enter(SYSTEM_B)
    const second = h.load('system-b', 'org-1', SYSTEM_B)

    h.release('system-a')
    await first
    assert.equal(h.state.scopeKey, SYSTEM_B)
    assert.equal(viewSystemFile(h.state, SYSTEM_B).file.system, null)
    assert.equal(viewSystemFile(h.state, SYSTEM_B).loading, true)

    h.release('system-b')
    await second
    const view = viewSystemFile(h.state, SYSTEM_B)
    assert.equal(view.file.system?.id, 'system-b')
    assert.equal(view.loading, false)
  })

  test('a refresh from a left system cannot pull the state back to it', async () => {
    const h = harness(SYSTEM_A)
    h.enter(SYSTEM_B)
    const stale = h.load('system-a', 'org-1', SYSTEM_A)
    h.release('system-a')
    await stale
    assert.equal(h.state.scopeKey, SYSTEM_B)
    assert.equal(viewSystemFile(h.state, SYSTEM_B).file.system, null)
  })

  test('loads the latest stored policy gate with the system file', async () => {
    const h = harness(SYSTEM_A)
    const loading = h.load('system-a', 'org-1', SYSTEM_A)
    h.release('system-a')
    await loading
    const view = viewSystemFile(h.state, SYSTEM_A)
    assert.equal(view.file.policyGate?.allowed, false)
    assert.equal(view.file.policyGate?.blocking.length, 1)
    assert.equal(view.file.policyGate?.blocking[0].ruleTitle, 'MFA required')
    assert.equal(h.gatePath, '/api/v1/ai-governance/organizations/org-1/policies/gate/system-a/latest?org_id=org-1')
    assert.equal(view.loading, false)
  })

  test('empty policy history clears the previous system’s result without reporting a pass', async () => {
    const h = harness(SYSTEM_A)
    const first = h.load('system-a', 'org-1', SYSTEM_A)
    h.release('system-a')
    await first
    assert.equal(viewSystemFile(h.state, SYSTEM_A).file.policyGate?.allowed, false)

    h.enter(SYSTEM_B)
    const second = h.load('system-b', 'org-1', SYSTEM_B)
    h.release('system-b')
    await second
    const view = viewSystemFile(h.state, SYSTEM_B)
    assert.equal(h.gatePath, '/api/v1/ai-governance/organizations/org-1/policies/gate/system-b/latest?org_id=org-1')
    assert.equal(view.file.system?.id, 'system-b')
    assert.equal(view.file.policyGate, null)
    assert.equal(view.error, null)
    assert.equal(view.loading, false)
  })

  test('waits for the organisations before fetching, so a cold load fetches the file once', () => {
    assert.equal(systemFileAwaitsOrg(true, null), true)
    assert.equal(systemFileAwaitsOrg(true, 'org-1'), false)
    assert.equal(systemFileAwaitsOrg(false, 'org-1'), false)
    assert.equal(systemFileAwaitsOrg(false, null), false)
  })

  test('a successful decision refreshes the stage, approval, gate and seals without rereading unrelated panels', async () => {
    const paths: string[] = []
    let state = enterSystemFileScope({ scopeKey: '', value: null as never }, SYSTEM_A)
    const update = (next: (s: SystemFileState) => SystemFileState) => { state = next(state) }
    const get = async <T,>(path: string): Promise<ApiResponse<T>> => {
      paths.push(path)
      const url = new URL(path, 'http://localhost')
      assert.equal(url.searchParams.get('org_id'), 'org-1')
      const data = url.pathname.endsWith('/systems/system-a') ? { id: 'system-a', lifecycleStage: 'operate' }
        : url.pathname.endsWith('/gate') ? { verdict: 'conditional_go' }
        : url.pathname.endsWith('/seals') ? [{ id: 'seal-1' }]
        : url.pathname.endsWith('/approval/system/system-a') ? { request: { status: 'approved' } }
        : []
      return { success: true, data: data as T }
    }
    const reader = createSystemFileReader(get, 'system-a', 'org-1', update)
    await reader.start()
    const runs = state.value.file.fairnessRuns
    paths.length = 0
    await reader.refresh('decision')
    assert.equal(paths.length, 4)
    assert.equal(state.value.file.system?.lifecycleStage, 'operate')
    assert.equal(state.value.file.approval?.request?.status, 'approved')
    assert.equal(state.value.file.gate?.verdict, 'conditional_go')
    assert.equal(state.value.file.seals[0].id, 'seal-1')
    assert.equal(state.value.file.fairnessRuns, runs)
  })

  test('fetches all system file records in the selected organisation', async () => {
    const paths: string[] = []
    const get = <T,>(path: string): Promise<ApiResponse<T>> => {
      paths.push(path)
      return Promise.resolve({ success: true, data: (path.split('?')[0].endsWith('/systems/system-a') ? { id: 'system-a' } : []) as T })
    }
    await loadSystemFile(get, 'system-a', SYSTEM_A, () => {}, 'org-1')
    assert.ok(paths.includes('/api/v1/packs/systems/system-a/evaluation-runs?org_id=org-1'))
    assert.ok(paths.includes('/api/v1/ai-governance/systems/system-a/gate?org_id=org-1'))
    assert.ok(paths.every((path) => new URL(path, 'http://localhost').searchParams.get('org_id') === 'org-1'))
  })
})
