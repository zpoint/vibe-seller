import { memo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AppMarkdown } from '../markdown/AppMarkdown'
import { MarkdownLink } from './MarkdownLink'
import { resultTitle } from '../../lib/resultTitle'
import type { SettingsTab } from '../../views/SettingsView'

const PROSE_RESULT = 'prose prose-neutral max-w-none text-[17px] leading-[1.65] prose-code:text-[14px] prose-code:font-mono prose-code:text-gray-800 prose-code:bg-gray-100 prose-code:px-1 prose-code:py-0.5 prose-code:rounded prose-code:before:content-none prose-code:after:content-none prose-pre:bg-gray-50 prose-pre:text-gray-800 prose-pre:border prose-pre:border-gray-200 prose-pre:rounded prose-pre:p-3 prose-pre:my-3 prose-pre:text-[14px] prose-h1:text-[20px] prose-h1:font-bold prose-h1:text-gray-900 prose-h1:border-b prose-h1:border-gray-200 prose-h1:pb-2 prose-h1:mb-3 prose-h2:text-[17px] prose-h2:font-semibold prose-h2:text-gray-800 prose-h2:border-b prose-h2:border-gray-100 prose-h2:pb-1.5 prose-h2:mb-2.5 prose-h2:mt-5 prose-p:my-2.5 prose-p:text-gray-800 prose-p:leading-[1.65] prose-ul:my-2.5 prose-ul:pl-6 prose-li:my-1 prose-li:marker:text-gray-400'

// The task result, often a long report: parsed as markdown only when its
// text changes, not on every re-render of the stream. Only the latest
// turn's report is open by default; an earlier one is one line (its title)
// the user can open — a task asked four questions otherwise reads as four
// full reports in a row. A click pins the user's choice. Its Settings
// links (an expired workplace sign-in) are in-app buttons; the handler is
// left out of the comparison — every version of it opens the same tab.
export const ResultCard = memo(function ResultCard({
  result,
  label,
  defaultOpen,
  onOpenSettings,
}: {
  result: string
  label: string
  defaultOpen: boolean
  onOpenSettings?: (tab: SettingsTab, anchor?: string) => void
}) {
  const { t } = useTranslation()
  const [pinned, setPinned] = useState<boolean | null>(null)
  const open = pinned ?? defaultOpen

  if (!open) {
    return (
      <button
        type="button"
        data-result-collapsed
        onClick={() => setPinned(true)}
        className="w-full text-left bg-white rounded-2xl border border-gray-200 shadow-sm px-5 py-3 flex items-center gap-2 hover:bg-gray-50"
      >
        <span className="w-1.5 h-1.5 rounded-full bg-green-500 shrink-0" />
        <span className="text-[11px] font-semibold uppercase tracking-[0.08em] text-green-600 shrink-0">{label}</span>
        <span className="text-[15px] font-medium text-gray-800 truncate min-w-0">{resultTitle(result)}</span>
        <span className="ml-auto text-xs text-indigo-500 shrink-0">{t('tasks.viewResult')} ›</span>
      </button>
    )
  }

  return (
    <div>
      <div className="bg-white rounded-2xl border border-gray-200 shadow-sm p-5 sm:p-6">
        <div className="flex items-center gap-2 mb-3">
          <span className="w-1.5 h-1.5 rounded-full bg-green-500" />
          <span className="text-[11px] font-semibold uppercase tracking-[0.08em] text-green-600">{label}</span>
          {!defaultOpen && (
            <button
              type="button"
              onClick={() => setPinned(false)}
              className="ml-auto text-xs text-indigo-500 hover:text-indigo-700"
            >
              {t('tasks.hideResult')}
            </button>
          )}
        </div>
        {/* No sideways scroll on the whole report: its scrollbar sat under
            the last line, out of sight. Each table scrolls in its own box
            (MarkdownTable); a long word or link breaks instead. */}
        <div className={`text-gray-800 ${PROSE_RESULT} break-words`}>
          <AppMarkdown
            components={{ a: (props) => <MarkdownLink {...props} onOpenSettings={onOpenSettings} /> }}
          >
            {result}
          </AppMarkdown>
        </div>
      </div>
    </div>
  )
}, (a, b) => a.result === b.result && a.label === b.label && a.defaultOpen === b.defaultOpen)
