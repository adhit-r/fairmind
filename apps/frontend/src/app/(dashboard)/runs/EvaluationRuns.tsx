'use client'

import Link from 'next/link'
import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'next/navigation'
import { recordParam } from '@/lib/assurance/evaluationLinks'
import { SANDBOX_INPUTS_ENABLED, SANDBOX_RUNS_ENABLED } from '@/lib/assurance/sandboxFlags'

import { BTN, BTN_P, LABEL, MUTED, Pill } from '@/components/packs/parts'
import { useSystemContext, type AISystemSummary } from '@/components/workflow/SystemContext'
import { SystemPicker } from '@/components/workflow/SystemPicker'
import { useOrg, type Organization } from '@/context/OrgContext'
import {
  useEvaluationRuns,
  type DeliveryMode,
  type EnforcementMode,
  type EvaluationPlan,
  type EvaluationRun,
  type EvaluationTargetKind,
} from '@/lib/api/hooks/useEvaluationRuns'
import { evaluationScopeKey } from '@/lib/evaluation-scope-state'
import { cn } from '@/lib/utils'
import { TechnicalStatusPill, VerdictPill } from '../tests/pills'

const fieldClass = 'h-9 w-full rounded-[10px] border border-[rgba(21,23,26,.14)] bg-white px-3 text-[13.5px] text-[var(--fm-ink)] outline-none focus:border-[var(--fm-ink)] disabled:cursor-not-allowed disabled:bg-[var(--fm-bg)]'
const labelClass = 'block text-[12px] font-medium text-[var(--fm-ink2)]'
const sub = `mt-1 text-[12.5px] ${MUTED}`
const targetKindLabels: Record<EvaluationTargetKind, string> = {
  predictive_model: 'Predictive model',
  llm_application: 'LLM application',
  agent: 'Agent',
  code_generator: 'Code generator',
  image_generator: 'Image generator',
  audio_model: 'Audio model',
  video_model: 'Video model',
  multimodal_system: 'Multimodal system',
}

const enforcementModeLabels: Record<EnforcementMode, string> = {
  advisory: 'Advisory',
  human_approval: 'Human approval',
  automatic: 'Automatic',
}

const deliveryModeLabels: Record<DeliveryMode, string> = {
  fairmind_worker: 'FairMind worker',
  external_provider: 'External provider',
  imported_report: 'Imported report',
}

const PLAN_TONE = { draft: 'you', active: 'done', archived: 'plain' } as const

function sentenceLabel(value: string) {
  return value.replace(/_/g, ' ').replace(/^./, (character) => character.toUpperCase())
}

function timestampLabel(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat('en', {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(date)
}

function RunsTable({ runs, plans }: { runs: EvaluationRun[]; plans: EvaluationPlan[] }) {
  const planNames = useMemo(() => new Map(plans.map((plan) => [plan.id, plan.name])), [plans])
  if (runs.length === 0) {
    return (
      <div className="mt-3 border-t border-[var(--fm-line)] pt-4">
        <h3 className="text-[13.5px] font-semibold">No past plan runs</h3>
        <p className={sub}>
          This history covers earlier plans. Individual check results are under Evaluations.
          {SANDBOX_RUNS_ENABLED && ' Find sandboxed runs in Assess under Recent runs.'}
        </p>
      </div>
    )
  }

  const th = `px-2 py-2 ${LABEL}`
  return (
    <div className="relative mt-3 max-w-full overflow-x-auto">
      <table aria-label="Recent evaluation runs" className="w-full min-w-[840px] border-collapse text-left text-[13px]">
        <thead>
          <tr>
            <th scope="col" className={th}>Run</th>
            <th scope="col" className={th}>Plan</th>
            <th scope="col" className={th}>Technical status</th>
            <th scope="col" className={th}>Overall verdict</th>
            <th scope="col" className={th}>Trigger</th>
            <th scope="col" className={th}>Created</th>
            <th scope="col" className="px-2 py-2"><span className="sr-only">Open run</span></th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => (
            <tr key={run.id} className="border-t border-[var(--fm-line)]">
              <td className="px-2 py-3 font-mono text-[11.5px]">{run.id}</td>
              <td className="px-2 py-3 font-medium">{planNames.get(run.planId) ?? run.planId}</td>
              <td className="px-2 py-3"><TechnicalStatusPill status={run.technicalStatus} /></td>
              <td className="px-2 py-3"><VerdictPill verdict={run.overallVerdict} /></td>
              <td className="px-2 py-3">{sentenceLabel(run.trigger)}</td>
              <td className={`px-2 py-3 ${MUTED}`}>{timestampLabel(run.createdAt)}</td>
              <td className="px-2 py-3 text-right">
                <Link href={`/tests/${run.id}?system=${encodeURIComponent(run.systemId)}`} aria-label={`Open run ${run.id}`} className={cn(BTN, 'h-8 px-3.5 text-[12px]')}>
                  Open
                </Link>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Fact({ name, children }: { name: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className={LABEL}>{name}</dt>
      <dd className="mt-0.5 text-[13.5px]">{children}</dd>
    </div>
  )
}

function EvaluationActions({ systemId }: { systemId: string }) {
  const id = encodeURIComponent(systemId)
  const assessment = `/systems/${id}?stage=assess`
  return (
    <section aria-label="New evaluation" className="grid gap-2">
      <div className="flex flex-wrap items-center gap-3">
        <Link className={BTN_P} href={`/evaluations?system=${id}`}>Choose an evaluation</Link>
        <Link className={BTN} href={SANDBOX_INPUTS_ENABLED ? `${assessment}#sandboxed-tests` : assessment}>
          {SANDBOX_RUNS_ENABLED ? 'Prepare a sandboxed run' : SANDBOX_INPUTS_ENABLED ? 'Review sandbox inputs' : 'Open system assessment'}
        </Link>
      </div>
      <p className={`max-w-[70ch] text-[13px] ${MUTED}`}>
        {SANDBOX_RUNS_ENABLED
          ? 'Open Assess to review plan preflight, check required inputs and see recent sandboxed runs.'
          : SANDBOX_INPUTS_ENABLED
            ? 'Only input setup is available for sandboxed tests. Ask an administrator to enable runs.'
            : 'Sandboxed runs are disabled. Choose an individual evaluation or ask an administrator to enable sandboxed runs.'}
      </p>
    </section>
  )
}

type EvaluationRunsScopeProps = {
  selectedOrg: Organization | null
  orgLoading: boolean
  realSystem?: AISystemSummary
  systemLoading: boolean
}

function ScopedEvaluationRunsPage({
  selectedOrg,
  orgLoading,
  realSystem,
  systemLoading,
}: EvaluationRunsScopeProps) {
  const evaluations = useEvaluationRuns(selectedOrg?.id, realSystem?.id)
  const [selectedPlanId, setSelectedPlanId] = useState<string | null>(null)
  const selectedPlan = evaluations.plans.find((plan) => plan.id === selectedPlanId)
    ?? evaluations.plans.find((plan) => plan.status === 'active') ?? evaluations.plans[0]
  const initialLoading = (orgLoading || systemLoading) || (evaluations.loading && evaluations.plans.length === 0 && evaluations.runs.length === 0)

  return (
    <div data-testid="evaluation-runs-workbench" className="grid grid-cols-1 gap-4 text-[var(--fm-ink)]">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <p className={`max-w-[640px] text-[15px] ${MUTED}`}>
            Choose a system to run checks and review results. Past plans and runs are read-only.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          <SystemPicker />
        </div>
      </header>

      {selectedOrg && realSystem && !orgLoading && !systemLoading && <EvaluationActions systemId={realSystem.id} />}

      {!selectedOrg && !initialLoading ? (
        <section className="fm-card grid content-start justify-items-start gap-3 p-6">
          <h2 className="text-[15px] font-semibold">Choose an organization</h2>
          <p className={`max-w-[560px] text-[13px] ${MUTED}`}>
            Select or create an organization before loading scoped plans, runs, or governance evidence.
          </p>
          <Link href="/settings?section=team" className={BTN_P}>Manage organizations</Link>
        </section>
      ) : !realSystem && !initialLoading ? (
        <section className="fm-card grid content-start justify-items-start gap-3 p-6">
          <h2 className="text-[15px] font-semibold">Choose an AI system</h2>
          <p className={`max-w-[560px] text-[13px] ${MUTED}`}>
            Pick a system in For system above, or register one. Placeholder systems are never evaluated.
          </p>
          <Link href="/onboard" className={BTN_P}>Register an AI system</Link>
        </section>
      ) : initialLoading ? (
        <div role="status" aria-label="Loading evaluation workspace" className="fm-card grid gap-3 p-6">
          <div className="h-5 w-48 animate-pulse rounded-lg bg-black/5 motion-reduce:animate-none" />
          <div className="h-9 w-full animate-pulse rounded-[10px] bg-black/5 motion-reduce:animate-none" />
          <div className="h-28 w-full animate-pulse rounded-[10px] bg-black/5 motion-reduce:animate-none" />
        </div>
      ) : (
        <>
          {evaluations.error && (
            <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-[#fde8e8] px-4 py-3 text-[13px] text-[#b42318]">
              <div className="min-w-0">
                <p className="font-semibold">Evaluation data unavailable</p>
                <p className="mt-0.5">{evaluations.error.message}</p>
              </div>
              <button type="button" onClick={() => void evaluations.refresh()} className={BTN}>
                Retry loading evaluations
              </button>
            </div>
          )}

          {selectedPlan && (
            <section aria-labelledby="evaluation-plan-heading" className="fm-card grid gap-4 p-5">
              <h2 id="evaluation-plan-heading" className="text-[15px] font-semibold">Past plans</h2>
              <div>
                <label htmlFor="evaluation-plan-selector" className={labelClass}>Selected plan</label>
                <select id="evaluation-plan-selector" value={selectedPlan.id} onChange={(event) => setSelectedPlanId(event.target.value)} className={fieldClass}>
                  {evaluations.plans.map((plan) => <option key={plan.id} value={plan.id}>{plan.name}</option>)}
                </select>
              </div>
              <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
                <Fact name="Status"><Pill tone={PLAN_TONE[selectedPlan.status] ?? 'plain'}>{sentenceLabel(selectedPlan.status)}</Pill></Fact>
                <Fact name="Target">{targetKindLabels[selectedPlan.targetKind]}</Fact>
                <Fact name="Depth">{sentenceLabel(selectedPlan.executionDepth)}</Fact>
                <Fact name="Delivery">{deliveryModeLabels[selectedPlan.deliveryMode]}</Fact>
                <Fact name="Enforcement">{enforcementModeLabels[selectedPlan.enforcementMode]}</Fact>
                <Fact name="Suites"><span className="break-all font-mono text-[12px]">{selectedPlan.suiteRefs.join(', ')}</span></Fact>
              </dl>
            </section>
          )}

          <section aria-labelledby="recent-runs-heading" className="fm-card p-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 id="recent-runs-heading" className="text-[15px] font-semibold">Past plan runs</h2>
                <p className={sub}>This table covers the earlier planner. Technical status and governance verdict are judged separately.</p>
              </div>
              <button type="button" onClick={() => void evaluations.refresh()} className={BTN}>Refresh</button>
            </div>
            {/* After a failed load the list is unknown, so "No past plan runs" would be a false claim. */}
            {evaluations.error && evaluations.runs.length === 0 ? (
              <p className={`mt-3 border-t border-[var(--fm-line)] pt-4 text-[13px] ${MUTED}`}>Runs could not be loaded. Retry above.</p>
            ) : (
              <RunsTable runs={evaluations.runs} plans={evaluations.plans} />
            )}
          </section>
        </>
      )}
    </div>
  )
}

export function EvaluationRuns() {
  const { selectedOrg, isLoading: orgLoading } = useOrg()
  const { systems, selectedSystem, loading: systemLoading, error, refreshSystems } = useSystemContext()
  const linked = recordParam(useSearchParams(), 'system')
  const system = linked === undefined ? selectedSystem : systems.find((s) => s.id === linked)
  const realSystem = system?.metadata?.source === 'fallback' ? undefined : system
  // Pin the initial choice too, so Back and shared links keep this system.
  useEffect(() => {
    if (linked !== undefined || systemLoading || error || !realSystem?.id) return
    const url = new URL(window.location.href)
    if (url.searchParams.has('system')) return
    url.searchParams.set('system', realSystem.id)
    window.history.replaceState(null, '', url)
  }, [linked, systemLoading, error, realSystem?.id])

  if (error) return <div role="alert">AI systems unavailable. {error} <button type="button" className={BTN} onClick={refreshSystems}>Try again</button></div>
  if (!systemLoading && linked !== undefined && !realSystem) {
    return <div role="alert"><p>Evaluation link unavailable</p><Link className={BTN} href="/runs?tab=evaluations">Choose another system</Link></div>
  }
  // Remounting on a scope change drops every piece of state from the previous org or system.
  const scopeKey = evaluationScopeKey({
    organizationId: selectedOrg?.id,
    systemId: realSystem?.id,
  })

  return (
    <ScopedEvaluationRunsPage
      key={scopeKey}
      selectedOrg={selectedOrg}
      orgLoading={orgLoading}
      realSystem={realSystem}
      systemLoading={systemLoading}
    />
  )
}
