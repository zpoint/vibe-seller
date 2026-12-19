import { useCallback, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { adsWorkspaceError, requestAdsWorkspaceUrl } from '../lib/adsWorkspace'

/**
 * One click on the ads-workspace entry: `open` fetches a fresh one-time
 * link and opens it in a new window; a failure reports its reason so
 * the caller can show it in a toast.
 *
 * The blank window is opened synchronously inside the click, before
 * the fetch: a window opened after an `await` is blocked by browsers.
 * On failure that window is closed again.
 */
export function useAdsWorkspaceLink() {
  const { t } = useTranslation()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const inFlight = useRef(false)

  const open = useCallback(async () => {
    if (inFlight.current) return
    inFlight.current = true
    setBusy(true)
    setError(null)
    const popup = window.open('', '_blank')
    if (popup) {
      try { popup.opener = null } catch { /* cross-origin window */ }
    }
    try {
      const url = await requestAdsWorkspaceUrl()
      if (popup && !popup.closed) {
        popup.location.href = url
      } else {
        window.open(url, '_blank', 'noopener,noreferrer')
      }
    } catch (e) {
      if (popup && !popup.closed) popup.close()
      setError(adsWorkspaceError(e, t))
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }, [t])

  const clearError = useCallback(() => setError(null), [])

  return { open, busy, error, clearError }
}
