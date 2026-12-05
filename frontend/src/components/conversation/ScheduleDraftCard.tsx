import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { ScheduleDraft } from '../../types'
import { formatScheduleBadge } from '../../lib/scheduleBadge'
import { AppMarkdown } from '../markdown/AppMarkdown'

interface ScheduleDraftCardProps {
  draft: ScheduleDraft
  /** Open the create-schedule form prefilled from this draft. */
  onOpen: (draft: ScheduleDraft) => void
  /** Go to the schedule the draft became. */
  onView: (draft: ScheduleDraft) => void
}

/** A schedule the agent drafted from this conversation. The user saves
 *  it through the ordinary create form. The card shows the draft's
 *  state: open (button to the form), saved (link to the schedule),
 *  dismissed (the form was closed; it can be reopened) or superseded (a
 *  newer draft below replaced it). */
export function ScheduleDraftCard({ draft, onOpen, onView }: ScheduleDraftCardProps) {
  const { t } = useTranslation()
  const [showContext, setShowContext] = useState(false)
  const status = draft.status ?? (draft.schedule_id ? 'saved' : 'open')
  const saved = status === 'saved'
  const superseded = status === 'superseded'
  const timing = draft.schedule_type
    ? formatScheduleBadge(
        {
          schedule_type: draft.schedule_type,
          schedule_time: draft.schedule_time || '09:00',
          schedule_day: draft.schedule_day,
          interval_value: draft.interval_value || 1,
        },
        t,
      )
    : null
  const target = draft.store_name
    ? draft.store_name
    : draft.per_store
      ? t('schedules.draft.eachStore')
      : t('tasks.allStores')
  const contextLines = draft.context ? draft.context.split('\n').length : 0

  return (
    <div
      data-testid="schedule-draft-card"
      data-status={status}
      className={`mb-4 bg-white rounded-2xl border shadow-sm p-4 ${superseded ? 'border-gray-200 opacity-60' : 'border-indigo-200'}`}
    >
      <div className="flex items-center gap-2 mb-2 flex-wrap">
        <span aria-hidden className="text-indigo-500">⏰</span>
        <span className="text-sm font-semibold text-gray-700">
          {t('schedules.draft.cardTitle')}
        </span>
        <span className="px-1.5 py-0.5 bg-gray-100 text-gray-600 rounded text-[11px]">
          {target}
        </span>
      </div>
      <div className="text-sm font-medium text-gray-900" data-testid="schedule-draft-title">
        {draft.title}
      </div>
      <p className="mt-1 text-sm text-gray-600 whitespace-pre-wrap line-clamp-4">
        {draft.prompt}
      </p>
      {draft.context && (
        <div className="mt-2">
          <button
            type="button"
            data-testid="schedule-draft-context-toggle"
            onClick={() => setShowContext(v => !v)}
            className="inline-flex items-center gap-1.5 px-2 py-1 rounded-md border border-gray-200 bg-gray-50 hover:bg-gray-100 text-xs text-gray-700"
          >
            <span aria-hidden>📄</span>
            README.md
            <span className="text-gray-400">
              · {t('schedules.draft.contextLines', { count: contextLines })}
            </span>
          </button>
          {showContext && (
            <div className="mt-2 max-h-72 overflow-y-auto rounded-lg border border-gray-100 bg-gray-50 px-3 py-2 text-sm prose prose-sm max-w-none">
              <AppMarkdown>{draft.context}</AppMarkdown>
            </div>
          )}
        </div>
      )}
      <div className="mt-3 flex items-center justify-between gap-3 flex-wrap">
        <span className="text-xs text-gray-500" data-testid="schedule-draft-state">
          {status === 'open'
            ? timing
              ? t('schedules.draft.suggested', { timing })
              : t('schedules.draft.pickTime')
            : status === 'dismissed'
              ? t('schedules.draft.dismissed')
              : status === 'superseded'
                ? t('schedules.draft.superseded')
                : null}
        </span>
        {saved ? (
          <div className="flex items-center gap-3">
            <span className="text-xs font-medium text-green-700" data-testid="schedule-draft-saved">
              ✓ {t('schedules.draft.saved')}
            </span>
            <button
              type="button"
              data-testid="schedule-draft-view"
              onClick={() => onView(draft)}
              className="text-xs font-medium text-indigo-600 hover:text-indigo-800"
            >
              {t('schedules.draft.view')}
            </button>
          </div>
        ) : superseded ? null : (
          <button
            type="button"
            data-testid="schedule-draft-open"
            onClick={() => onOpen(draft)}
            className={status === 'dismissed'
              ? 'px-3 py-1.5 text-sm font-medium text-indigo-700 bg-indigo-50 hover:bg-indigo-100 rounded-lg'
              : 'px-3 py-1.5 text-sm font-medium text-white bg-indigo-600 hover:bg-indigo-700 rounded-lg'}
          >
            {status === 'dismissed' ? t('schedules.draft.reopen') : t('schedules.draft.open')}
          </button>
        )}
      </div>
    </div>
  )
}
