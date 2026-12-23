import test from 'node:test'
import assert from 'node:assert/strict'
import { healthOf, lastImport, sourceMethod, type Integration } from './discovery'

const at = '2026-12-18T12:00:00Z'
const now = Date.parse(at)
const source: Integration = {
  kind: 'okta', id: 's1', name: 'Directory', config: {}, hasToken: true,
  createdAt: at, lastSyncedAt: null, lastSync: null, scheduleMinutes: 60,
  nextSyncAt: '2026-12-18T13:00:00Z',
}

test('configuration alone and unsupported sources do not count as live reads', () => {
  assert.equal(healthOf(source, now), 'waiting')
  assert.equal(lastImport(source), null)
  const imported = { ...source, lastSyncedAt: at, lastSync: { at, found: 0 } }
  assert.equal(healthOf(imported, now), 'live')
  assert.deepEqual(lastImport(imported), { at, found: 0 })
  assert.equal(healthOf(imported, now + 7200000), 'overdue')
  assert.equal(healthOf({ ...imported, kind: 'chatgpt_workspace' }, now), 'description')
  assert.equal(healthOf({ ...imported, kind: 'laptop_script' }, now), 'reports')
  assert.equal(healthOf({ ...imported, kind: 'proxy_logs' }, now), 'upload')
  assert.equal(healthOf({ ...imported, kind: 'unsupported' as Integration['kind'] }, now), 'unavailable')
  assert.match(sourceMethod('chatgpt_enterprise'), /SCIM directory/)
})

test('a summary-only failure keeps the last successful time and leaves the count unknown', () => {
  const failed = { ...source, lastSyncedAt: at, lastSync: { at: '2026-12-18T13:00:00Z', error: 'Failed', found: 0 } }
  assert.equal(healthOf(failed, now), 'failing')
  assert.deepEqual(lastImport(failed), { at, found: null })
})
