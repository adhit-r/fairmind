'use client'

import { useState } from 'react'
import { usePathname, useSearchParams } from 'next/navigation'
import { recordParam } from '@/lib/assurance/evaluationLinks'
import { replaceReviewParams } from '@/lib/assurance/reviewLinks'
import { useSession } from '@/context/SessionContext'
import { useOrg } from '@/context/OrgContext'
import { useNeedsYou } from '@/astryx/data/needsYou'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { HStack, VStack } from '@astryxdesign/core/Layout'
import { Text } from '@astryxdesign/core/Text'
import { TextArea } from '@astryxdesign/core/TextArea'
import { useCanDecide } from '@/astryx/data/approvals'
import { decisionsFor, GATE_KINDS, usePackActions, useRun, type Decision, type MutationResult, type Run } from '@/lib/api/hooks/usePacks'

export const DECISION_LABEL: Record<Decision, string> = { approve: 'Approve', request_changes: 'Request changes', reject: 'Reject' }

// Both run pages must keep a link to an older request from opening its replacement.
export function useWorkflowRun(runId: string, onChanged?: () => void) {
  const run = useRun(runId)
  const { waiting } = useNeedsYou()
  const refresh = () => {
    run.reload()
    waiting.reload()
    onChanged?.()
  }
  const selected = recordParam(useSearchParams(), 'approval')
  const path = usePathname()
  const openCurrent = () => {
    const live = new URL(window.location.href)
    if (selected !== undefined && path === live.pathname && selected === recordParam(live.searchParams, 'approval')) {
      replaceReviewParams({ approval: undefined })
    }
    refresh()
  }
  const stale = selected !== undefined && (!selected || run.data?.waitingFor !== 'approval' || selected !== run.data.approvalRequestId)
  return { run, waiting, refresh, stale, openCurrent }
}

export function ReplacedRequest({ onOpen }: { onOpen: () => void }) {
  return <Banner status="warning" title="This workflow request is no longer pending."
    description="Open the run again to review its current step."
    endContent={<Button label="Open current run" size="sm" onClick={onOpen} />} />
}

export function WorkflowTarget({ systemId }: { systemId: string | null }) {
  const { records } = useNeedsYou()
  const { selectedOrg } = useOrg()
  const name = systemId ? records?.find(system => system.id === systemId)?.name ?? systemId : 'Organisation-wide'
  return <Text weight="semibold">{selectedOrg?.name} · {name}</Text>
}

type ReviewIssue = 'changed' | 'unconfirmed'

export function RunChanged({ onReload, queue = false, issue = 'changed' }: {
  onReload: () => void; queue?: boolean; issue?: ReviewIssue
}) {
  const uncertain = issue === 'unconfirmed'
  return (
    <Banner status="warning" title={uncertain ? 'Could not confirm the result' : 'Review the latest workflow step'}
      description={uncertain
        ? 'Your submission may have been recorded. Check the latest workflow before trying again.'
        : 'The selected step could not be confirmed. Reload and check the latest work before continuing.'}
      endContent={<Button size="sm" variant="secondary" label={queue ? 'Refresh queue' : 'Reload run'} onClick={onReload} />}
    />
  )
}

// A timeout can arrive after the server commits. Require a fresh read before another write.
export function useWorkflowWrite<Action extends string>(runId: string, onAccepted: () => void) {
  const [busy, setBusy] = useState<Action | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [issue, setIssue] = useState<ReviewIssue>()
  async function submit(action: Action, write: () => Promise<MutationResult<Run>>) {
    setBusy(action)
    setFailure(null)
    const { status, data, error } = await write()
    if (!error && data?.id === runId) return onAccepted()
    if (status === 409) return setIssue('changed')
    if (!status || status < 400 || status === 408 || status >= 500) return setIssue('unconfirmed')
    setBusy(null)
    setFailure(error || 'The server declined this submission.')
  }
  return { busy, failure, issue, submit, clearFailure: () => setFailure(null) }
}

type ReviewProps = {
  run: Run
  onAccepted: () => void
  onReload: () => void
  queue?: boolean
}

export function WorkflowReview(props: ReviewProps) {
  const { run, onReload, queue } = props
  const current = run.steps.find(step => step.id === run.currentStep)
  const event = run.events.at(-1)
  const requestId = run.approvalRequestId
  if (!current || !GATE_KINDS.includes(current.kind) || !run.chainValid ||
      run.status !== 'waiting' || run.waitingFor !== 'approval' || run.approval?.status !== 'pending' ||
      !requestId || event?.kind !== 'gate.opened' || event.stepId !== current.id || event.payload?.approvalRequestId !== requestId) {
    return <RunChanged onReload={onReload} queue={queue} />
  }
  return <DecisionForm key={requestId} {...props} requestId={requestId} choices={decisionsFor(current)} />
}

// Key by the approval request, since asking for changes can reopen the very same gate.
function DecisionForm({ run, requestId, choices, onAccepted, onReload, queue }: ReviewProps & {
  requestId: string; choices: Decision[]
}) {
  const { decideRun } = usePackActions()
  const canDecide = useCanDecide()
  const me = useSession().user?.id
  const [notes, setNotes] = useState('')
  const { busy, failure, issue, submit } = useWorkflowWrite<Decision>(run.id, onAccepted)
  const proposal = run.events.findLast(e => e.kind === 'step.completed' && typeof e.payload?.summary === 'string')
  const { summary, route, externalReference } = proposal?.payload ?? {}

  const decide = (decision: Decision) => submit(decision, () =>
    decideRun({ runId: run.id, requestId }, decision, notes.trim() || undefined))

  if (issue) return <RunChanged issue={issue} onReload={onReload} queue={queue} />
  return (
    <VStack gap={3}>
      <div className="grid gap-1 [overflow-wrap:anywhere]">
        <WorkflowTarget systemId={run.systemId} />
        <Text type="supporting" color="secondary">Request {requestId}</Text>
        {typeof summary === 'string' ? (
          <>
            <Text weight="semibold">Latest submitted output</Text>
            <p className="whitespace-pre-wrap text-sm">{summary}</p>
            {typeof route === 'string' && <Text type="supporting">Selected branch · {route}</Text>}
            {typeof externalReference === 'string' && <Text type="supporting">External record supplied by reviewer · {externalReference}</Text>}
          </>
        ) : <Text color="secondary">No step output has been submitted.</Text>}
      </div>
      {run.proposalBy && run.proposalBy !== me && (
        <Text type="supporting">Proposal recorded by {run.proposalBy === 'agent' ? 'the agent' : 'another person'}.</Text>
      )}
      {canDecide && me && run.proposalBy === me && (
        <Banner status="warning" title="You recorded this proposal."
          description="Check whether your workflow requires another reviewer. If you decide, the ledger will mark this as a self-review." />
      )}
      {!canDecide ? <Text color="secondary">You have read-only access to this decision.</Text>
        : !choices.length ? <Text color="secondary">This step offers no decision options.</Text> : (
          <>
            <TextArea label="Notes (optional)" value={notes} onChange={setNotes} rows={3} isDisabled={busy !== null} />
            {failure && <Banner status="error" title="Decision not recorded" description={failure} />}
            <HStack gap={2} wrap="wrap">
              {choices.map((d, i) => (
                <Button key={d} label={DECISION_LABEL[d]} variant={i === 0 ? 'primary' : 'secondary'} size="sm"
                  isLoading={busy === d} isDisabled={busy !== null} onClick={() => void decide(d)} />
              ))}
            </HStack>
          </>
        )}
    </VStack>
  )
}
