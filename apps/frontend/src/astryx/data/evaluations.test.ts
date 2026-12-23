import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { EvaluationRow, RunWay } from '@/lib/api/hooks/usePacks'
import { bucketOf, catalogueView, defaultWay, groupRows, keptAs, presetFor, proves, resultsFor } from './evaluations'

const w = (way: RunWay, ready = true) => ({ way, ready })

test('the run page opens on calling the system when ready, then live runs, then files', () => {
  assert.equal(defaultWay([w('files'), w('calls_system')]), 'calls_system')
  assert.equal(defaultWay([w('files'), w('calls_system', false), w('live_runs')]), 'live_runs')
  assert.equal(defaultWay([w('calls_system', false), w('live_runs', false), w('files')]), 'files')
  assert.equal(defaultWay([w('calls_system', false)]), 'calls_system') // shows its setup
  assert.equal(defaultWay([w('platform'), w('files')]), 'platform')
  assert.equal(defaultWay([w('fairmind_data'), w('files')]), 'fairmind_data') // records FairMind holds beat an upload
  assert.equal(defaultWay([w('fairmind_data', false), w('files')]), 'files')
  assert.equal(defaultWay([w('files'), w('live_runs')], 'live_runs'), 'live_runs') // asked by a link
  assert.equal(defaultWay([w('files'), w('live_runs', false)], 'live_runs'), 'files') // asked, but no live runs yet
  assert.equal(defaultWay([w('files')], 'live_runs'), 'files')
  assert.equal(defaultWay([]), null)
})

test('the probe count defaults to the smallest preset that proves the limit, else the largest', () => {
  const bounds = [{ count: 50, bound: 5.82 }, { count: 10, bound: 25.89 }, { count: 20, bound: 13.91 }]
  assert.equal(presetFor(bounds, 15), 20)
  assert.equal(presetFor(bounds, 30), 10)
  assert.equal(presetFor(bounds, 2), 50) // none can: a pass at 2% needs an uploaded set
  assert.equal(presetFor(bounds, 0), 10) // zero tolerance needs no bound
  assert.equal(presetFor(bounds, null), null)
  assert.equal(presetFor([], 5), null)
  assert.ok(proves(13.91, 13.91) && !proves(13.92, 13.91))
})

test('only the system readiness assessment can say a check is ready here', () => {
  assert.equal(bucketOf({ readiness: 'ready', ways: [w('fairmind_data')] }), 'ready')
  assert.equal(bucketOf({ readiness: 'connection', ways: [w('calls_system')], readinessReason: 'Set a judge model.' }), 'connection')
  assert.equal(bucketOf({ readiness: 'input', ways: [w('calls_system'), w('files')], preferredWay: 'files' }), 'input')
  assert.equal(bucketOf({ readiness: 'input', ways: [] }), 'input')
  assert.equal(bucketOf({ readiness: 'input', fit: 'unknown' }), 'input')
  assert.equal(bucketOf({ readiness: 'other', ways: [w('calls_system')] }), 'other')
  assert.equal(bucketOf({ readiness: 'derived', derivedFrom: 'monitoring' }), 'derived')
  // A legacy response only confirms whether each source is available.
  assert.equal(bucketOf({ fit: 'applies', ways: [w('calls_system')] }), 'unavailable')
  assert.equal(bucketOf({ derivedFrom: 'fairness_test', ways: [] }), 'derived')
  assert.equal(bucketOf({ fit: 'other', ways: [w('calls_system')] }), 'other')
})

test('viewers can see applicable checks and their results without revealing unrelated checks', () => {
  const viewer = { readiness: 'other', canRun: false } as const
  const grouped = groupRows([
    { ...viewer, id: 'current', fit: 'applies' },
    { ...viewer, id: 'unrelated', fit: 'other' },
    { ...viewer, id: 'measured', readiness: 'derived' },
  ])
  assert.deepEqual(grouped.view.map((r) => r.id), ['current'])
  assert.deepEqual(grouped.other.map((r) => r.id), ['unrelated'])
  assert.deepEqual(grouped.derived.map((r) => r.id), ['measured'])
  assert.equal(grouped.ready.length, 0)
})

test('installed pack counts follow the filters and count each check backed by the same fairness record', () => {
  const record = {
    systemId: 'credit', systemName: 'Credit model', evidenceId: 'record-42', at: '2026-12-01T10:00:00Z',
    detail: 'Impact ratio 0.92', status: 'passed' as const,
  }
  const results = { status: record.status, systems: [record], latestAt: record.at }
  const check: EvaluationRow = {
    id: 'EV-FAI-01', name: 'Selection-rate parity', pillar: 'EVALUATE', metric: 'Impact ratio', measures: 'Selection rate',
    appliesTo: 'Decision systems', threshold: '>= 0.8', pattern: { id: 'FP-EVA-03', name: 'Fairness' },
    pack: { id: 'PK-FAIRNESS', name: 'Fairness' }, installed: true, engine: 'Engine exists', tests: [], codeLocation: null,
    readiness: 'derived', derivedFrom: 'fairness_test', runnable: false, results,
  }
  const rows: EvaluationRow[] = [
    check,
    { ...check, id: 'EV-FAI-02', name: 'Error rates' },
    { ...check, id: 'EV-FAI-03', readiness: 'input', derivedFrom: null, runnable: true, results: null },
    { ...check, id: 'EV-FAI-04', readiness: 'input', derivedFrom: null, runnable: true, results: null, ways: [w('calls_system'), w('files')] },
    { ...check, id: 'EV-FAI-05', readiness: 'other', derivedFrom: null, runnable: true, results: null },
    { ...check, id: 'EV-FAI-06', results: null },
    { ...check, id: 'EV-FAI-07', derivedFrom: 'monitoring', results: null },
    { ...check, id: 'EV-TST-10', readiness: 'other', derivedFrom: null, runnable: true, results: null },
    { ...check, id: 'EV-SEC-01', pillar: 'SECURE', installed: false, derivedFrom: null, runnable: true, readiness: 'connection', results: null },
  ]
  const filters = { query: '', pillar: 'all', method: 'all', installedOnly: true, systemId: 'credit' }
  const { filtered, counts } = catalogueView(rows, filters)
  assert.deepEqual(counts, { total: 8, runnable: 4, derived: 4, installed: 8, withResults: 2 })
  const g = groupRows(filtered)
  assert.deepEqual([g.ready.length, g.input.length, g.connection.length, g.derived.length, g.other.length], [0, 2, 0, 4, 2])
  assert.equal(Object.values(g).flat().length, counts.total)
  assert.equal(catalogueView(rows, { ...filters, installedOnly: false }).counts.total, 9)
  assert.equal(catalogueView(rows, { ...filters, method: 'derived' }).counts.total, 4)
  assert.equal(catalogueView(rows, { ...filters, pillar: 'SECURE' }).counts.total, 0)
  assert.equal(catalogueView(rows, { ...filters, method: 'runnable', query: ' ev-fai-04 ' }).counts.total, 1)
  assert.equal(catalogueView(rows, { ...filters, systemId: 'another' }).counts.withResults, 0)
  assert.deepEqual(resultsFor(check, 'another'), [])
  assert.deepEqual(resultsFor(check, 'credit'), [record])
  assert.deepEqual(resultsFor(check), [record])
})

test('a run is kept as measured live only when FairMind called the system or read the platform', () => {
  assert.equal(keptAs('calls_system'), 'Measured live')
  assert.equal(keptAs('platform'), 'Measured live')
  assert.equal(keptAs('live_runs'), 'Computed from upload')
  assert.equal(keptAs('files'), 'Computed from upload')
  assert.equal(keptAs('fairmind_data'), 'Computed from FairMind records') // nothing is uploaded
  assert.equal(keptAs('files', true), 'Measured live') // FairMind's own agent answers live
  assert.equal(keptAs('live_runs', true), 'Computed from upload')
  assert.equal(keptAs('live_runs', false, true), 'Measured live') // Explanation quality replays live runs on the connection
})
