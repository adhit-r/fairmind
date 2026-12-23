type CsvRecord = { line: number; cells: string[]; error?: string }

/** Keep the original cell text and the physical line on which each record starts. */
export function* csvRecords(text: string): Generator<CsvRecord, void> {
  let line = 1
  let start = 1
  let cells: string[] = []
  let field = ''
  let quoted = false
  let closed = false
  let error: string | undefined
  for (let i = 0; i <= text.length; i++) {
    const c = text[i]
    const end = i === text.length
    const newline = c === '\r' || c === '\n'
    const crlf = c === '\r' && text[i + 1] === '\n'

    if (quoted && !end) {
      if (c === '"') {
        if (text[i + 1] === '"') { field += '"'; i++ }
        else { quoted = false; closed = true }
      } else {
        field += c
        if (crlf) field += text[++i]
        if (newline) line++
      }
    } else if (c === ',' || newline || end) {
      if (quoted) error = 'Unclosed quote. Check this field and the remaining lines.'
      // Skip blank lines. A row of empty fields separated by commas is still a record.
      if (c === ',' || cells.length || field.trim() || closed || error) cells.push(field.trim())
      field = ''
      closed = false
      if (c === ',') continue
      if (cells.length) yield { line: start, cells, error }
      if (crlf) i++
      start = ++line
      error = undefined
      cells = []
    } else if (c === '"' && !closed && !field.trim()) {
      quoted = true
    } else {
      if (c === '"' || (closed && c.trim())) error = 'Unexpected quote or text after a quoted field. Quote the whole field and double any quotes inside it.'
      field += c
    }
  }
}

/** Parse CSV text into a header and rows; numeric-looking cells become numbers. */
export function parseCsv(text: string, maxRows = 5000): { header: string[]; rows: Record<string, string | number>[]; truncated: boolean } {
  const records = csvRecords(text)
  const first = records.next()
  const header = first.done ? [] : first.value.cells
  const rows: Record<string, string | number>[] = []
  for (const { cells } of records) {
    if (rows.length === maxRows) return { header, rows, truncated: true }
    rows.push(Object.fromEntries(header.map((h, i) => {
      const raw = cells[i] ?? ''
      return [h, raw !== '' && !Number.isNaN(Number(raw)) ? Number(raw) : raw]
    })))
  }
  return { header, rows, truncated: false }
}
