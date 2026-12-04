import { memo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AppMarkdown } from '../markdown/AppMarkdown'
import { MarkdownLink } from './MarkdownLink'
import { TurnFilesSection } from './TurnFiles'
import { resultTitle } from '../../lib/resultTitle'
import type { TurnFile } from '../../lib/turnFiles'
import type { SettingsTab } from '../../views/SettingsView'

const PROSE_RESULT = 'prose prose-neutral max-w-none text-[17px] leading-[1.65] prose-code:text-[14px] prose-code:font-mono prose-code:text-gray-800 prose-code:bg-gray-100 prose-code:px-1 prose-code:py-0.5 prose-code:rounded prose-code:before:content-none prose-code:after:content-none prose-pre:bg-gray-50 prose-pre:text-gray-800 prose-pre:border prose-pre:border-gray-200 prose-pre:rounded prose-pre:p-3 prose-pre:my-3 prose-pre:text-[14px] prose-h1:text-[20px] prose-h1:font-bold prose-h1:text-gray-900 prose-h1:border-b prose-h1:border-gray-200 prose-h1:pb-2 prose-h1:mb-3 prose-h2:text-[17px] prose-h2:font-semibold prose-h2:text-gray-800 prose-h2:border-b prose-h2:border-gray-100 prose-h2:pb-1.5 prose-h2:mb-2.5 prose-h2:mt-5 prose-p:my-2.5 prose-p:text-gray-800 prose-p:leading-[1.65] prose-ul:my-2.5 prose-ul:pl-6 prose-li:my-1 prose-li:marker:text-gray-400'

// The task result, often a long report: parsed as markdown only when its
// text changes, not on every re-render of the stream. Only the latest
// turn's report is open by default; an earlier one is one line (its title)
// the user can open — a task asked four questions otherwise reads as four
// full reports in a row. A click on the header line opens or folds any
// card, the latest too, and pins the user's choice. Its Settings
// links (an expired workplace sign-in) are in-app buttons; the handler is
// left out of the comparison — every version of it opens the same tab.
//
// The files the turn handed over (``files``) are part of its answer: they
// sit in the same card under the report, and a folded card names their
// count after its title.
export const ResultCard = memo(function ResultCard({
  result,
  label,
  defaultOpen,
  taskId,
  files,
  onOpenSettings,
}: {
  result: string
  label: string
  defaultOpen: boolean
  taskId: string
  files?: TurnFile[]
  onOpenSettings?: (tab: SettingsTab, anchor?: string) => void
}) {
  const { t } = useTranslation()
  const [pinned, setPinned] = useState<boolean | null>(null)
  const open = pinned ?? defaultOpen
  const fileCount = files?.length ?? 0
  const title = resultTitle(result)

  // The whole header line toggles, open or folded (the same as the
  // generated-files card).
  return (
    <div
      data-testid="result-card"
      data-file-count={fileCount || undefined}
      className={`bg-white rounded-2xl border border-gray-200 shadow-sm ${open ? 'p-5 sm:p-6' : 'px-5 py-3'}`}
    >
      <button
        type="button"
        aria-expanded={open}
        data-result-collapsed={open ? undefined : ''}
        onClick={() => setPinned(!open)}
        className={`w-full text-left flex items-center gap-2 ${open ? 'mb-3' : ''}`}
      >
        <span className="w-1.5 h-1.5 rounded-full bg-green-500 shrink-0" />
        <span className="text-[11px] font-semibold uppercase tracking-[0.08em] text-green-600 shrink-0">{label}</span>
        {!open && title && (
          <span className="text-[15px] font-medium text-gray-800 truncate min-w-0">{title}</span>
        )}
        {!open && fileCount > 0 && (
          <span className="text-xs text-gray-500 shrink-0">
            {title ? '· ' : ''}{t('turnFiles.title', { count: fileCount })}
          </span>
        )}
        <span className="ml-auto text-xs text-indigo-500 hover:text-indigo-700 shrink-0">
          {open ? t('tasks.hideResult') : `${t('tasks.viewResult')} ›`}
        </span>
      </button>
      {open && result.trim() && (
        // No sideways scroll on the whole report: its scrollbar sat under
        // the last line, out of sight. Each table scrolls in its own box
        // (MarkdownTable); a long word or link breaks instead.
        <div className={`text-gray-800 ${PROSE_RESULT} break-words`}>
          <AppMarkdown
            components={{ a: (props) => <MarkdownLink {...props} onOpenSettings={onOpenSettings} /> }}
          >
            {result}
          </AppMarkdown>
        </div>
      )}
      {open && files && <TurnFilesSection taskId={taskId} files={files} />}
    </div>
  )
}, (a, b) => a.result === b.result && a.label === b.label && a.defaultOpen === b.defaultOpen
  // The task id only names the files' ZIP.
  && a.files === b.files && (!a.files || a.taskId === b.taskId))
