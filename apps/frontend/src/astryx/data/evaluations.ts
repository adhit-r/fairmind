import type { EvaluationReadiness, EvaluationRow, ResultStatus, RunWay, SystemFit } from '@/lib/api/hooks/usePacks'

/** How a stored evaluation result reads on screen. Static labels only. */
export const RESULT_WORD: Record<ResultStatus, string> = {
  passed: 'Passed',
  failed: 'Failed',
  insufficient: 'Not enough data',
  not_run: 'No result yet',
}
export const RESULT_COLOR: Record<ResultStatus, 'green' | 'red' | 'yellow' | 'gray'> = {
  passed: 'green',
  failed: 'red',
  insufficient: 'yellow',
  not_run: 'gray',
}

export const fmtWhen = (iso: string | null | undefined) => {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

type Ways = NonNullable<SystemFit['ways']>

/** The way a run page opens on: the asked one when it applies and is ready, else calling the system, then live runs, then the platform, then records FairMind holds, when set up, then files. */
export function defaultWay(ways: Ways, asked?: RunWay | null): RunWay | null {
  if (asked && ways.some((w) => w.way === asked && w.ready)) return asked
  for (const way of ['calls_system', 'live_runs', 'platform', 'fairmind_data'] as const) if (ways.some((w) => w.way === way && w.ready)) return way
  return ways.find((w) => w.way === 'files')?.way ?? ways[0]?.way ?? null
}

type Bounds = Array<{ count: number; bound: number }>
/** A pass stands when the 95% upper bound is within the limit (common.sampled); a zero limit is zero tolerance, which any count meets. */
export const proves = (bound: number, limit: number) => limit === 0 || bound <= limit
/** The smallest offered count that can prove the limit, else the largest; null when there is no limit to prove yet. */
export function presetFor(bounds: Bounds, limit: number | null): number | null {
  if (limit === null || Number.isNaN(limit) || bounds.length === 0) return null
  const sorted = [...bounds].sort((a, b) => a.count - b.count)
  return (sorted.find((b) => proves(b.bound, limit)) ?? sorted[sorted.length - 1]).count
}

export type Bucket = EvaluationReadiness | 'view' | 'unavailable'
export const BUCKET_LABEL: Record<Bucket, string> = {
  ready: 'Ready here',
  input: 'Needs input',
  connection: 'Needs connection',
  derived: 'Derived',
  view: 'View only',
  other: 'Does not apply',
  unavailable: 'Readiness unavailable',
}

type CatalogueFit = SystemFit & Pick<EvaluationRow, 'derivedFrom'>
/** A source can be available even when the judge, connection or required parameters are missing. */
export function bucketOf(row: CatalogueFit): Bucket {
  // The API groups permission restrictions and unrelated system kinds together. Keep applicable results visible to viewers.
  if (row.readiness === 'other' && row.canRun === false && row.fit !== 'other') return 'view'
  return row.readiness ?? (row.derivedFrom ? 'derived' : row.fit === 'other' ? 'other' : 'unavailable')
}
export function groupRows<T extends CatalogueFit>(rows: T[]): Record<Bucket, T[]> {
  const out: Record<Bucket, T[]> = { ready: [], input: [], connection: [], derived: [], view: [], other: [], unavailable: [] }
  for (const r of rows) out[bucketOf(r)].push(r)
  return out
}

export function resultsFor(row: EvaluationRow, systemId?: string) {
  const results = row.results?.systems ?? []
  return systemId ? results.filter((result) => result.systemId === systemId) : results
}

/** Count matching checks, even when several checks refer to the same evidence record. */
export function catalogueView(rows: EvaluationRow[], filters: {
  systemId?: string
  query: string
  pillar: string
  method: string
  installedOnly: boolean
}) {
  const needle = filters.query.trim().toLowerCase()
  const filtered = rows.filter((r) =>
    (filters.pillar === 'all' || r.pillar === filters.pillar) &&
    (filters.method === 'all' || (filters.method === 'runnable' ? r.runnable : !!r.derivedFrom)) &&
    (!filters.installedOnly || r.installed) &&
    (!needle || `${r.id} ${r.name} ${r.measures} ${r.appliesTo}`.toLowerCase().includes(needle)),
  )
  return {
    filtered,
    counts: {
      total: filtered.length,
      runnable: filtered.filter((r) => r.runnable).length,
      derived: filtered.filter((r) => r.derivedFrom).length,
      installed: filtered.filter((r) => r.installed).length,
      withResults: filtered.filter((r) => resultsFor(r, filters.systemId).length > 0).length,
    },
  }
}

/** How a run by this way is kept (evaluation_runs provenance): calling the system, FairMind's own agent, the platform or replaying live runs on the connection is measured live; files, records FairMind holds and live runs read alone are computed. Records FairMind holds keep the computed class but read as that, since nothing is uploaded. */
export const keptAs = (way: RunWay, live = false, replays = false) =>
  way === 'fairmind_data' ? 'Computed from FairMind records' : way === 'calls_system' || way === 'platform' || (live && way !== 'live_runs') || (replays && way === 'live_runs') ? 'Measured live' : 'Computed from upload'
