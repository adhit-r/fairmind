'use client'

import { use, useEffect, useState } from 'react'
import { IconArrowLeft } from '@tabler/icons-react'

import { EvidenceTrustPanel } from '@/components/evaluations/EvidenceTrustPanel'
import { RunJobsPanel } from '@/components/evaluations/RunJobsPanel'
import { EvaluationWorkbenchStatusNotice } from '@/components/evaluations/EvaluationWorkbenchStatusNotice'
import { FramedIcon } from '@/components/ui/FramedIcon'
import { useSystemContext } from '@/components/workflow/SystemContext'
import { SystemLink, useLinkedSystem } from '@/components/workflow/SystemPicker'
import { useOrg } from '@/context/OrgContext'
import {
  StaleEvaluationWorkbenchResultError,
  useEvaluationWorkbenchV2,
  type EvaluationRunV2,
} from '@/lib/api/hooks/useEvaluationWorkbenchV2'
import { fetchRunJobs, type RunJobs } from '@/lib/api/hooks/useAssuredEvaluation'
import {
  evaluationScopeKey,
  readEvaluationScopeState,
  writeEvaluationScopeState,
  type EvaluationScopeState,
} from '@/lib/evaluation-scope-state'

interface PageProps {
  params: Promise<{ runId: string }>
}

type RunDetailState = {
  run: EvaluationRunV2 | null
  loading: boolean
  error: Error | null
}

const ASSURANCE_V2_UI_ENABLED = process.env.NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED === 'true'
const ASSURANCE_V2_RUN_UI_ENABLED = ASSURANCE_V2_UI_ENABLED
  && process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED === 'true'
const TERMINAL_RUN = new Set(['succeeded', 'failed', 'timed_out', 'cancelled'])
const POLL_MS = 5000

export default function AssuranceEvaluationDetailPage({ params }: PageProps) {
  const { runId } = use(params)
  const { selectedOrg, isLoading: orgLoading } = useOrg()
  const { selectedSystem, loading: systemLoading } = useSystemContext()
  useLinkedSystem()
  const realSystem = selectedSystem.metadata?.source === 'fallback' ? undefined : selectedSystem
  const workbench = useEvaluationWorkbenchV2(
    ASSURANCE_V2_RUN_UI_ENABLED ? selectedOrg?.id : undefined,
    ASSURANCE_V2_RUN_UI_ENABLED ? realSystem?.workspaceId : undefined,
    ASSURANCE_V2_RUN_UI_ENABLED ? realSystem?.id : undefined,
  )
  const scopeKey = evaluationScopeKey({
    organizationId: selectedOrg?.id,
    workspaceId: realSystem?.workspaceId,
    systemId: realSystem?.id,
    runId,
  })
  const [detailState, setDetailState] = useState<EvaluationScopeState<RunDetailState>>({
    scopeKey,
    value: { run: null, loading: false, error: null },
  })

  const scopeCanLoad = Boolean(
    ASSURANCE_V2_RUN_UI_ENABLED
      && selectedOrg?.id
      && realSystem?.workspaceId
      && realSystem.id,
  )
  // Keep payload, loading, and failure state on the same exact scope key.
  const {
    run,
    loading: detailLoading,
    error: detailError,
  } = readEvaluationScopeState(detailState, scopeKey, {
    run: null,
    loading: scopeCanLoad,
    error: null,
  })

  useEffect(() => {
    let current = true
    setDetailState({
      scopeKey,
      value: { run: null, loading: scopeCanLoad, error: null },
    })
    if (!ASSURANCE_V2_RUN_UI_ENABLED || !selectedOrg?.id || !realSystem?.workspaceId || !realSystem.id) {
      return () => { current = false }
    }

    void workbench.getRun(runId)
      .then((result) => {
        if (current) {
          setDetailState({
            scopeKey,
            value: { run: result, loading: false, error: null },
          })
        }
      })
      .catch((reason) => {
        if (!current || reason instanceof StaleEvaluationWorkbenchResultError) return
        setDetailState({
          scopeKey,
          value: {
            run: null,
            loading: false,
            error: reason instanceof Error ? reason : new Error('Unable to load evaluation evidence.'),
          },
        })
      })

    return () => { current = false }
  }, [realSystem?.id, realSystem?.workspaceId, runId, scopeCanLoad, scopeKey, selectedOrg?.id, workbench.getRun])

  const [jobs, setJobs] = useState<{ runId: string; value: RunJobs } | null>(null)
  const runKey = run ? `${run.id}:${run.technicalStatus}:${run.updatedAt}` : ''
  useEffect(() => {
    if (!run) return
    let current = true
    const loadJobs = () => fetchRunJobs(run.organizationId, run.systemId, run.id)
      .then((value) => { if (current) setJobs({ runId: run.id, value }) })
      .catch(() => { if (current) setJobs(null) })
    void loadJobs()
    if (TERMINAL_RUN.has(run.technicalStatus)) return () => { current = false }
    // While suites are live, follow the worker: refresh the run and its jobs together.
    const timer = setInterval(() => {
      void loadJobs()
      void workbench.getRun(run.id)
        .then((next) => {
          if (current) setDetailState((state) => writeEvaluationScopeState(state, scopeKey, { run: next, loading: false, error: null }))
        })
        .catch(() => undefined)
    }, POLL_MS)
    return () => { current = false; clearInterval(timer) }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runKey captures the run fields that matter
  }, [runKey, scopeKey, workbench.getRun])

  const reload = () => {
    if (!run) return
    void workbench.getRun(run.id)
      .then((next) => setDetailState((state) => writeEvaluationScopeState(state, scopeKey, { run: next, loading: false, error: null })))
      .catch(() => undefined)
  }
  const canCancel = Boolean(selectedOrg?.permissions?.includes('evaluation:run:cancel'))

  const retry = () => {
    const retryScopeKey = scopeKey
    setDetailState({
      scopeKey: retryScopeKey,
      value: { run: null, loading: true, error: null },
    })
    void workbench.getRun(runId)
      .then((result) => {
        setDetailState((current) => writeEvaluationScopeState(
          current,
          retryScopeKey,
          { run: result, loading: false, error: null },
        ))
      })
      .catch((reason) => {
        if (reason instanceof StaleEvaluationWorkbenchResultError) return
        setDetailState((current) => writeEvaluationScopeState(
          current,
          retryScopeKey,
          {
            run: null,
            loading: false,
            error: reason instanceof Error ? reason : new Error('Unable to load evaluation evidence.'),
          },
        ))
      })
  }

  const initialLoading = orgLoading || systemLoading || detailLoading || (!run && !detailError && Boolean(
    ASSURANCE_V2_RUN_UI_ENABLED && selectedOrg?.id && realSystem?.workspaceId && realSystem.id,
  ))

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

      {!ASSURANCE_V2_UI_ENABLED ? (
        <section className="border border-[var(--fm-line)] bg-[var(--fm-bg)] p-6">
          <h2 className="text-xl font-semibold">Assurance preview disabled</h2>
          <p className="mt-2 text-sm font-semibold text-[var(--fm-ink2)]">Set <code className="font-mono font-semibold">NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED=true</code> only in an allowlisted environment. The API must independently enable <code className="font-mono font-semibold">assurance_v2_enabled</code> before any v2 response can render.</p>
        </section>
      ) : !ASSURANCE_V2_RUN_UI_ENABLED ? (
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
          onRetry={retry}
        />
      ) : run ? (
        <>
          <RunJobsPanel run={run} jobs={jobs?.runId === run.id ? jobs.value : null} canCancel={canCancel} onChanged={reload} />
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
