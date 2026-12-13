/**
 * What changed while the page could not reach Vibe Seller is shown once
 * it can again.
 *
 * Observed: with the connection down (server off, a dropped or stalled
 * tunnel), a task that asked a question meanwhile never arrived as a
 * live event. After the connection came back, the "waiting for you"
 * banner and the lists stayed stale until a manual reload. Now the page
 * asks again as soon as the server answers.
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { act } from '@testing-library/react'
import { bootApp } from '../test/appHarness'

vi.mock('../lib/telemetry', () => ({
  sendEvent: vi.fn(), lengthBucket: () => 'small', ageBucket: () => 'new',
  registerUserHash: vi.fn(), unregisterUserHash: vi.fn(),
}))

interface Stream {
  onopen?: (() => void) | null
  onerror?: (() => void) | null
}

type FetchMock = Awaited<ReturnType<typeof bootApp>>['fetchMock']

/** How often the page asked for the lists the banner and sidebar show. */
function asked(fetchMock: FetchMock) {
  const n = (path: string) =>
    fetchMock.mock.calls.filter(([url]) => String(url).split('?')[0] === path).length
  return {
    waitingTasks: n('/api/tasks/attention'),
    waitingSchedules: n('/api/schedules/attention'),
    adsAttention: n('/api/ads/attention'),
    schedules: n('/api/schedules'),
  }
}

describe('after the connection comes back', () => {
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

  it('a live stream that reconnects asks for the banner and lists again', async () => {
    window.history.pushState({}, '', '/tasks/task-1')
    const { fetchMock, sources } = await bootApp()
    vi.useFakeTimers()
    const stream = sources[0] as unknown as Stream

    // The first connect is not a recovery: nothing is asked twice.
    await act(async () => { stream.onopen?.() })
    const before = asked(fetchMock)
    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    expect(asked(fetchMock)).toEqual(before)

    // The stream drops (server off, tunnel down), then reconnects.
    await act(async () => { stream.onerror?.() })
    expect(asked(fetchMock)).toEqual(before)
    await act(async () => { stream.onopen?.() })
    await act(async () => { await vi.advanceTimersByTimeAsync(0) })

    const after = asked(fetchMock)
    expect(after.waitingTasks).toBeGreaterThan(before.waitingTasks)
    expect(after.waitingSchedules).toBeGreaterThan(before.waitingSchedules)
    expect(after.adsAttention).toBeGreaterThan(before.adsAttention)
    expect(after.schedules).toBeGreaterThan(before.schedules)
  })

  it('a stream that went silent (a stalled tunnel) is noticed, and the page catches up once the server answers', async () => {
    window.history.pushState({}, '', '/tasks/task-1')
    let serverAnswers = false
    const { fetchMock, sources } = await bootApp({
      route: url => url === '/api/health' && !serverAnswers
        ? Promise.reject(new TypeError('Failed to fetch'))
        : undefined,
    })
    vi.useFakeTimers()
    const stream = sources[0] as unknown as Stream
    await act(async () => { stream.onopen?.() })
    const before = asked(fetchMock)

    // No message, not even the server's ping, for 45 s: the page checks.
    await act(async () => { await vi.advanceTimersByTimeAsync(45_000) })
    expect(fetchMock.mock.calls.some(([url]) => url === '/api/health')).toBe(true)
    expect(asked(fetchMock)).toEqual(before)

    // It keeps checking; the first answer brings the page up to date.
    serverAnswers = true
    await act(async () => { await vi.advanceTimersByTimeAsync(3_000) })

    const after = asked(fetchMock)
    expect(after.waitingTasks).toBeGreaterThan(before.waitingTasks)
    expect(after.adsAttention).toBeGreaterThan(before.adsAttention)
    expect(after.schedules).toBeGreaterThan(before.schedules)
  })
})
