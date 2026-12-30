import { useEffect, useState, useSyncExternalStore } from 'react'
import { api } from '../api'
import { ADS_AUTH_EVENT, ADS_RECHECK_EVENT } from '../lib/adsAuth'

// The latest answer any reader of this hook got, for places that must not
// ask on their own (useAdsWorkspaceKnown).
let known = false
const listeners = new Set<() => void>()
const remember = (value: boolean) => {
  known = value
  listeners.forEach(notify => notify())
}
const subscribe = (notify: () => void) => {
  listeners.add(notify)
  return () => { listeners.delete(notify) }
}

/** Whether it was on when last heard, without a request of its own. */
export function useAdsWorkspaceKnown(): boolean {
  return useSyncExternalStore(subscribe, () => known)
}

/**
 * Whether the ads workspace is turned on for this install (Settings →
 * Integrations; app/ads_workspace_state.py). Off by default.
 *
 * Re-read when the server says the ads settings changed (ADS_AUTH_EVENT)
 * and after a reconnect (ADS_RECHECK_EVENT), so every open page follows
 * the switch without a reload.
 */
export function useAdsWorkspaceEnabled(): boolean {
  const [enabled, setEnabled] = useState(false)

  useEffect(() => {
    let alive = true
    const load = () => {
      Promise.resolve(api.get('/api/ads/workspace'))
        .then((body: { enabled?: unknown } | null) => {
          if (!alive) return
          setEnabled(body?.enabled === true)
          remember(body?.enabled === true)
        })
        .catch(() => {
          // No answer leaves the last known value in place.
        })
    }
    load()
    window.addEventListener(ADS_AUTH_EVENT, load)
    window.addEventListener(ADS_RECHECK_EVENT, load)
    return () => {
      alive = false
      window.removeEventListener(ADS_AUTH_EVENT, load)
      window.removeEventListener(ADS_RECHECK_EVENT, load)
    }
  }, [])

  return enabled
}
