'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { IconLockCheck } from '@tabler/icons-react'

import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { useOrg } from '@/context/OrgContext'
import { useAIGovernance } from '@/lib/api/hooks/useAIGovernance'

/** Whether the signed-in person may request and record release decisions in this organization. */
export function useCanDecide() {
  const { selectedOrg } = useOrg()
  return selectedOrg?.role === 'admin'
    || selectedOrg?.role === 'owner'
    || selectedOrg?.permissions?.includes('model:write') === true
}

/** Persisted approval request and reviewer decision for one AI system. */
export function ApprovalDecision({ systemId, systemOwner, onRequested }: { systemId: string; systemOwner: string; onRequested?: (requestId: string) => void }) {
  const canDecide = useCanDecide()
  const {
    approvalLoading,
    getSystemApproval,
    requestSystemApproval,
    decideApprovalRequest,
  } = useAIGovernance()
  type ApprovalState = Awaited<ReturnType<typeof getSystemApproval>>
  const approvalRequestIdRef = useRef(0)
  const approvalSystemIdRef = useRef(systemId)
  approvalSystemIdRef.current = systemId
  const [approvalSnapshot, setApprovalSnapshot] = useState<{
    systemId: string
    state: ApprovalState | null
    loading: boolean
    error: string | null
  }>({ systemId, state: null, loading: true, error: null })
  const approvalState = approvalSnapshot.systemId === systemId ? approvalSnapshot.state : null
  const approvalError = approvalSnapshot.systemId === systemId ? approvalSnapshot.error : null
  const approvalScopeLoading = approvalSnapshot.systemId !== systemId || approvalSnapshot.loading

  const loadApproval = useCallback(async (id: string) => {
    const requestId = ++approvalRequestIdRef.current
    setApprovalSnapshot({ systemId: id, state: null, loading: true, error: null })
    try {
      const state = await getSystemApproval(id)
      if (requestId === approvalRequestIdRef.current && approvalSystemIdRef.current === id) {
        setApprovalSnapshot({ systemId: id, state, loading: false, error: null })
      }
    } catch (reason) {
      if (requestId === approvalRequestIdRef.current && approvalSystemIdRef.current === id) {
        setApprovalSnapshot({
          systemId: id,
          state: null,
          loading: false,
          error: reason instanceof Error ? reason.message : 'Approval state unavailable',
        })
      }
    }
  }, [getSystemApproval])

  useEffect(() => {
    void loadApproval(systemId)
  }, [loadApproval, systemId])

  const decideApproval = async (decision: 'approved' | 'rejected') => {
    const requestId = approvalState?.request?.id
    if (!requestId || approvalSnapshot.systemId !== systemId || approvalSnapshot.loading) return
    const actionId = ++approvalRequestIdRef.current
    setApprovalSnapshot((current) => ({ ...current, loading: true, error: null }))
    try {
      await decideApprovalRequest(
        requestId,
        decision,
        decision === 'approved'
          ? 'Approved after assurance review.'
          : 'Rejected pending assurance blockers.',
        systemOwner,
      )
      if (actionId === approvalRequestIdRef.current && approvalSystemIdRef.current === systemId) {
        await loadApproval(systemId)
      }
    } catch (reason) {
      if (actionId === approvalRequestIdRef.current && approvalSystemIdRef.current === systemId) {
        setApprovalSnapshot((current) => ({
          ...current,
          loading: false,
          error: reason instanceof Error ? reason.message : 'Approval decision failed',
        }))
      }
    }
  }

  const submitApproval = async () => {
    if (approvalSnapshot.systemId !== systemId || approvalSnapshot.loading) return
    const actionId = ++approvalRequestIdRef.current
    setApprovalSnapshot((current) => ({ ...current, loading: true, error: null }))
    try {
      const state = await requestSystemApproval(systemId, systemOwner)
      if (actionId === approvalRequestIdRef.current && approvalSystemIdRef.current === systemId) {
        setApprovalSnapshot({ systemId, state, loading: false, error: null })
        if (state.request?.id) onRequested?.(state.request.id)
      }
    } catch (reason) {
      if (actionId === approvalRequestIdRef.current && approvalSystemIdRef.current === systemId) {
        setApprovalSnapshot((current) => ({
          ...current,
          loading: false,
          error: reason instanceof Error ? reason.message : 'Approval request failed',
        }))
      }
    }
  }

  return (
    <section aria-label="Approval decision" className="border border-[var(--fm-line)] bg-white">
      <div className="flex items-center gap-3 border-b border-[var(--fm-line)] bg-[var(--fm-bg)] px-4 py-3">
        <IconLockCheck aria-hidden="true" />
        <div>
          <h3 className="font-semibold">Approval Decision</h3>
          <p className="mt-1 text-xs text-[var(--fm-ink2)]">Persisted request and reviewer decision for this AI system.</p>
        </div>
      </div>
      <div className="space-y-4 p-5">
        {approvalScopeLoading ? (
          <div aria-label="Loading approval decision" className="space-y-2">
            <Skeleton className="h-4 w-28" />
            <Skeleton className="h-9 w-44" />
          </div>
        ) : <div>
          <p className="text-xs font-semibold uppercase tracking-[0.1em] text-[var(--fm-ink2)]">Current state</p>
          <p className="mt-1 text-2xl font-semibold">
            {approvalState?.request?.status
              ? `${approvalState.request.status[0].toUpperCase()}${approvalState.request.status.slice(1)}`
              : 'Not submitted'}
          </p>
          {approvalState?.decisions?.at(-1) ? (
            <p className="mt-2 text-sm font-bold">Latest decision: <span className="capitalize">{approvalState.decisions.at(-1)?.decision}</span>. {approvalState.decisions.at(-1)?.notes || 'No decision rationale recorded.'}</p>
          ) : null}
        </div>}
        {approvalError ? <p role="alert" className="border border-[#D83A2E] bg-[#FFF0ED] p-3 text-sm font-bold">{approvalError}</p> : null}
        {!approvalScopeLoading && canDecide && approvalState?.request?.status === 'pending' ? (
          <div className="grid gap-3 sm:grid-cols-2">
            <Button
              type="button"
              disabled={approvalLoading || approvalSnapshot.loading}
              onClick={() => void decideApproval('approved')}
              className="border border-[var(--fm-line)] bg-[oklch(0.60_0.13_163)] font-semibold text-[var(--fm-ink)]"
            >
              Approve request
            </Button>
            <Button
              type="button"
              variant="neutral"
              disabled={approvalLoading || approvalSnapshot.loading}
              onClick={() => void decideApproval('rejected')}
              className="border border-[var(--fm-line)] bg-[#FFF0ED] font-semibold"
            >
              Reject request
            </Button>
          </div>
        ) : !approvalScopeLoading && canDecide && approvalState?.request?.status === 'rejected' ? (
          <Button
            type="button"
            disabled={approvalLoading || approvalSnapshot.loading}
            onClick={() => void submitApproval()}
            className="border border-[var(--fm-line)] bg-[var(--fm-ink)] font-semibold text-white"
          >
            Request a new decision
          </Button>
        ) : !approvalScopeLoading && !canDecide ? (
          <p className="text-sm font-bold text-[var(--fm-ink2)]">Read-only access. Approval actions require organization mutation permission.</p>
        ) : null}
      </div>
    </section>
  )
}
