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

/** The last heard availability, without a request of its own. */
export function useAdsWorkspaceKnown(): boolean {
  return useSyncExternalStore(subscribe, () => known)
}

/**
 * Whether the ads workspace entry shows: the ads service's latest
 * `workspace.available`, as our server last heard it on a store sync
 * (app/ads_workspace_state.py). Hidden by default, while the service is
 * unreachable, and whenever the service says so.
 *
 * Re-read on the server's authorization word (ADS_AUTH_EVENT) and after
 * a reconnect (ADS_RECHECK_EVENT), so a change the server heard while
 * the stream was down is caught up without a page reload.
 */
export function useAdsWorkspaceAvailable(): boolean {
  const [available, setAvailable] = useState(false)

  useEffect(() => {
    let alive = true
    const load = () => {
      Promise.resolve(api.get('/api/ads/workspace'))
        .then((body: { available?: unknown } | null) => {
          if (!alive) return
          setAvailable(body?.available === true)
          remember(body?.available === true)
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

  return available
}
