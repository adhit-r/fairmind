import assert from 'node:assert/strict'
import test from 'node:test'
import { gateCheckLabel, gateCheckSummary, releaseSummary } from './releaseReadiness'

test('the effective gate and the human decision are independent', () => {
  const ready = { verdict: 'go' }
  assert.equal(releaseSummary(ready), 'Evidence ready · Approval status unavailable')
  assert.equal(releaseSummary({ ...ready, approvalStatus: 'not_requested' }), 'Evidence ready · Approval not requested')
  assert.equal(releaseSummary({ ...ready, approvalStatus: 'pending' }), 'Evidence ready · Awaiting reviewer')
  assert.equal(releaseSummary({ verdict: 'conditional_go', approvalStatus: 'approved' }), 'Conditions apply · Approval recorded')
  const replacement = { verdict: 'no_go', reviewVerdict: 'go', approvalStatus: 'pending' }
  assert.equal(releaseSummary(replacement), 'Release blocked · Awaiting reviewer')
  assert.equal(releaseSummary({ ...replacement, approvalStatus: 'rejected' }), 'Release blocked · Request rejected')
  assert.equal(releaseSummary({ ...ready, retired: true, approvalStatus: 'approved' }), 'Retired · Release blocked · Historical approval')
  assert.equal(releaseSummary({ verdict: null, approvalStatus: 'unknown' }), 'No verdict recorded · Approval status unavailable')
})

test('only passing measurements count as measured and missing provenance stays unknown', () => {
  const measured = { state: 'proven', evidenceClass: 'measured' }
  assert.equal(gateCheckSummary([
    measured, { ...measured, evidenceClass: 'computed_from_upload' },
    { state: 'attested', evidenceClass: 'manual' }, { state: 'attested', evidenceClass: 'manual' },
    { ...measured, evidenceClass: 'tool_estimated' }, { ...measured, fails: true },
    { state: 'open', stale: true }, { state: 'open' },
  ]), '2 measured · 2 attested · 1 tool estimate · 1 failing · 1 out of date · 1 open')
  assert.equal(gateCheckLabel({ ...measured, state: 'attested' }), 'Measured (limited confidence)')
  assert.equal(gateCheckLabel({ state: 'proven' }), 'Source unavailable')
  assert.equal(gateCheckLabel({ state: 'attested' }), 'Source unavailable')
  assert.equal(gateCheckLabel({ state: 'attested', evidenceClass: 'unknown' }), 'Source unavailable')
  assert.equal(gateCheckSummary([]), 'No checks recorded')
})
