// ─── API helpers ─────────────────────────────────────
// Centralized fetch wrapper. On 401 we fire a single window-level
// `auth:expired` event so any view/button that hits an expired
// session redirects to the login screen — no per-caller handling
// needed (App.tsx listens once and clears auth state).
import type { ApiToken, CreatedApiToken, ScheduleAttachment } from './types'
import {
  DEFAULT_TIMEOUT_MS, RequestTimeoutError, type RequestOptions,
} from './lib/requestDeadline'
import { apiRouteShape } from './lib/telemetry'
import { recordRepeated, recoverRepeated } from './lib/eventAggregator'
import { FrontendEvent } from './lib/telemetryEvents'
import { reportReachable, reportTrouble, ServerUnreachableError } from './lib/serverConnection'

export const AUTH_EXPIRED_EVENT = 'auth:expired'

// Monotonic session boundary: a response may expire only the generation in
// which its request started. Raw login/logout endpoints advance this through
// App so a delayed 401 from A can never sign out a newly authenticated B.
let authGeneration = 0
export function advanceAuthGeneration(): void {
  authGeneration += 1
}

const handleResponse = async (r: Response, requestGeneration: number) => {
  if (r.status === 401) {
    if (requestGeneration === authGeneration) {
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT))
    }
    throw new Error('unauthorized')
  }
  if (!r.ok) {
    const err = await r.json().catch(() => ({}))
    const detail = err.detail
    // Preserve the structured ``detail`` object so callers can branch
    // on ``err.detail.code``.
    // Stringify only when ``detail`` is already a string / missing.
    const msg = typeof detail === 'string' && detail
      ? detail
      : `Request failed (${r.status})`
    const e = new Error(msg) as Error & { detail?: unknown; status?: number }
    e.detail = detail
    e.status = r.status
    throw e
  }
  return r.json()
}

// Store API errors: stable structured codes are localized here, never matched
// against English prose. Ordinary plain-text server errors pass through.
// Pure (no alert) so each UI layer decides how to surface the result.
export function storeErrorMessage(
  e: unknown,
  t: (k: string, o?: Record<string, unknown>) => string,
): string {
  const value = (e as { detail?: unknown } | null)?.detail
  const detail = value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
  const code = detail?.code
  if (
    code === 'browser_profile_already_bound' &&
    typeof detail?.store_name === 'string'
  ) {
    return t('settings.browserProfileAlreadyBound', {
      name: detail.store_name,
    })
  }
  if (
    code === 'store_name_collision' &&
    typeof detail?.store_name === 'string' &&
    typeof detail?.slug === 'string'
  ) {
    return t('settings.storeNameCollision', {
      name: detail.store_name,
      slug: detail.slug,
    })
  }
  if (code === 'account_changed') return t('settings.storeAccountChanged')
  return e instanceof Error ? e.message : ''
}

// Friendly message for a failed store-create (POST /api/stores).
export function storeCreateError(
  e: unknown,
  t: (k: string, o?: Record<string, unknown>) => string,
): string {
  return t('settings.createStoreFailed', { msg: storeErrorMessage(e, t) })
}

const jsonInit = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: body ? JSON.stringify(body) : undefined,
  credentials: 'include',
})

// Every request carries a deadline — see lib/requestDeadline.ts.
async function request(
  url: string,
  init: RequestInit,
  opts?: RequestOptions,
) {
  const ms = opts?.timeoutMs ?? DEFAULT_TIMEOUT_MS
  const requestGeneration = authGeneration
  const ctrl = new AbortController()
  let timedOut = false
  const timer = setTimeout(() => { timedOut = true; ctrl.abort() }, ms)
  try {
    // The deadline covers the body too: a server can send headers and
    // then stall mid-body.
    const response = await fetch(url, { ...init, signal: ctrl.signal })
    reportReachable()
    const result = await handleResponse(response, requestGeneration)
    reportRecovery(url, init.method ?? 'GET')
    return result
  } catch (e) {
    const status = (e as { status?: number })?.status
    const kind = timedOut ? 'timeout'
      : e instanceof TypeError ? 'network'
        : status !== undefined && status >= 500 ? 'http_5xx' : null
    if (kind) {
      reportFailure(url, init.method ?? 'GET', kind, ms, status)
    } else if (status !== undefined) {
      reportRecovery(url, init.method ?? 'GET')
    }
    if (kind === 'timeout' || kind === 'network') reportTrouble()
    if (timedOut) throw new RequestTimeoutError(url, ms)
    if (kind === 'network') throw new ServerUnreachableError()
    throw e
  } finally {
    clearTimeout(timer)
  }
}

// The route shape telemetry reports; null for the telemetry routes.
function reportedPath(url: string): string | null {
  const path = new URL(url, window.location.origin).pathname
  if (path.startsWith('/api/telemetry')) return null
  return apiRouteShape(path).split('/').slice(0, 5).join('/')
}

function reportFailure(
  url: string,
  method: string,
  kind: 'timeout' | 'network' | 'http_5xx',
  ms: number,
  status?: number,
) {
  try {
    const path = reportedPath(url)
    if (path === null) return
    recordRepeated(
      FrontendEvent.API_REQUEST_FAILED,
      {
        method,
        path,
        kind,
        status: kind === 'http_5xx' ? status : undefined,
      },
      { timeout_ms: ms },
    )
  } catch {
    // ignore
  }
}

function reportRecovery(url: string, method: string) {
  try {
    const path = reportedPath(url)
    if (path === null) return
    recoverRepeated(FrontendEvent.API_REQUEST_FAILED, { method, path })
  } catch {
    // ignore
  }
}

export const api = {
  get: (url: string, opts?: RequestOptions) =>
    request(url, { credentials: 'include' }, opts),
  post: (url: string, body?: unknown, opts?: RequestOptions) =>
    request(url, jsonInit('POST', body), opts),
  put: (url: string, body?: unknown, opts?: RequestOptions) =>
    request(url, jsonInit('PUT', body), opts),
  patch: (url: string, body?: unknown, opts?: RequestOptions) =>
    request(url, jsonInit('PATCH', body), opts),
  del: (url: string, opts?: RequestOptions) =>
    request(url, { method: 'DELETE', credentials: 'include' }, opts),
}

// ─── API tokens (external-agent access) ───────────────
// Typed wrappers over the generic `api` helper: a caller that mints
// or revokes a token should not have to re-declare the response
// shape, and the shapes live with the rest of the types.
export const apiTokens = {
  /** Tokens owned by the signed-in user. Never includes the
   *  plaintext — only the display prefix. */
  list: (): Promise<ApiToken[]> => api.get('/api/auth/tokens'),
  /** Mint a token. `expiresInDays` null = never expires. The
   *  plaintext `token` is returned by this call and by no other. */
  create: (
    name: string,
    expiresInDays: number | null,
  ): Promise<CreatedApiToken> =>
    api.post('/api/auth/tokens', {
      name,
      expires_in_days: expiresInDays,
    }),
  /** Revoke a token. */
  revoke: (id: string): Promise<void> => api.del(`/api/auth/tokens/${id}`),
}

// ─── Stored-secret reveal (admin only) ────────────────
// Every list/get returns secrets masked, for every caller; this is
// the one endpoint that hands the stored value out — admin session
// only (members and every API token are refused server-side). Used
// by SecretReveal's Show/Copy buttons next to masked fields.
export const revealSecret = (
  resource: string,
  id: string,
  field: string,
): Promise<{ resource: string; id: string; field: string; value: string }> =>
  api.post('/api/secrets/reveal', { resource, id, field })

/**
 * Upload one attachment into a task's workspace.
 *
 * Multipart, so it can't go through `api.post` (which sets a JSON
 * content-type). It still has to REJECT on a non-2xx: a raw `fetch`
 * resolves on 4xx/5xx, and an unchecked upload let the deferred launch
 * proceed with the file missing from the workspace — the agent then asks
 * for an image the user already attached.
 */
export const uploadTaskAttachment = async (taskId: string, file: File) => {
  const form = new FormData()
  form.append('file', file)
  const r = await fetch(`/api/attachments/${taskId}`, { method: 'POST', body: form, credentials: 'include' })
  if (!r.ok) throw new Error(`upload failed (${r.status})`)
}

/**
 * Stage one file for a schedule (the create / edit form uploads each
 * new file first, then saves the schedule with the staged ids, so the
 * files are attached in the same commit). Rejects on a non-2xx.
 */
export const stageScheduleAttachment = async (file: File): Promise<ScheduleAttachment> => {
  const form = new FormData()
  form.append('file', file)
  const r = await fetch('/api/schedule-attachments/staged', { method: 'POST', body: form, credentials: 'include' })
  if (!r.ok) throw new Error(`upload failed (${r.status})`)
  return r.json()
}

/** Download URL of a staged schedule file (a draft's, a form's). */
export const stagedScheduleFileUrl = (id: string) => `/api/schedule-attachments/staged/${id}`

/** Download URL of a schedule's saved attachment. */
export const scheduleAttachmentUrl = (id: string) => `/api/schedule-attachments/${id}`
