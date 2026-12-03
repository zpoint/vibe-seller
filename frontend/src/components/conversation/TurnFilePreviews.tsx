import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AppMarkdown } from '../markdown/AppMarkdown'
import { parseDelimited, readFirstSheet, type TurnFile } from '../../lib/turnFiles'

// How much a preview shows.
export const TABLE_ROWS = 20
const TEXT_LINES = 12
const PDF_WIDTH = 220

// The soft panel every preview sits in, under the file's chip.
export const PANEL = 'rounded-lg border border-gray-100 bg-gray-50/70'

export function MarkdownPreview({ text }: { text: string }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  return (
    <div className={`${PANEL} px-4 py-3`}>
      <div
        data-testid="turn-file-md"
        className={`prose prose-sm prose-neutral max-w-none break-words prose-headings:mt-0 prose-h1:text-base prose-h2:text-sm ${open ? '' : 'max-h-28 overflow-hidden [mask-image:linear-gradient(to_bottom,black_55%,transparent)]'}`}
      >
        <AppMarkdown>{text}</AppMarkdown>
      </div>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(o => !o)}
        className="mt-1 text-xs text-indigo-500 hover:text-indigo-700"
      >
        {open ? t('turnFiles.showLess') : t('turnFiles.showMore')}
      </button>
    </div>
  )
}

/** First rows as a table: a CSV/TSV's or a workbook's first sheet. */
export function DataTable({
  rows,
  more,
  caption,
}: {
  rows: string[][]
  more: boolean
  caption?: string
}) {
  const { t } = useTranslation()
  if (rows.length === 0) return null
  const [header, ...body] = rows
  return (
    <div>
      {caption && <div className="mb-1.5 text-[11px] font-medium text-gray-500">{caption}</div>}
      <div className={`${PANEL} overflow-auto max-h-72 bg-white`}>
        <table data-testid="turn-file-table" className="text-xs text-gray-700 border-collapse">
          <thead className="bg-gray-50 sticky top-0">
            <tr>{header.map((h, i) => <th key={i} className="px-2.5 py-1.5 text-left font-medium text-gray-600 border-b border-gray-200 whitespace-nowrap">{h}</th>)}</tr>
          </thead>
          <tbody>
            {body.map((r, i) => (
              <tr key={i} className="odd:bg-white even:bg-gray-50/60">
                {r.map((c, j) => <td key={j} className="px-2.5 py-1 border-b border-gray-100 whitespace-nowrap max-w-[18rem] overflow-hidden text-ellipsis">{c}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {more && (
        <div className="mt-1 text-[11px] text-gray-400">{t('turnFiles.firstRows', { count: TABLE_ROWS })}</div>
      )}
    </div>
  )
}

export function DelimitedPreview({ text, name }: { text: string; name: string }) {
  const rows = parseDelimited(text, name, TABLE_ROWS + 1)
  return <DataTable rows={rows.slice(0, TABLE_ROWS)} more={rows.length > TABLE_ROWS} />
}

export function TextPreview({ text }: { text: string }) {
  const lines = text.split('\n')
  return (
    <pre data-testid="turn-file-text" className={`${PANEL} text-xs text-gray-700 p-3 overflow-x-auto max-h-60`}>
      {lines.slice(0, TEXT_LINES).join('\n')}{lines.length > TEXT_LINES ? '\n…' : ''}
    </pre>
  )
}

export function ImagePreview({ file, onGone }: { file: TurnFile; onGone: () => void }) {
  const [full, setFull] = useState(false)
  const thumb = useRef<HTMLButtonElement>(null)
  const dialog = useRef<HTMLDivElement>(null)
  // The full-size view closes on Escape or a click; focus moves into it
  // while open and back to the thumbnail after.
  useEffect(() => {
    if (!full) return
    dialog.current?.focus()
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.stopPropagation(); setFull(false) }
    }
    window.addEventListener('keydown', onKey)
    const back = thumb.current
    return () => { window.removeEventListener('keydown', onKey); back?.focus() }
  }, [full])
  return (
    <>
      {/* A fixed 16:10 box, the image fitted inside: a wide chart and a
          tall photo take the same space, with no strip of empty card. */}
      <button
        ref={thumb}
        type="button"
        onClick={() => setFull(true)}
        className={`${PANEL} w-full aspect-[16/10] p-2 flex items-center justify-center overflow-hidden cursor-zoom-in`}
      >
        <img
          data-testid="turn-file-thumb"
          src={file.url}
          alt={file.name}
          onError={onGone}
          className="max-h-full max-w-full rounded object-contain"
        />
      </button>
      {full && (
        <div
          ref={dialog}
          role="dialog"
          aria-modal="true"
          aria-label={file.name}
          tabIndex={-1}
          data-testid="turn-file-full"
          onClick={() => setFull(false)}
          className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-6 cursor-zoom-out outline-none"
        >
          <img src={file.url} alt={file.name} className="max-h-full max-w-full rounded shadow-lg" />
        </div>
      )}
    </>
  )
}

/** A workbook's first sheet, first rows. *data* is the whole file. */
export function SheetPreview({ data }: { data: ArrayBuffer }) {
  const { t } = useTranslation()
  const [sheet, setSheet] = useState<{ sheet: string; rows: string[][] } | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let live = true
    readFirstSheet(data, TABLE_ROWS + 1)
      .then(s => { if (live) setSheet(s) })
      .catch(() => { if (live) setFailed(true) })
    return () => { live = false }
  }, [data])
  if (failed) return <div className="text-[11px] text-gray-400">{t('turnFiles.noPreview')}</div>
  if (!sheet) return <div className={`${PANEL} h-16 animate-pulse`} />
  return (
    <DataTable
      rows={sheet.rows.slice(0, TABLE_ROWS)}
      more={sheet.rows.length > TABLE_ROWS}
      caption={t('turnFiles.sheet', { name: sheet.sheet })}
    />
  )
}

/** A PDF's first page, drawn by pdf.js (loaded with the first PDF). */
export function PdfPreview({ data }: { data: ArrayBuffer }) {
  const { t } = useTranslation()
  const canvas = useRef<HTMLCanvasElement>(null)
  const [pages, setPages] = useState<number | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let live = true
    import('../../lib/pdfThumb')
      .then(({ renderFirstPage }) => renderFirstPage(data, canvas.current!, PDF_WIDTH))
      .then(n => { if (live) setPages(n) })
      .catch(() => { if (live) setFailed(true) })
    return () => { live = false }
  }, [data])
  if (failed) return <div className="text-[11px] text-gray-400">{t('turnFiles.noPreview')}</div>
  return (
    <div className={`${PANEL} inline-flex flex-col items-start gap-1 p-2`}>
      <canvas
        ref={canvas}
        data-testid="turn-file-pdf"
        data-rendered={pages != null ? 'true' : undefined}
        className="rounded bg-white shadow-sm"
        style={{ width: PDF_WIDTH }}
      />
      {pages != null && (
        <span className="text-[11px] text-gray-400">{t('turnFiles.pdfPages', { count: pages })}</span>
      )}
    </div>
  )
}
