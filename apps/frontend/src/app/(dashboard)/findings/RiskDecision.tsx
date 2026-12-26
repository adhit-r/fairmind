import Link from 'next/link'
import { useState } from 'react'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { VStack } from '@astryxdesign/core/Layout'
import { Heading, Text } from '@astryxdesign/core/Text'
import { TextArea } from '@astryxdesign/core/TextArea'
import { TextInput } from '@astryxdesign/core/TextInput'
import { reviewerKey } from '@/astryx/data/needsYou'
import { useSession } from '@/context/SessionContext'
import { evidenceRecordHref } from '@/lib/assurance/evidenceLinks'
import { findingReviewHref } from '@/lib/assurance/evaluationLinks'
import { isOpenRisk, RiskConflict, type Risk, type SubmittedReview, type useRisks } from '@/lib/api/hooks/useRisks'

export function proposalOf(risk: Risk) {
  const pending = risk.metadata?.pendingAcceptance
  const id = pending?.proposalId || pending?.proposedAt
  return risk.status === 'acceptance_pending' && typeof id === 'string' && id && id === id.trim() ? id : undefined
}

function ReviewLink({ href }: { href: string }) {
  const [copied, setCopied] = useState<boolean | null>(null)
  async function copy() {
    try {
      await navigator.clipboard.writeText(new URL(href, window.location.origin).href)
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }
  return <>
    <Button variant="secondary" label="Copy review link" onClick={() => void copy()} />
    <div role="status">
      {copied === true && 'Review link copied.'}
      {copied === false && <Link className="underline" href={href}>Copy this link address to share the request</Link>}
    </div>
  </>
}

function RecordedTime({ at }: { at: string }) {
  if (!Number.isFinite(Date.parse(at))) return null
  return <time dateTime={at}>{new Date(at).toLocaleString()}</time>
}

const methods = {
  tasks: 'All linked remediation tasks were completed',
  acceptance: 'Residual risk accepted after independent review',
  mitigation: 'Mitigation recorded',
  retest: 'Resolved by a passing retest',
}

function Resolution({ risk }: { risk: Risk }) {
  const record = risk.metadata?.resolution
  return (
    <VStack gap={2}>
      <Heading level={3}>How this finding closed</Heading>
      {record && Object.hasOwn(methods, record.method) ? <>
        <Text weight="semibold">{methods[record.method]}</Text>
        <Text color="secondary"><RecordedTime at={record.at} /></Text>
        {record.method === 'tasks' && <Text color="secondary">Task completion alone does not establish a passing retest. New or reopened linked work reopens this finding.</Text>}
        {record.proposedBy && <Text>Proposed by {record.proposedBy}</Text>}
        {record.decidedBy && <Text>{record.method === 'acceptance' ? 'Approved' : 'Recorded'} by {record.decidedBy}</Text>}
        {record.owner && <Text>Risk owner · {record.owner}</Text>}
        {record.rationale && <p className="fm-fnd-prose">{record.rationale}</p>}
        {record.proposalId && <small>Request <code>{record.proposalId}</code></small>}
        {risk.systemId && record.evidenceId &&
          <Link className="underline" href={evidenceRecordHref(risk.systemId, record.evidenceId)}>
            {record.method === 'retest' ? 'View passing evidence' : 'View decision evidence'}
          </Link>}
      </> : <Text color="secondary">This record does not identify the closing action. Check the evidence before relying on its status.</Text>}
    </VStack>
  )
}

export function RiskDecision({ risk, orgId, writable, retired, treat, settle, onChanged, onRefresh }: {
  risk: Risk
  orgId: string
  writable: boolean
  retired: boolean
  treat: ReturnType<typeof useRisks>['treatRisk']
  settle: ReturnType<typeof useRisks>['settleAcceptance']
  onChanged: (message: string, submitted?: SubmittedReview) => void
  onRefresh: () => void
}) {
  const { user } = useSession()
  const [mode, setMode] = useState<'accepted' | 'mitigated' | null>(null)
  const [reason, setReason] = useState('')
  const [owner, setOwner] = useState('')
  const [problem, setProblem] = useState('')
  const [conflict, setConflict] = useState(false)
  const [saving, setSaving] = useState(false)
  const pending = risk.status === 'acceptance_pending' ? risk.metadata?.pendingAcceptance : undefined
  const needsMitigation = risk.violationTasks?.some((task) => !task.resolved)
  const proposalId = proposalOf(risk)
  const proposer = reviewerKey(pending?.proposedById)
  const canApprove = proposer && user?.id && proposer !== reviewerKey(user.id)
  if (!isOpenRisk(risk)) return <Resolution risk={risk} />
  if (!risk.systemId || (!writable && !pending)) return null

  async function record(action: () => Promise<SubmittedReview | void>, message: string) {
    if (saving) return
    setSaving(true)
    setProblem('')
    try {
      const submitted = await action()
      onChanged(message, submitted || undefined)
    } catch (err) {
      if (err instanceof RiskConflict) setConflict(true)
      setProblem(err instanceof Error ? err.message : 'Unable to record this decision. Reload the finding and try again.')
    } finally {
      setSaving(false)
    }
  }

  if (conflict) return <Banner status="warning" title="This risk review has changed"
    description="Review the current finding before taking another action."
    endContent={<Button label="Reload finding" onClick={onRefresh} />} />

  return (
    <VStack gap={2}>
      <Heading level={3}>Risk decision</Heading>
      {!retired && needsMitigation && <Text color="secondary">A linked compliance violation is still open. Mitigate this finding before verifying the violation.</Text>}
      {problem && <Banner status="error" title="Decision could not be saved" description={problem} />}
      {pending && <>
        <Text>Proposed by {pending.proposedBy}{pending.owner && ` · Owner ${pending.owner}`}</Text>
        {pending.proposedAt && <Text color="secondary"><RecordedTime at={pending.proposedAt} /></Text>}
        <p className="fm-fnd-prose">{pending.rationale}</p>
        {!retired && proposalId && risk.updatedAt && <ReviewLink href={findingReviewHref({
          systemId: risk.systemId, findingId: risk.id, proposalId, orgId, updatedAt: risk.updatedAt,
        })} />}
      </>}
      {retired ? (
        <Text color="secondary">This request is read-only because the system is retired.</Text>
      ) : risk.status === 'acceptance_pending' && !proposalId ? (
        <Text color="secondary">Proposal details are unavailable. Reload the finding before deciding.</Text>
      ) : !writable ? (
        <Text color="secondary">You can read this request. A different reviewer with write access must decide it.</Text>
      ) : mode ? <>
        <Text color="secondary">{mode === 'accepted'
          ? 'Explain the remaining risk. Another reviewer must approve acceptance.'
          : 'Describe the change and how you verified it. Confirming closes this finding and records your reason.'}</Text>
        {proposalId && <Text color="secondary">Mitigation will also end the pending acceptance request.</Text>}
        <TextArea label="Decision reason" value={reason} onChange={setReason} rows={3} isRequired />
        <TextInput label="Risk owner (optional)" value={owner} onChange={setOwner} />
        {(reason.trim().length > 2000 || owner.trim().length > 200) && <Text>Use up to 2,000 characters for the reason and 200 for the owner.</Text>}
        <Button label={mode === 'accepted' ? 'Request independent approval' : 'Confirm mitigation'}
          isDisabled={saving || !reason.trim() || reason.trim().length > 2000 || owner.trim().length > 200}
          onClick={() => void record(() => treat(risk, {
            status: mode, rationale: reason.trim(), owner: owner.trim() || null, proposalId,
          }), mode === 'accepted' ? 'Acceptance requested. The finding stays open until a second person approves.' : 'Mitigation recorded.')} />
        <Button label="Cancel" variant="ghost" isDisabled={saving} onClick={() => { setMode(null); setProblem(''); setReason(''); setOwner('') }} />
      </> : proposalId ? <>
        {!needsMitigation && (canApprove
          ? <Button label="Approve acceptance" isDisabled={saving} onClick={() => void record(() => settle(risk, 'approve', proposalId), 'Risk acceptance approved.')} />
          : <Text color="secondary">{proposer
            ? 'A different reviewer must approve this request. The finding stays open until then.'
            : 'The proposer could not be identified. Withdraw this request and submit a new one.'}</Text>)}
        <Button label="Withdraw request" variant="secondary" isDisabled={saving} onClick={() => void record(() => settle(risk, 'withdraw', proposalId), 'Acceptance request withdrawn.')} />
        <Button label="Mitigate instead" variant="ghost" isDisabled={saving} onClick={() => setMode('mitigated')} />
      </> : <>
        <Button label="Record mitigation" variant="secondary" onClick={() => setMode('mitigated')} />
        {!needsMitigation && <Button label="Propose acceptance" variant="secondary" onClick={() => setMode('accepted')} />}
      </>}
    </VStack>
  )
}
