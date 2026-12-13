/**
 * Where a store's Amazon Ads authorization stands, as the server derives
 * it (app/ads_auth_state.py), and the page-wide signals around it.
 *
 * The state is computed once, on the server; everything here only shows
 * it: the settings table, the bar at the top of the app, the note on an
 * ad task.
 */

export type AdsAuthState = 'ok' | 'expiring' | 'expired' | 'revoked' | null

export interface AdsAuthInfo {
  state: AdsAuthState
  authorized_at: string | null
  expires_at: string | null
  days_left: number | null
  lapsed_at: string | null
}

/** A store whose authorization a person has to renew. */
export interface AdsAttentionItem {
  store_id: string
  name: string
  state: 'expiring' | 'expired' | 'revoked'
  days_left: number | null
  expires_at: string | null
}

/** Fired (from the server's SSE) when a store's authorization changed or
 *  a consent finished — every view showing the state re-reads it. */
export const ADS_AUTH_EVENT = 'vibe:ads-auth'
/** Fired (by the page's own reconnect catch-up, useSSE's resync) when the
 *  server is answering again after an outage: views showing the server's
 *  own records re-ask them. The server said nothing — a view that would
 *  call the ads service for a fresh answer (the settings panel) must not
 *  take this as its word; only ADS_AUTH_EVENT is that. */
export const ADS_RECHECK_EVENT = 'vibe:ads-recheck'
/** Fired (from the server's SSE) when the consent tab moved. */
export const ADS_CONSENT_EVENT = 'vibe:ads-consent'
/** Asks the app to open New Task for a store with a prompt filled in. */
export const NEW_TASK_EVENT = 'vibe:new-task'

export interface NewTaskRequest {
  storeId: string
  prompt: string
}

export function requestNewTask(request: NewTaskRequest): void {
  window.dispatchEvent(new CustomEvent(NEW_TASK_EVENT, { detail: request }))
}

/** The settings anchor of a store's row in the Amazon Ads panel. Opening
 *  Settings at it starts that store's authorization. */
export function adsStoreAnchor(storeId: string): string {
  return `ads-store-${storeId}`
}

/** YYYY-MM-DD in the viewer's own time zone. */
export function ymd(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}
