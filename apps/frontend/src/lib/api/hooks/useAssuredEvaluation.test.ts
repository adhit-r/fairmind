import assert from 'node:assert/strict'
import { test } from 'node:test'

import { apiClient } from '../api-client'
import { AssuredRequestError, fetchPlanPreflight } from './useAssuredEvaluation'

const ready = { planId: 'plan A', lifecyclePhase: 'post_deploy', canCreateRun: true, blockers: [] }
const worker = {
  code: 'worker_unavailable', message: 'The FairMind worker API is not enabled on this deployment.',
  suiteVersionId: null, suiteOrdinal: null,
}
const suite = {
  code: 'suite_not_active', message: 'The suite version is not active.',
  suiteVersionId: 'suite-1', suiteOrdinal: 0,
}
const check = () => fetchPlanPreflight('org A', 'system A', 'plan A', 'post_deploy')

test('checks the selected plan and lifecycle phase once without automatic retries', async (t) => {
  const get = t.mock.method(apiClient, 'get', async () => ({ success: true, data: ready }))
  assert.deepEqual(await check(), ready)
  assert.deepEqual(get.mock.calls.map((call) => call.arguments), [[
    '/api/v1/ai-governance/organizations/org%20A/systems/system%20A/evaluation-v2/plans/plan%20A/preflight?lifecyclePhase=post_deploy',
    { enableRetry: false },
  ]])
})

test('retains both deployment and suite blockers in server order', async (t) => {
  const blocked = { ...ready, canCreateRun: false, blockers: [worker, suite] }
  t.mock.method(apiClient, 'get', async () => ({ success: true, data: blocked }))
  assert.deepEqual(await check(), blocked)
})

test('rejects wrong-scope, contradictory and malformed preflight responses', async (t) => {
  let data: unknown
  t.mock.method(apiClient, 'get', async () => ({ success: true, data }))
  for (data of [
    { ...ready, planId: 'plan B' },
    { ...ready, lifecyclePhase: 'pre_deploy' },
    { ...ready, canCreateRun: false },
    { ...ready, blockers: [worker] },
    { ...ready, blockers: null },
    { ...ready, canCreateRun: 'true' },
    { ...ready, canCreateRun: false, blockers: [{ ...worker, message: ' ' }] },
    { ...ready, canCreateRun: false, blockers: [{ ...suite, suiteOrdinal: null }] },
    { ...ready, canCreateRun: false, blockers: [{ ...suite, suiteOrdinal: -1 }] },
  ]) {
    await assert.rejects(check(), AssuredRequestError)
  }
})

test('preserves the API error when the plan service is disabled', async (t) => {
  const apiError = { status: 404, code: 'assurance_feature_disabled', message: 'Evaluation plans are not enabled.' }
  t.mock.method(apiClient, 'get', async () => ({ success: false, apiError }))
  await assert.rejects(check(), (error) => error instanceof AssuredRequestError
    && error.status === apiError.status && error.code === apiError.code && error.message === apiError.message)
})
