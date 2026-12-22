import { useEffect, useState } from 'react'
import { api } from '../api'
import { ADS_AUTH_EVENT, ADS_RECHECK_EVENT } from '../lib/adsAuth'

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
          if (alive) setAvailable(body?.available === true)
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
