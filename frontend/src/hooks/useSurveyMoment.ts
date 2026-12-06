import { useEffect, useRef } from 'react'
import { api } from '../api'
import { sendEvent } from '../lib/telemetry'
import type { AppView } from '../types'

/** Is the user just browsing — a page open, no task in front of them?
 *  A user who opened a task result is working on it; a survey then is
 *  an interruption. */
export function isBrowsing(appView: AppView, selectedTaskId: string | null | undefined): boolean {
  if (appView === 'tasks') return !selectedTaskId
  return appView === 'workspace' || appView === 'settings'
}

/** Reports `survey_eligible` once per page the user opens while
 *  browsing with none of their own tasks in progress. Which survey (if
 *  any) shows, and how often, is configured in PostHog — this only
 *  marks the moment. */
export function useSurveyMoment(
  enabled: boolean,
  appView: AppView,
  selectedTaskId: string | null | undefined,
): void {
  const lastKey = useRef('')
  useEffect(() => {
    if (!enabled || !isBrowsing(appView, selectedTaskId)) {
      lastKey.current = ''
      return
    }
    const key = appView
    if (lastKey.current === key) return
    lastKey.current = key
    let cancelled = false
    api
      .get('/api/tasks/mine/active')
      .then((r: { count?: number }) => {
        if (!cancelled && r?.count === 0) sendEvent('survey_eligible', { view: appView })
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [enabled, appView, selectedTaskId])
}
