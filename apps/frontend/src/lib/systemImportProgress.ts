import { z } from 'zod'
import { SYSTEM_IMPORTS_KEY } from './session-state'
import { STAGE_KEYS, SYSTEMS_CSV_MAX_ROWS, TIERS } from './systemsCsv'

const line = z.number().int().positive()
const batch = z.object({
  name: z.string(),
  workspace: z.object({ id: z.uuid(), name: z.string().min(1), owner: z.string().min(1), ready: z.boolean() }),
  problems: z.array(z.object({ line, message: z.string() })).max(SYSTEMS_CSV_MAX_ROWS),
  rows: z.array(z.object({
    id: z.uuid(), line, name: z.string().min(1), owner: z.string(),
    riskTier: z.enum(TIERS), stage: z.enum(STAGE_KEYS),
    version: z.string().optional(), businessLine: z.string().optional(),
    registered: z.boolean(), error: z.string().optional(),
  })).min(1).max(SYSTEMS_CSV_MAX_ROWS),
})

export type SystemImport = z.infer<typeof batch>

// A tab may have unfinished imports in multiple organisations. Session cleanup
// removes the entire key. Save normalized rows and retry IDs, never the CSV itself.
function imports(): Record<string, unknown> {
  const value = JSON.parse(sessionStorage.getItem(SYSTEM_IMPORTS_KEY) ?? '{}')
  return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
}

export function restoreImport(scope: string): SystemImport | null {
  try {
    return batch.safeParse(imports()[scope]).data ?? null
  } catch {
    return null
  }
}

export function saveImport(scope: string, progress: SystemImport | null) {
  try {
    const all = imports()
    if (progress) all[scope] = progress
    else delete all[scope]
    if (Object.keys(all).length) sessionStorage.setItem(SYSTEM_IMPORTS_KEY, JSON.stringify(all))
    else sessionStorage.removeItem(SYSTEM_IMPORTS_KEY)
    return true
  } catch {
    return false
  }
}
