'use client'

import { useState } from 'react'
import Link from 'next/link'
import { type Trace, useOrgResource } from '@/lib/api/hooks/usePacks'

type Row = Pick<Trace, 'traceId' | 'status' | 'receivedAt' | 'stepCount' | 'truncated' | 'rationaleCoverage'>
const labels = { ok: 'OK', running: 'Running', error: 'Error' }

function valid(row: Row) {
  return row && typeof row.traceId === 'string' && row.traceId.length > 0 &&
    Object.hasOwn(labels, row.status) && Number.isInteger(row.stepCount) && row.stepCount >= 0 &&
    typeof row.truncated === 'boolean' && Number.isFinite(Date.parse(row.receivedAt)) &&
    (row.rationaleCoverage === null || (Number.isFinite(row.rationaleCoverage) && row.rationaleCoverage >= 0 && row.rationaleCoverage <= 1))
}

export function TraceHistory({ systemId }: { systemId: string }) {
  const [open, setOpen] = useState(false)
  const [status, setStatus] = useState('all')
  const [query, setQuery] = useState('')
  const [truncated, setTruncated] = useState(false)
  const id = encodeURIComponent(systemId)
  const { data, loading, error, reload } = useOrgResource<{ systemId: string; traces: Row[] }>(
    open ? `/api/v1/packs/ai-systems/${id}/traces?metadata_only=true&limit=50` : null,
  )
  const rows = data?.systemId === systemId && Array.isArray(data.traces) && data.traces.every(valid) ? data.traces : null
  const filtered = rows?.filter((row) => (status === 'all' || row.status === status) &&
    (!truncated || row.truncated) && row.traceId.toLowerCase().includes(query.trim().toLowerCase()))
  return (
    <section aria-label="Trace history" className="grid min-w-0 gap-3 text-[13px]">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="justify-self-start font-semibold underline">
        {open ? 'Hide trace history' : 'Show trace history'}
      </button>
      {open && (loading ? <p role="status">Loading trace history…</p> : error || !rows ? (
        <p role="alert">Trace history unavailable. <button type="button" className="underline" onClick={reload}>Try again</button></p>
      ) : !rows.length ? <p>No traces recorded for this system.</p> : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <input type="search" aria-label="Search trace ID" placeholder="Search trace ID" className="min-w-0 rounded border bg-white p-2" value={query} onChange={(e) => setQuery(e.target.value)} />
            <select aria-label="Trace status" className="rounded border bg-white p-2" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="all">All statuses</option>
              {Object.entries(labels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
            <label><input type="checkbox" checked={truncated} onChange={(e) => setTruncated(e.target.checked)} /> Truncated only</label>
          </div>
          <p role="status">{filtered?.length} of {rows.length} traces · Newest 50 by receipt time</p>
          <ul className="max-h-72 divide-y overflow-y-auto rounded-lg bg-white px-3">
            {filtered?.map((row) => (
              <li key={row.traceId} className="py-2">
                <strong>{labels[row.status]}</strong> · <code className="break-all">{row.traceId}</code>
                <p className="text-xs text-[var(--fm-ink2)]">
                  {new Date(row.receivedAt).toLocaleString()} · {row.stepCount} steps
                  {row.truncated && ' · Truncated'}
                  {row.rationaleCoverage !== null && ` · ${Math.round(row.rationaleCoverage * 100)}% of decisions include reasons`}
                </p>
              </li>
            ))}
          </ul>
          <p><Link className="font-semibold underline" href={`/evaluations?system=${id}`}>Review system evaluations</Link> · Live checks use a time window across runs.</p>
        </>
      ))}
    </section>
  )
}
