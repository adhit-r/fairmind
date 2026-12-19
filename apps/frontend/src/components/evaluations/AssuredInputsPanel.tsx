'use client'

import Link from 'next/link'
import { useCallback, useEffect, useRef, useState } from 'react'
import { IconCheck, IconFileText, IconUpload } from '@tabler/icons-react'

import { useOrg } from '@/context/OrgContext'
import {
  AssuredRequestError,
  fetchPlans,
  fetchRunSummaries,
  fetchSuiteInputRoles,
  fetchTargetVersions,
  lookupArtifacts,
  sha256Hex,
  startPlanRun,
  uploadArtifact,
  type ArtifactState,
  type EvaluationPlanSummary,
  type EvaluationRunSummary,
  type TargetVersion,
} from '@/lib/api/hooks/useAssuredEvaluation'

const UI_ENABLED = process.env.NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED === 'true'
const RUN_UI_ENABLED = UI_ENABLED && process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED === 'true'
const GREEN = '#12805f'
const BLUE = '#1f6fc4'
const RED = '#b42318'
const NONE = '#b9b9b2'

export const REJECTION: Record<string, { label: string; fix: string }> = {
  private_key_detected: { label: 'Private key found', fix: 'Remove the key, then upload again.' },
  credential_detected: { label: 'Credential found', fix: 'Remove the secret column or field, then upload again.' },
  chain_of_thought_detected: { label: 'Model reasoning trace found', fix: 'Strip the reasoning text, then upload again.' },
  undecodable_content: { label: 'Unreadable content', fix: 'Save it as UTF-8 CSV or JSON, then upload again.' },
  stored_digest_mismatch: { label: 'Stored copy did not match', fix: 'Upload the file again.' },
  stored_size_mismatch: { label: 'Stored copy did not match', fix: 'Upload the file again.' },
}

type InputRow = {
  key: string
  targetId: string
  role: string
  sha256: string
  sizeBytes: number | null
  target: string
  plans: string[]
}

type RowState =
  | { kind: 'admitted' }
  | { kind: 'held' }
  | { kind: 'rejected'; reason: string | null }
  | { kind: 'missing' }
  | { kind: 'unknown' }

function rowState(row: InputRow, states: Map<string, ArtifactState> | null, local: Record<string, RowState>): RowState {
  if (local[row.key]) return local[row.key]
  if (!states) return { kind: 'unknown' }
  const found = states.get(row.sha256)
  if (!found) return { kind: 'missing' }
  if (found.state === 'available') return { kind: 'admitted' }
  if (found.state === 'quarantined') return { kind: 'held' }
  return { kind: 'rejected', reason: found.rejectionReason }
}

function size(bytes: number | null) {
  if (bytes === null) return null
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function Steps({ state }: { state: RowState }) {
  const steps: [string, string, boolean][] = state.kind === 'admitted'
    ? [['Received', GREEN, true], ['Scanned', GREEN, true], ['Admitted', GREEN, true]]
    : state.kind === 'held'
      ? [['Received', GREEN, true], ['Scanned', BLUE, false], ['Admitted', NONE, false]]
      : state.kind === 'rejected'
        ? [['Received', GREEN, true], ['Scanned', RED, true], ['Rejected', RED, true]]
        : [['Received', NONE, false], ['Scanned', NONE, false], ['Admitted', NONE, false]]
  return (
    <span className="flex items-center gap-1.5">
      {steps.map(([label, colour, done], i) => (
        <span key={label} className="flex items-center gap-1.5">
          {i > 0 && <span aria-hidden="true" className="h-px w-3.5 bg-[#d6d6d0]" />}
          <span className="flex items-center gap-1.5 text-xs text-[#3c4048]">
            {done
              ? <span className="h-2.5 w-2.5 rounded-full" style={{ background: colour }} />
              : <span className="box-border h-2.5 w-2.5 rounded-full border-[1.5px] border-dashed" style={{ borderColor: colour }} />}
            {label}
          </span>
        </span>
      ))}
    </span>
  )
}

const TONE: Record<RowState['kind'], { border: string; bg: string; iconBg: string; iconFg: string }> = {
  admitted: { border: 'var(--fm-line)', bg: '#fff', iconBg: '#dcf3e8', iconFg: '#0c5a43' },
  held: { border: '#b5d8fa', bg: '#f6faff', iconBg: '#e6f1fb', iconFg: '#0c447c' },
  rejected: { border: '#f3c7c2', bg: '#fef6f5', iconBg: '#fde4e1', iconFg: RED },
  missing: { border: 'var(--fm-line)', bg: '#fff', iconBg: '#ebebe7', iconFg: '#5a5f68' },
  unknown: { border: 'var(--fm-line)', bg: '#fff', iconBg: '#ebebe7', iconFg: '#5a5f68' },
}

type PlanReadiness = 'ready' | 'waiting' | 'needs_new_file' | 'needs_file'

const READINESS: Record<PlanReadiness, { label: string; colour: string }> = {
  ready: { label: 'ready', colour: GREEN },
  waiting: { label: 'waiting on scan', colour: BLUE },
  needs_new_file: { label: 'needs a new file', colour: RED },
  needs_file: { label: 'needs a file', colour: RED },
}

/** A plan is as ready as the worst input its suites require; unknown suites require every declared input. */
export function planReadiness(kinds: RowState['kind'][]): PlanReadiness {
  if (kinds.includes('rejected')) return 'needs_new_file'
  if (kinds.includes('missing')) return 'needs_file'
  if (kinds.includes('held') || kinds.includes('unknown')) return 'waiting'
  return 'ready'
}

const RUN_DOT: Record<string, string> = {
  succeeded: GREEN, failed: RED, timed_out: '#c27c0e', cancelled: '#5a5f68',
}

export function AssuredInputsPanel({ systemId, hidden: hiddenByPage = false }: { systemId: string; hidden?: boolean }) {
  const { selectedOrg } = useOrg()
  const orgId = selectedOrg?.id
  const canUpload = Boolean(selectedOrg?.permissions?.includes('evaluation:artifact:upload'))
  const canRun = Boolean(selectedOrg?.permissions?.includes('evaluation:run:create'))
  const [targets, setTargets] = useState<TargetVersion[] | null>(null)
  const [setupError, setSetupError] = useState<string | null>(null)
  const [planError, setPlanError] = useState<string | null>(null)
  const [historyFailed, setHistoryFailed] = useState(false)
  const [scanFailed, setScanFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [plans, setPlans] = useState<EvaluationPlanSummary[] | null>(null)
  const [runs, setRuns] = useState<EvaluationRunSummary[]>([])
  const [states, setStates] = useState<Map<string, ArtifactState> | null>(null)
  const [local, setLocal] = useState<Record<string, RowState>>({})
  const [notes, setNotes] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState<string | null>(null)
  const [suiteRoles, setSuiteRoles] = useState<Map<string, string[]> | null>(null)
  const [skipped, setSkipped] = useState<Set<string>>(new Set())
  const [starting, setStarting] = useState(false)
  const [started, setStarted] = useState<Record<string, { runId?: string; error?: string }>>({})
  const pickers = useRef<Record<string, HTMLInputElement | null>>({})

  const rows: InputRow[] = (targets ?? [])
    .filter((target) => target.status === 'active')
    .flatMap((target) => Object.entries(target.manifest.inputs).map(([role, input]) => ({
      key: `${target.id}:${role}`,
      targetId: target.id,
      role,
      sha256: input.sha256,
      sizeBytes: input.sizeBytes ?? null,
      target: `${target.targetKey} ${target.version}`,
      plans: (plans ?? []).filter((plan) => plan.targetVersionId === target.id && plan.status !== 'archived').map((plan) => plan.name),
    })))
  const digests = [...new Set(rows.map((row) => row.sha256))].slice(0, 32).join(',')

  const loadStates = useCallback(async () => {
    if (!orgId || !digests) return
    try {
      const found = await lookupArtifacts(orgId, digests.split(','))
      setStates(new Map(found.map((item) => [item.sha256, item])))
      setScanFailed(false)
    } catch {
      setScanFailed(true)
      setStates(null)
    }
  }, [orgId, digests])

  useEffect(() => {
    if (!UI_ENABLED || !orgId) return
    let current = true
    fetchTargetVersions(orgId, systemId).then((versions) => {
      if (current) { setTargets(versions); setSetupError(null) }
    }).catch((error) => {
      if (!current) return
      const status = error instanceof AssuredRequestError ? error.status : undefined
      setSetupError(status === 403
        ? 'You need permission to read the sandboxed test setup. Ask an administrator for access.'
        : status === 404
          ? 'The sandboxed test service is unavailable for this system. Ask an administrator to check the deployment.'
          : 'Could not load the sandboxed test setup. Try again.')
    })
    // Reading plans can require additional permissions. Keep declared input uploads available.
    Promise.all([
      fetchPlans(orgId, systemId),
      RUN_UI_ENABLED ? fetchSuiteInputRoles(orgId) : null,
    ]).then(([definitions, roles]) => {
      if (!current) return
      setPlans(definitions)
      setSuiteRoles(roles)
      setPlanError(null)
    }).catch((error) => {
      if (!current) return
      setPlans([])
      setPlanError(error instanceof AssuredRequestError && error.status === 403
        ? 'You need permission to read the plans and suites. Ask an administrator for access.'
        : 'Could not load the plans and suites.')
    })
    if (RUN_UI_ENABLED) {
      fetchRunSummaries(orgId, systemId).then((value) => {
        if (current) { setRuns(value); setHistoryFailed(false) }
      }).catch(() => { if (current) setHistoryFailed(true) })
    }
    return () => { current = false }
  }, [orgId, systemId, attempt])

  useEffect(() => { void loadStates() }, [loadStates])

  if (!UI_ENABLED || !orgId) return null
  if (setupError) return (
    <section className="fm-card fm-sf-embed" aria-label="Inputs for sandboxed tests" hidden={hiddenByPage}>
      <h2 className="text-base font-semibold">Inputs for sandboxed tests</h2>
      <p role="alert">{setupError}</p>
      <button type="button" className="underline" onClick={() => setAttempt((n) => n + 1)}>Retry setup</button>
    </section>
  )

  const choose = async (row: InputRow, file: File | undefined) => {
    if (!file) return
    setBusy(row.key)
    setNotes((n) => ({ ...n, [row.key]: '' }))
    try {
      const digest = await sha256Hex(file)
      if (digest !== row.sha256) {
        setNotes((n) => ({ ...n, [row.key]: `${file.name} is not the file declared for ${row.role}. Its fingerprint is ${digest.slice(0, 8)}…, the declared one is ${row.sha256.slice(0, 8)}….` }))
        return
      }
      const result = await uploadArtifact(orgId, file)
      setLocal((l) => ({ ...l, [row.key]: result.state === 'available' ? { kind: 'admitted' } : { kind: 'held' } }))
      void loadStates()
    } catch (error) {
      if (error instanceof AssuredRequestError && error.code === 'artifact_rejected') {
        setLocal((l) => ({ ...l, [row.key]: { kind: 'rejected', reason: error.reasonCode ?? null } }))
      } else {
        setNotes((n) => ({ ...n, [row.key]: error instanceof Error ? error.message : 'The upload did not finish.' }))
      }
    } finally {
      setBusy(null)
      const picker = pickers.current[row.key]
      if (picker) picker.value = ''
    }
  }

  const ready = rows.filter((row) => rowState(row, states, local).kind === 'admitted').length

  const runnable = (plans ?? [])
    .filter((plan) => plan.status === 'active' && (plan.deliveryMode ?? 'fairmind_worker') === 'fairmind_worker')
    .map((plan) => {
      const roles = plan.suites?.map((suite) => suiteRoles?.get(suite.suiteVersionId))
      const known = roles && roles.length > 0 && roles.every(Boolean) ? new Set(roles.flat()) : null
      const needed = rows.filter((row) => row.targetId === plan.targetVersionId && (!known || known.has(row.role)))
      return { plan, needed, readiness: planReadiness(needed.map((row) => rowState(row, states, local).kind)) }
    })
    .filter((item) => item.needed.length > 0)
  const chosen = runnable.filter((item) => item.readiness === 'ready' && !skipped.has(item.plan.id) && !started[item.plan.id]?.runId)

  const runReady = async () => {
    setStarting(true)
    const results: typeof started = {}
    for (const { plan } of chosen) {
      const phases = plan.lifecyclePhases ?? []
      try {
        const run = await startPlanRun(orgId, systemId, plan.id, phases.includes('pre_deploy') ? 'pre_deploy' : phases[0] ?? 'pre_deploy')
        results[plan.id] = { runId: run.id }
      } catch (error) {
        results[plan.id] = { error: error instanceof Error ? error.message : 'The run did not start.' }
      }
    }
    setStarted((s) => ({ ...s, ...results }))
    setStarting(false)
    fetchRunSummaries(orgId, systemId)
      .then((value) => { setRuns(value); setHistoryFailed(false) })
      .catch(() => setHistoryFailed(true))
  }

  return (
    <section className="fm-card fm-sf-embed" aria-label="Inputs for sandboxed tests" hidden={hiddenByPage}>
    <div className="flex flex-wrap items-start gap-[18px] text-[var(--fm-ink)]">
      <div className="flex min-w-0 flex-col gap-4" style={{ flex: '999 1 520px' }}>
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 className="text-base font-semibold">Inputs for sandboxed tests</h2>
          {rows.length > 0 && <span className="rounded-full bg-[#ebebe7] px-2 py-0.5 text-xs font-medium text-[#3c4048]">{ready} of {rows.length} ready</span>}
          <span className="ml-auto text-xs text-[var(--fm-ink3)]">CSV or JSON, up to 10 MB</span>
        </div>
        {scanFailed && (
          <p role="alert">Input scan status unavailable. <button type="button" className="underline" onClick={() => void loadStates()}>Retry scan status</button></p>
        )}
        {targets === null ? (
          <div className="h-20 animate-pulse rounded-xl bg-[var(--fm-bg)] motion-reduce:animate-none" />
        ) : rows.length === 0 ? (
          <p className="text-sm text-[var(--fm-ink2)]">No sandboxed test declares an input for this system yet. Ask an administrator to configure a target, suite and active plan for this system.</p>
        ) : (
          <ul className="flex flex-col gap-2.5">
            {rows.map((row) => {
              const state = rowState(row, states, local)
              const tone = TONE[state.kind]
              const rejection = state.kind === 'rejected' ? REJECTION[state.reason ?? ''] : undefined
              const offerUpload = canUpload && (state.kind === 'missing' || state.kind === 'rejected')
              return (
                <li key={row.key} className="flex flex-col gap-2.5 rounded-xl border p-3.5" style={{ borderColor: tone.border, background: tone.bg }}>
                  <div className="flex flex-wrap items-center gap-3.5">
                    <span className="flex h-12 w-10 flex-none items-center justify-center rounded-lg" style={{ background: tone.iconBg, color: tone.iconFg }}>
                      <IconFileText size={18} aria-hidden="true" />
                    </span>
                    <div className="flex min-w-[180px] flex-1 flex-col gap-0.5">
                      <span className="text-[11px] font-semibold uppercase tracking-[.06em] text-[var(--fm-ink3)]">{row.role}</span>
                      <span className="font-mono text-[13px]" title={row.sha256}>sha256:{row.sha256.slice(0, 8)}…{row.sha256.slice(-4)}</span>
                      <span className="text-xs text-[var(--fm-ink3)]">{[size(row.sizeBytes), row.target].filter(Boolean).join(' · ')}</span>
                    </div>
                    {state.kind === 'unknown'
                      ? <span className="text-xs text-[var(--fm-ink3)]">Scan state unavailable</span>
                      : <Steps state={state} />}
                    <span className="min-w-[120px] text-right text-xs text-[var(--fm-ink2)]">{planError ? 'Plans unavailable' : !plans ? 'Loading plans' : row.plans.join(', ') || 'No plan uses it yet'}</span>
                  </div>
                  {(rejection || state.kind === 'rejected' || offerUpload || notes[row.key]) && (
                    <div className="flex flex-wrap items-center gap-2.5 sm:pl-[54px]">
                      {state.kind === 'rejected' && (
                        <span className="rounded-full bg-[#fde4e1] px-2.5 py-0.5 text-[12.5px] font-semibold text-[#8a1c12]">{rejection?.label ?? 'Rejected by the scan'}</span>
                      )}
                      {rejection && <span className="text-[13px] text-[#3c4048]">{rejection.fix}</span>}
                      {notes[row.key] && <span role="status" className="text-[13px] text-[#8a1c12]">{notes[row.key]}</span>}
                      {offerUpload && (
                        <label className="ml-auto flex h-[34px] cursor-pointer items-center gap-1.5 rounded-full border border-[var(--fm-line)] bg-white px-3.5 text-[13px] font-semibold focus-within:ring-2 focus-within:ring-[var(--fm-ink)]">
                          <input
                            ref={(element) => { pickers.current[row.key] = element }}
                            type="file"
                            accept=".csv,.json,text/csv,application/json"
                            className="sr-only"
                            disabled={busy !== null}
                            onChange={(event) => void choose(row, event.target.files?.[0])}
                          />
                          <IconUpload size={13} aria-hidden="true" />
                          {busy === row.key ? 'Scanning' : state.kind === 'rejected' ? 'Upload again' : `Upload ${row.role}`}
                        </label>
                      )}
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        )}
      </div>

      <aside className="flex flex-col gap-3.5" style={{ flex: '1 1 240px' }}>
        <div className="flex flex-col gap-3 rounded-[14px] border border-[var(--fm-line)] bg-white p-[18px]">
          <span className="text-[11px] font-semibold uppercase tracking-[.06em] text-[var(--fm-ink3)]">Scan checks for</span>
          <ul className="flex flex-col gap-2 text-[13px]">
            {['Private keys', 'Credentials and secrets', 'Model reasoning traces', 'Unreadable content'].map((item) => (
              <li key={item} className="flex items-center gap-2">
                <span className="flex h-[18px] w-[18px] items-center justify-center rounded-md bg-[#ebebe7]"><IconCheck size={11} aria-hidden="true" /></span>{item}
              </li>
            ))}
          </ul>
        </div>
        {planError && (
          <p role="alert">{planError} <button type="button" className="underline" onClick={() => setAttempt((n) => n + 1)}>Retry plans</button></p>
        )}
        {plans && !planError && rows.length > 0 && runnable.length === 0 && (
          <p className="text-sm">No active worker plan uses these inputs. Ask an administrator to activate a plan and check its suite and target.</p>
        )}
        {!RUN_UI_ENABLED && <p className="text-sm">This workspace supports input setup only. Ask an administrator to enable sandboxed runs.</p>}
        {RUN_UI_ENABLED && runnable.length > 0 && (
          <div className="flex flex-col gap-2.5 rounded-[14px] border border-[var(--fm-line)] bg-white p-[18px]">
            <span className="text-[11px] font-semibold uppercase tracking-[.06em] text-[var(--fm-ink3)]">Plan inputs</span>
            <div aria-hidden="true" className="flex h-2.5 gap-[3px] overflow-hidden rounded-full">
              {runnable.map(({ plan, readiness }) => (
                <span key={plan.id} className="flex-1" style={{ background: READINESS[readiness].colour }} />
              ))}
            </div>
            <ul className="flex flex-col gap-1.5 text-[12.5px] text-[#3c4048]">
              {runnable.map(({ plan, readiness }) => {
                const result = started[plan.id]
                return (
                  <li key={plan.id} className="flex flex-col gap-0.5">
                    {readiness === 'ready' && canRun && !result?.runId ? (
                      <label className="flex cursor-pointer items-center gap-2">
                        <input
                          type="checkbox"
                          className="h-4 w-4 accent-[var(--fm-ink)]"
                          checked={!skipped.has(plan.id)}
                          disabled={starting}
                          onChange={(event) => setSkipped((s) => {
                            const next = new Set(s)
                            if (event.target.checked) next.delete(plan.id)
                            else next.add(plan.id)
                            return next
                          })}
                        />
                        {plan.name}: ready
                      </label>
                    ) : (
                      <span className="flex items-center gap-2">
                        <span className="h-2 w-2 flex-none rounded-full" style={{ background: READINESS[readiness].colour }} />
                        {plan.name}: {result?.runId ? 'started' : READINESS[readiness].label}
                      </span>
                    )}
                    {result?.runId && (
                      <Link href={`/assurance/evaluations/${encodeURIComponent(result.runId)}?system=${encodeURIComponent(systemId)}`} className="pl-4 text-xs underline">
                        Open the run
                      </Link>
                    )}
                    {result?.error && <span role="status" className="pl-6 text-xs text-[#8a1c12]">{result.error}</span>}
                  </li>
                )
              })}
            </ul>
            {canRun ? (
              <button
                type="button"
                className="mt-1 h-[38px] rounded-full bg-[var(--fm-ink)] text-[13.5px] font-semibold text-white disabled:cursor-not-allowed disabled:opacity-40"
                disabled={starting || chosen.length === 0}
                onClick={() => void runReady()}
              >
                {starting ? 'Starting' : 'Run what is ready'}
              </button>
            ) : (
              <span className="text-xs text-[var(--fm-ink3)]">Starting runs needs the evaluation:run:create permission.</span>
            )}
          </div>
        )}
        {historyFailed && (
          <p role="alert">Recent runs unavailable. <button type="button" className="underline" onClick={() => setAttempt((n) => n + 1)}>Retry loading runs</button></p>
        )}
        {RUN_UI_ENABLED && !historyFailed && runs.length > 0 && (
          <div className="flex flex-col gap-2.5 rounded-[14px] border border-[var(--fm-line)] bg-white p-[18px]">
            <span className="text-[11px] font-semibold uppercase tracking-[.06em] text-[var(--fm-ink3)]">Recent runs</span>
            <ul className="flex flex-col gap-1.5 text-[13px]">
              {[...runs].sort((a, b) => b.createdAt.localeCompare(a.createdAt)).slice(0, 5).map((run) => (
                <li key={run.id}>
                  <Link href={`/assurance/evaluations/${encodeURIComponent(run.id)}?system=${encodeURIComponent(systemId)}`} className="flex items-center gap-2 rounded-lg px-1.5 py-1 hover:bg-[var(--fm-bg)]">
                    <span className="h-2 w-2 flex-none rounded-full" style={{ background: RUN_DOT[run.technicalStatus] ?? BLUE }} />
                    <span className="flex-1 truncate">{plans?.find((plan) => plan.id === run.planId)?.name ?? 'Evaluation run'}</span>
                    <span className="text-xs text-[var(--fm-ink3)]">{new Date(run.createdAt).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })}</span>
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        )}
      </aside>
    </div>
    </section>
  )
}
