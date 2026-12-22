import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { loadTaskById, type LoadTaskDeps } from '../handlers/loadTaskById'
import { CONVERSATION_STALE_EVENT } from '../lib/conversation'

/** The task the route asks for, while it is loading (error null) or
 *  after it failed to load. */
export type TaskLoad = { taskId: string; error: unknown } | null

type SetterDeps = Omit<LoadTaskDeps, 'api' | 'seqRef' | 'onLoaded' | 'onLoadError'>

/**
 * Opens tasks for the route: runs loadTaskById and tracks the load, so
 * TasksView shows a pending or error state for the task being opened
 * instead of whatever was open before.
 */
export function useTaskOpener(setters: SetterDeps) {
  // Monotonic token for loadTaskById: only the latest selection applies
  // its fetched state (stale-response-wins guard for fast task switches).
  const seqRef = useRef(0)
  const [taskLoad, setTaskLoad] = useState<TaskLoad>(null)
  // The task the latest load is for.
  const currentRef = useRef<string | null>(null)

  const open = (taskId: string) => {
    currentRef.current = taskId
    setTaskLoad({ taskId, error: null })
    return loadTaskById(taskId, {
      ...setters,
      api, seqRef,
      onLoaded: () => setTaskLoad(null),
      onLoadError: (error) => setTaskLoad({ taskId, error }),
    })
  }

  /** Retire any load still in flight (it would switch the pane away)
   *  and drop a failed one's error — unless that load is for `keep`,
   *  the task that is meant to be open. */
  const retire = (keep?: string) => {
    if (keep != null && currentRef.current === keep) return
    currentRef.current = null
    seqRef.current++
    setTaskLoad(null)
  }

  const retry = () => { if (taskLoad) open(taskLoad.taskId) }

  // A message saved outside the chat box (the ads 执行 return) re-reads
  // the open task's conversation (lib/conversation.ts).
  const openRef = useRef(open)
  useEffect(() => { openRef.current = open })
  useEffect(() => {
    const reread = (e: Event) => {
      const taskId = (e as CustomEvent<{ taskId?: string }>).detail?.taskId
      if (taskId && taskId === currentRef.current) void openRef.current(taskId)
    }
    window.addEventListener(CONVERSATION_STALE_EVENT, reread)
    return () => window.removeEventListener(CONVERSATION_STALE_EVENT, reread)
  }, [])

  return { taskLoad, open, retire, retry }
}
