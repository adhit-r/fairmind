import assert from 'node:assert/strict'
import { test } from 'node:test'
import { frameworkCapabilities } from './capabilities'

test('framework scope, mapping and report assignment use distinct live catalogues', () => {
  const mapped = new Set(['ISO42001', 'EUAIA'])
  const reports = new Set(['iso-42001', 'aiuc-1', 'oecd-ai'])
  assert.equal(frameworkCapabilities('ISO42001', mapped, reports), 'Scope review · Clause mapping and audit export · System reports after assignment')
  assert.equal(frameworkCapabilities('AIUC1', mapped, reports), 'Scope review · No clause mapping or audit export · System reports after assignment')
  assert.match(frameworkCapabilities('OECDAI', mapped, reports), /System reports after assignment/)
  assert.match(frameworkCapabilities('EUAIA', mapped, reports), /Clause mapping and audit export · No system reporting/)
})

test('failed capability reads remain unknown', () => {
  assert.equal(frameworkCapabilities('ISO42001', null, null), 'Scope review · Mapping and audit export unknown · System reporting unknown')
})
