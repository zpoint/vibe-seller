// Rate-limits a repeating telemetry event without dropping any occurrence.
//
// Occurrences are grouped by event + identity. The first one of a group is
// sent at once; repeats are only counted, and the count goes out as a
// summary on a doubling interval, on recovery and on page hide. A group
// ends after SUMMARY_MAX_MS without an occurrence. Summed `calls` over the
// events is the number of occurrences. `app/telemetry_rollup.py` is the
// backend half, with the same `calls` / `window_s` properties.

import { sendEvent } from './telemetry'
import type { FrontendEventName } from './telemetryEvents'

export const SUMMARY_FIRST_MS = 5 * 60_000
export const SUMMARY_MAX_MS = 60 * 60_000

/** The properties that tell two groups of one event apart. */
type Identity = Record<string, string | number | undefined>

type Report = 'first' | 'ongoing' | 'recovered' | 'page_hidden'

interface Group {
  name: FrontendEventName
  identity: Identity
  // Sent with every report; taken from the first occurrence.
  props: Record<string, unknown>
  firstAt: number
  lastAt: number
  // When the group was last reported: where the pending window starts.
  windowAt: number
  total: number
  pending: number
  interval: number
  timer?: ReturnType<typeof setTimeout>
  recoveryReported: boolean
}

const groups = new Map<string, Group>()

function send(group: Group, report: Report) {
  const now = Date.now()
  const props = {
    // Through JSON so an absent identity value is left out.
    ...(JSON.parse(JSON.stringify(group.identity)) as Identity),
    ...group.props,
    report,
    calls: group.pending,
    window_s: Math.round((now - group.windowAt) / 1000),
    first_at: new Date(group.firstAt).toISOString(),
    last_at: new Date(group.lastAt).toISOString(),
    duration_s: Math.round((now - group.firstAt) / 1000),
  }
  const sent = report === 'page_hidden'
    ? sendEvent(group.name, props, { unloading: true })
    : sendEvent(group.name, props)
  // Telemetry not up yet: keep the count for the next report.
  if (!sent) return
  group.pending = 0
  group.windowAt = now
}

function schedule(key: string, group: Group) {
  clearTimeout(group.timer)
  group.timer = setTimeout(() => {
    if (group.pending > 0) {
      send(group, 'ongoing')
    } else if (Date.now() - group.lastAt >= SUMMARY_MAX_MS) {
      // Shorter than this and a slow poller would be "new" every time.
      groups.delete(key)
      return
    }
    group.interval = Math.min(group.interval * 2, SUMMARY_MAX_MS)
    schedule(key, group)
  }, group.interval)
}

export function recordRepeated(
  name: FrontendEventName,
  identity: Identity,
  props: Record<string, unknown> = {},
) {
  const key = JSON.stringify([name, identity])
  const now = Date.now()
  const known = groups.get(key)
  if (known) {
    known.lastAt = now
    known.total += 1
    known.pending += 1
    return
  }
  const group: Group = {
    name, identity, props, firstAt: now, lastAt: now, windowAt: now,
    total: 1, pending: 1, interval: SUMMARY_FIRST_MS,
    recoveryReported: false,
  }
  groups.set(key, group)
  send(group, 'first')
  schedule(key, group)
}

/** What was failing works again: close out the groups whose identity
 *  includes `match`. */
export function recoverRepeated(name: FrontendEventName, match: Identity) {
  for (const [key, group] of groups) {
    if (group.name !== name) continue
    if (Object.entries(match).some(([k, v]) => group.identity[k] !== v)) {
      continue
    }
    // Once per group, so something flapping cannot report on every
    // success. A single occurrence already sent has nothing to add.
    if (group.recoveryReported) continue
    if (group.total === 1 && group.pending === 0) continue
    group.recoveryReported = true
    send(group, 'recovered')
    group.interval = SUMMARY_FIRST_MS
    schedule(key, group)
  }
}

window.addEventListener('pagehide', () => {
  for (const group of groups.values()) {
    if (group.pending > 0) send(group, 'page_hidden')
  }
})
