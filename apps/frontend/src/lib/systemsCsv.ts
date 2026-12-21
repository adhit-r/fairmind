import { z } from 'zod'
import { csvRecords } from './csvRows'

export const TIERS = ['low', 'medium', 'high', 'critical'] as const
export const STAGE_KEYS = ['onboard', 'assess', 'govern', 'remediate', 'operate'] as const

export const systemRowSchema = z.object({
  line: z.number().int().positive(),
  name: z.string().min(1),
  owner: z.string(),
  riskTier: z.enum(TIERS),
  stage: z.enum(STAGE_KEYS),
  businessLine: z.string().optional(),
  version: z.string().optional(),
})
export type SystemRow = z.infer<typeof systemRowSchema>

/** The header a systems CSV needs, offered as a template. */
export const SYSTEMS_CSV_TEMPLATE = 'name,owner,risk_tier,stage,business_line,version\n'
export const SYSTEMS_CSV_MAX_ROWS = 1000

const aliases = new Map([
  ['system', 'name'], ['system_name', 'name'], ['system_owner', 'owner'],
  ['tier', 'risk_tier'], ['risk', 'risk_tier'], ['lifecycle_stage', 'stage'], ['line', 'business_line'],
])

/** File-level problems block the batch. Other errors are reported for each row before registration. */
export function readSystemsCsv(text: string): { rows: SystemRow[]; problems: { line: number; message: string }[] } {
  const invalid = (line: number, message: string) => ({ rows: [], problems: [{ line, message }] })
  const records = csvRecords(text)
  const first = records.next()
  if (first.done) return invalid(1, 'The file is empty.')
  const header = first.value
  if (header.error) return invalid(header.line, header.error)
  const keys = new Set<string>()
  for (const cell of header.cells) {
    if (!cell) return invalid(header.line, 'Empty column name. Name each column or remove it.')
    const key = cell.toLowerCase().replace(/\s+/g, '_')
    const column = aliases.get(key) ?? key
    if (keys.has(column)) return invalid(header.line, `The header maps to "${column}" more than once. Keep one column for it.`)
    keys.add(column)
  }
  if (!keys.has('name') || !keys.has('risk_tier')) {
    return invalid(header.line, 'Include both name and risk_tier in the header. Download the template for an example.')
  }

  const columns = [...keys]
  const problems: { line: number; message: string }[] = []
  const rows: SystemRow[] = []
  const seen = new Set<string>()
  for (const { line, cells, error } of records) {
    if (rows.length + problems.length === SYSTEMS_CSV_MAX_ROWS) {
      const limit = SYSTEMS_CSV_MAX_ROWS.toLocaleString('en-US')
      return invalid(line, `Split the file into batches of at most ${limit} data rows. No rows will be imported.`)
    }
    if (error) {
      problems.push({ line, message: error })
      continue
    }
    if (cells.length !== columns.length) {
      problems.push({ line, message: `Expected ${columns.length} columns, found ${cells.length}. Include empty fields and quote values containing commas.` })
      continue
    }
    const row = Object.fromEntries(columns.map((column, i) => [column, cells[i]] as const))
    const name = row.name
    const tier = row.risk_tier.toLowerCase()
    const stage = (row.stage || 'onboard').toLowerCase()
    if (!name) problems.push({ line, message: 'No name.' })
    else if (seen.has(name.toLowerCase())) problems.push({ line, message: `"${name}" appears twice in this file.` })
    else if (!TIERS.includes(tier as SystemRow['riskTier'])) problems.push({ line, message: `Risk tier must be low, medium, high or critical (got "${tier || 'nothing'}").` })
    else if (!STAGE_KEYS.includes(stage as SystemRow['stage'])) problems.push({ line, message: `Stage must be one of ${STAGE_KEYS.join(', ')} (got "${stage}").` })
    else {
      seen.add(name.toLowerCase())
      rows.push({
        line,
        name,
        owner: row.owner || '',
        riskTier: tier as SystemRow['riskTier'],
        stage: stage as SystemRow['stage'],
        businessLine: row.business_line || undefined,
        version: row.version || undefined,
      })
    }
  }
  if (!rows.length && !problems.length) return invalid(header.line, 'The file contains a header but no data rows.')
  return { rows, problems }
}
