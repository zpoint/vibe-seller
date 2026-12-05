import { useTranslation } from 'react-i18next'
import type { Schedule, Store } from '../types'

/** The schedules saved from this task's chat drafts, in the task
 *  header — the counterpart of the schedule page's "created from task"
 *  line. A link to each, with its timing and where it runs. */
export function CreatedSchedules({ taskId, schedules, stores, getScheduleBadge, onOpen }: {
  taskId: string
  schedules: Schedule[]
  stores: Store[]
  getScheduleBadge: (s: Schedule) => string
  onOpen: (s: Schedule) => void
}) {
  const { t } = useTranslation()
  const created = schedules.filter(s => s.source_task_id === taskId)
  if (created.length === 0) return null
  return (
    <div className="mt-2" data-testid="created-schedules">
      <div className="text-xs font-medium text-gray-500 mb-1">
        {t('schedules.draft.createdHere')} ({created.length})
      </div>
      <div className="flex flex-wrap gap-1.5">
        {created.map(s => (
          <button
            key={s.id}
            type="button"
            onClick={() => onOpen(s)}
            className="inline-flex items-center gap-1.5 px-2 py-1 text-xs rounded border border-indigo-200 bg-indigo-50/50 hover:bg-indigo-50 text-gray-700"
          >
            <span aria-hidden className="text-indigo-500">⏰</span>
            <span className="truncate max-w-[16rem]">{s.title}</span>
            <span className="text-gray-400">· {getScheduleBadge(s)}</span>
            <span className="text-gray-400">
              · {s.store_id ? stores.find(st => st.id === s.store_id)?.name ?? s.store_id.slice(0, 8) : t('tasks.allStores')}
            </span>
            {!s.is_active && <span className="text-gray-400">· {t('schedules.paused')}</span>}
          </button>
        ))}
      </div>
    </div>
  )
}
