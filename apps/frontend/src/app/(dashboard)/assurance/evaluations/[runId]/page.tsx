'use client'

import { use, useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import { IconArrowLeft } from '@tabler/icons-react'

import { EvidenceTrustPanel } from '@/components/evaluations/EvidenceTrustPanel'
import { RunJobsPanel } from '@/components/evaluations/RunJobsPanel'
import { EvaluationWorkbenchStatusNotice } from '@/components/evaluations/EvaluationWorkbenchStatusNotice'
import { BTN } from '@/components/packs/parts'
import { FramedIcon } from '@/components/ui/FramedIcon'
import { useSystemContext, type AISystemSummary } from '@/components/workflow/SystemContext'
import { SystemLink, useLinkedSystem } from '@/components/workflow/SystemPicker'
import { useOrg } from '@/context/OrgContext'
import {
  EvaluationWorkbenchRequestError,
  StaleEvaluationWorkbenchResultError,
  useEvaluationWorkbenchV2,
  type EvaluationRunV2,
} from '@/lib/api/hooks/useEvaluationWorkbenchV2'
import { AssuredRequestError, fetchRunJobs, type RunJobs } from '@/lib/api/hooks/useAssuredEvaluation'
import { recordParam } from '@/lib/assurance/evaluationLinks'
import { SANDBOX_INPUTS_ENABLED, SANDBOX_RUNS_ENABLED } from '@/lib/assurance/sandboxFlags'
import {
  evaluationScopeKey,
  readEvaluationScopeState,
  type EvaluationScopeState,
} from '@/lib/evaluation-scope-state'

interface PageProps {
  params: Promise<{ runId: string }>
}

type RunDetailState = {
  run: EvaluationRunV2 | null
  jobs?: RunJobs | null
  error: Error | null
}

const TERMINAL_RUN = new Set(['succeeded', 'failed', 'timed_out', 'cancelled'])
const POLL_MS = 5000

export default function AssuranceEvaluationDetailPage({ params }: PageProps) {
  const { runId } = use(params)
  const linked = recordParam(useSearchParams(), 'system')
  const { systems, selectedSystem, loading, error, refreshSystems } = useSystemContext()
  const system = linked === undefined ? selectedSystem : systems.find((item) => item.id === linked)
  const realSystem = system?.metadata?.source === 'fallback' ? undefined : system

  // An explicit system must resolve before the workbench can request any runs.
  if (linked !== undefined) {
    if (loading) return <div role="status">Loading AI systems…</div>
    if (error) return <div role="alert">AI systems unavailable. {error} <button type="button" className={BTN} onClick={refreshSystems}>Try again</button></div>
    if (!realSystem) return (
      <div role="alert" className="grid justify-items-start gap-3">
        <p>Evaluation link unavailable. This run needs one accessible AI system.</p>
        <Link className={BTN} href="/runs?tab=evaluations">Back to Evaluation runs</Link>
      </div>
    )
  }
  return <RunDetail runId={runId} realSystem={realSystem} systemLoading={loading} />
}

function RunDetail({ runId, realSystem, systemLoading }: { runId: string; realSystem?: AISystemSummary; systemLoading: boolean }) {
  const { selectedOrg, isLoading: orgLoading } = useOrg()
  useLinkedSystem()
  const workbench = useEvaluationWorkbenchV2(
    SANDBOX_RUNS_ENABLED ? selectedOrg?.id : undefined,
    SANDBOX_RUNS_ENABLED ? realSystem?.workspaceId : undefined,
    SANDBOX_RUNS_ENABLED ? realSystem?.id : undefined,
  )
  const scopeKey = evaluationScopeKey({
    organizationId: selectedOrg?.id,
    workspaceId: realSystem?.workspaceId,
    systemId: realSystem?.id,
    runId,
  })
  const [detailState, setDetailState] = useState<EvaluationScopeState<RunDetailState>>({
    scopeKey,
    value: { run: null, error: null },
  })

  const scopeCanLoad = Boolean(
    SANDBOX_RUNS_ENABLED
      && selectedOrg?.id
      && realSystem?.workspaceId
      && realSystem.id,
  )
  const { run, jobs, error: detailError } = readEvaluationScopeState(detailState, scopeKey, {
    run: null,
    error: null,
  })
  const refresh = useRef<(() => void) | null>(null)
  const getRun = workbench.getRun

  useEffect(() => {
    if (!scopeCanLoad) return
    let current = true
    let busy = false
    let requested = false
    let timer: number | undefined

    // Wait for both reads before polling again. Overlapping run requests
    // supersede one another, which can starve a slow connection of updates.
    async function load() {
      if (busy) {
        requested = true
        return
      }
      window.clearTimeout(timer)
      busy = true
      try {
        const next = await getRun(runId)
        if (!current) return
        // Keep the current job details visible while refreshing an unchanged run.
        setDetailState((state) => {
          if (state.scopeKey === scopeKey && state.value.run?.updatedAt === next.updatedAt
            && state.value.run.technicalStatus === next.technicalStatus) return state
          return { scopeKey, value: { run: next, error: null } }
        })
        let jobs: RunJobs | null = null
        try {
          const result = await fetchRunJobs(next.organizationId, next.systemId, next.id)
          if (result.runId === next.id) jobs = result
        } catch (reason) {
          if (reason instanceof AssuredRequestError && [401, 403, 404].includes(reason.status ?? 0)) {
            throw new EvaluationWorkbenchRequestError(reason.message, reason.apiError)
          }
        }
        if (!current) return
        setDetailState({ scopeKey, value: { run: next, jobs, error: null } })
        if (!TERMINAL_RUN.has(next.technicalStatus)) timer = window.setTimeout(load, POLL_MS)
      } catch (reason) {
        if (!current || reason instanceof StaleEvaluationWorkbenchResultError) return
        const error = reason instanceof Error ? reason : new Error('Unable to load evaluation evidence.')
        setDetailState({ scopeKey, value: { run: null, error } })
      } finally {
        busy = false
        if (current && requested) {
          requested = false
          void load()
        }
      }
    }

    refresh.current = load
    void load()
    return () => {
      current = false
      refresh.current = null
      window.clearTimeout(timer)
    }
  }, [getRun, runId, scopeCanLoad, scopeKey])

  const reload = () => refresh.current?.()
  const canCancel = Boolean(selectedOrg?.permissions?.includes('evaluation:run:cancel'))
  const initialLoading = orgLoading || systemLoading || (!run && !detailError && scopeCanLoad)

  return (
    <div className="mx-auto w-full max-w-[1320px] space-y-5 text-[var(--fm-ink)]">
      <header className="space-y-3 pt-1">
        <FramedIcon
          href={realSystem ? `/systems/${encodeURIComponent(realSystem.id)}` : '/evaluations'}
          icon={IconArrowLeft}
          label={realSystem ? 'Back to the system' : 'Back to evaluations'}
          text={realSystem ? 'Back to the system' : 'Back to evaluations'}
          className="w-auto"
        />
        <div>
          <h1 className="text-[26px] font-bold tracking-[-0.01em]">Evaluation run</h1>
          <p className="mt-1 break-all font-mono text-xs text-[var(--fm-ink3)]">{runId}</p>
          {realSystem && <div className="mt-3"><SystemLink id={realSystem.id} name={realSystem.name} /></div>}
        </div>
      </header>

      {!SANDBOX_INPUTS_ENABLED ? (
        <section className="border border-[var(--fm-line)] bg-[var(--fm-bg)] p-6">
          <h2 className="text-xl font-semibold">Assurance preview disabled</h2>
          <p className="mt-2 text-sm font-semibold text-[var(--fm-ink2)]">Set <code className="font-mono font-semibold">NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED=true</code> only in an allowlisted environment. The API must independently enable <code className="font-mono font-semibold">assurance_v2_enabled</code> before any v2 response can render.</p>
        </section>
      ) : !SANDBOX_RUNS_ENABLED ? (
        <section className="border border-[var(--fm-line)] bg-[var(--fm-bg)] p-6">
          <h2 className="text-xl font-semibold">Assurance run preview disabled</h2>
          <p className="mt-2 text-sm font-semibold text-[var(--fm-ink2)]">Set <code className="font-mono font-semibold">NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED=true</code> only when this read-only surface is approved. The API must independently enable <code className="font-mono font-semibold">assurance_v2_runs_enabled</code> before any run response can render.</p>
        </section>
      ) : !selectedOrg && !initialLoading ? (
        <section className="border border-[var(--fm-line)] bg-white p-6">
          <h2 className="text-xl font-semibold">Choose an organization</h2>
          <p className="mt-2 text-sm font-semibold text-[var(--fm-ink2)]">An organization is required before this scoped run can be retrieved.</p>
        </section>
      ) : !realSystem?.workspaceId && !initialLoading ? (
        <section className="border border-[var(--fm-line)] bg-white p-6">
          <h2 className="text-xl font-semibold">Choose an AI system</h2>
          <p className="mt-2 text-sm font-semibold text-[var(--fm-ink2)]">A real selected system with a workspace binding is required before this run can be retrieved.</p>
        </section>
      ) : initialLoading ? (
        <section aria-label="Loading evaluation evidence" className="space-y-3 border border-[var(--fm-line)] bg-white p-6">
          <div className="h-11 w-full animate-pulse bg-[var(--fm-bg)] motion-reduce:animate-none" />
          <div className="h-28 w-full animate-pulse bg-[var(--fm-bg)] motion-reduce:animate-none" />
          <div className="h-40 w-full animate-pulse bg-[var(--fm-bg)] motion-reduce:animate-none" />
        </section>
      ) : detailError ? (
        <EvaluationWorkbenchStatusNotice
          error={detailError}
          onRetry={reload}
        />
      ) : run ? (
        <>
          {jobs === null && (
            <p role="alert">
              Job details unavailable for this run. <button type="button" className="underline" onClick={reload}>Retry job details</button>
            </p>
          )}
          <RunJobsPanel run={run} jobs={jobs ?? null} canCancel={canCancel} onChanged={reload} />
          <section id="evidence-details" aria-labelledby="evidence-details-title" className="space-y-3 pt-4">
            <h2 id="evidence-details-title" className="text-lg font-semibold">Evidence details</h2>
            <EvidenceTrustPanel run={run} />
          </section>
        </>
      ) : (
        <section role="alert" className="rounded-[14px] border border-[#D83A2E] bg-red-50 p-6">
          <h2 className="text-xl font-semibold text-[#8F2019]">Evaluation evidence unavailable</h2>
          <p className="mt-2 text-sm font-semibold text-[#5B211D]">The scoped v2 run did not return a response. No legacy result was substituted.</p>
        </section>
      )}
    </div>
  )
}
