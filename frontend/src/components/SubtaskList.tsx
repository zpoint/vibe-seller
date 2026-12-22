import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../api'
import { StatusBadge } from './ui'
import { badgeStatus } from '../lib/taskBadge'
import type { Task, Store } from '../types'

/** How many children show before "Show all": the list sits in the
 *  task's fixed header, so a long one would leave the conversation one
 *  row. */
export const SUBTASKS_PREVIEW = 3

/**
 * Child tasks of a parent, polled every 10s (no second SSE stream), and
 * re-read whenever the parent's status changes: a parent completes the
 * moment its last child finishes, so a poll-only list would show that
 * child still running under a completed parent.
 *
 * The heading always shows how many children are in each state. The
 * first few children show; "Show all" lists every one, scrolling inside a
 * bounded height.
 */
export function SubtaskList({ parentTaskId, parentStatus, onSelect, stores }: {
  parentTaskId: string
  parentStatus?: string
  onSelect: (t: Task) => void
  stores: Store[]
}) {
  const { t } = useTranslation()
  const [children, setChildren] = useState<Task[]>([])
  // The parent whose full list the user opened; any other parent shows
  // the first few only.
  const [allFor, setAllFor] = useState<string | null>(null)
  const showAll = allFor === parentTaskId

  useEffect(() => {
    let cancelled = false
    // One poll at a time: a request may take up to the 30 s deadline,
    // longer than the 10 s interval, and overlapping polls pile up on a
    // slow server.
    let inFlight = false
    const fetchChildren = () => {
      if (inFlight) return
      inFlight = true
      api.get(`/api/tasks?parent_task_id=${encodeURIComponent(parentTaskId)}`).then((data: Task[]) => {
        if (!cancelled) setChildren(data)
      }).catch(() => {}).finally(() => { inFlight = false })
    }
    fetchChildren()
    // Poll every 10s for status updates instead of opening a second SSE
    const interval = setInterval(fetchChildren, 10000)
    return () => { cancelled = true; clearInterval(interval) }
  }, [parentTaskId, parentStatus])

  if (children.length === 0) return null

  const storeName = (sid: string | null) => {
    if (!sid) return ''
    return stores.find(s => s.id === sid)?.name || sid.slice(0, 8)
  }

  const counts = new Map<string, number>()
  for (const child of children) {
    const st = badgeStatus(child)
    counts.set(st, (counts.get(st) ?? 0) + 1)
  }
  const more = children.length - SUBTASKS_PREVIEW
  const shown = showAll ? children : children.slice(0, SUBTASKS_PREVIEW)

  return (
    <div className="mt-2" data-testid="subtask-list">
      <div className="flex items-center gap-1.5 text-xs font-medium text-gray-500 mb-1">
        <span>{t('tasks.subtasks', 'Subtasks')} ({children.length})</span>
        <span data-testid="subtask-list-summary" className="font-normal text-gray-400">
          {[...counts].map(([st, n]) => `${t(`status.${st}`) || st} ${n}`).join(' · ')}
        </span>
      </div>
      <div
        data-testid="subtask-list-items"
        className={`space-y-1${showAll ? ' max-h-48 overflow-y-auto pr-1' : ''}`}
      >
        {shown.map(child => (
          <button
            key={child.id}
            onClick={() => onSelect(child)}
            className="w-full text-left px-2 py-1.5 text-xs rounded border border-gray-200 hover:bg-gray-50 flex items-center gap-2"
          >
            <StatusBadge task={child} />
            <span className="truncate flex-1">{child.title}</span>
            {child.store_id && <span className="text-gray-400 text-[10px]">{storeName(child.store_id)}</span>}
          </button>
        ))}
      </div>
      {more > 0 && (
        <button
          type="button"
          data-testid="subtask-list-toggle"
          aria-expanded={showAll}
          onClick={() => setAllFor(showAll ? null : parentTaskId)}
          className="mt-1 text-xs text-indigo-600 hover:text-indigo-800"
        >
          {showAll
            ? t('tasks.subtasksShowLess', 'Show less')
            : t('tasks.subtasksShowAll', { count: children.length, defaultValue: 'Show all {{count}}' })}
        </button>
      )}
    </div>
  )
}
