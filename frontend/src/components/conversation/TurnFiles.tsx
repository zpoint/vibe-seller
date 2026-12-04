import { memo, useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import {
  LIST_FILES,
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

/** A file's preview (by ``previewKind``) and whether the file is gone:
 *  the bytes a preview needs are read once, a no-preview file is only
 *  checked to still exist. */
function useFilePreview(file: TurnFile): { kind: TurnFileKind; gone: boolean; preview: ReactNode; cut: boolean } {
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
  return { kind, gone, preview, cut: !gone && !!head?.truncated && kind !== 'table' }
}

/** A file's card in the preview popup: badge, name, size, download and
 *  its preview. */
function FileCard({ file }: { file: TurnFile }) {
  const { t } = useTranslation()
  const { kind, gone, preview, cut } = useFilePreview(file)

  return (
    <div
      data-testid="turn-file"
      data-file-name={file.name}
      data-unavailable={gone ? 'true' : undefined}
      className={`rounded-xl border bg-white p-3 ${gone ? 'border-dashed border-gray-200' : 'border-gray-200'}`}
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
      {cut && <div className="mt-1 text-[11px] text-gray-400">{t('turnFiles.previewCut')}</div>}
    </div>
  )
}

/** A turn's lone file: the same row as in a list, its preview open under
 *  it in the same box (a no-preview file is the row alone). */
function SingleFile({ file, onPreview }: { file: TurnFile; onPreview: (f: TurnFile) => void }) {
  const { t } = useTranslation()
  const { kind, gone, preview, cut } = useFilePreview(file)
  return (
    <div data-testid="turn-file" data-file-name={file.name} data-unavailable={gone ? 'true' : undefined}>
      <FileRow file={file} onPreview={onPreview} gone={gone} />
      {preview && (
        <div className="border-t border-gray-100 px-2.5 pt-3 pb-2">
          {/* An image keeps a thumbnail's size; full size is a click away. */}
          {kind === 'image' ? <div className="max-w-sm">{preview}</div> : preview}
          {cut && <div className="mt-1 text-[11px] text-gray-400">{t('turnFiles.previewCut')}</div>}
        </div>
      )}
    </div>
  )
}

/** One file's row: a small thumbnail (images, loaded only when scrolled
 *  into view) or the type badge, the name, the size and a download. It
 *  reads nothing itself: a turn may list hundreds. A file with a preview
 *  opens it in a popup on a click anywhere on the row but the download;
 *  any other row does nothing on a click. *gone* (known only for a lone
 *  file, SingleFile) says so in place of the size and the download. */
function FileRow({ file, onPreview, gone = false }: { file: TurnFile; onPreview: (f: TurnFile) => void; gone?: boolean }) {
  const { t } = useTranslation()
  const kind = turnFileKind(file.name)
  const previewable = !gone && previewKind(file) !== 'other'
  const [thumbGone, setThumbGone] = useState(false)
  const body = (
    <>
      {kind === 'image' && !thumbGone ? (
        <img
          src={file.url}
          alt=""
          loading="lazy"
          onError={() => setThumbGone(true)}
          className="shrink-0 w-8 h-8 rounded-md object-cover ring-1 ring-inset ring-gray-200 bg-gray-50"
        />
      ) : (
        <span className={`shrink-0 w-8 h-8 rounded-md ring-1 ring-inset flex items-center justify-center text-[9px] font-bold tracking-wide ${TONE[kind]}`}>
          {turnFileBadge(file.name)}
        </span>
      )}
      <span className={`min-w-0 flex-1 text-[13px] truncate ${gone ? 'text-gray-400 line-through' : 'text-gray-800'}`} title={file.path}>
        {file.name}
      </span>
      <span className="shrink-0 max-w-[50%] truncate text-[11px] text-gray-400 tabular-nums">
        {gone
          ? t('turnFiles.unavailable')
          : file.snapshot === false ? `${formatSize(file.size)} · ${t('turnFiles.liveCopy')}` : formatSize(file.size)}
      </span>
    </>
  )
  return (
    <div
      data-testid="turn-file-row"
      data-file-name={file.name}
      className="flex items-center gap-1 pr-2.5 rounded-lg hover:bg-gray-50"
    >
      {previewable ? (
        <button
          type="button"
          data-testid="turn-file-open"
          onClick={() => onPreview(file)}
          title={t('turnFiles.preview')}
          className="min-w-0 flex-1 flex items-center gap-3 pl-2.5 py-2 text-left cursor-pointer"
        >
          {body}
        </button>
      ) : (
        <div className="min-w-0 flex-1 flex items-center gap-3 pl-2.5 py-2">{body}</div>
      )}
      {!gone && (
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
      )}
    </div>
  )
}

/** The files one turn handed to the user, inside that turn's result card
 *  (ResultCard), under the answer: a small label with the count and, for
 *  several, the whole turn as a ZIP.
 *
 *  One style for any count: a list of rows — the first ``LIST_FILES``
 *  in the agent's order, the rest behind a "N more" toggle, scrolling
 *  inside the card once open so hundreds stay one card tall. Only a lone
 *  file's preview is open under its row; in a list (a mix of previews
 *  reads as clutter) a file with a preview opens it in a popup from its
 *  row. */
export const TurnFilesSection = memo(function TurnFilesSection({
  taskId,
  files,
}: {
  taskId: string
  files: TurnFile[]
}) {
  const { t } = useTranslation()
  const [restOpen, setRestOpen] = useState(false)
  const [previewing, setPreviewing] = useState<TurnFile | null>(null)
  if (files.length === 0) return null
  const rest = Math.max(0, files.length - LIST_FILES)
  const zip = files.length > 1 ? turnZipUrl(taskId, files) : null
  return (
    <div data-testid="turn-files" className="mt-5 pt-4 border-t border-gray-100">
      <div className="flex items-center gap-2 mb-2.5">
        <span className="text-[11px] font-semibold uppercase tracking-[0.08em] text-gray-500">
          {t('turnFiles.title', { count: files.length })}
        </span>
        {zip && (
          <a
            href={zip}
            download
            data-testid="turn-files-zip"
            className="ml-auto text-xs text-indigo-500 hover:text-indigo-700 shrink-0"
          >
            {t('turnFiles.downloadAll')}
          </a>
        )}
      </div>
      <div data-testid="turn-files-list" className="rounded-xl border border-gray-200">
        <ul className={`p-1 divide-y divide-gray-100 ${restOpen ? 'max-h-96 overflow-y-auto' : ''}`}>
          {files.length === 1
            ? <li><SingleFile file={files[0]} onPreview={setPreviewing} /></li>
            : (restOpen ? files : files.slice(0, LIST_FILES)).map(f => <li key={f.url}><FileRow file={f} onPreview={setPreviewing} /></li>)}
        </ul>
        {rest > 0 && (
          <button
            type="button"
            aria-expanded={restOpen}
            data-testid="turn-files-more"
            onClick={() => setRestOpen(o => !o)}
            className="w-full flex items-center gap-2 px-3 py-2 text-left border-t border-gray-100 text-xs text-indigo-500 hover:text-indigo-700 hover:bg-gray-50 rounded-b-xl"
          >
            {restOpen ? t('turnFiles.showLess') : `${t('turnFiles.more', { count: rest })} ›`}
          </button>
        )}
      </div>
      {previewing && <PreviewDialog file={previewing} onClose={() => setPreviewing(null)} />}
    </div>
  )
})

/** A listed file's preview in a popup: the same card a lone file shows.
 *  Escape, a click outside or the close button closes it; an Escape meant
 *  for the full-size image inside closes only that. */
function PreviewDialog({ file, onClose }: { file: TurnFile; onClose: () => void }) {
  const { t } = useTranslation()
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const back = document.activeElement as HTMLElement | null
    ref.current?.focus()
    return () => { back?.focus() }
  }, [])
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={file.name}
      data-testid="turn-file-dialog"
      tabIndex={-1}
      ref={ref}
      onClick={e => { if (e.target === e.currentTarget) onClose() }}
      onKeyDown={e => {
        if (e.key !== 'Escape') return
        if ((e.target as Element).closest('[data-testid="turn-file-full"]')) return
        e.stopPropagation()
        onClose()
      }}
      className="fixed inset-0 z-40 bg-black/40 flex items-center justify-center p-4 sm:p-8 outline-none"
    >
      <div className="relative w-full max-w-3xl max-h-[85vh] overflow-y-auto rounded-2xl bg-white shadow-xl p-4 sm:p-5">
        <button
          type="button"
          onClick={onClose}
          aria-label={t('turnFiles.closePreview')}
          data-testid="turn-file-dialog-close"
          className="absolute top-3 right-3 z-10 w-8 h-8 rounded-full flex items-center justify-center text-gray-400 hover:text-gray-700 hover:bg-gray-100"
        >
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" className="w-4 h-4" aria-hidden="true">
            <path d="M4 4l8 8M12 4l-8 8" strokeLinecap="round" />
          </svg>
        </button>
        <div className="pr-10">
          <FileCard file={file} />
        </div>
      </div>
    </div>
  )
}
