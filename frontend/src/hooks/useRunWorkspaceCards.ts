import { useEffect, useRef, useState } from 'react'
import {
  ADS_RUN_WORKSPACE_EVENT,
  fetchRunWorkspaces,
  type AdsRunWorkspaceCard,
} from '../lib/adsRunWorkspace'
import { useAdsWorkspaceKnown } from './useAdsWorkspaceAvailable'

const NONE: AdsRunWorkspaceCard[] = []

/**
 * The run workspaces this task's agent opened with the ads service,
 * oldest first, as the service words them. Re-read when the server says
 * the task's agent touched one, and on focus (the person may have
 * reviewed it meanwhile). The conversation places each card under the
 * reply of the turn that opened it (lib/adsRunWorkspace.ts).
 */
export function useRunWorkspaceCards(taskId: string): AdsRunWorkspaceCard[] {
  const [cards, setCards] = useState<AdsRunWorkspaceCard[]>([])
  const [nudge, setNudge] = useState(0)
  const seq = useRef(0)
  const enabled = useAdsWorkspaceKnown()

  useEffect(() => {
    const bump = (e: Event) => {
      const detail = (e as CustomEvent<{ task_id?: string }>).detail
      if (!detail?.task_id || detail.task_id === taskId) setNudge(n => n + 1)
    }
    window.addEventListener(ADS_RUN_WORKSPACE_EVENT, bump)
    window.addEventListener('focus', bump)
    return () => {
      window.removeEventListener(ADS_RUN_WORKSPACE_EVENT, bump)
      window.removeEventListener('focus', bump)
    }
  }, [taskId])

  useEffect(() => {
    const mine = ++seq.current
    if (!enabled) return
    fetchRunWorkspaces(taskId)
      .then(next => { if (mine === seq.current) setCards(next) })
      .catch(() => { /* non-fatal — the next nudge retries */ })
  }, [taskId, nudge, enabled])

  return enabled ? cards : NONE
}
