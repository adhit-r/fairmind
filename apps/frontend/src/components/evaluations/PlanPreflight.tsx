import { useEffect, useMemo, useState } from 'react'
import {
  AssuredRequestError,
  fetchPlanPreflight,
  type EvaluationPlanSummary,
  type LifecyclePhase,
  type PlanPreflight,
} from '@/lib/api/hooks/useAssuredEvaluation'

const PHASE: Record<LifecyclePhase, string> = {
  pre_deploy: 'Before deployment',
  realtime: 'Real time',
  post_deploy: 'After deployment',
}

type Check = { result: PlanPreflight } | { error: string }

async function checkPlan(orgId: string, systemId: string, plan: EvaluationPlanSummary): Promise<Check> {
  const phases = plan.lifecyclePhases
  const phase = phases?.includes('pre_deploy') ? 'pre_deploy' : phases?.[0]
  if (!phase) return { error: 'No lifecycle phase is configured. Ask an administrator to check the plan.' }
  try {
    return { result: await fetchPlanPreflight(orgId, systemId, plan.id, phase) }
  } catch (error) {
    const status = error instanceof AssuredRequestError ? error.status : undefined
    if (status === 403) return { error: 'You need permission to check this plan. Ask an administrator for access.' }
    if (status === 404) return { error: 'The plan or its preflight service is unavailable. Ask an administrator to check the setup.' }
    return { error: 'Preflight unavailable. Recheck plans to try again.' }
  }
}

/** Only a reply for this exact set of plans and this visit to Assess can enable a launch. */
export function usePlanPreflights(orgId: string | undefined, systemId: string, plans: EvaluationPlanSummary[] | null) {
  const batch = useMemo(() => ({
    orgId, systemId,
    plans: (plans ?? []).filter((plan) => plan.status === 'active' && plan.deliveryMode === 'fairmind_worker'),
  }), [orgId, systemId, plans])
  const [completed, setCompleted] = useState<{ batch: typeof batch; checks: Map<string, Check> } | null>(null)

  useEffect(() => {
    if (!orgId || !batch.plans.length) return
    let current = true
    void Promise.all(batch.plans.map(async (plan) =>
      [plan.id, await checkPlan(orgId, systemId, plan)] as const
    )).then((checks) => {
      if (current) setCompleted({ batch, checks: new Map(checks) })
    })
    return () => { current = false }
  }, [orgId, systemId, batch])

  const checks = completed?.batch === batch ? completed.checks : null
  return { plans: batch.plans, checks }
}

export function PreflightStatus({ check }: { check?: Check }) {
  if (!check) return <span>Checking plan…</span>
  if ('error' in check) return <span role="alert">{check.error}</span>
  const { lifecyclePhase, canCreateRun, blockers } = check.result
  return (
    <div className="space-y-1">
      <span>{canCreateRun ? 'Preflight passed' : 'Preflight blocked'} · {PHASE[lifecyclePhase]}</span>
      {blockers.map((blocker, index) => (
        <p key={index} className="text-sm">
          {blocker.suiteOrdinal !== null && `Suite ${blocker.suiteOrdinal + 1} · `}{blocker.message}
        </p>
      ))}
    </div>
  )
}
