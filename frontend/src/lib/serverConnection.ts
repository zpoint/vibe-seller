// ─── Did the page lose Vibe Seller, and is it back? ──
// No notice of its own: a failed action says so where the user clicked
// (connection.unreachable). This only notices that requests stopped
// getting answers (api.ts, and the live-update stream's drops and
// silences in useSSE), probes /api/health until one comes back, then
// fires CONNECTION_RESTORED_EVENT so the lists and the top banner ask
// again: what changed while the page could not hear the server never
// arrives as an event.
// The instance main.tsx initialises (../i18n): importing that module here
// would run its setup in everything that imports api.ts.
import i18n from 'i18next'

export const CONNECTION_RESTORED_EVENT = 'vibe:connection-restored'

const PROBE_EVERY_MS = 3_000
const PROBE_TIMEOUT_MS = 6_000
// The live stream carries a ping at least every 30 s, so a longer
// silence means it stalled (a hung tunnel never errors): ask once.
const STREAM_SILENT_MS = 45_000

let inTrouble = false
let probeTimer: number | null = null
let streamWatchdog: number | null = null

/** A request got an answer from the server (any status). */
export function reportReachable(): void {
  if (!inTrouble) return
  inTrouble = false
  if (probeTimer !== null) { window.clearTimeout(probeTimer); probeTimer = null }
  window.dispatchEvent(new Event(CONNECTION_RESTORED_EVENT))
}

/** A request got no answer: refused, dropped, or too slow. */
export function reportTrouble(): void {
  inTrouble = true
  if (probeTimer === null) probeTimer = window.setTimeout(() => void probe(), PROBE_EVERY_MS)
}

async function probe(force = false) {
  probeTimer = null
  if (!inTrouble && !force) return
  const ctrl = new AbortController()
  const timer = window.setTimeout(() => ctrl.abort(), PROBE_TIMEOUT_MS)
  try {
    await fetch('/api/health', { cache: 'no-store', signal: ctrl.signal })
    reportReachable()
  } catch {
    reportTrouble()
  } finally {
    window.clearTimeout(timer)
  }
}

/** Any message (ping included) arrived on the live stream. */
export function noteStreamAlive(): void {
  if (streamWatchdog !== null) window.clearTimeout(streamWatchdog)
  streamWatchdog = window.setTimeout(() => { streamWatchdog = null; void probe(true) }, STREAM_SILENT_MS)
}

/** What api.ts throws when no answer arrived at all (fetch's own
 *  "Failed to fetch"): its message is the one sentence the user reads
 *  for this, so a caller that shows `e.message` shows that sentence.
 *  Still a TypeError, as fetch's was. */
export class ServerUnreachableError extends TypeError {
  constructor() {
    super(i18n.t('connection.unreachable'))
    this.name = 'ServerUnreachableError'
  }
}

/** The request got no answer from Vibe Seller. Only api.ts's own error
 *  counts: a TypeError from a bug is not a lost connection. */
export function isUnreachable(e: unknown): e is ServerUnreachableError {
  return e instanceof ServerUnreachableError
}
