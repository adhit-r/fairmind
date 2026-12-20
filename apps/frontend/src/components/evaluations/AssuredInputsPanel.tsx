'use client'

import Link from 'next/link'
import { useCallback, useEffect, useRef, useState } from 'react'
import { IconCheck, IconFileText, IconUpload } from '@tabler/icons-react'

import { useOrg } from '@/context/OrgContext'
import {
  AssuredRequestError,
  fetchPlans,
  fetchRunSummaries,
  fetchSuiteInputs,
  fetchTargetVersions,
  isUploadMediaType,
  lookupArtifacts,
  sha256Hex,
  startPlanRun,
  uploadArtifact,
  type ArtifactState,
  type EvaluationPlanSummary,
  type EvaluationRunSummary,
  type SuiteInputs,
  type TargetVersion,
} from '@/lib/api/hooks/useAssuredEvaluation'
import { SANDBOX_INPUTS_ENABLED, SANDBOX_RUNS_ENABLED } from '@/lib/assurance/sandboxFlags'
import { PreflightStatus, usePlanPreflights } from './PlanPreflight'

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
  mediaType: string | null
  sizeBytes: number | null
  target: string
  plans: string[]
}

type RowState =
  | { kind: 'admitted' }
  | { kind: 'held' }
  | { kind: 'rejected'; reason: string | null }
  | { kind: 'incompatible'; message: string }
  | { kind: 'missing' }
  | { kind: 'unknown' }

function rowState(row: InputRow, states: Map<string, ArtifactState> | null, local: Record<string, RowState>): RowState {
  if (row.mediaType !== null && !isUploadMediaType(row.mediaType)) {
    return { kind: 'incompatible', message: `This target requires ${row.mediaType}. Ask an administrator to configure a CSV or JSON input.` }
  }
  if (local[row.key]) return local[row.key]
  if (!states) return { kind: 'unknown' }
  const found = states.get(row.sha256)
  if (!found) return { kind: 'missing' }
  // The worker checks the declared media type when it resolves each required role.
  if (row.mediaType !== null && found.mediaType !== row.mediaType) {
    return { kind: 'incompatible', message: `Stored as ${found.mediaType}, but this target requires ${row.mediaType}. Ask an administrator to correct the target.` }
  }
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
          {i > 0 && <span aria-hidden="true" className="h-px w-3.5 bg-[var(--fm-line)]" />}
          <span className="flex items-center gap-1.5 text-xs text-[var(--fm-ink2)]">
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
  incompatible: { border: '#f3c7c2', bg: '#fef6f5', iconBg: '#fde4e1', iconFg: RED },
  missing: { border: 'var(--fm-line)', bg: '#fff', iconBg: '#ebebe7', iconFg: '#5a5f68' },
  unknown: { border: 'var(--fm-line)', bg: '#fff', iconBg: '#ebebe7', iconFg: '#5a5f68' },
}

type PlanReadiness = 'ready' | 'waiting' | 'needs_new_file' | 'needs_file' | 'unverified' | 'incompatible' | 'external'

const READINESS: Record<PlanReadiness, string> = {
  ready: 'inputs ready',
  waiting: 'waiting on scan',
  needs_new_file: 'needs a new file',
  needs_file: 'needs a file',
  unverified: 'inputs unverified',
  incompatible: 'incompatible input format',
  external: 'requires external evidence. No sandbox jobs.',
}

/** File admission is independent of the server’s plan checks. */
export function planReadiness(kinds: RowState['kind'][]): PlanReadiness {
  if (kinds.includes('incompatible')) return 'incompatible'
  if (kinds.includes('rejected')) return 'needs_new_file'
  if (kinds.includes('missing')) return 'needs_file'
  if (kinds.includes('unknown')) return 'unverified'
  if (kinds.includes('held')) return 'waiting'
  return 'ready'
}

const RUN_DOT: Record<string, string> = {
  succeeded: GREEN, failed: RED, timed_out: '#c27c0e', cancelled: '#5a5f68',
}

const RECENT_RUN_LIMIT = 5

function RecentRuns({ systemId, plans, runs }: {
  systemId: string
  plans: EvaluationPlanSummary[] | null
  runs: EvaluationRunSummary[]
}) {
  const [expanded, setExpanded] = useState(false)
  const planNames = new Map(plans?.map((plan) => [plan.id, plan.name]))
  const ordered = [...runs].sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt))
  const visible = expanded ? ordered : ordered.slice(0, RECENT_RUN_LIMIT)
  return (
    <section aria-label="Recent runs" className="flex flex-col gap-2.5 rounded-[14px] border border-[var(--fm-line)] bg-white p-[18px]">
      <span className="text-[11px] font-semibold uppercase tracking-[.06em] text-[var(--fm-ink3)]">Recent runs</span>
      <ul className="flex flex-col gap-1.5 text-[13px]">
        {visible.map((run) => (
          <li key={run.id}>
            <Link href={`/assurance/evaluations/${encodeURIComponent(run.id)}?system=${encodeURIComponent(systemId)}`} className="flex items-center gap-2 rounded-lg px-1.5 py-1 hover:bg-[var(--fm-bg)]">
              <span className="h-2 w-2 flex-none rounded-full" style={{ background: RUN_DOT[run.technicalStatus] ?? BLUE }} />
              <span className="min-w-0">
                <span className="block break-words">{planNames.get(run.planId) ?? 'Evaluation run'}</span>
                <span className="block text-xs text-[var(--fm-ink2)]">
                  <time dateTime={run.createdAt}>{new Date(run.createdAt).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}</time>
                  {' · '}{run.technicalStatus.replaceAll('_', ' ')}
                </span>
                <span className="font-mono text-xs text-[var(--fm-ink3)]">{run.id.slice(0, 8)}</span>
              </span>
            </Link>
          </li>
        ))}
      </ul>
      {ordered.length > RECENT_RUN_LIMIT && (
        <button type="button" className="self-start text-sm underline" aria-expanded={expanded} onClick={() => setExpanded((value) => !value)}>
          {expanded ? 'Show fewer' : `Show all ${ordered.length} runs`}
        </button>
      )}
    </section>
  )
}

export function AssuredInputsPanel({ systemId, hidden: hiddenByPage = false }: { systemId: string; hidden?: boolean }) {
  const { selectedOrg } = useOrg()
  const orgId = selectedOrg?.id
  const canUpload = Boolean(selectedOrg?.permissions?.includes('evaluation:artifact:upload'))
  const canRun = Boolean(selectedOrg?.permissions?.includes('evaluation:run:create'))
  const [targets, setTargets] = useState<TargetVersion[] | null>(null)
  const [setupError, setSetupError] = useState<string | null>(null)
  const [planError, setPlanError] = useState<string | null>(null)
  const [historyError, setHistoryError] = useState<string | null>(null)
  const [scanFailed, setScanFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [plans, setPlans] = useState<EvaluationPlanSummary[] | null>(null)
  const [runs, setRuns] = useState<EvaluationRunSummary[] | null>(null)
  const [states, setStates] = useState<Map<string, ArtifactState> | null>(null)
  const [local, setLocal] = useState<Record<string, RowState>>({})
  const [notes, setNotes] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState<string | null>(null)
  const [suiteInputs, setSuiteInputs] = useState<Map<string, SuiteInputs> | null>(null)
  const [skipped, setSkipped] = useState<Set<string>>(new Set())
  const [starting, setStarting] = useState(false)
  const [started, setStarted] = useState<Record<string, { runId?: string; error?: string }>>({})
  const pendingStarts = useRef(new Map<string, string>())
  const scanRequest = useRef(0)
  const preflight = usePlanPreflights(orgId, systemId, SANDBOX_RUNS_ENABLED && !hiddenByPage && !setupError ? plans : null)
  const pickers = useRef<Record<string, HTMLInputElement | null>>({})

  const rows: InputRow[] = (targets ?? [])
    .filter((target) => target.status === 'active')
    .flatMap((target) => Object.entries(target.manifest.inputs).map(([role, input]) => ({
      key: `${target.id}:${role}`,
      targetId: target.id,
      role,
      sha256: input.sha256,
      mediaType: input.mediaType ?? null,
      sizeBytes: input.sizeBytes ?? null,
      target: `${target.targetKey} ${target.version}`,
      plans: (plans ?? []).filter((plan) => plan.targetVersionId === target.id && plan.status !== 'archived').map((plan) => plan.name),
    })))
  const digests = [...new Set(rows.map((row) => row.sha256))].join(',')

  const loadStates = useCallback(async () => {
    const request = ++scanRequest.current
    if (!orgId || !digests) return
    try {
      // The lookup endpoint accepts at most 32 fingerprints per request.
      const pending = digests.split(',')
      const found: ArtifactState[] = []
      while (pending.length) found.push(...await lookupArtifacts(orgId, pending.splice(0, 32)))
      if (request !== scanRequest.current) return
      setLocal({})
      setStates(new Map(found.map((item) => [item.sha256, item])))
      setScanFailed(false)
    } catch {
      if (request !== scanRequest.current) return
      setLocal({})
      setScanFailed(true)
      setStates(null)
    }
  }, [orgId, digests])

  useEffect(() => {
    if (!SANDBOX_INPUTS_ENABLED || !orgId) return
    let current = true
    fetchTargetVersions(orgId, systemId).then((versions) => {
      if (current) { setTargets(versions); setSetupError(null) }
    }).catch((error) => {
      if (!current) return
      const status = error instanceof AssuredRequestError ? error.status : undefined
      setSetupError(status === 403
        ? 'You need permission to read the sandboxed test setup. Ask an administrator for access.'
        : status === 404
          ? 'The sandboxed test setup service is unavailable for this system. Ask an administrator to check the deployment.'
          : 'Could not load the sandboxed test setup. Try again.')
    })
    // Reading plans can require additional permissions. Keep declared input uploads available.
    Promise.all([
      fetchPlans(orgId, systemId),
      SANDBOX_RUNS_ENABLED ? fetchSuiteInputs(orgId) : null,
    ]).then(([definitions, inputs]) => {
      if (!current) return
      setPlans(definitions)
      setSuiteInputs(inputs)
      setPlanError(null)
    }).catch((error) => {
      if (!current) return
      setPlans([])
      setPlanError(error instanceof AssuredRequestError && error.status === 403
        ? 'You need permission to read the plans and suites. Ask an administrator for access.'
        : 'Could not load the plans and suites.')
    })
    if (SANDBOX_RUNS_ENABLED) {
      fetchRunSummaries(orgId, systemId).then((value) => {
        if (current) { setRuns(value); setHistoryError(null) }
      }).catch((error) => {
        if (!current) return
        const status = error instanceof AssuredRequestError ? error.status : undefined
        setHistoryError(status === 403
          ? 'You need permission to view runs. Ask an administrator for access.'
          : status === 404
            ? 'Sandboxed runs are unavailable for this system. Ask an administrator to check the service.'
            : 'Recent runs unavailable.')
      })
    }
    return () => { current = false }
  }, [orgId, systemId, attempt])

  useEffect(() => { void loadStates() }, [loadStates])

  // The system file and its inputs load after the initial hash navigation.
  // Position the finished panel once, without moving focus on subsequent retries.
  const anchored = useRef(false)
  // Scan labels can make the file list taller and push the controls below the viewport.
  const scansSettled = !digests || states !== null || scanFailed
  const settled = Boolean(setupError || (targets && plans && scansSettled && (!preflight.plans.length || preflight.checks)))
  useEffect(() => {
    if (hiddenByPage || !settled || anchored.current || window.location.hash !== '#sandboxed-tests') return
    const frame = requestAnimationFrame(() => {
      const panel = document.getElementById('sandboxed-tests')
      if (!panel) return
      panel.focus({ preventScroll: true })
      panel.scrollIntoView({ block: 'start' })
      // On narrow layouts the plan follows the file list instead of sitting beside it.
      document.getElementById('sandbox-plan-preflight')?.scrollIntoView({ block: 'nearest' })
      anchored.current = true
    })
    return () => cancelAnimationFrame(frame)
  }, [hiddenByPage, settled])

  const recheck = () => {
    // A teammate may have replaced a target, activated a plan or admitted a file.
    setTargets(null)
    setPlans(null)
    setRuns(null)
    setStates(null)
    setLocal({})
    setStarted((previous) => Object.fromEntries(Object.entries(previous).filter(([, result]) => result.runId)))
    setAttempt((n) => n + 1)
  }

  if (!SANDBOX_INPUTS_ENABLED || !orgId) return null
  // Existing results remain available even when the separate setup request fails.
  const history = SANDBOX_RUNS_ENABLED && (historyError ? (
    <p role="alert">
      {historyError}{' '}
      {!setupError && !planError && <button type="button" className="underline" onClick={recheck}>Retry loading runs</button>}
    </p>
  ) : runs && runs.length > 0 && <RecentRuns systemId={systemId} plans={plans} runs={runs} />)
  if (setupError) return (
    <section id="sandboxed-tests" tabIndex={-1} className="fm-card fm-sf-embed scroll-mt-36 md:scroll-mt-6" aria-label="Inputs for sandboxed tests" hidden={hiddenByPage}>
      <h2 className="text-base font-semibold">Inputs for sandboxed tests</h2>
      <p role="alert">{setupError}</p>
      <button type="button" className="underline" onClick={recheck}>{historyError ? 'Retry setup and runs' : 'Retry setup'}</button>
      {history}
    </section>
  )

  const choose = async (row: InputRow, file: File | undefined) => {
    if (!file) return
    scanRequest.current++
    setBusy(row.key)
    setNotes((n) => ({ ...n, [row.key]: '' }))
    try {
      const digest = await sha256Hex(file)
      if (digest !== row.sha256) {
        setNotes((n) => ({ ...n, [row.key]: `${file.name} is not the file declared for ${row.role}. Its fingerprint is ${digest.slice(0, 8)}…, the declared one is ${row.sha256.slice(0, 8)}….` }))
        return
      }
      await uploadArtifact(orgId, file, row.mediaType)
      // The same digest may be shared by several roles with different declared formats.
      await loadStates()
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

  const runnable = preflight.plans.map((plan) => {
    const check = preflight.checks?.get(plan.id)
    const phase = check && 'result' in check && check.result.canCreateRun ? check.result.lifecyclePhase : null
    const target = targets?.find((t) => t.id === plan.targetVersionId && t.status === 'active')
    const suites = plan.suites?.map((suite) => suiteInputs?.get(suite.suiteVersionId))
    let readiness: PlanReadiness = 'unverified'
    let mixed = false
    if (target && suites?.length && suites.every((suite) => suite !== undefined)) {
      // Preflight checks every role descriptor. Only worker suites read uploaded files.
      const workers = suites.filter((suite) => suite.workerType === 'fairmind_worker')
      if (!workers.length) {
        readiness = 'external'
      } else {
        mixed = workers.length < suites.length
        const required = new Set(workers.flatMap((suite) => suite.requiredInputRoles))
        const needed = rows.filter((row) => row.targetId === target.id && required.has(row.role))
        if (needed.length === required.size) readiness = planReadiness(needed.map((row) => rowState(row, states, local).kind))
      }
    }
    const eligible = Boolean(phase && readiness === 'ready' && canRun && runs && !historyError && !started[plan.id])
    return { plan, readiness, check, phase, eligible, mixed }
  })
  const chosen = runnable.filter((item) => item.eligible && !skipped.has(item.plan.id))

  const runReady = async () => {
    setStarting(true)
    const results: typeof started = {}
    for (const { plan, phase } of chosen) {
      if (!phase) continue
      // The response can be lost after the server commits. Retry that same
      // request for this plan and phase until the outcome is known.
      const intent = JSON.stringify([plan.id, phase])
      const key = pendingStarts.current.get(intent) ?? crypto.randomUUID()
      pendingStarts.current.set(intent, key)
      try {
        const run = await startPlanRun(orgId, systemId, plan.id, phase, key)
        pendingStarts.current.delete(intent)
        results[plan.id] = { runId: run.id }
      } catch (error) {
        // Only the plan service can confirm a launch was rejected. A later
        // rate limit or permission change cannot rule out a prior success.
        const rejected = error instanceof AssuredRequestError
          && error.status === 409 && error.code === 'preflight_failed'
        if (rejected) pendingStarts.current.delete(intent)
        results[plan.id] = { error: rejected
          ? 'The server declined this run. Recheck plans before trying again.'
          : 'Submission could not be confirmed. Check Recent runs or recheck plans to retry the same request.' }
      }
    }
    setStarted((s) => ({ ...s, ...results }))
    setStarting(false)
    fetchRunSummaries(orgId, systemId)
      .then((value) => { setRuns(value); setHistoryError(null) })
      .catch(() => setHistoryError('Recent runs unavailable.'))
  }

  return (
    <section id="sandboxed-tests" tabIndex={-1} className="fm-card fm-sf-embed scroll-mt-36 md:scroll-mt-6" aria-label="Inputs for sandboxed tests" hidden={hiddenByPage}>
    <div className="flex flex-wrap items-start gap-[18px] text-[var(--fm-ink)]">
      <div className="flex min-w-0 flex-col gap-4" style={{ flex: '999 1 520px' }}>
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 className="text-base font-semibold">Inputs for sandboxed tests</h2>
          {rows.length > 0 && <span className="rounded-full bg-[var(--fm-bg)] px-2 py-0.5 text-xs font-medium text-[var(--fm-ink2)]">{ready} of {rows.length} ready</span>}
          <span className="ml-auto text-xs text-[var(--fm-ink3)]">CSV or JSON, up to 10 MB</span>
        </div>
        {scanFailed && (
          <p role="alert">Input scan status unavailable. <button type="button" className="underline" onClick={() => void loadStates()}>Retry scan status</button></p>
        )}
        {targets === null ? (
          <div className="h-20 animate-pulse rounded-xl bg-[var(--fm-bg)] motion-reduce:animate-none" />
        ) : rows.length === 0 ? (
          <p className="text-sm text-[var(--fm-ink2)]">
            {runnable.length ? 'There are no declared files to upload. Check each plan below.'
              : 'No sandboxed test declares an input for this system yet. Ask an administrator to configure a target, suite and active plan for this system.'}
          </p>
        ) : (
          <ul className="flex flex-col gap-2.5">
            {rows.map((row) => {
              const state = rowState(row, states, local)
              const tone = TONE[state.kind]
              const rejection = state.kind === 'rejected' ? REJECTION[state.reason ?? ''] : undefined
              const offerUpload = canUpload && (state.kind === 'missing' || state.kind === 'rejected' || state.kind === 'held')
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
                    {state.kind === 'incompatible' ? (
                      <span className="text-[13px] text-[#8a1c12]">{state.message}</span>
                    ) : state.kind === 'unknown' ? (
                      <span className="text-xs text-[var(--fm-ink3)]">Scan state unavailable</span>
                    ) : <Steps state={state} />}
                    <span className="min-w-[120px] text-right text-xs text-[var(--fm-ink2)]">{planError ? 'Plans unavailable' : !plans ? 'Loading plans' : row.plans.join(', ') || 'No plan uses it yet'}</span>
                  </div>
                  {(rejection || state.kind === 'rejected' || offerUpload || notes[row.key]) && (
                    <div className="flex flex-wrap items-center gap-2.5 sm:pl-[54px]">
                      {state.kind === 'rejected' && (
                        <span className="rounded-full bg-[#fde4e1] px-2.5 py-0.5 text-[12.5px] font-semibold text-[#8a1c12]">{rejection?.label ?? 'Rejected by the scan'}</span>
                      )}
                      {rejection && <span className="text-[13px] text-[var(--fm-ink2)]">{rejection.fix}</span>}
                      {notes[row.key] && <span role="status" className="text-[13px] text-[#8a1c12]">{notes[row.key]}</span>}
                      {offerUpload && (
                        <label className="ml-auto flex h-[34px] cursor-pointer items-center gap-1.5 rounded-full border border-[var(--fm-line)] bg-white px-3.5 text-[13px] font-semibold focus-within:ring-2 focus-within:ring-[var(--fm-ink)]">
                          <input
                            ref={(element) => { pickers.current[row.key] = element }}
                            type="file"
                            accept={row.mediaType === 'text/csv' ? '.csv,text/csv' : row.mediaType === 'application/json' ? '.json,application/json' : '.csv,.json,text/csv,application/json'}
                            className="sr-only"
                            disabled={busy !== null || starting}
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
        {planError && (
          <p role="alert">{planError} <button type="button" className="underline" onClick={recheck}>{historyError ? 'Retry plans and runs' : 'Retry plans'}</button></p>
        )}
        {SANDBOX_RUNS_ENABLED && plans && !planError && rows.length > 0 && runnable.length === 0 && (
          <p className="text-sm">No active worker plan uses these inputs. Ask an administrator to activate a plan and check its suite and target.</p>
        )}
        {!SANDBOX_RUNS_ENABLED && <p className="text-sm">This workspace supports input setup only. Ask an administrator to enable sandboxed runs.</p>}
        {SANDBOX_RUNS_ENABLED && runnable.length > 0 && (
          <div id="sandbox-plan-preflight" className="flex scroll-mb-5 flex-col gap-2.5 rounded-[14px] border border-[var(--fm-line)] bg-white p-[18px]">
            <h3 className="text-sm font-semibold">Plan preflight</h3>
            <p className="text-xs text-[var(--fm-ink2)]">
              A plan can queue when its inputs are admitted and preflight passes. A worker must pick it up to start testing.
            </p>
            <ul className="flex flex-col gap-3 text-[13px]" aria-live="polite">
              {runnable.map(({ plan, readiness, check, eligible, mixed }) => {
                const result = started[plan.id]
                return (
                  <li key={plan.id} className="flex flex-col gap-1 break-words">
                    {eligible ? (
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
                        {plan.name}: {result?.runId ? 'submitted' : READINESS[readiness]}
                      </span>
                    )}
                    {mixed && <span>Only worker suites queue for testing. The other suites require external evidence.</span>}
                    {!result && <PreflightStatus check={check} />}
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
            <button type="button" className="self-start text-sm underline" disabled={starting || busy !== null || !preflight.checks} onClick={recheck}>
              Recheck plans
            </button>
            {canRun ? (
              <button
                type="button"
                className="mt-1 h-[38px] rounded-full bg-[var(--fm-ink)] text-[13.5px] font-semibold text-white disabled:cursor-not-allowed disabled:opacity-40"
                disabled={starting || busy !== null || chosen.length === 0}
                onClick={() => void runReady()}
              >
                {starting ? 'Starting' : 'Run what is ready'}
              </button>
            ) : (
              <span className="text-xs text-[var(--fm-ink3)]">Starting runs needs the evaluation:run:create permission.</span>
            )}
          </div>
        )}
        {history}
        <div className="flex flex-col gap-3 rounded-[14px] border border-[var(--fm-line)] bg-white p-[18px]">
          <span className="text-[11px] font-semibold uppercase tracking-[.06em] text-[var(--fm-ink3)]">Scan checks for</span>
          <ul className="flex flex-col gap-2 text-[13px]">
            {['Private keys', 'Credentials and secrets', 'Model reasoning traces', 'Unreadable content'].map((item) => (
              <li key={item} className="flex items-center gap-2">
                <span className="flex h-[18px] w-[18px] items-center justify-center rounded-md bg-[var(--fm-bg)]"><IconCheck size={11} aria-hidden="true" /></span>{item}
              </li>
            ))}
          </ul>
        </div>
      </aside>
    </div>
    </section>
  )
}
