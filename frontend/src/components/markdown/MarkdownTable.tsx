import { useEffect, useRef, useState, type ComponentProps, type KeyboardEvent, type MouseEvent } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { copyText } from '../../lib/clipboard'
import { sendEvent } from '../../lib/telemetry'
import { FrontendEvent } from '../../lib/telemetryEvents'
import { downloadName, tableRows, toSheetRows, toTsv } from '../../lib/tableData'

type Props = ComponentProps<'table'> & {
  /** react-markdown's syntax-tree node: never reaches the DOM. */
  node?: unknown
}

const TOOL_BTN =
  'inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[12px] font-medium text-gray-500 hover:bg-gray-100 hover:text-gray-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500'

/**
 * Every markdown table the app renders (agent messages, task results,
 * plans, workspace files).
 *
 * The table scrolls sideways inside its own box — a wide table never
 * stretches the page, and its scrollbar sits under the table rather
 * than under the whole report. Long cells wrap (lib/markdownPlugins).
 * Above it, shown on hover: open the table full screen, copy it (pastes
 * into a spreadsheet as cells), download it as an Excel file.
 *
 * Everything here works on the table already on the page: no request,
 * and copy / download read the cells only when clicked.
 */
export function MarkdownTable({ node, children, ...props }: Props) {
  void node
  const { t } = useTranslation()
  const wrapRef = useRef<HTMLDivElement>(null)
  const tableRef = useRef<HTMLTableElement>(null)
  const boxRef = useRef<HTMLDivElement>(null)
  // Which sides have more table out of view. macOS hides scrollbars
  // until you scroll, so without a shade a wide table just looks cut.
  const [more, setMore] = useState({ left: false, right: false })
  // The heading the table sits under, read when full screen opens.
  const [fullscreen, setFullscreen] = useState<{ title: string } | null>(null)
  const [copied, setCopied] = useState<'ok' | 'failed' | null>(null)

  useEffect(() => {
    const box = boxRef.current
    if (!box) return
    const update = () => {
      const left = box.scrollLeft > 1
      const right = box.scrollLeft + box.clientWidth < box.scrollWidth - 1
      setMore((m) => (m.left === left && m.right === right ? m : { left, right }))
    }
    update()
    // The box resizes with the window; the table grows while a message
    // streams in. Both are layout reads on change only, never per frame.
    const ro = new ResizeObserver(update)
    ro.observe(box)
    if (tableRef.current) ro.observe(tableRef.current)
    box.addEventListener('scroll', update, { passive: true })
    return () => {
      ro.disconnect()
      box.removeEventListener('scroll', update)
    }
  }, [])

  useEffect(() => {
    if (!copied) return
    const id = setTimeout(() => setCopied(null), 1500)
    return () => clearTimeout(id)
  }, [copied])

  const copy = async () => {
    if (!tableRef.current) return
    const ok = await copyText(toTsv(tableRows(tableRef.current)))
    setCopied(ok ? 'ok' : 'failed')
    sendEvent(FrontendEvent.MARKDOWN_TABLE_ACTION, { action: 'copy', ok })
  }

  const download = async () => {
    if (!tableRef.current) return
    const rows = toSheetRows(tableRows(tableRef.current))
    const name = downloadName(wrapRef.current, t('markdownTable.fileName'))
    // Loaded on the first download, not with the page.
    const { utils, writeFile } = await import('xlsx')
    const book = utils.book_new()
    utils.book_append_sheet(book, utils.aoa_to_sheet(rows), 'Sheet1')
    writeFile(book, `${name}.xlsx`)
    sendEvent(FrontendEvent.MARKDOWN_TABLE_ACTION, { action: 'download' })
  }

  const tools = (inFullscreen: boolean) => (
    <>
      {!inFullscreen && (
        <button
          type="button"
          className={TOOL_BTN}
          onClick={() => {
            setFullscreen({ title: downloadName(wrapRef.current, '') })
            sendEvent(FrontendEvent.MARKDOWN_TABLE_ACTION, { action: 'fullscreen' })
          }}
        >
          <svg className="h-3.5 w-3.5" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
            <path d="M2 6V2h4M14 6V2h-4M2 10v4h4M14 10v4h-4" />
          </svg>
          {t('markdownTable.fullscreen')}
        </button>
      )}
      <button type="button" className={TOOL_BTN} onClick={copy} aria-live="polite">
        {copied === 'ok'
          ? t('markdownTable.copied')
          : copied === 'failed'
            ? t('markdownTable.copyFailed')
            : t('markdownTable.copy')}
      </button>
      <button type="button" className={TOOL_BTN} onClick={download}>
        {t('markdownTable.download')}
      </button>
    </>
  )

  return (
    <div ref={wrapRef} className="md-table group">
      {/* Sticks to the top of the view while the table is on screen, so
          full screen is in reach from the middle of a 40-row table. The
          strip itself lets clicks through; the buttons take clicks only
          while shown (hover, keyboard focus, or a touch screen). */}
      <div className="pointer-events-none sticky top-0 z-10 flex h-7 items-center justify-end">
        <div className="flex items-center gap-0.5 rounded-md border border-gray-200 bg-white/95 px-0.5 opacity-0 shadow-sm transition-opacity group-hover:pointer-events-auto group-hover:opacity-100 focus-within:pointer-events-auto focus-within:opacity-100 [@media(hover:none)]:pointer-events-auto [@media(hover:none)]:opacity-100">
          {tools(false)}
        </div>
      </div>
      <div className="relative">
        <div ref={boxRef} className="overflow-x-auto">
          <table ref={tableRef} {...props}>
            {children}
          </table>
        </div>
        {more.left && (
          <div aria-hidden="true" data-more="left" className="pointer-events-none absolute inset-y-0 left-0 w-8 bg-gradient-to-r from-gray-900/15 to-transparent" />
        )}
        {more.right && (
          <div aria-hidden="true" data-more="right" className="pointer-events-none absolute inset-y-0 right-0 w-8 bg-gradient-to-l from-gray-900/15 to-transparent" />
        )}
      </div>
      {fullscreen && (
        <FullscreenTable
          title={fullscreen.title}
          label={fullscreen.title || t('markdownTable.fullscreen')}
          closeLabel={t('markdownTable.close')}
          tools={tools(true)}
          onClose={() => setFullscreen(null)}
        >
          <table {...props}>{children}</table>
        </FullscreenTable>
      )}
    </div>
  )
}

/**
 * The table over the whole window: both directions scroll inside it and
 * the header row stays in view. Esc, the close button or a click on the
 * backdrop closes it.
 */
function FullscreenTable({
  title,
  label,
  closeLabel,
  tools,
  onClose,
  children,
}: {
  title: string
  label: string
  closeLabel: string
  tools: React.ReactNode
  onClose: () => void
  children: React.ReactNode
}) {
  const panelRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null
    panelRef.current?.focus()
    return () => opener?.focus?.()
  }, [])

  // Portalled to <body>, but React still bubbles its events up the
  // component tree: stop them here so a click or key in the table never
  // reaches whatever card the table was rendered in.
  const onKeyDown = (e: KeyboardEvent) => {
    e.stopPropagation()
    if (e.key === 'Escape') onClose()
  }
  const onBackdrop = (e: MouseEvent) => {
    e.stopPropagation()
    if (e.target === e.currentTarget) onClose()
  }

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label={label}
      className="fixed inset-0 z-50 flex bg-black/40 p-3 sm:p-6"
      onClick={onBackdrop}
      onKeyDown={onKeyDown}
    >
      <div ref={panelRef} tabIndex={-1} className="flex min-h-0 min-w-0 flex-1 flex-col rounded-xl bg-white shadow-2xl outline-none">
        <div className="flex items-center gap-0.5 border-b border-gray-200 px-3 py-1.5">
          <span className="mr-auto truncate pl-1 text-[14px] font-semibold text-gray-800">{title}</span>
          {tools}
          <button type="button" className={`${TOOL_BTN} ml-2`} onClick={onClose} aria-label={closeLabel}>
            <svg className="h-3.5 w-3.5" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <path d="M3 3l10 10M13 3L3 13" />
            </svg>
            {closeLabel}
          </button>
        </div>
        <div className="md-table-full prose prose-neutral max-w-none min-h-0 flex-1 overflow-auto overscroll-contain px-4 pb-4 text-[15px] leading-[1.6]">
          {children}
        </div>
      </div>
    </div>,
    document.body,
  )
}
