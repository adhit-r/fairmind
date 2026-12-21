import assert from 'node:assert/strict'
import test, { afterEach } from 'node:test'

import { ApiClient } from './api-client'

class MemoryStorage {
  private readonly values = new Map<string, string>()

  getItem(key: string) {
    return this.values.get(key) ?? null
  }

  setItem(key: string, value: string) {
    this.values.set(key, value)
  }

  removeItem(key: string) {
    this.values.delete(key)
  }
}

const originalWindow = globalThis.window
const originalFetch = globalThis.fetch

function installBrowser(storage = new MemoryStorage()) {
  Object.defineProperty(globalThis, 'window', {
    configurable: true,
    value: { localStorage: storage },
  })
  return storage
}

function response(status: number, payload: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => payload,
  } as Response
}

afterEach(() => {
  Object.defineProperty(globalThis, 'window', {
    configurable: true,
    value: originalWindow,
  })
  globalThis.fetch = originalFetch
})

test('does not repopulate an authenticated cache after logout clears an in-flight response', async () => {
  const storage = installBrowser()
  storage.setItem('access_token', 'old-access')
  storage.setItem('refresh_token', 'old-refresh')
  const client = new ApiClient('https://fairmind.test')
  client.setAccessToken('old-access')
  client.setRefreshToken('old-refresh')

  let resolveFirstResponse!: (value: Response) => void
  const firstResponse = new Promise<Response>((resolve) => {
    resolveFirstResponse = resolve
  })
  let requestCount = 0
  globalThis.fetch = (async () => {
    requestCount += 1
    return requestCount === 1
      ? await firstResponse
      : response(200, { models: ['fresh'] })
  }) as typeof fetch

  const staleRequest = client.get<{ models: string[] }>('/api/v1/core/models', {
    enableRetry: false,
    useCache: true,
    cacheKey: 'authenticated-models',
  })
  client.clearSession()
  resolveFirstResponse(response(200, { models: ['stale'] }))

  const staleResult = await staleRequest
  assert.equal(staleResult.success, false)
  assert.equal(storage.getItem('access_token'), null)
  assert.equal(storage.getItem('refresh_token'), null)

  client.setAccessToken('new-access')
  const freshResult = await client.get<{ models: string[] }>('/api/v1/core/models', {
    enableRetry: false,
    useCache: true,
    cacheKey: 'authenticated-models',
  })
  assert.deepEqual(freshResult.data, { models: ['fresh'] })
  assert.equal(requestCount, 2)
})

test('does not restore an access token when logout races an in-flight refresh', async () => {
  const storage = installBrowser()
  storage.setItem('access_token', 'expired-access')
  storage.setItem('refresh_token', 'refresh-token')
  const client = new ApiClient('https://fairmind.test')
  client.setAccessToken('expired-access')
  client.setRefreshToken('refresh-token')

  let resolveRefresh!: (value: Response) => void
  const refreshResponse = new Promise<Response>((resolve) => {
    resolveRefresh = resolve
  })
  let signalRefreshStarted!: () => void
  const refreshStarted = new Promise<void>((resolve) => {
    signalRefreshStarted = resolve
  })
  globalThis.fetch = (async (url) => {
    if (String(url).endsWith('/api/v1/auth/refresh')) {
      signalRefreshStarted()
      return await refreshResponse
    }
    return response(401, { detail: 'expired' })
  }) as typeof fetch

  const request = client.get('/api/v1/auth/me', { enableRetry: false })
  await refreshStarted
  client.clearSession()
  resolveRefresh(response(200, { access_token: 'resurrected-access' }))

  const result = await request
  assert.equal(result.success, false)
  assert.equal(storage.getItem('access_token'), null)
  assert.equal(storage.getItem('refresh_token'), null)
})

test('refreshes an expired current-user request once before returning its authenticated response', async () => {
  const storage = installBrowser()
  storage.setItem('access_token', 'expired-access')
  storage.setItem('refresh_token', 'refresh-token')
  const client = new ApiClient('https://fairmind.test')
  client.setAccessToken('expired-access')
  client.setRefreshToken('refresh-token')
  const urls: string[] = []
  let currentUserCalls = 0
  globalThis.fetch = (async (url) => {
    const target = String(url)
    urls.push(target)
    if (target.endsWith('/api/v1/auth/refresh')) {
      return response(200, { access_token: 'refreshed-access' })
    }
    currentUserCalls += 1
    return currentUserCalls === 1
      ? response(401, { detail: 'expired' })
      : response(200, { id: 'user-1', username: 'reviewer', email: 'reviewer@fairmind.test' })
  }) as typeof fetch

  const result = await client.get('/api/v1/auth/me', { enableRetry: false })

  assert.equal(result.success, true)
  assert.deepEqual(result.data, { id: 'user-1', username: 'reviewer', email: 'reviewer@fairmind.test' })
  assert.equal(storage.getItem('access_token'), 'refreshed-access')
  assert.deepEqual(urls, [
    'https://fairmind.test/api/v1/auth/me',
    'https://fairmind.test/api/v1/auth/refresh',
    'https://fairmind.test/api/v1/auth/me',
  ])
})

test('refreshes with the HttpOnly cookie when no refresh token is held in the page', async () => {
  const storage = installBrowser()
  storage.setItem('access_token', 'expired-access')
  const client = new ApiClient('https://fairmind.test')
  client.setAccessToken('expired-access')
  const refreshCalls: RequestInit[] = []
  let meCalls = 0
  globalThis.fetch = (async (url, init) => {
    if (String(url).endsWith('/api/v1/auth/refresh')) {
      refreshCalls.push(init ?? {})
      return response(200, { access_token: 'refreshed-access' })
    }
    meCalls += 1
    return meCalls === 1 ? response(401, { detail: 'expired' }) : response(200, { id: 'user-1' })
  }) as typeof fetch

  const result = await client.get('/api/v1/auth/me', { enableRetry: false })

  assert.equal(result.success, true)
  assert.equal(refreshCalls.length, 1)
  assert.equal(refreshCalls[0].body, '{}') // the token travels in the cookie, not the body
  assert.equal(refreshCalls[0].credentials, 'include')
  assert.equal(storage.getItem('refresh_token'), null)
})

test('does not turn UI organization selection into API query authority', async () => {
  const storage = installBrowser()
  storage.setItem('selected_org_id', 'organization-1')
  const client = new ApiClient('https://fairmind.test')
  const urls: string[] = []
  globalThis.fetch = (async (url) => {
    urls.push(String(url))
    return response(200, { id: 'user-1', username: 'reviewer', email: 'reviewer@example.com' })
  }) as typeof fetch

  await client.get('/api/v1/auth/me', { enableRetry: false })
  await client.get('/api/v1/core/models', { enableRetry: false })
  await client.get(
    '/api/v1/ai-governance/organizations/organization-from-path/systems/system-1/evaluation-v2/plans',
    { enableRetry: false },
  )

  assert.deepEqual(urls, [
    'https://fairmind.test/api/v1/auth/me',
    'https://fairmind.test/api/v1/core/models',
    'https://fairmind.test/api/v1/ai-governance/organizations/organization-from-path/systems/system-1/evaluation-v2/plans',
  ])
})

test('preserves an explicitly supplied legacy organization query without replacing it', async () => {
  const storage = installBrowser()
  storage.setItem('selected_org_id', 'ui-selection-org')
  const client = new ApiClient('https://fairmind.test')
  const urls: string[] = []
  globalThis.fetch = (async (url) => {
    urls.push(String(url))
    return response(200, { data: [] })
  }) as typeof fetch

  await client.get('/api/v1/core/models?org_id=legacy-query-org', { enableRetry: false })

  assert.deepEqual(urls, ['https://fairmind.test/api/v1/core/models?org_id=legacy-query-org'])
})

test('preserves the catalog feature-disabled code from the real API error envelope', async () => {
  installBrowser()
  const client = new ApiClient('https://fairmind.test')
  globalThis.fetch = (async () => response(404, {
    detail: {
      code: 'assurance_feature_disabled',
      message: 'Evaluator catalog administration is not enabled.',
    },
  })) as typeof fetch

  const result = await client.get(
    '/api/v1/ai-governance/organizations/org-1/evaluation-v2/evaluator-catalog/registrations',
    { enableRetry: false },
  )

  assert.equal(result.success, false)
  assert.equal(result.apiError?.status, 404)
  assert.equal(result.apiError?.code, 'assurance_feature_disabled')
  assert.equal(result.error, 'Evaluator catalog administration is not enabled.')
})

test('preserves the exact catalog permission code from the real API error envelope', async () => {
  installBrowser()
  const client = new ApiClient('https://fairmind.test')
  globalThis.fetch = (async () => response(403, {
    detail: {
      code: 'evaluation_catalog_admin_forbidden',
      message: 'The evaluation:catalog:admin permission is required.',
    },
  })) as typeof fetch

  const result = await client.get(
    '/api/v1/ai-governance/organizations/org-1/evaluation-v2/evaluator-catalog/registrations',
    { enableRetry: false },
  )

  assert.equal(result.success, false)
  assert.equal(result.apiError?.status, 403)
  assert.equal(result.apiError?.code, 'evaluation_catalog_admin_forbidden')
  assert.equal(result.error, 'The evaluation:catalog:admin permission is required.')
})

test('does not treat a workflow code without nextAction as a decoded workflow envelope', async () => {
  installBrowser()
  const client = new ApiClient('https://fairmind.test')
  globalThis.fetch = (async () => response(409, {
    detail: {
      code: 'plan_archived',
      message: 'This plan is archived.',
    },
  })) as typeof fetch

  const result = await client.get('/api/v1/ai-governance/workflow', { enableRetry: false })

  assert.equal(result.success, false)
  assert.equal(result.error, 'This plan is archived.')
  assert.equal(result.apiError?.code, undefined)
  assert.equal(result.apiError?.nextAction, undefined)
})

test('names the field and reason of a request validation failure', async () => {
  installBrowser()
  const client = new ApiClient('https://fairmind.test')
  globalThis.fetch = (async () => response(422, {
    error: 'Validation error',
    message: 'Invalid request data',
    details: [{ type: 'value_error', loc: ['body', 'email'], msg: 'value is not a valid email address' }],
  })) as typeof fetch

  const result = await client.post('/api/v1/auth/register', {}, { enableRetry: false })

  assert.equal(result.success, false)
  assert.equal(result.error, 'email: value is not a valid email address')
})

test('retries only idempotent methods unless a POST or PATCH opts in', async () => {
  installBrowser()
  const client = new ApiClient('https://fairmind.test')
  const failures: Array<[string, () => Promise<Response>]> = [
    ['5xx', async () => response(503, { detail: 'unavailable' })],
    ['timeout', async () => { throw Object.assign(new Error('aborted'), { name: 'AbortError' }) }],
  ]
  for (const [failure, fail] of failures) {
    let attempts = 0
    globalThis.fetch = (async () => { attempts += 1; return fail() }) as typeof fetch
    const options = { maxRetries: 2, retryDelay: 0, timeout: 50 }
    const cases: Array<[string, () => Promise<unknown>, number]> = [
      ['GET', () => client.get('/x', options), 3],
      ['PUT', () => client.put('/x', {}, options), 3],
      ['DELETE', () => client.delete('/x', options), 3],
      ['POST', () => client.post('/x', {}, options), 1],
      ['PATCH', () => client.patch('/x', {}, options), 1],
      ['POST opted in', () => client.post('/x', {}, { ...options, enableRetry: true }), 3],
    ]
    for (const [name, call, expected] of cases) {
      attempts = 0
      await call()
      assert.equal(attempts, expected, `${name} after a ${failure}`)
    }
  }
})

test('a 204 with no body succeeds once and is not retried', async () => {
  installBrowser()
  const client = new ApiClient('https://fairmind.test')
  let calls = 0
  globalThis.fetch = (async () => {
    calls += 1
    return {
      ok: true,
      status: 204,
      json: async () => {
        throw new SyntaxError('Unexpected end of JSON input')
      },
    } as unknown as Response
  }) as typeof fetch

  const result = await client.delete('/api/v1/organizations/org-1/invitations/inv-1', { retryDelay: 0 })

  assert.equal(result.success, true)
  assert.equal(calls, 1)
})

test('a JSON null body succeeds once with null data and is not retried', async () => {
  installBrowser()
  const client = new ApiClient('https://fairmind.test')
  let calls = 0
  globalThis.fetch = (async () => {
    calls += 1
    return response(200, null)
  }) as typeof fetch

  const result = await client.get('/api/v1/packs/ai-systems/sys-1/traces/summary', { retryDelay: 0 })

  assert.equal(result.success, true)
  assert.equal(result.data, null)
  assert.equal(calls, 1)
})

test('retains the confirmed organisation on automatic cookie refresh and clears it for a new login', async () => {
  const storage = installBrowser()
  const client = new ApiClient('https://fairmind.test')
  client.setAccessToken('old')
  const bodies: unknown[] = []
  let attempts = 0
  globalThis.fetch = async (url, init) => {
    if (String(url).endsWith('/auth/refresh')) {
      bodies.push(JSON.parse(String(init?.body)))
      return response(200, { access_token: 'renewed' })
    }
    return ++attempts === 1 ? response(401, {}) : response(200, { ok: true })
  }

  assert.equal(await client.selectOrganization('A', 'A'), true)
  assert.equal(bodies.length, 0)
  assert.equal((await client.get('/systems')).success, true)
  assert.deepEqual(bodies, [{ org_id: 'A' }])

  storage.setItem('selected_org_id', 'A')
  client.setAccessToken('different-user')
  assert.equal(storage.getItem('selected_org_id'), null)
  await client.refreshSession()
  assert.deepEqual(bodies, [{ org_id: 'A' }, {}])
})

test('rejecting a switch keeps the original session usable and allows a retry', async () => {
  const storage = installBrowser()
  storage.setItem('access_token', 'session-A')
  storage.setItem('selected_org_id', 'A')
  const client = new ApiClient('https://fairmind.test')
  client.hydrateSession()
  const bodies: unknown[] = []
  globalThis.fetch = async (_, init) => {
    bodies.push(JSON.parse(String(init?.body)))
    return bodies.length === 1 ? response(403, {}) : response(200, { access_token: 'session-B' })
  }

  assert.equal(await client.selectOrganization('B', 'A'), false)
  assert.equal(storage.getItem('access_token'), 'session-A')
  assert.equal(storage.getItem('selected_org_id'), 'A')
  assert.equal(await client.selectOrganization('B', 'A'), true)
  assert.equal(storage.getItem('access_token'), 'session-B')
  await client.refreshSession()
  assert.deepEqual(bodies, [{ org_id: 'B' }, { org_id: 'B' }, { org_id: 'B' }])
  client.clearSession()
  assert.equal(storage.getItem('selected_org_id'), null)
})

test('waits for an ordinary token rotation before switching and shares duplicate switches', async () => {
  installBrowser()
  const client = new ApiClient('https://fairmind.test')
  client.setAccessToken('old')
  client.setRefreshToken('first')
  await client.selectOrganization('A', 'A')
  const bodies: unknown[] = []
  let release!: (res: Response) => void
  const first = new Promise<Response>(resolve => { release = resolve })
  globalThis.fetch = async (_, init) => {
    bodies.push(JSON.parse(String(init?.body)))
    return bodies.length === 1 ? first : response(200, { access_token: 'B' })
  }

  const ordinary = client.refreshSession()
  const switch1 = client.selectOrganization('B', 'A')
  const switch2 = client.selectOrganization('B', 'A')
  assert.equal(bodies.length, 1)
  release(response(200, { access_token: 'A', refresh_token: 'second' }))
  assert.deepEqual(await Promise.all([ordinary, switch1, switch2]), [true, true, true])
  assert.deepEqual(bodies, [
    { org_id: 'A', refresh_token: 'first' },
    { org_id: 'B', refresh_token: 'second' },
  ])
})

test('does not retry old requests or restore stale cache entries after switching', async () => {
  installBrowser()
  const client = new ApiClient('https://fairmind.test')
  client.setAccessToken('A')
  const urls: string[] = []
  let release!: (res: Response) => void
  const delayed = new Promise<Response>(resolve => { release = resolve })
  globalThis.fetch = async url => {
    urls.push(String(url))
    if (String(url).endsWith('/auth/refresh')) return response(200, { access_token: 'B' })
    if (String(url).endsWith('/write')) return delayed
    return response(200, { org: urls.length === 1 ? 'A' : 'B' })
  }

  const options = { cacheKey: 'switch-test', useCache: true }
  await client.get('/cached', options)
  const write = client.post('/write', {})
  assert.equal(await client.selectOrganization('B', 'A'), true)
  release(response(401, {}))
  assert.equal((await write).success, false)
  assert.deepEqual((await client.get('/cached', options)).data, { org: 'B' })
  assert.equal(urls.length, 4)
})

test('logout cancels a queued organisation switch', async () => {
  const storage = installBrowser()
  const client = new ApiClient('https://fairmind.test')
  client.setAccessToken('A')
  let requests = 0
  let release!: (res: Response) => void
  globalThis.fetch = async () => {
    requests++
    return new Promise<Response>(resolve => { release = resolve })
  }
  const ordinary = client.refreshSession()
  const switching = client.selectOrganization('B', 'A')
  client.clearSession()
  release(response(200, { access_token: 'stale' }))
  assert.deepEqual(await Promise.all([ordinary, switching]), [false, false])
  assert.equal(storage.getItem('access_token'), null)
  assert.equal(requests, 1)
})

test('ignores a download that finishes after the organisation changes', async () => {
  installBrowser()
  const client = new ApiClient('https://fairmind.test')
  client.setAccessToken('A')
  let reading!: () => void
  let complete!: (value: Blob) => void
  const started = new Promise<void>(resolve => { reading = resolve })
  const data = new Promise<Blob>(resolve => { complete = resolve })
  globalThis.fetch = async url => {
    if (String(url).endsWith('/auth/refresh')) return response(200, { access_token: 'B' })
    return Object.assign(response(200, null), { blob: () => { reading(); return data } })
  }
  const download = client.get('/download', { responseType: 'blob' })
  await started
  await client.selectOrganization('B', 'A')
  complete(new Blob(['previous organisation']))
  assert.equal((await download).success, false)
})

test('renewal retains a selected membership when the original access token was unscoped', async () => {
  installBrowser()
  const client = new ApiClient('https://fairmind.test')
  const bodies: unknown[] = []
  globalThis.fetch = async (_, init) => {
    bodies.push(JSON.parse(String(init?.body)))
    return response(200, { access_token: 'renewed' })
  }
  assert.equal(await client.selectOrganization('A'), true)
  assert.deepEqual(bodies, [])
  assert.equal(await client.refreshSession(), true)
  assert.deepEqual(bodies, [{ org_id: 'A' }])
})
