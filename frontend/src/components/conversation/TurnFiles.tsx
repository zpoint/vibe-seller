import { memo, useEffect, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import {
  CARD_FILES,
  fetchBytes,
  fetchHead,
  fileAvailable,
  formatSize,
  previewKind,
  turnFileBadge,
  turnFileKind,
  turnZipUrl,
  type TurnFile,
  type TurnFileKind,
} from '../../lib/turnFiles'
import {
  DelimitedPreview,
  ImagePreview,
  MarkdownPreview,
  PdfPreview,
  SheetPreview,
  TextPreview,
} from './TurnFilePreviews'

// How much of a text file a preview reads.
const PREVIEW_BYTES = 64 * 1024

const TONE: Record<TurnFileKind, string> = {
  image: 'bg-violet-50 text-violet-600 ring-violet-100',
  markdown: 'bg-sky-50 text-sky-600 ring-sky-100',
  table: 'bg-emerald-50 text-emerald-600 ring-emerald-100',
  sheet: 'bg-emerald-50 text-emerald-700 ring-emerald-100',
  pdf: 'bg-rose-50 text-rose-600 ring-rose-100',
  text: 'bg-gray-100 text-gray-600 ring-gray-200',
  other: 'bg-amber-50 text-amber-700 ring-amber-100',
}

const TEXTUAL = new Set<TurnFileKind>(['markdown', 'table', 'text'])
const BINARY = new Set<TurnFileKind>(['sheet', 'pdf'])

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

/** A workbook's or PDF's bytes (capped by ``previewKind``); ``null``
 *  once the file is known gone. */
function useBytes(url: string, enabled: boolean): ArrayBuffer | null | undefined {
  const [data, setData] = useState<ArrayBuffer | null | undefined>(undefined)
  useEffect(() => {
    if (!enabled) return
    let live = true
    fetchBytes(url)
      .then(d => { if (live) setData(d) })
      .catch(() => { if (live) setData(null) })
    return () => { live = false }
  }, [url, enabled])
  return data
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

function DownloadIcon() {
  return (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" className="w-3.5 h-3.5" aria-hidden="true">
      <path d="M8 2.5v8m0 0L4.75 7.25M8 10.5l3.25-3.25M3 13h10" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

function FileCard({ file }: { file: TurnFile }) {
  const { t } = useTranslation()
  const kind = previewKind(file)
  const head = useHead(file.url, TEXTUAL.has(kind))
  const bytes = useBytes(file.url, BINARY.has(kind))
  const available = useAvailable(file.url, kind === 'other')
  const [imageGone, setImageGone] = useState(false)
  const gone = head === null || bytes === null || available === false || imageGone

  let preview: ReactNode = null
  if (!gone) {
    if (kind === 'image') preview = <ImagePreview file={file} onGone={() => setImageGone(true)} />
    else if (head && kind === 'markdown') preview = <MarkdownPreview text={head.text} />
    else if (head && kind === 'table') preview = <DelimitedPreview text={head.text} name={file.name} />
    else if (head && kind === 'text') preview = <TextPreview text={head.text} />
    else if (bytes && kind === 'sheet') preview = <SheetPreview data={bytes} />
    else if (bytes && kind === 'pdf') preview = <PdfPreview data={bytes} />
  }
  // A document preview (text, table, workbook, PDF) takes the whole row;
  // an image or a download-only file is a card two to a row.
  const wide = !gone && kind !== 'other' && kind !== 'image'

  return (
    <div
      data-testid="turn-file"
      data-file-name={file.name}
      data-unavailable={gone ? 'true' : undefined}
      className={`rounded-xl border bg-white p-3 transition-colors ${wide ? 'sm:col-span-2' : ''} ${gone ? 'border-dashed border-gray-200' : 'border-gray-200 hover:border-gray-300'}`}
    >
      <div className="flex items-center gap-3">
        <span className={`shrink-0 w-10 h-10 rounded-lg ring-1 ring-inset flex items-center justify-center text-[10px] font-bold tracking-wide ${TONE[kind === 'other' ? 'other' : kind]}`}>
          {turnFileBadge(file.name)}
        </span>
        <div className="min-w-0 flex-1">
          <div className={`text-sm font-medium truncate ${gone ? 'text-gray-400 line-through' : 'text-gray-900'}`} title={file.path}>
            {file.name}
          </div>
          <div className="text-[11px] text-gray-400 truncate">
            {gone
              ? t('turnFiles.unavailable')
              : file.snapshot
                ? `${turnFileBadge(file.name)} · ${formatSize(file.size)}`
                : `${formatSize(file.size)} · ${t('turnFiles.liveCopy')}`}
          </div>
        </div>
        {!gone && (
          <a
            href={file.url}
            download={file.name}
            data-testid="turn-file-download"
            title={t('turnFiles.download')}
            className="shrink-0 inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium rounded-lg border border-gray-200 text-indigo-600 hover:bg-indigo-50 hover:border-indigo-200"
          >
            <DownloadIcon />
            {t('turnFiles.download')}
          </a>
        )}
      </div>
      {preview && <div className="mt-3">{preview}</div>}
      {!gone && head?.truncated && kind !== 'table' && (
        <div className="mt-1 text-[11px] text-gray-400">{t('turnFiles.previewCut')}</div>
      )}
    </div>
  )
}

/** One line of the folded rest: a small thumbnail (images, loaded only
 *  when scrolled into view) or the type badge, the name, the size and a
 *  download. No preview fetch: a turn may list hundreds. */
function FileRow({ file }: { file: TurnFile }) {
  const { t } = useTranslation()
  const kind = turnFileKind(file.name)
  const [thumbGone, setThumbGone] = useState(false)
  return (
    <li
      data-testid="turn-file-row"
      data-file-name={file.name}
      className="flex items-center gap-2.5 px-2 py-1.5 rounded-lg hover:bg-gray-50"
    >
      {kind === 'image' && !thumbGone ? (
        <img
          src={file.url}
          alt=""
          loading="lazy"
          onError={() => setThumbGone(true)}
          className="shrink-0 w-7 h-7 rounded-md object-cover ring-1 ring-inset ring-gray-200 bg-gray-50"
        />
      ) : (
        <span className={`shrink-0 w-7 h-7 rounded-md ring-1 ring-inset flex items-center justify-center text-[8px] font-bold tracking-wide ${TONE[kind]}`}>
          {turnFileBadge(file.name)}
        </span>
      )}
      <span className="min-w-0 flex-1 text-[13px] text-gray-800 truncate" title={file.path}>
        {file.name}
      </span>
      <span className="shrink-0 text-[11px] text-gray-400 tabular-nums">{formatSize(file.size)}</span>
      <a
        href={file.url}
        download={file.name}
        data-testid="turn-file-download"
        title={t('turnFiles.download')}
        aria-label={`${t('turnFiles.download')} ${file.name}`}
        className="shrink-0 p-1.5 rounded-md text-gray-400 hover:text-indigo-600 hover:bg-indigo-50"
      >
        <DownloadIcon />
      </a>
    </li>
  )
}

/** The files one turn handed to the user, under that turn's result.
 *  The same card, label and whole-line Show/Hide as a report
 *  (ResultCard): open with the latest answer, an earlier turn's folded
 *  to the files' names. A click pins the user's choice.
 *
 *  The first ``CARD_FILES`` are cards with a preview, in the order the
 *  agent listed them; any more fold into one scrolling list of rows, so
 *  a turn of hundreds of files stays one card tall. With more than one
 *  file, the header offers the whole turn as a ZIP. */
export const TurnFiles = memo(function TurnFiles({
  taskId,
  files,
  defaultOpen,
}: {
  taskId: string
  files: TurnFile[]
  defaultOpen: boolean
}) {
  const { t } = useTranslation()
  const [pinned, setPinned] = useState<boolean | null>(null)
  const [restOpen, setRestOpen] = useState(false)
  const open = pinned ?? defaultOpen
  if (files.length === 0) return null
  const cards = files.slice(0, CARD_FILES)
  const rest = files.slice(CARD_FILES)
  const zip = files.length > 1 ? turnZipUrl(taskId, files) : null
  const shown = files.slice(0, 3).map(f => f.name).join(', ')
  return (
    <div
      data-testid="turn-files"
      className={`bg-white rounded-2xl border border-gray-200 shadow-sm ${open ? 'p-5 sm:p-6' : 'px-5 py-3'}`}
    >
      <div className={`flex items-center gap-2 ${open ? 'mb-3' : ''}`}>
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setPinned(!open)}
          className="flex-1 min-w-0 text-left flex items-center gap-2"
        >
          <span className="w-1.5 h-1.5 rounded-full bg-gray-400 shrink-0" />
          <span className="text-[11px] font-semibold uppercase tracking-[0.08em] text-gray-500 shrink-0">
            {t('turnFiles.title', { count: files.length })}
          </span>
          {!open && (
            <span className="text-[15px] font-medium text-gray-800 truncate min-w-0">
              {files.length > 3 ? `${shown}…` : shown}
            </span>
          )}
          <span className="ml-auto text-xs text-indigo-500 hover:text-indigo-700 shrink-0">
            {open ? t('tasks.hideResult') : `${t('tasks.viewResult')} ›`}
          </span>
        </button>
        {zip && (
          <>
            <span className="text-gray-200 shrink-0">|</span>
            <a
              href={zip}
              download
              data-testid="turn-files-zip"
              className="text-xs text-indigo-500 hover:text-indigo-700 shrink-0"
            >
              {t('turnFiles.downloadAll')}
            </a>
          </>
        )}
      </div>
      {open && (
        <>
          <div className="grid gap-2.5 sm:grid-cols-2 items-start">
            {cards.map(f => <FileCard key={f.url} file={f} />)}
          </div>
          {rest.length > 0 && (
            <div data-testid="turn-files-rest" className="mt-2.5 rounded-xl border border-gray-200">
              <button
                type="button"
                aria-expanded={restOpen}
                onClick={() => setRestOpen(o => !o)}
                className="w-full flex items-center gap-2 px-3 py-2 text-left"
              >
                <span className="text-[13px] font-medium text-gray-700">
                  {t('turnFiles.more', { count: rest.length })}
                </span>
                <span className="ml-auto text-xs text-indigo-500 hover:text-indigo-700 shrink-0">
                  {restOpen ? t('tasks.hideResult') : `${t('tasks.viewResult')} ›`}
                </span>
              </button>
              {restOpen && (
                <ul className="max-h-80 overflow-y-auto border-t border-gray-100 p-1">
                  {rest.map(f => <FileRow key={f.url} file={f} />)}
                </ul>
              )}
            </div>
          )}
        </>
      )}
    </div>
  )
})
