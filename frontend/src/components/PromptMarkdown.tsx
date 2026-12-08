import { useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AppMarkdown } from './markdown/AppMarkdown'

const PROSE =
  'prose prose-sm max-w-none text-gray-700 prose-p:my-1.5 prose-headings:text-gray-900 prose-headings:font-semibold prose-h1:text-base prose-h2:text-sm prose-h2:mt-3 prose-h2:mb-1 prose-h3:text-sm prose-h3:mt-2 prose-h3:mb-1 prose-ul:my-1.5 prose-ol:my-1.5 prose-li:my-0.5 prose-code:text-xs prose-code:font-mono prose-code:text-gray-800 prose-code:bg-gray-100 prose-code:px-1 prose-code:py-0.5 prose-code:rounded prose-code:before:content-none prose-code:after:content-none'

/** A task's or schedule's instruction, rendered as the markdown the
 *  user (or the drafting agent) wrote. *folded* caps a long one at a
 *  few lines with a "show all" toggle. */
export function PromptMarkdown({ text, folded = false }: { text: string; folded?: boolean }) {
  const { t } = useTranslation()
  const box = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [overflows, setOverflows] = useState(false)

  useLayoutEffect(() => {
    const el = box.current
    if (folded && el) setOverflows(el.scrollHeight > el.clientHeight + 1)
  }, [folded, text])

  const capped = folded && !open
  return (
    <div data-testid="prompt-markdown">
      <div
        ref={box}
        className={`${PROSE} ${capped ? 'max-h-40 overflow-hidden' : ''} ${capped && overflows ? '[mask-image:linear-gradient(to_bottom,black_70%,transparent)]' : ''}`}
      >
        <AppMarkdown>{text}</AppMarkdown>
      </div>
      {folded && (overflows || open) && (
        <button
          type="button"
          data-testid="prompt-markdown-toggle"
          onClick={() => setOpen(v => !v)}
          className="mt-1 text-xs text-indigo-600 hover:text-indigo-800"
        >
          {open ? t('schedules.promptShowLess') : t('schedules.promptShowAll')}
        </button>
      )}
    </div>
  )
}
