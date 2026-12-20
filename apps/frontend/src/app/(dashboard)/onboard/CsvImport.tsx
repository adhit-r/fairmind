'use client'

import Link from 'next/link'
import { useEffect, useState, type FormEvent } from 'react'
import { useSystemContext } from '@/components/workflow/SystemContext'
import type { Organization } from '@/context/OrgContext'
import { createRegisteredSystem, createRegistrationWorkspace, RegistrationPaused } from '@/lib/api/systemRegistration'
import { restoreImport, saveImport, type SystemImport } from '@/lib/systemImportProgress'
import { readSystemsCsv, SYSTEMS_CSV_TEMPLATE } from '@/lib/systemsCsv'

type Preview = ReturnType<typeof readSystemsCsv> & { name: string }

const field = 'mt-1 h-10 w-full rounded-[10px] border border-[var(--fm-line)] bg-white px-3 text-[14px]'
const action = 'font-medium text-[var(--fm-ink)] underline underline-offset-2'
const problem = 'text-[#b4232c]'

export function CsvImport({ org, userId }: { org: Organization; userId: string }) {
  const scope = JSON.stringify([userId, org.id])
  const { records, loading, error: inventoryError, refreshSystems } = useSystemContext()
  const [preview, setPreview] = useState<Preview | null>(null)
  const [progress, setProgress] = useState(() => restoreImport(scope))
  const [busy, setBusy] = useState(false)
  const [clearing, setClearing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (location.hash === '#import') document.getElementById('import')?.scrollIntoView()
  }, [])

  async function read(file?: File) {
    setPreview(null)
    setError(null)
    if (!file) return
    setBusy(true)
    try {
      setPreview({ name: file.name, ...readSystemsCsv(await file.text()) })
    } catch {
      setError('Could not read this file. Choose the CSV again.')
    } finally {
      setBusy(false)
    }
  }

  function clear() {
    if (!saveImport(scope, null)) {
      setError('Could not clear progress. Check browser storage and try again.')
      return
    }
    setProgress(null)
    setPreview(null)
    setClearing(false)
    setError(null)
  }

  async function register(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (busy || clearing) return
    const form = e.currentTarget
    let batch = progress
    if (!batch) {
      if (!preview?.rows.length) return
      const data = new FormData(form)
      const name = String(data.get('importWorkspace') ?? '').trim()
      const owner = String(data.get('importOwner') ?? '').trim()
      if (!name || !owner) return setError('Enter a workspace name and owner.')
      batch = {
        ...preview,
        workspace: { id: crypto.randomUUID(), name, owner, ready: false },
        rows: preview.rows.map(row => ({ ...row, id: crypto.randomUUID(), registered: false })),
      }
    }

    // Checkpoint every ID before sending the first request. If a response is
    // lost, the server can safely replay that same create on the next attempt.
    function checkpoint(value: SystemImport) {
      if (!saveImport(scope, value)) {
        throw new Error('Could not save progress in this tab. Check browser storage or split large files into smaller batches.')
      }
      setProgress(value)
    }

    setBusy(true)
    setError(null)
    try {
      checkpoint(batch)
      const workspace = batch.workspace
      if (!workspace.ready) {
        await createRegistrationWorkspace(org.id, workspace)
        if (!form.isConnected) return
        batch = { ...batch, workspace: { ...workspace, ready: true } }
        checkpoint(batch)
      }
      for (const [index, row] of batch.rows.entries()) {
        if (row.registered) continue
        let message: string | undefined
        let pause = false
        try {
          await createRegisteredSystem(org.id, {
            id: row.id, workspaceId: workspace.id, workspaceName: workspace.name,
            name: row.name, owner: row.owner || workspace.owner,
            riskTier: row.riskTier, stage: row.stage, source: 'csv_import',
            businessLine: row.businessLine, systemVersion: row.version,
          })
        } catch (err) {
          pause = err instanceof RegistrationPaused
          message = (err instanceof Error && err.message) || 'Registration failed'
        }
        if (!form.isConnected) return
        const rows: SystemImport['rows'] = batch.rows.slice()
        rows[index] = { ...row, registered: !message, error: message }
        batch = { ...batch, rows }
        checkpoint(batch)
        if (pause) break
      }
      await refreshSystems()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Registration stopped. Try again.')
    } finally {
      setBusy(false)
    }
  }

  const file = progress ?? preview
  const registered = progress?.rows.filter(row => row.registered).length ?? 0
  const remaining = (file?.rows.length ?? 0) - registered
  const inventory = new Map(records.map(record => [record.id, record]))

  return (
    <form id="import" onSubmit={register} className="fm-card mt-6 grid min-w-0 scroll-mt-20 gap-4 p-5 text-[13px] sm:p-7">
      <div>
        <h2 className="text-[18px] font-semibold tracking-[-.01em]">Register many from a CSV</h2>
        <p className="mt-1 text-[14px]">
          Import into <strong>{org.name}</strong>. After import, confirm the tier and rules on each system file.
        </p>
      </div>
      {!progress && (
        <div className="min-w-0">
          <p className="mb-3 text-[var(--fm-ink2)]">
            Include <code>name</code> and <code>risk_tier</code> (low, medium, high or critical).
            Optional columns are <code>owner</code>, <code>stage</code>, <code>business_line</code> and <code>version</code>.
            Use up to 1,000 rows per file.{' '}
            <a className={action} href={`data:text/csv;charset=utf-8,${encodeURIComponent(SYSTEMS_CSV_TEMPLATE)}`} download="fairmind-systems.csv">
              Download the header
            </a>
          </p>
          <label className="font-medium" htmlFor="importFile">CSV file</label>
          <input id="importFile" disabled={busy} type="file" accept=".csv,text/csv" onChange={e => void read(e.target.files?.[0])} className="mt-1 block w-full" />
        </div>
      )}
      {file && (
        <div className="grid min-w-0 gap-3 [overflow-wrap:anywhere]">
          <div role="status">
            {progress ? (
              <>
                <p><strong>{registered} of {file.rows.length} registered</strong> · {file.name}</p>
                <p>Workspace <strong>{progress.workspace.name}</strong> · Default owner {progress.workspace.owner}</p>
              </>
            ) : (
              <p><strong>{file.rows.length} {file.rows.length === 1 ? 'system' : 'systems'} ready</strong> in {file.name}</p>
            )}
          </div>
          {file.problems.length > 0 && (
            <div className={problem}>
              {file.rows.length > 0 && <p className="font-medium">{file.problems.length} {file.problems.length === 1 ? 'row' : 'rows'} excluded</p>}
              <ul className="max-h-40 overflow-auto">
                {file.problems.map(p => <li key={p.line}>Line {p.line} · {p.message}</li>)}
              </ul>
            </div>
          )}
          {!progress && file.rows.length > 0 && (
            <div className="grid gap-3 sm:grid-cols-2">
              <label>Workspace for these systems
                <input name="importWorkspace" required className={field} autoComplete="off" />
              </label>
              <label>Owner when a row names none
                <input name="importOwner" required className={field} autoComplete="off" />
              </label>
            </div>
          )}
          {progress && registered > 0 && inventoryError && (
            <p role="alert">Could not check confirmation status. <button type="button" className={action} onClick={() => void refreshSystems()}>Check again</button></p>
          )}
          <ul className="max-h-96 divide-y divide-[var(--fm-line)] overflow-auto">
            {file.rows.map((row, index) => {
              const result = progress?.rows[index]
              const record = result?.registered ? inventory.get(result.id) : null
              const confirmation = record?.applicability
              const review = confirmation?.tierBelowSuggestion && !confirmation.overrideAcceptedBy
              const status = record?.lifecycleStage === 'retired' ? 'Retired' : review ? 'Awaiting second review' : confirmation ? 'Confirmed' : null
              return (
                <li key={row.line} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-2">
                  <div>
                    <strong>{row.name}</strong>{row.version && <> · Version {row.version}</>}
                    <p className="text-[var(--fm-ink2)]">Line {row.line} · {row.owner || progress?.workspace.owner || 'Default owner'} · {record?.riskTier ?? row.riskTier} · {record?.lifecycleStage ?? row.stage}</p>
                  </div>
                  {result?.error && <span className={problem}>{result.error}</span>}
                  {result && !result.registered && !result.error && <span>{busy ? 'Pending' : 'Unfinished'}</span>}
                  {result?.registered && (
                    <div>
                      {status && <span className="mr-2">{status}</span>}
                      <Link prefetch={false} className={action} href={`/systems/${encodeURIComponent(result.id)}?stage=onboard&from=csv-import`}>
                        {status || loading || inventoryError || !record ? 'Open system file' : 'Confirm tier and rules'}
                      </Link>
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
          {file.rows.length > 0 && <p className="text-[var(--fm-ink2)]">This tab keeps import progress until you clear it, sign out or close the tab.</p>}
        </div>
      )}
      {error && <p role="alert" className={problem}>{error}</p>}
      {clearing ? (
        <div>
          <p>Registered systems will stay in the inventory. Clearing removes this checklist and its retry IDs. Importing the same rows again can create duplicates.</p>
          <div className="mt-2 flex gap-4">
            <button type="button" className={action} onClick={clear}>Clear import progress</button>
            <button type="button" className={action} onClick={() => setClearing(false)}>Cancel</button>
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap items-center justify-end gap-4">
          {progress && !busy && <button type="button" className={action} onClick={() => setClearing(true)}>Start another import</button>}
          {remaining > 0 && (
            <button type="submit" disabled={busy} className="h-10 rounded-full bg-[var(--fm-ink)] px-5 font-semibold text-white disabled:opacity-60">
              {busy ? 'Registering…' : `${progress ? 'Retry' : 'Register'} ${remaining} ${remaining === 1 ? 'system' : 'systems'}`}
            </button>
          )}
        </div>
      )}
    </form>
  )
}
