import { memo, useEffect, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { AppMarkdown } from '../markdown/AppMarkdown'
import {
  fetchHead,
  fileAvailable,
  formatSize,
  parseDelimited,
  turnFileBadge,
  turnFileKind,
  type TurnFile,
  type TurnFileKind,
} from '../../lib/turnFiles'

// How much of a file a preview reads, and shows.
const PREVIEW_BYTES = 64 * 1024
const TABLE_ROWS = 20
const TEXT_LINES = 12

const BADGE_TONE: Record<TurnFileKind, string> = {
  image: 'bg-violet-50 text-violet-600',
  markdown: 'bg-sky-50 text-sky-600',
  table: 'bg-emerald-50 text-emerald-600',
  text: 'bg-gray-100 text-gray-600',
  other: 'bg-amber-50 text-amber-700',
}

type Head = { text: string; truncated: boolean } | null | undefined

/** A text preview's first bytes; ``null`` once the file is known gone. */
function useHead(url: string, enabled: boolean): Head {
  const [head, setHead] = useState<Head>(undefined)
  useEffect(() => {
    if (!enabled) return
    let live = true
    fetchHead(url, PREVIEW_BYTES)
      .then(h => { if (live) setHead(h) })
      .catch(() => { if (live) setHead(null) })
    return () => { live = false }
  }, [url, enabled])
  return head
}

/** Whether a no-preview file can still be downloaded. */
function useAvailable(url: string, enabled: boolean): boolean | undefined {
  const [ok, setOk] = useState<boolean | undefined>(undefined)
  useEffect(() => {
    if (!enabled) return
    let live = true
    fileAvailable(url).then(v => { if (live) setOk(v) })
    return () => { live = false }
  }, [url, enabled])
  return ok
}

function MarkdownPreview({ text }: { text: string }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  return (
    <div>
      <div
        data-testid="turn-file-md"
        className={`prose prose-sm prose-neutral max-w-none break-words ${open ? '' : 'max-h-24 overflow-hidden [mask-image:linear-gradient(to_bottom,black_60%,transparent)]'}`}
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

function TablePreview({ text, name }: { text: string; name: string }) {
  const { t } = useTranslation()
  const rows = parseDelimited(text, name, TABLE_ROWS + 1)
  if (rows.length === 0) return null
  const [header, ...body] = rows
  const shown = body.slice(0, TABLE_ROWS - 1)
  return (
    <div>
      <div className="overflow-x-auto max-h-72 overflow-y-auto rounded border border-gray-100">
        <table data-testid="turn-file-table" className="text-xs text-gray-700 border-collapse">
          <thead className="bg-gray-50 sticky top-0">
            <tr>{header.map((h, i) => <th key={i} className="px-2 py-1 text-left font-medium border-b border-gray-200 whitespace-nowrap">{h}</th>)}</tr>
          </thead>
          <tbody>
            {shown.map((r, i) => (
              <tr key={i} className="odd:bg-white even:bg-gray-50/50">
                {r.map((c, j) => <td key={j} className="px-2 py-0.5 border-b border-gray-100 whitespace-nowrap">{c}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {body.length > shown.length && (
        <div className="mt-1 text-[11px] text-gray-400">{t('turnFiles.firstRows', { count: TABLE_ROWS })}</div>
      )}
    </div>
  )
}

function TextPreview({ text }: { text: string }) {
  const lines = text.split('\n')
  return (
    <pre data-testid="turn-file-text" className="text-xs text-gray-700 bg-gray-50 rounded border border-gray-100 p-2 overflow-x-auto max-h-60">
      {lines.slice(0, TEXT_LINES).join('\n')}{lines.length > TEXT_LINES ? '\n…' : ''}
    </pre>
  )
}

function ImagePreview({ file, onGone }: { file: TurnFile; onGone: () => void }) {
  const [full, setFull] = useState(false)
  return (
    <>
      <button type="button" onClick={() => setFull(true)} className="block">
        <img
          data-testid="turn-file-thumb"
          src={file.url}
          alt={file.name}
          onError={onGone}
          className="max-h-48 max-w-full rounded-lg border border-gray-100 object-contain"
        />
      </button>
      {full && (
        <div
          role="dialog"
          data-testid="turn-file-full"
          onClick={() => setFull(false)}
          className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-6 cursor-zoom-out"
        >
          <img src={file.url} alt={file.name} className="max-h-full max-w-full rounded shadow-lg" />
        </div>
      )}
    </>
  )
}

function FileCard({ file }: { file: TurnFile }) {
  const { t } = useTranslation()
  const kind = turnFileKind(file.name)
  // A report's text is the result card right above: no second copy.
  const textual = !file.report && (kind === 'markdown' || kind === 'table' || kind === 'text')
  const head = useHead(file.url, textual)
  const available = useAvailable(file.url, !textual && kind !== 'image')
  const [imageGone, setImageGone] = useState(false)
  const gone = head === null || available === false || imageGone

  let preview: ReactNode = null
  if (!gone && kind === 'image') {
    preview = <ImagePreview file={file} onGone={() => setImageGone(true)} />
  } else if (!gone && head) {
    if (kind === 'markdown') preview = <MarkdownPreview text={head.text} />
    else if (kind === 'table') preview = <TablePreview text={head.text} name={file.name} />
    else preview = <TextPreview text={head.text} />
  }

  return (
    <div
      data-testid="turn-file"
      data-file-name={file.name}
      data-unavailable={gone ? 'true' : undefined}
      className={`rounded-xl border bg-white p-3 ${textual && !gone ? 'sm:col-span-2' : ''} ${gone ? 'border-dashed border-gray-200' : 'border-gray-200'}`}
    >
      <div className="flex items-center gap-2.5">
        <span className={`shrink-0 w-9 h-9 rounded-lg flex items-center justify-center text-[10px] font-bold ${BADGE_TONE[kind]}`}>
          {turnFileBadge(file.name)}
        </span>
        <div className="min-w-0 flex-1">
          <div className={`text-sm font-medium truncate ${gone ? 'text-gray-400 line-through' : 'text-gray-800'}`} title={file.path}>
            {file.name}
          </div>
          <div className="text-[11px] text-gray-400">
            {gone
              ? t('turnFiles.unavailable')
              : file.snapshot
                ? formatSize(file.size)
                : `${formatSize(file.size)} · ${t('turnFiles.liveCopy')}`}
          </div>
        </div>
        {!gone && (
          <a
            href={file.url}
            download={file.name}
            data-testid="turn-file-download"
            className="shrink-0 px-2.5 py-1 text-xs rounded-md border border-gray-200 text-indigo-600 hover:bg-indigo-50"
          >
            {t('turnFiles.download')}
          </a>
        )}
      </div>
      {preview && <div className="mt-2.5">{preview}</div>}
      {!gone && head?.truncated && kind !== 'table' && (
        <div className="mt-1 text-[11px] text-gray-400">{t('turnFiles.previewCut')}</div>
      )}
    </div>
  )
}

/** The files one turn handed to the user, under that turn's result.
 *  The same card, label and whole-line Show/Hide as a report
 *  (ResultCard): open with the latest answer, an earlier turn's folded
 *  to the files' names. A click pins the user's choice. */
export const TurnFiles = memo(function TurnFiles({
  files,
  defaultOpen,
}: {
  files: TurnFile[]
  defaultOpen: boolean
}) {
  const { t } = useTranslation()
  const [pinned, setPinned] = useState<boolean | null>(null)
  const open = pinned ?? defaultOpen
  if (files.length === 0) return null
  return (
    <div
      data-testid="turn-files"
      className={`bg-white rounded-2xl border border-gray-200 shadow-sm ${open ? 'p-5 sm:p-6' : 'px-5 py-3'}`}
    >
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setPinned(!open)}
        className={`w-full text-left flex items-center gap-2 ${open ? 'mb-3' : ''}`}
      >
        <span className="w-1.5 h-1.5 rounded-full bg-indigo-400 shrink-0" />
        <span className="text-[11px] font-semibold uppercase tracking-[0.08em] text-indigo-500 shrink-0">
          {t('turnFiles.title', { count: files.length })}
        </span>
        {!open && (
          <span className="text-[15px] font-medium text-gray-800 truncate min-w-0">
            {files.map(f => f.name).join(', ')}
          </span>
        )}
        <span className="ml-auto text-xs text-indigo-500 hover:text-indigo-700 shrink-0">
          {open ? t('tasks.hideResult') : `${t('tasks.viewResult')} ›`}
        </span>
      </button>
      {open && (
        <div className="grid gap-2 sm:grid-cols-2">
          {files.map(f => <FileCard key={f.url} file={f} />)}
        </div>
      )}
    </div>
  )
})
