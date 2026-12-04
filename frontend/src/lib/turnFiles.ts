/**
 * The files a turn handed to the user (``set_task_result(files=)``).
 *
 * The server copies each one as the turn's own and stores the list as a
 * ``files`` transcript row right after the turn's result
 * (app/turn_files.py). Pure helpers: parsing that row, choosing a card's
 * preview, and the small CSV reader behind the table preview.
 */

export const FILES_ROLE = 'files'

export interface TurnFile {
  name: string
  // Workspace path the agent named (relative to the task folder).
  path: string
  size: number
  mime: string
  // Download href: the turn's copy, or the live file when it was too big
  // to copy (``snapshot`` false).
  url: string
  snapshot: boolean
  // The turn's declared result_file: its text is already the result
  // card above, so its card offers the download without a preview.
  report?: boolean
  // The turn's snapshot id: names the ZIP of all the turn's files.
  turn?: string
}

// A turn of several files is a plain list (only a lone file is previewed):
// this many rows show, the rest behind a toggle, beside a ZIP of the turn.
export const LIST_FILES = 5

/** The ZIP of every file a turn handed over, if the row names its turn. */
export function turnZipUrl(taskId: string, files: TurnFile[]): string | null {
  const turn = files.find(f => f.turn)?.turn
  return turn && /^[0-9a-f]{32}$/.test(turn)
    ? `/api/tasks/${taskId}/turn-files/${turn}.zip`
    : null
}

export type TurnFileKind =
  | 'image' | 'markdown' | 'table' | 'text' | 'sheet' | 'pdf' | 'other'

/** A ``files`` row's entries; a malformed row shows nothing. */
export function parseTurnFiles(content: string): TurnFile[] {
  try {
    const raw = JSON.parse(content)
    if (!Array.isArray(raw)) return []
    return raw.filter(
      (f): f is TurnFile =>
        !!f && typeof f.name === 'string' && typeof f.url === 'string',
    )
  } catch {
    return []
  }
}

const ext = (name: string) => {
  const i = name.lastIndexOf('.')
  return i < 0 ? '' : name.slice(i + 1).toLowerCase()
}

// Only the types the server serves inline render as a thumbnail
// (app/uploads.py INLINE_SERVE_TYPES); an SVG is served as a download.
const IMAGE_EXTS = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp'])
const TEXT_EXTS = new Set(['txt', 'json', 'log'])
const SHEET_EXTS = new Set(['xlsx', 'xls', 'xlsm'])

export function turnFileKind(name: string): TurnFileKind {
  const e = ext(name)
  if (IMAGE_EXTS.has(e)) return 'image'
  if (e === 'md' || e === 'markdown') return 'markdown'
  if (e === 'csv' || e === 'tsv') return 'table'
  if (TEXT_EXTS.has(e)) return 'text'
  if (SHEET_EXTS.has(e)) return 'sheet'
  if (e === 'pdf') return 'pdf'
  return 'other'
}

// A workbook or a PDF is read whole to preview it; past these sizes the
// card is download-only instead of pulling megabytes into the page.
export const SHEET_PREVIEW_MAX = 5 * 1024 * 1024
export const PDF_PREVIEW_MAX = 15 * 1024 * 1024

/** The preview a card shows: its kind, or ``other`` (download only) for
 *  the declared report (its text is the result card above) and for a
 *  workbook or PDF too big to read whole. Heavy types (pptx, docx, zip,
 *  …) are ``other`` already. */
export function previewKind(file: TurnFile): TurnFileKind {
  const kind = turnFileKind(file.name)
  if (file.report && kind !== 'image') return 'other'
  if (kind === 'sheet' && file.size > SHEET_PREVIEW_MAX) return 'other'
  if (kind === 'pdf' && file.size > PDF_PREVIEW_MAX) return 'other'
  return kind
}

/** The first sheet's name and its first *maxRows* rows, as text cells.
 *  The spreadsheet library loads with the first workbook shown. */
export async function readFirstSheet(
  data: ArrayBuffer,
  maxRows: number,
): Promise<{ sheet: string; rows: string[][] }> {
  const { read, utils } = await import('xlsx')
  // Only the first sheet, only the rows shown: a big workbook's other
  // sheets and rows are never materialised.
  const book = read(data, { sheets: 0, sheetRows: maxRows })
  const sheet = book.SheetNames[0] ?? ''
  const ws = book.Sheets[sheet]
  const raw = ws ? (utils.sheet_to_json(ws, { header: 1, defval: '' }) as unknown[][]) : []
  // Cell values render as text through React, never as markup.
  return { sheet, rows: raw.map(r => r.map(c => (c == null ? '' : String(c)))) }
}

/** A whole file's bytes, ``null`` when it is gone. */
export async function fetchBytes(url: string): Promise<ArrayBuffer | null> {
  const r = await fetch(url, { credentials: 'same-origin' })
  if (!r.ok) return null
  return r.arrayBuffer()
}

/** The short type label on a card's icon. */
export function turnFileBadge(name: string): string {
  const e = ext(name)
  return e ? e.slice(0, 4).toUpperCase() : 'FILE'
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

/** The first *maxRows* rows of a CSV/TSV text (quoted fields allowed). */
export function parseDelimited(text: string, name: string, maxRows: number): string[][] {
  const sep = ext(name) === 'tsv' ? '\t' : ','
  const rows: string[][] = []
  let row: string[] = []
  let field = ''
  let quoted = false
  for (let i = 0; i < text.length && rows.length < maxRows; i++) {
    const c = text[i]
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') { field += '"'; i++ }
      else if (c === '"') quoted = false
      else field += c
    } else if (c === '"' && field === '') {
      quoted = true
    } else if (c === sep) {
      row.push(field); field = ''
    } else if (c === '\n' || c === '\r') {
      if (c === '\r' && text[i + 1] === '\n') i++
      row.push(field); field = ''
      rows.push(row); row = []
    } else {
      field += c
    }
  }
  if (rows.length < maxRows && (field !== '' || row.length)) {
    row.push(field)
    rows.push(row)
  }
  return rows
}

/** At most *maxBytes* of a file's text, and whether it was cut there.
 *  ``null`` when the file is gone. A CSV can be megabytes; a preview
 *  needs its first rows. */
export async function fetchHead(
  url: string,
  maxBytes: number,
): Promise<{ text: string; truncated: boolean } | null> {
  const r = await fetch(url, { credentials: 'same-origin' })
  if (!r.ok) return null
  const reader = r.body?.getReader?.()
  if (!reader) {
    const text = await r.text()
    return { text: text.slice(0, maxBytes), truncated: text.length > maxBytes }
  }
  const chunks: Uint8Array[] = []
  let got = 0
  let truncated = false
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    chunks.push(value)
    got += value.length
    if (got >= maxBytes) {
      truncated = true
      await reader.cancel()
      break
    }
  }
  const all = new Uint8Array(got)
  let at = 0
  for (const c of chunks) { all.set(c, at); at += c.length }
  const text = new TextDecoder().decode(all.slice(0, maxBytes))
  return { text, truncated: truncated || got > maxBytes }
}

/** Whether a file can still be downloaded, without reading it. */
export async function fileAvailable(url: string): Promise<boolean> {
  const ctrl = new AbortController()
  try {
    const r = await fetch(url, { credentials: 'same-origin', signal: ctrl.signal })
    return r.ok
  } catch {
    return false
  } finally {
    ctrl.abort()
  }
}
