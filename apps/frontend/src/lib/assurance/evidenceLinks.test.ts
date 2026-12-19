import assert from 'node:assert/strict'
import test from 'node:test'

import type { ClauseMap } from '@/lib/api/hooks/useSystemFile'
import { evidenceContext, evidenceRecordHref, evidenceSystemHref } from './evidenceLinks'

const record = {
  id: 'older', systemId: 'system/1', type: 'evaluation_run', gateCheck: 'data_governance',
  linkedEntities: [{ id: 'link', entityType: 'control', entityId: 'control-1', createdAt: '' }],
}
const map: ClauseMap = {
  systemId: record.systemId, scoped: true, confirmed: [{ key: 'ISO42001', name: 'ISO 42001' }],
  gateChecks: ['data_governance'], verdict: null, confidence: null,
  frameworks: [{
    key: 'ISO42001', name: 'ISO 42001', counts: { total: 1, open: 1, proven: 0, attested: 0 },
    clauses: [{
      key: 'ISO42001|4.1', control: '4.1', title: 'Organisation and its context', group: null,
      cell: 'open', state: 'open', assessmentIds: ['control-1'], checks: [],
    }],
  }],
}

test('a measured check comes from the API and an explicit control link does not imply proof', () => {
  const { check, clauses } = evidenceContext(record, map)
  assert.equal(check, 'data_governance')
  assert.equal(clauses.length, 1)
  assert.equal(clauses[0].referenced, false)
  assert.equal(evidenceContext({ ...record, type: 'policy', gateCheck: null }).check, null)
  assert.equal(evidenceContext({ ...record, gateCheck: 'environmental' }, map).check, null)
  assert.equal(evidenceContext({ ...record, type: 'policy', gateCheck: undefined }).check, 'human_oversight')
})

test('unconfirmed, foreign, removed or unrelated assignments never become clause links', () => {
  for (const variant of [{ scoped: false }, { confirmed: [] }, { systemId: 'other' }]) {
    assert.deepEqual(evidenceContext(record, { ...map, ...variant }).clauses, [])
  }
  for (const variant of [{ entityId: 'older-version' }, { entityType: 'policy' }]) {
    assert.deepEqual(evidenceContext({ ...record, linkedEntities: [{ ...record.linkedEntities[0], ...variant }] }, map).clauses, [])
  }
})

test('a failure points at its actual evidence even when a newer record is on the check', () => {
  const scoped = structuredClone(map)
  const check = {
    check: 'data_governance', label: 'Data governance', state: 'open' as const,
    confidence: 0, evidenceId: 'newer', relation: 'Supports',
  }
  const clause = scoped.frameworks[0].clauses[0]
  clause.checks = [{ ...check, fails: true, failureEvidenceIds: [record.id] }]
  const measured = { ...record, linkedEntities: [] }
  assert.equal(evidenceContext(measured, scoped).clauses[0].referenced, true)
  assert.deepEqual(evidenceContext({ ...measured, id: 'newer' }, scoped).clauses, [])
  clause.checks = [check]
  assert.deepEqual(evidenceContext(measured, scoped).clauses, [])
  assert.equal(evidenceContext({ ...measured, id: 'newer' }, scoped).clauses[0].referenced, true)
})

test('library and record links retain the exact search within the selected system', () => {
  assert.equal(evidenceSystemHref('system/1', 'file & tag'), '/evidence?system=system%2F1&q=file+%26+tag')
  assert.equal(evidenceRecordHref('system/1', 'a+b', 'file & tag'), '/evidence?system=system%2F1&evidence=a%2Bb&q=file+%26+tag')
})
