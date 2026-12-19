import { useEffect, useState } from 'react'
import { api } from '../api'
import { ADS_AUTH_EVENT } from '../lib/adsAuth'

/**
 * Whether this installation has the ads workspace: the ads service's
 * `workspace.available`, persisted on the server (app/ads_workspace_state.py).
 *
 * Once an installation has had an authorized store the value stays true
 * — including while the service is unreachable — and one that never had
 * one keeps it false. The value is read from our own server's record,
 * never derived from which stores are authorized right now.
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
    return () => {
      alive = false
      window.removeEventListener(ADS_AUTH_EVENT, load)
    }
  }, [])

  return available
}
