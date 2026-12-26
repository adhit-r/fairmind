'use client'

import { createContext, useCallback, useContext, useMemo, type ReactNode } from 'react'
import { useOrg } from '@/context/OrgContext'
import { useSession } from '@/context/SessionContext'
import { API_ENDPOINTS } from '@/lib/api/endpoints'
import { needsSecondReview } from '@/lib/api/hooks/useApplicability'
import { useOrgResource, useWaitingRuns, type Resource } from '@/lib/api/hooks/usePacks'
import { usePlan } from '@/lib/api/hooks/usePlan'
import { usePolicyResource, type Policy, type PolicyAlert } from '@/lib/api/hooks/usePolicies'
import { useSystemContext } from '@/components/workflow/SystemContext'
import { findingReviewHref } from '@/lib/assurance/evaluationLinks'
import { useCanDecide, useApprovalRequests } from '@/astryx/data/approvals'
import { useReviewUpdates, useReviewRevalidation } from './reviewUpdates'
import type { ReleaseReview } from '@/lib/assurance/reviewLinks'
import { useMyAuditWork } from '@/lib/api/hooks/useInternalAudit'
import { useTasks } from '@/lib/api/hooks/useTasks'
import type { SystemRecord } from '@/lib/api/hooks/useSystemFile'

export type Kind = 'risk' | 'approval' | 'run' | 'task' | 'plan' | 'tier' | 'ack' | 'policy' | 'alert' | 'audit'
export const KIND: Record<Kind, { label: string; color: 'orange' | 'blue' | 'green' | 'red' | 'gray' }> = {
  approval: { label: 'Release approval', color: 'orange' },
  risk: { label: 'Risk acceptance', color: 'orange' },
  run: { label: 'Workflow run', color: 'blue' },
  task: { label: 'Task', color: 'gray' },
  plan: { label: 'Plan task', color: 'gray' },
  tier: { label: 'Tier sign-off', color: 'orange' },
  ack: { label: 'Read a policy', color: 'green' },
  policy: { label: 'Policy approval', color: 'orange' },
  alert: { label: 'Policy alert', color: 'red' },
  audit: { label: 'Internal audit', color: 'blue' },
}

export interface Item {
  id: string
  kind: Kind
  title: string
  detail: string
  who: string
  href?: string
  release?: ReleaseReview
  workflow?: { runId: string; requestId: string | null }
  /** What the primary button does; absent when the row is a link only. */
  cta?: string
}

interface NeedsYou {
  waiting: ReturnType<typeof useWaitingRuns>
  refreshRegister: () => void
  approvals: ReturnType<typeof useApprovalRequests>
  pendingBySystem: ReadonlyMap<string, string>
  items: Item[]
  reportAssignments: Resource<ReviewAssignment[]>
  total: number | undefined
  loading: boolean
  errors: string[]
  reload: () => void
  records: SystemRecord[] | null
}

type ReviewAssignment = {
  title: string
  systemName: string
  run: {
    id: string; systemId: string; definitionId: string; dateFrom: string; dateTo: string
    status: 'ready'; reviewState: 'awaiting_review'; reviewer: { id: string }
  }
}

const textPresent = (value: unknown): value is string => typeof value === 'string' && value.trim().length > 0
const calendarDay = /^\d{4}-\d{2}-\d{2}$/
const uuid = /^(?:[\da-f]{32}|[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12})$/i
export const reviewerKey = (id?: string) => typeof id === 'string' && uuid.test(id) ? id.replace(/-/g, '').toLowerCase() : id

function assignedReport(row: ReviewAssignment | null, userId?: string) {
  const run = row?.run
  return Boolean(row && run && userId && reviewerKey(run.reviewer?.id) === reviewerKey(userId) && run.status === 'ready' && run.reviewState === 'awaiting_review'
    && textPresent(row.title) && textPresent(row.systemName) && textPresent(run.id) && textPresent(run.definitionId) && textPresent(run.systemId)
    && typeof run.dateFrom === 'string' && typeof run.dateTo === 'string' && calendarDay.test(run.dateFrom) && calendarDay.test(run.dateTo)
    && Number.isFinite(Date.parse(run.dateFrom)) && Number.isFinite(Date.parse(run.dateTo)) && run.dateFrom <= run.dateTo)
}

const Ctx = createContext<NeedsYou | null>(null)

/**
 * Everything that waits on a person, built once for the dashboard: the Needs you
 * page lists it and the menu counts it, so the two always agree, and acting on
 * the page reloads the count too.
 */
export function NeedsYouProvider({ children }: { children: ReactNode }) {
  const { user } = useSession()
  return <NeedsYouScope key={user?.id} userId={user?.id}>{children}</NeedsYouScope>
}

function NeedsYouScope({ children, userId }: { children: ReactNode; userId?: string }) {
  const { selectedOrg } = useOrg()
  const orgId = selectedOrg?.id ?? null
  const approvals = useApprovalRequests()
  const canDecide = useCanDecide()
  const { records, loading: systemsLoading, error: systemsError, refreshSystems } = useSystemContext()
  const { reload: reloadApprovals } = approvals
  const refreshRegister = useCallback(() => {
    reloadApprovals()
    void refreshSystems()
  }, [reloadApprovals, refreshSystems])
  useReviewUpdates(refreshRegister)
  useReviewRevalidation(orgId, approvals.data)
  const waiting = useWaitingRuns()
  const plan = usePlan()
  const policies = usePolicyResource<Policy[]>(orgId, '')
  const alerts = usePolicyResource<PolicyAlert[]>(orgId, '/alerts')
  const audits = useMyAuditWork()
  const assignments = useOrgResource<ReviewAssignment[]>(userId ? API_ENDPOINTS.aiGovernance.systemAssuranceReviewAssignments : null)
  const myTasks = useTasks({ mine: true, status: 'open' })

  const value = useMemo<NeedsYou>(() => {
    const errors: string[] = []
    function itemsFrom<T>(name: string, data: T[] | null | undefined, error: string | null, loading: boolean): T[] {
      if (error || (!loading && !Array.isArray(data))) errors.push(`${name}: ${error || 'Incomplete response'}`)
      return !error && Array.isArray(data) ? data : []
    }
    const systemRows = itemsFrom('System register', records, systemsError, systemsLoading)
    const names = new Map(systemRows.map((s) => [s.id, s.name]))
    const planLoading = !plan.data && !plan.error
    const tasks = plan.data?.status === 'discovery' ? [] : plan.data?.tasks
    const out: Item[] = []
    const requests = itemsFrom('Release approvals', approvals.data, approvals.error, approvals.loading)
    // The register is newest first. Only the current request of an active system can be reviewed.
    const unseenActiveSystemIds = new Set(systemRows.filter(s => (s.lifecycleSummary?.stage || s.lifecycleStage) !== 'retired').map(s => s.id))
    const pendingBySystem = new Map<string, string>()
    for (const r of requests) {
      if (!unseenActiveSystemIds.has(r.entity_id)) continue
      unseenActiveSystemIds.delete(r.entity_id)
      if (r.status === 'pending') pendingBySystem.set(r.entity_id, r.id)
    }
    for (const r of requests) {
      if (pendingBySystem.get(r.entity_id) !== r.id) continue
      out.push({ id: `approval:${r.id}`, kind: 'approval', title: `Release decision for ${names.get(r.entity_id) ?? 'a system'}`, detail: 'Waiting for a reviewer to approve or reject the release.', who: r.requested_by ? `Requested by ${r.requested_by}` : 'Requested', cta: 'Review', release: { systemId: r.entity_id, requestId: r.id } })
    }
    for (const run of itemsFrom('Workflow runs', waiting.data, waiting.error, waiting.loading)) {
      const approval = run.waitingFor === 'approval'
      out.push({
        id: approval ? `run:${run.id}:${run.approvalRequestId}` : `run:${run.id}`,
        kind: 'run', title: run.workflowName, who: run.systemId ? names.get(run.systemId) ?? run.systemId : 'Workflow run',
        detail: approval ? 'Waiting for a decision.' : 'Waiting for your input.',
        href: approval && run.approvalRequestId
          ? `/runs?${new URLSearchParams({ run: run.id, approval: run.approvalRequestId })}`
          : `/runs?run=${encodeURIComponent(run.id)}`,
        cta: approval ? 'Decide' : 'Open run',
        workflow: approval ? { runId: run.id, requestId: run.approvalRequestId } : undefined,
      })
    }
    for (const t of itemsFrom('Tasks', myTasks.data?.tasks, myTasks.error, myTasks.loading)) {
      out.push({ id: `task:${t.id}`, kind: 'task', title: t.title, detail: [t.subject.label, t.dueDate ? `Due ${t.dueDate}` : 'No due date'].filter(Boolean).join(' · '), who: 'Assigned to you', href: `/plan?task=${encodeURIComponent(t.id)}`, cta: 'Open' })
    }
    for (const t of itemsFrom('Plan tasks', tasks, plan.error, planLoading)) {
      if (t.state !== 'needs_you' && t.state !== 'review') continue
      out.push({ id: `plan:${t.key}`, kind: 'plan', title: t.title, detail: t.state === 'review' ? 'An agent finished this; it waits for your review.' : 'This task needs a person.', who: t.owner ? `Owner ${t.owner}` : 'No owner yet', href: '/plan', cta: 'Open team tasks' })
    }
    for (const s of systemRows) {
      if (orgId && canDecide && userId && (s.lifecycleSummary?.stage || s.lifecycleStage) !== 'retired') {
        for (const review of s.pendingRiskReviews ?? []) {
          if (!review.proposalId || !review.updatedAt || !review.proposedById || reviewerKey(review.proposedById) === reviewerKey(userId)) continue
          out.push({
            id: `risk:${review.id}:${review.proposalId}`, kind: 'risk', title: review.title,
            detail: 'A different reviewer must decide whether to accept the remaining risk.',
            who: s.name, cta: 'Review risk',
            href: findingReviewHref({
              systemId: s.id, findingId: review.id, proposalId: review.proposalId, orgId, updatedAt: review.updatedAt,
            }),
          })
        }
      }
      const a = s.applicability
      if (!a || !needsSecondReview(a)) continue
      out.push({ id: `tier:${s.id}`, kind: 'tier', title: `Tier lowered on ${s.name}`, detail: `Set to ${a.tier} where the rules suggested ${a.suggestedTier}.${a.reason ? ` Reason: ${a.reason}` : ''}`, who: `Changed by ${a.confirmedBy}`, cta: 'Accept lower tier' })
    }
    for (const p of itemsFrom('Policies', policies.data, policies.error, policies.loading)) {
      if (p.status === 'published' && p.acknowledgement && !p.acknowledgement.mine) {
        out.push({ id: `ack:${p.id}`, kind: 'ack', title: p.name, detail: p.summary || 'Published policy that you have not acknowledged.', who: `${p.acknowledgement.acknowledged} of ${p.acknowledgement.required} have read it`, cta: 'Acknowledge' })
      }
      if (p.status === 'in_review') {
        out.push({ id: `policy:${p.id}`, kind: 'policy', title: p.name, detail: p.summary || 'Submitted for approval.', who: p.submittedBy ? `Submitted by ${p.submittedBy}` : 'Submitted', cta: 'Review' })
      }
    }
    for (const al of itemsFrom('Policy alerts', alerts.data, alerts.error, alerts.loading)) {
      if (al.status !== 'open' || al.acknowledgedAt) continue
      out.push({ id: `alert:${al.id}`, kind: 'alert', title: `${al.ruleTitle} on ${al.systemName}`, detail: al.detail, who: `${al.policyName}, ${al.severity}`, href: `/systems/${encodeURIComponent(al.systemId)}?stage=assess`, cta: 'Acknowledge' })
    }
    for (const w of itemsFrom('Internal audits', audits.data?.items, audits.error, audits.loading)) {
      const area = `/internal-audit/${encodeURIComponent(w.auditId)}/areas/${encodeURIComponent(w.areaId)}`
      out.push(w.kind === 'conclude'
        ? { id: `audit:${w.areaId}`, kind: 'audit', title: `${w.areaName}: ${w.open} ${w.open === 1 ? 'check' : 'checks'} to conclude`, detail: 'You audit this area. Conclude each check, then send the area to the lead auditor.', who: w.auditTitle, href: area, cta: 'Open area' }
        : { id: `audit:${w.areaId}`, kind: 'audit', title: `Accept ${w.areaName}`, detail: 'The auditor sent this area to you as lead auditor.', who: w.auditTitle, href: area, cta: 'Review area' })
    }
    const reportRows = Array.isArray(assignments.data) && !assignments.error
      ? [...new Map(assignments.data.filter((row) => assignedReport(row, userId)).map((row) => [row.run.id, row])).values()] : null
    const reportAssignments = { ...assignments, data: reportRows }
    const loading = systemsLoading || [approvals, waiting, policies, alerts, audits, myTasks].some((r) => r.loading) || planLoading
    return {
      approvals,
      waiting,
      refreshRegister,
      pendingBySystem,
      items: out,
      reportAssignments,
      total: loading || errors.length || assignments.loading || reportRows === null ? undefined : out.length + reportRows.length,
      loading,
      errors,
      reload: () => {
        refreshRegister()
        waiting.reload()
        policies.reload()
        alerts.reload()
        audits.reload()
        assignments.reload()
        myTasks.reload()
        void plan.reload()
      },
      records,
    }
  }, [orgId, canDecide, approvals, records, systemsLoading, systemsError, refreshRegister, waiting, plan, policies, alerts, audits, assignments, myTasks, userId])

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useNeedsYou(): NeedsYou {
  const value = useContext(Ctx)
  if (!value) throw new Error('useNeedsYou must be used inside NeedsYouProvider')
  return value
}
