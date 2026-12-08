import { useEffect, useRef } from 'react'
import { NEW_TASK_EVENT, type NewTaskRequest } from '../lib/adsAuth'
import type { Store } from '../types'

/** "Create an ads task" after an authorization (AdsAuthorizedDialog):
 *  open the store's task list, then New Task on the suggested prompt.
 *  The handlers are read through refs so the listener is added once. */
export function useNewTaskRequests(
  stores: Store[],
  selectStore: (store: Store) => void,
  openNewTask: (prompt: string) => void,
): void {
  const latest = useRef({ stores, selectStore, openNewTask })
  useEffect(() => {
    latest.current = { stores, selectStore, openNewTask }
  })
  useEffect(() => {
    const onNewTask = (e: Event) => {
      const request = (e as CustomEvent<NewTaskRequest>).detail
      const store = latest.current.stores.find(s => s.id === request?.storeId)
      if (!store) return
      latest.current.selectStore(store)
      latest.current.openNewTask(request.prompt)
    }
    window.addEventListener(NEW_TASK_EVENT, onNewTask)
    return () => window.removeEventListener(NEW_TASK_EVENT, onNewTask)
  }, [])
}
