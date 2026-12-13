import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { ADS_AUTH_EVENT, ADS_RECHECK_EVENT, type AdsAttentionItem } from '../lib/adsAuth'

/** How often it re-asks on its own: the days left move once a day, and
 *  every change the server learns of arrives as an event anyway. */
const RECHECK_MS = 10 * 60_000

export interface AdsAttention {
  /** Whether this user can renew (the bar is for admins only). */
  admin: boolean
  items: AdsAttentionItem[]
}

/**
 * Stores whose Amazon Ads authorization needs renewing, most urgent first
 * (GET /api/ads/attention — the server's own records, no call to the ads
 * service). Re-asked on mount, every few minutes, on focus, whenever the
 * server says a store's authorization changed, and once the page can hear
 * the server again after an outage (ADS_RECHECK_EVENT). State only
 * changes when the content does.
 */
export function useAdsAttention(): AdsAttention {
  const [value, setValue] = useState<AdsAttention>({ admin: false, items: [] })
  const [nudge, setNudge] = useState(0)
  const seq = useRef(0)
  const last = useRef('')

  useEffect(() => {
    const bump = () => setNudge(n => n + 1)
    window.addEventListener(ADS_AUTH_EVENT, bump)
    window.addEventListener(ADS_RECHECK_EVENT, bump)
    window.addEventListener('focus', bump)
    const timer = setInterval(bump, RECHECK_MS)
    return () => {
      window.removeEventListener(ADS_AUTH_EVENT, bump)
      window.removeEventListener(ADS_RECHECK_EVENT, bump)
      window.removeEventListener('focus', bump)
      clearInterval(timer)
    }
  }, [])

  useEffect(() => {
    const mine = ++seq.current
    api
      .get('/api/ads/attention')
      .then((r: Partial<AdsAttention> | null) => {
        if (mine !== seq.current) return
        const next = { admin: !!r?.admin, items: r?.items ?? [] }
        const key = JSON.stringify(next)
        if (key === last.current) return
        last.current = key
        setValue(next)
      })
      .catch(() => {
        /* non-fatal — the next nudge retries */
      })
  }, [nudge])

  return value
}
