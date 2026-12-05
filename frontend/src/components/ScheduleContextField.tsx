import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AppMarkdown } from './markdown/AppMarkdown'

interface ScheduleContextFieldProps {
  /** The schedule's background README (Schedule.context). */
  value: string
  /** Omit for a read-only view. '' removes it. */
  onChange?: (next: string) => void
}

/** A schedule's background, shown as an attached README: every run
 *  reads it beside the prompt. Folded to one line; opens to read, and
 *  — in a form — to edit or remove. */
export function ScheduleContextField({ value, onChange }: ScheduleContextFieldProps) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const lines = value.split('\n').length

  return (
    <div className="px-6 pb-4" data-testid="schedule-context">
      <div className="text-sm font-medium text-gray-700 mb-1">
        {t('schedules.context.label')}
      </div>
      <p className="text-xs text-gray-500 mb-2">{t('schedules.context.hint')}</p>
      <div className="flex items-center gap-2">
        <button
          type="button"
          data-testid="schedule-context-toggle"
          onClick={() => setOpen(v => !v)}
          className="inline-flex items-center gap-1.5 px-2 py-1 rounded-md border border-gray-200 bg-gray-50 hover:bg-gray-100 text-xs text-gray-700"
        >
          <span aria-hidden>📄</span>
          README.md
          <span className="text-gray-400">
            · {t('schedules.draft.contextLines', { count: lines })}
          </span>
          <span className={`text-[10px] text-gray-400 transition-transform ${open ? 'rotate-90' : ''}`}>
            ▶
          </span>
        </button>
        {onChange && (
          <button
            type="button"
            data-testid="schedule-context-remove"
            onClick={() => onChange('')}
            className="text-xs text-gray-400 hover:text-red-600"
          >
            {t('schedules.context.remove')}
          </button>
        )}
      </div>
      {open &&
        (onChange ? (
          <textarea
            data-testid="schedule-context-editor"
            value={value}
            onChange={e => onChange(e.target.value)}
            rows={10}
            className="mt-2 w-full px-3 py-2 border border-gray-300 rounded-lg text-xs font-mono focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        ) : (
          <div className="mt-2 max-h-80 overflow-y-auto rounded-lg border border-gray-100 bg-gray-50 px-3 py-2 text-sm prose prose-sm max-w-none">
            <AppMarkdown>{value}</AppMarkdown>
          </div>
        ))}
    </div>
  )
}
