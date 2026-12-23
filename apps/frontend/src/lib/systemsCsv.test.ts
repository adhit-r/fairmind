import assert from 'node:assert/strict'
import test from 'node:test'

import { parseCsv } from './csvRows'
import { readSystemsCsv, SYSTEMS_CSV_TEMPLATE } from './systemsCsv'

test('reads valid rows and reports bad ones by line', () => {
  const { rows, problems } = readSystemsCsv(
    'Name,Owner,Risk Tier,Stage\nCredit scorer,Risk team,HIGH,\n,x,low,onboard\nChat helper,,medium,launch\nCredit scorer,y,low,assess\nFraud ranker,Ops,critical,operate\n',
  )
  assert.deepEqual(rows.map((r) => [r.name, r.riskTier, r.stage, r.line]), [
    ['Credit scorer', 'high', 'onboard', 2],
    ['Fraud ranker', 'critical', 'operate', 6],
  ])
  assert.deepEqual(problems.map((p) => p.line), [3, 4, 5])
})

test('an empty file is one problem, not zero rows silently', () => {
  assert.equal(readSystemsCsv('').problems.length, 1)
})

test('preserves identifiers, version text, and distinct numeric-looking system names', () => {
  const { rows, problems } = readSystemsCsv(
    SYSTEMS_CSV_TEMPLATE + '001,00045,low,assess,003,1.10\n1,Ops,critical,,1e3,9007199254740993',
  )
  assert.deepEqual(problems, [])
  assert.deepEqual(rows, [
    { line: 2, name: '001', owner: '00045', riskTier: 'low', stage: 'assess', businessLine: '003', version: '1.10' },
    { line: 3, name: '1', owner: 'Ops', riskTier: 'critical', stage: 'onboard', businessLine: '1e3', version: '9007199254740993' },
  ])
})

test('keeps the existing aliases and counts actual source lines across blank and multiline records', () => {
  const { rows, problems } = readSystemsCsv(
    '\uFEFF"System Name",System Owner,Risk,Lifecycle Stage,Line\r\n\r\n"Tax, ""UK""",Ops,HIGH,Operate,"First\r\nSecond"\r\n,Ops,low,,\r\n\r\nValid,Ops,low,,',
  )
  assert.deepEqual(problems.map(p => p.line), [5])
  assert.deepEqual(rows.map(r => [r.line, r.name, r.owner, r.stage, r.businessLine]), [
    [3, 'Tax, "UK"', 'Ops', 'operate', 'First\r\nSecond'],
    [7, 'Valid', 'Ops', 'onboard', undefined],
  ])
})

test('requires a clear header and at least one record', () => {
  for (const [input, message] of [
    ['name,risk_tier,risk tier\nScorer,low,high', /risk_tier.*once/i],
    ['name,system,tier\nScorer,Other,low', /name.*once/i],
    ['name,,tier\nScorer,,low', /empty.*column/i],
    ['name,owner\nScorer,Ops', /risk_tier/i],
    ['owner,tier\nOps,low', /name/i],
    ['"name,risk_tier\nScorer,high', /quote/i],
    [SYSTEMS_CSV_TEMPLATE, /no data rows/i],
  ] as const) {
    const result = readSystemsCsv(input)
    assert.equal(result.rows.length, 0)
    assert.equal(result.problems.length, 1)
    assert.equal(result.problems[0].line, 1)
    assert.match(result.problems[0].message, message)
  }
})

test('reports malformed records without shifting cells onto another system', () => {
  const { rows, problems } = readSystemsCsv(
    'name,tier\nA,low,extra\nToo short\n"Name"rest,low\nBad"quote,low\nGood,high\n"Last,low',
  )
  assert.deepEqual(rows.map(r => r.name), ['Good'])
  assert.deepEqual(problems.map(p => p.line), [2, 3, 4, 5, 7])
  for (const p of problems.slice(0, 2)) assert.match(p.message, /columns/i)
  for (const p of problems.slice(2)) assert.match(p.message, /quote/i)
})

test('allows 1,000 data rows and rejects the entire file if any more would be dropped', () => {
  const text = 'name,risk_tier\n' + Array.from({ length: 1000 }, (_, i) => `System ${i},low\n`).join('')
  assert.equal(readSystemsCsv(text).rows.length, 1000)
  const overflow = readSystemsCsv(text + 'Last,low')
  assert.equal(overflow.rows.length, 0)
  assert.equal(overflow.problems.length, 1)
  assert.equal(overflow.problems[0].line, 1002)
  assert.match(overflow.problems[0].message, /split.*1,000/i)
})

test('the general CSV reader still returns numeric values and reports truncation', () => {
  assert.deepEqual(parseCsv('name,value\n"Sales, US",001.10\nTax,2', 1), {
    header: ['name', 'value'], rows: [{ name: 'Sales, US', value: 1.1 }], truncated: true,
  })
})
