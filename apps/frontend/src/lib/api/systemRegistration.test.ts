import assert from 'node:assert/strict'
import { test } from 'node:test'

import { apiClient } from './api-client'
import { createRegisteredSystem, createRegistrationWorkspace, type SystemRegistration } from './systemRegistration'

const orgId = 'Org B & C'
const workspace = { id: 'ws-1', name: 'Operations', owner: 'Ops' }
const system = {
  id: 'system-1',
  name: 'Ticket routing',
  owner: 'Support',
  workspaceId: workspace.id,
  workspaceName: workspace.name,
  riskTier: 'high',
  stage: 'assess',
  systemVersion: '1.2',
  businessLine: 'Customer operations',
} as const

test('manual and CSV registration pin both posts to one organisation and share the same payload', async (t) => {
  const post = t.mock.method(apiClient, 'post', async (_path: string, body: { id: string }) => ({
    success: true, data: body.id === workspace.id ? workspace : system,
  }))
  for (const source of ['csv_import', 'onboard'] as const) {
    const input: SystemRegistration = { ...system, source }
    assert.deepEqual(await createRegistrationWorkspace(orgId, workspace), workspace)
    assert.deepEqual(await createRegisteredSystem(orgId, input), system)
    assert.deepEqual(post.mock.calls.map((call) => call.arguments), [
      ['/api/v1/ai-governance/workspaces?org_id=Org%20B%20%26%20C', workspace],
      ['/api/v1/ai-governance/systems?org_id=Org%20B%20%26%20C', {
        id: system.id, name: system.name, owner: system.owner, workspace_id: workspace.id,
        risk_tier: 'high', lifecycle_stage: 'assess',
        metadata: {
          created_from: source, workspace_name: workspace.name,
          system_version: '1.2', business_line: 'Customer operations',
        },
      }],
    ])
    post.mock.resetCalls()
  }
})

test('keeps manual kind and frameworks when the server chooses the IDs', async (t) => {
  const post = t.mock.method(apiClient, 'post', async (path: string) => ({
    success: true, data: path.includes('/workspaces?') ? workspace : system,
  }))
  assert.equal((await createRegistrationWorkspace(orgId, { name: workspace.name, owner: workspace.owner })).id, workspace.id)
  const record = await createRegisteredSystem(orgId, {
    ...system, id: undefined, source: 'onboard', kind: 'llm_app', complianceFrameworks: ['EU_AI_ACT'],
  })
  assert.equal(record.id, system.id)
  const [ws, created] = post.mock.calls.map((call) => call.arguments[1])
  assert.equal('id' in ws, false)
  assert.equal('id' in created, false)
  assert.equal(created.metadata.asset_kind, 'llm_app')
  assert.deepEqual(created.metadata.compliance_frameworks, ['EU_AI_ACT'])
})

test('does not send unscoped registrations or create a system without a workspace', async (t) => {
  const post = t.mock.method(apiClient, 'post')
  await assert.rejects(createRegistrationWorkspace('', workspace), /organisation/)
  await assert.rejects(createRegisteredSystem(' ', { ...system, source: 'onboard' }), /organisation/)
  await assert.rejects(createRegisteredSystem(orgId, { ...system, workspaceId: '', source: 'csv_import' }), /workspace/)
  assert.equal(post.mock.callCount(), 0)
})

test('refuses mismatched or missing IDs, malformed successes and systems in another workspace', async (t) => {
  let data: unknown
  t.mock.method(apiClient, 'post', async () => ({ success: true, data }))
  const register = () => createRegisteredSystem(orgId, { ...system, source: 'csv_import' })
  for (data of [null, {}, { id: ' ' }, { id: 7 }, { id: 'another', workspaceId: workspace.id }]) {
    await assert.rejects(createRegistrationWorkspace(orgId, workspace), /workspace/)
    await assert.rejects(register(), /AI system/)
  }
  for (data of [{ id: system.id }, { ...system, workspaceId: 'wrong' }]) {
    await assert.rejects(register(), /workspace/)
  }
})

test('propagates the API error even if the response contains a record', async (t) => {
  t.mock.method(apiClient, 'post', async () => ({ success: false, data: system, error: 'Registration denied' }))
  await assert.rejects(createRegistrationWorkspace(orgId, workspace), /Registration denied/)
  await assert.rejects(createRegisteredSystem(orgId, { ...system, source: 'onboard' }), /Registration denied/)
})
