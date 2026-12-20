'use client'

import { useEffect, useRef, useState } from 'react'
import { IconPlayerStopFilled, IconShieldCheck } from '@tabler/icons-react'

import { useSession } from '@/context/SessionContext'
import type { EvaluationRunV2, SuiteExecutionV2 } from '@/lib/api/hooks/useEvaluationWorkbenchV2'
import {
  AssuredRequestError,
  cancelEvaluation,
  type RunJobs,
  type SuiteAttempt,
} from '@/lib/api/hooks/useAssuredEvaluation'

const TERMINAL = new Set(['succeeded', 'failed', 'timed_out', 'cancelled'])
const STEPS = ['Queued', 'Claimed', 'Running', 'Signed', 'Admitted'] as const
const BLUE = '#1f6fc4'
const GREEN = '#12805f'
const AMBER = '#c27c0e'
const RED = '#b42318'
const INK = 'var(--fm-ink)'
const EMPTY = '#ebebe7'
// Cancelled steps: a flat mid grey, darker than a step not reached yet.
const CANCELLED = '#c9cbcf'

type Segment = { fill: string; current?: boolean }

const RESULT_LABEL: Record<string, string> = {
  passed: 'Passed',
  passed_with_limitations: 'Passed with limitations',
  failed: 'Failed',
  informational: 'Informational',
  error: 'Error',
  unavailable: 'Unavailable',
  insufficient_data: 'Not enough data',
  unknown: 'Unknown',
  pending: 'Pending',
}

const RUN_STATE: Record<string, { label: string; dot: string; bg: string; fg: string }> = {
  awaiting_evidence: { label: 'Waiting for evidence', dot: '#5a5f68', bg: EMPTY, fg: '#3c4048' },
  queued: { label: 'Queued', dot: BLUE, bg: '#e6f1fb', fg: '#0c447c' },
  leased: { label: 'Claimed', dot: BLUE, bg: '#e6f1fb', fg: '#0c447c' },
  running: { label: 'Running', dot: BLUE, bg: '#e6f1fb', fg: '#0c447c' },
  succeeded: { label: 'Finished', dot: GREEN, bg: '#dcf3e8', fg: '#0c5a43' },
  failed: { label: 'Failed', dot: RED, bg: '#fde4e1', fg: '#8a1c12' },
  timed_out: { label: 'Timed out', dot: AMBER, bg: '#fdf0d5', fg: '#7a4b00' },
  cancelled: { label: 'Cancelled', dot: '#5a5f68', bg: EMPTY, fg: '#3c4048' },
}

function reachedStep(suite: SuiteExecutionV2, attempts: SuiteAttempt[]): number {
  const last = attempts[attempts.length - 1]
  if (last?.startedAt) return 2
  if (last) return 1
  return 0
}

/** One segment per step: done steps fill, the live step is blue, where it stopped takes the outcome colour. */
export function segmentsFor(suite: SuiteExecutionV2, attempts: SuiteAttempt[]): Segment[] {
  const status = suite.technicalStatus
  const live = (index: number): Segment[] => STEPS.map((_, i) => (
    i < index ? { fill: INK } : i === index ? { fill: BLUE, current: true } : { fill: EMPTY }
  ))
  if (status === 'queued' || status === 'awaiting_evidence') return live(0)
  if (status === 'leased') return live(1)
  if (status === 'running') return live(2)
  if (status === 'succeeded') {
    const admitted = suite.admissionStatus === 'verified'
    return STEPS.map((_, i) => ({ fill: i < 4 || admitted ? GREEN : EMPTY }))
  }
  const stop = reachedStep(suite, attempts)
  if (status === 'cancelled') return STEPS.map((_, i) => ({ fill: i < stop ? INK : CANCELLED }))
  const colour = status === 'timed_out' ? AMBER : RED
  return STEPS.map((_, i) => ({ fill: i < stop ? INK : i === stop ? colour : EMPTY }))
}

function ago(from: string, now: number) {
  const seconds = Math.max(0, Math.round((now - Date.parse(from)) / 1000))
  return seconds < 90 ? `${seconds} s ago` : `${Math.round(seconds / 60)} min ago`
}

function left(until: string, now: number) {
  const seconds = Math.round((Date.parse(until) - now) / 1000)
  return seconds > 0 ? `${seconds} s left` : 'expired'
}

function clock(iso: string | null) {
  return iso ? new Date(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : ''
}

function Label({ children }: { children: React.ReactNode }) {
  return <span className="text-[11px] font-semibold uppercase tracking-[.06em] text-[var(--fm-ink3)]">{children}</span>
}

function Strip({ segments }: { segments: Segment[] }) {
  return (
    <>
      {segments.map((segment, i) => (
        <span
          key={STEPS[i]}
          aria-hidden="true"
          className="h-2.5"
          style={{
            background: segment.fill,
            borderRadius: i === 0 ? '999px 0 0 999px' : i === STEPS.length - 1 ? '0 999px 999px 0' : 0,
            boxShadow: segment.current ? '0 0 0 3px #cfe3f8' : undefined,
          }}
        />
      ))}
    </>
  )
}

function AttemptDots({ attempts, max }: { attempts: SuiteAttempt[]; max: number }) {
  const colour = (attempt: SuiteAttempt) => (
    attempt.technicalStatus === 'succeeded' ? GREEN
      : attempt.technicalStatus === 'timed_out' ? AMBER
        : attempt.technicalStatus === 'failed' ? RED
          : attempt.technicalStatus === 'cancelled' ? '#5a5f68' : BLUE
  )
  return (
    <span className="flex items-center gap-2">
      <Label>Attempt</Label>
      <span className="flex gap-1" aria-label={`${attempts.length} of ${max} attempts used`}>
        {Array.from({ length: max }, (_, i) => {
          const attempt = attempts[i]
          return attempt
            ? <span key={i} className="h-3 w-3 rounded-full" style={{ background: colour(attempt) }} />
            : <span key={i} className="box-border h-3 w-3 rounded-full border-[1.5px] border-dashed border-[#b9b9b2]" />
        })}
      </span>
      <span className="text-[var(--fm-ink2)]">{attempts.length} of {max}</span>
    </span>
  )
}

function Outcome({ suite }: { suite: SuiteExecutionV2 }) {
  const status = suite.technicalStatus
  const [label, bg, fg] = status === 'succeeded'
    ? [RESULT_LABEL[suite.evidenceResultStatus] ?? suite.evidenceResultStatus,
      suite.evidenceResultStatus.startsWith('passed') ? '#dcf3e8' : suite.evidenceResultStatus === 'failed' ? '#fde4e1' : EMPTY,
      suite.evidenceResultStatus.startsWith('passed') ? '#0c5a43' : suite.evidenceResultStatus === 'failed' ? '#8a1c12' : '#3c4048']
    : status === 'timed_out' ? ['Timed out', '#fdf0d5', '#7a4b00']
      : status === 'failed' ? ['Did not finish', '#fde4e1', '#8a1c12']
        : ['Cancelled', EMPTY, '#3c4048']
  return <span className="rounded-full px-2.5 py-1 text-[12.5px] font-semibold" style={{ background: bg, color: fg }}>{label}</span>
}

type SuiteRow = {
  execution: SuiteExecutionV2
  name: string
  roles: string[]
}

function suiteRows(run: EvaluationRunV2): SuiteRow[] {
  const envelope = new Map(run.envelope.suites.map((suite) => [suite.suiteExecutionId, suite as Record<string, unknown>]))
  return [...run.suiteExecutions].sort((a, b) => a.ordinal - b.ordinal).map((execution) => {
    const binding = envelope.get(execution.id) ?? {}
    const ref = typeof binding.suiteRef === 'string' ? binding.suiteRef : execution.suiteVersionId
    const roles = Array.isArray(binding.inputRoles) ? binding.inputRoles.filter((r): r is string => typeof r === 'string') : []
    return { execution, name: ref, roles }
  })
}

export function RunJobsPanel({
  run,
  jobs,
  canCancel,
  onChanged,
}: {
  run: EvaluationRunV2
  jobs: RunJobs | null
  canCancel: boolean
  onChanged: () => void
}) {
  const me = useSession().user?.id
  const [cancelTarget, setCancelTarget] = useState<{ scope: 'run' } | { scope: 'suite'; id: string } | null>(null)
  const rows = suiteRows(run)
  const jobsBySuite = new Map((jobs?.suites ?? []).map((suite) => [suite.suiteExecutionId, suite]))
  // Lease clocks count from the server's time, not the browser's: the tick carries the skew.
  const serverTime = jobs?.serverTime
  const [serverNow, setServerNow] = useState(() => (serverTime ? Date.parse(serverTime) : 0))
  useEffect(() => {
    if (!serverTime) return
    const skew = Date.parse(serverTime) - Date.now()
    const tick = () => setServerNow(Date.now() + skew)
    const first = setTimeout(tick, 0)
    const timer = setInterval(tick, 1000)
    return () => { clearTimeout(first); clearInterval(timer) }
  }, [serverTime])
  const runState = RUN_STATE[run.technicalStatus] ?? RUN_STATE.queued
  const open = rows.filter((row) => !TERMINAL.has(row.execution.technicalStatus))
  const counts = {
    passed: rows.filter((r) => r.execution.technicalStatus === 'succeeded').length,
    active: rows.filter((r) => ['queued', 'leased', 'running', 'awaiting_evidence'].includes(r.execution.technicalStatus)).length,
    timedOut: rows.filter((r) => r.execution.technicalStatus === 'timed_out').length,
    failed: rows.filter((r) => r.execution.technicalStatus === 'failed').length,
    cancelled: rows.filter((r) => r.execution.technicalStatus === 'cancelled').length,
  }
  const cancellationFor = (suiteId: string) => {
    const list = jobs?.cancellations ?? []
    return list.find((c) => c.scopeKind === 'suite' && c.suiteExecutionId === suiteId)
      ?? list.find((c) => c.scopeKind === 'run')
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <span role="status" aria-label="Run status" className="flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold" style={{ background: runState.bg, color: runState.fg }}>
          <span className="h-[7px] w-[7px] rounded-full" style={{ background: runState.dot }} />{runState.label}
        </span>
        <span className="rounded-md bg-[#ebebe7] px-2 py-0.5 text-[11.5px] text-[var(--fm-ink2)]">{run.lifecyclePhase.replace('_', '-')}</span>
        <span className="rounded-md bg-[#ebebe7] px-2 py-0.5 text-[11.5px] capitalize text-[var(--fm-ink2)]">{run.trigger.replace('_', ' ')}</span>
        {canCancel && open.length > 0 && (
          <button
            type="button"
            onClick={() => setCancelTarget({ scope: 'run' })}
            className="ml-auto flex h-[38px] items-center gap-2 rounded-full border border-[var(--fm-line)] bg-white px-4 text-[13.5px] font-semibold text-[var(--fm-ink)] hover:bg-[var(--fm-bg)]"
          >
            <IconPlayerStopFilled size={13} aria-hidden="true" />Cancel run
          </button>
        )}
      </div>

      <div className="flex flex-wrap items-start gap-[18px]">
        <div className="min-w-0 space-y-3.5" style={{ flex: '999 1 560px' }}>
          <div aria-hidden="true" className="hidden grid-cols-[220px_repeat(5,minmax(0,1fr))] gap-1.5 px-5 text-[11px] font-semibold uppercase tracking-[.06em] text-[var(--fm-ink3)] sm:grid">
            <span>Suite</span>{STEPS.map((step) => <span key={step}>{step}</span>)}
          </div>
          {rows.map(({ execution, name, roles }) => {
            const job = jobsBySuite.get(execution.id)
            const attempts = job?.attempts ?? []
            const status = execution.technicalStatus
            const terminal = TERMINAL.has(status)
            const active = terminal ? undefined : attempts.find((a) => a.technicalStatus === 'leased' || a.technicalStatus === 'running')
            const cancellation = status === 'cancelled' ? cancellationFor(execution.id) : undefined
            return (
              <section key={execution.id} aria-label={name} className="space-y-3.5 rounded-[14px] border border-[var(--fm-line)] bg-white px-5 py-[18px] shadow-[var(--fm-shadow)]">
                <div className="grid grid-cols-[1fr] gap-1.5 sm:grid-cols-[220px_repeat(5,minmax(0,1fr))] sm:items-center">
                  <div className="flex min-w-0 flex-col gap-0.5">
                    <span className="truncate text-[15px] font-semibold" title={name}>{name}</span>
                    <span className="text-xs text-[var(--fm-ink3)]">Suite {execution.ordinal + 1}</span>
                  </div>
                  <div className="grid grid-cols-5 gap-1.5 sm:contents">
                    <Strip segments={segmentsFor(execution, attempts)} />
                  </div>
                  <span className="sr-only">Status: {(RUN_STATE[status] ?? RUN_STATE.queued).label}</span>
                </div>
                <div className="flex flex-wrap items-center gap-x-6 gap-y-2.5 border-t border-[#f0f0ec] pt-3 text-[13px]">
                  {terminal && <Outcome suite={execution} />}
                  {(status === 'failed' || status === 'timed_out') && (
                    <span className="flex items-center gap-2">
                      <Label>Why</Label>
                      <span>{execution.failureMessage ?? 'No reason was recorded.'}</span>
                      {execution.failureCode && <span className="font-mono text-[11.5px] text-[var(--fm-ink3)]">{execution.failureCode}</span>}
                    </span>
                  )}
                  {cancellation && (
                    <span className="flex items-center gap-2">
                      <Label>By</Label>
                      <span>{cancellation.requestedBy === me ? 'You' : 'A member'}, {clock(cancellation.requestedAt)}</span>
                    </span>
                  )}
                  {job && (status !== 'cancelled' || attempts.length > 0) && <AttemptDots attempts={attempts} max={job.maxAttempts} />}
                  {active && (
                    <>
                      <span className="flex items-center gap-2"><Label>Heartbeat</Label><span className="h-[7px] w-[7px] rounded-full bg-[#12805f]" />{ago(active.lastHeartbeatAt, serverNow)}</span>
                      <span className="flex items-center gap-2"><Label>Lease</Label>{left(active.leaseExpiresAt, serverNow)}</span>
                      {active.workerType && <span className="flex items-center gap-2"><Label>Worker</Label>{active.workerType.replace('_', ' ')}</span>}
                    </>
                  )}
                  {!terminal && attempts.length === 0 && status === 'queued' && (
                    <span className="text-[var(--fm-ink2)]">Waits for a free worker</span>
                  )}
                  {!terminal && roles.length > 0 && (
                    <span className="flex flex-wrap items-center gap-2">
                      <Label>Reads</Label>
                      {roles.map((role) => <span key={role} className="rounded-full bg-[#ebebe7] px-2 py-0.5 text-xs font-medium text-[#3c4048]">{role}</span>)}
                    </span>
                  )}
                  {status === 'succeeded' && execution.admissionStatus === 'verified' && (
                    <a href="#evidence-details" className="ml-auto flex items-center gap-1.5 text-[12.5px] font-semibold"><IconShieldCheck size={14} aria-hidden="true" />Signed evidence</a>
                  )}
                  {canCancel && !terminal && (
                    <button type="button" onClick={() => setCancelTarget({ scope: 'suite', id: execution.id })} className="ml-auto text-[12.5px] font-medium text-[var(--fm-ink2)] underline underline-offset-2 hover:text-[var(--fm-ink)]">
                      Cancel this suite
                    </button>
                  )}
                </div>
              </section>
            )
          })}
        </div>

        <aside className="flex flex-col gap-3.5" style={{ flex: '1 1 260px' }}>
          <div className="flex flex-col gap-2.5 rounded-[14px] border border-[var(--fm-line)] bg-white p-[18px] shadow-[var(--fm-shadow)]">
            <Label>Suites</Label>
            <div aria-hidden="true" className="flex h-2.5 gap-[3px] overflow-hidden rounded-full">
              {counts.passed > 0 && <span style={{ flex: counts.passed, background: GREEN }} />}
              {counts.active > 0 && <span style={{ flex: counts.active, background: BLUE }} />}
              {counts.timedOut > 0 && <span style={{ flex: counts.timedOut, background: AMBER }} />}
              {counts.failed > 0 && <span style={{ flex: counts.failed, background: RED }} />}
              {counts.cancelled > 0 && <span style={{ flex: counts.cancelled, background: CANCELLED }} />}
            </div>
            <div className="flex flex-wrap gap-x-3.5 gap-y-1.5 text-[12.5px] text-[#3c4048]">
              {([['finished', counts.passed, GREEN], ['in progress', counts.active, BLUE], ['timed out', counts.timedOut, AMBER], ['did not finish', counts.failed, RED], ['cancelled', counts.cancelled, CANCELLED]] as const)
                .filter(([, n]) => n > 0)
                .map(([label, n, colour]) => (
                  <span key={label} className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-sm" style={{ background: colour }} />{n} {label}</span>
                ))}
            </div>
          </div>
          <div className="flex flex-col gap-2 rounded-[14px] border border-[var(--fm-line)] bg-white p-[18px] text-[13px] shadow-[var(--fm-shadow)]">
            <Label>Run</Label>
            <div className="flex justify-between gap-3"><span className="text-[var(--fm-ink2)]">Submitted</span><span>{clock(run.createdAt)}</span></div>
            {run.startedAt && <div className="flex justify-between gap-3"><span className="text-[var(--fm-ink2)]">Started</span><span>{clock(run.startedAt)}</span></div>}
            {run.completedAt && <div className="flex justify-between gap-3"><span className="text-[var(--fm-ink2)]">Finished</span><span>{clock(run.completedAt)}</span></div>}
            <div className="flex justify-between gap-3"><span className="text-[var(--fm-ink2)]">By</span><span>{run.requestedBy === me ? 'You' : 'A member'}</span></div>
            <div className="flex justify-between gap-3"><span className="text-[var(--fm-ink2)]">Envelope</span><span className="font-mono text-xs" title={run.envelopeHash}>{run.envelopeHash.slice(0, 10)}…</span></div>
          </div>
        </aside>
      </div>

      {canCancel && cancelTarget && (
        <CancelEvaluationDialog
          run={run}
          rows={rows}
          initial={cancelTarget}
          onClose={() => setCancelTarget(null)}
          onCancelled={() => { setCancelTarget(null); onChanged() }}
        />
      )}
    </div>
  )
}

const CANCEL_ERRORS: Record<string, string> = {
  evaluation_cancellation_not_applicable: 'It finished before the cancellation arrived.',
  evaluation_cancellation_conflict: 'Someone else cancelled it at the same moment. Refresh to see the result.',
  evaluation_run_cancel_forbidden: 'Your role cannot cancel evaluations.',
}

function CancelEvaluationDialog({
  run,
  rows,
  initial,
  onClose,
  onCancelled,
}: {
  run: EvaluationRunV2
  rows: SuiteRow[]
  initial: { scope: 'run' } | { scope: 'suite'; id: string }
  onClose: () => void
  onCancelled: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const open = rows.filter((row) => !TERMINAL.has(row.execution.technicalStatus))
  const [scope, setScope] = useState<'run' | 'suite'>(initial.scope)
  const [suiteId, setSuiteId] = useState(initial.scope === 'suite' ? initial.id : open[0]?.execution.id ?? '')
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // Polling may finish the selected suite. Only the reviewer can choose a replacement.
  const suiteIsOpen = open.some((row) => row.execution.id === suiteId)
  const canSubmit = !busy && Boolean(reason.trim()) && (scope === 'run' ? open.length > 0 : suiteIsOpen)

  useEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
  }, [])

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!canSubmit) return
    setBusy(true)
    setError(null)
    try {
      await cancelEvaluation(
        { orgId: run.organizationId, workspaceId: run.workspaceId, systemId: run.systemId, runId: run.id },
        scope === 'run' ? { scopeKind: 'run', reason: reason.trim() } : { scopeKind: 'suite', suiteExecutionId: suiteId, reason: reason.trim() },
      )
      onCancelled()
    } catch (reasonError) {
      const code = reasonError instanceof AssuredRequestError ? reasonError.code : undefined
      setError((code && CANCEL_ERRORS[code]) || (reasonError instanceof Error ? reasonError.message : 'The cancellation was not recorded.'))
      setBusy(false)
    }
  }

  return (
    <dialog
      ref={dialog}
      onClose={onClose}
      aria-labelledby="cancel-title"
      className="m-auto w-[520px] max-w-[calc(100%-32px)] rounded-[14px] bg-white p-6 text-[var(--fm-ink)] shadow-[0_24px_60px_rgba(21,23,26,.22)] backdrop:bg-[rgba(21,23,26,.32)]"
    >
      <form onSubmit={submit} className="flex flex-col gap-[18px]">
        <h2 id="cancel-title" className="text-lg font-bold">Cancel</h2>
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-2 text-[11px] font-semibold uppercase tracking-[.06em] text-[var(--fm-ink3)]">What to stop</legend>
          <label className={`flex items-center gap-3 rounded-xl px-3.5 py-3 ${scope === 'run' ? 'border-[1.5px] border-[var(--fm-ink)] bg-[#fbfbfa]' : 'border border-[var(--fm-line)]'}`}>
            <input type="radio" name="scope" checked={scope === 'run'} onChange={() => setScope('run')} className="h-4 w-4 accent-[var(--fm-ink)]" />
            <span className="flex flex-1 flex-col gap-0.5">
              <span className="text-sm font-semibold">Whole run</span>
              <span className="text-[12.5px] text-[var(--fm-ink2)]">{open.length === 1 ? '1 suite not finished' : `${open.length} suites not finished`}</span>
            </span>
          </label>
          <label className={`flex items-center gap-3 rounded-xl px-3.5 py-3 ${scope === 'suite' ? 'border-[1.5px] border-[var(--fm-ink)] bg-[#fbfbfa]' : 'border border-[var(--fm-line)]'}`}>
            <input type="radio" name="scope" checked={scope === 'suite'} onChange={() => setScope('suite')} className="h-4 w-4 accent-[var(--fm-ink)]" />
            <span className="flex flex-1 flex-col gap-1.5">
              <span className="text-sm font-semibold">One suite</span>
              <select
                aria-label="Suite"
                value={suiteIsOpen ? suiteId : ''}
                onChange={(event) => { setSuiteId(event.target.value); setScope('suite') }}
                className="max-w-[300px] rounded-[10px] border border-[var(--fm-line)] bg-white px-2 py-1.5 text-[13px]"
              >
                {!suiteIsOpen && <option value="" disabled>Choose a suite</option>}
                {open.map((row) => <option key={row.execution.id} value={row.execution.id}>{row.name} ({RUN_STATE[row.execution.technicalStatus].label})</option>)}
              </select>
            </span>
          </label>
        </fieldset>
        {open.length === 0 ? (
          <p role="status">All suites have finished. There is nothing left to cancel.</p>
        ) : scope === 'suite' && !suiteIsOpen && (
          <p role="status">The selected suite has finished. Choose another suite to cancel.</p>
        )}
        <label className="flex flex-col gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-[.06em] text-[var(--fm-ink3)]">Reason, kept on the record</span>
          <textarea
            required
            maxLength={2000}
            rows={3}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            className="resize-y rounded-[10px] border border-[var(--fm-line)] px-3 py-2.5 text-sm"
          />
        </label>
        <ul className="flex flex-col gap-2 rounded-[10px] bg-[var(--fm-bg)] px-3.5 py-3 text-[13px] text-[#3c4048]">
          <li>A running suite stops at its next heartbeat.</li>
          <li>Finished suites and their signed results stay.</li>
        </ul>
        {error && <p role="alert" className="text-[13px] font-medium text-[#8a1c12]">{error}</p>}
        <div className="flex justify-end gap-2.5">
          <button type="button" onClick={() => dialog.current?.close()} className="h-10 rounded-full border border-[var(--fm-line)] bg-white px-[18px] text-sm font-semibold">Keep running</button>
          <button type="submit" disabled={!canSubmit} className="h-10 rounded-full bg-[#b42318] px-[18px] text-sm font-semibold text-white disabled:opacity-40">
            {busy ? 'Cancelling' : scope === 'run' ? 'Cancel run' : 'Cancel suite'}
          </button>
        </div>
      </form>
    </dialog>
  )
}
