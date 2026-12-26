/**
 * A failure that keeps recurring is counted, not sent each time, and no
 * failure is left out of the counts.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

type Props = Record<string, unknown>
type Send = (name: string, props: Props, opts?: object) => boolean
const sendEvent = vi.fn<Send>(() => true)
vi.mock('../lib/telemetry', async (orig) => ({
  ...(await orig<typeof import('../lib/telemetry')>()),
  sendEvent: (...args: Parameters<Send>) => sendEvent(...args),
}))

const MIN = 60_000
let api: typeof import('../api').api
let answer: () => Response

const down = () => { throw new TypeError('Failed to fetch') }
const ok = () => new Response('{}', { status: 200 })
const events = () => sendEvent.mock.calls.map((c) => c[1])
const total = () => events().reduce((n, p) => n + (p.calls as number), 0)
const call = (path = '/api/tasks') => api.get(path).catch(() => {})

async function failEvery(ms: number, times: number) {
  for (let i = 0; i < times; i++) {
    await call()
    await vi.advanceTimersByTimeAsync(ms)
  }
}

describe('api_request_failed frequency', () => {
  beforeEach(async () => {
    vi.useFakeTimers()
    vi.resetModules()
    sendEvent.mockReset().mockReturnValue(true)
    answer = down
    vi.stubGlobal('fetch', vi.fn(async () => answer()))
    api = (await import('../api')).api
  })
  afterEach(() => {
    // Clears the groups' timers; earlier modules keep their listener.
    vi.clearAllTimers()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('a long outage stays bounded and every failure is counted', async () => {
    await failEvery(10_000, 12 * 360) // 12 hours of 10 s polling
    await vi.advanceTimersByTimeAsync(60 * MIN)
    expect(events().length).toBeLessThanOrEqual(17)
    expect(total()).toBe(12 * 360)
    expect(events()[0]).toMatchObject({ report: 'first', calls: 1 })
    expect(events()[1]).toMatchObject({ report: 'ongoing', calls: 29, window_s: 300 })
  })

  it('recovery reports the rest, with the outage duration', async () => {
    await failEvery(10_000, 6)
    answer = ok
    await call()
    expect(events()[1]).toMatchObject({
      report: 'recovered', calls: 5, duration_s: 60,
    })
    const [first, last] = [events()[1].first_at, events()[1].last_at]
    expect(Date.parse(last as string) - Date.parse(first as string))
      .toBe(50_000)
  })

  it('a flapping route does not report on every swing', async () => {
    for (let i = 0; i < 60; i++) {
      answer = down
      await call()
      answer = ok
      await call()
      await vi.advanceTimersByTimeAsync(10_000)
    }
    await vi.advanceTimersByTimeAsync(60 * MIN)
    expect(events().length).toBeLessThanOrEqual(5)
    expect(total()).toBe(60)
  })

  it('a different group is sent at once', async () => {
    await call()
    await call('/api/stores')
    await api.post('/api/tasks').catch(() => {})
    for (const status of [502, 503, 503]) {
      answer = () => new Response('{}', { status })
      await call()
    }
    expect(events().map((p) => [p.method, p.path, p.kind, p.status])).toEqual([
      ['GET', '/api/tasks', 'network', undefined],
      ['GET', '/api/stores', 'network', undefined],
      ['POST', '/api/tasks', 'network', undefined],
      ['GET', '/api/tasks', 'http_5xx', 502],
      ['GET', '/api/tasks', 'http_5xx', 503],
    ])
  })

  it('a slow poller failing all day is summarised, not repeated', async () => {
    await failEvery(10 * MIN, 144) // every 10 minutes for 24 hours
    await vi.advanceTimersByTimeAsync(3 * 60 * MIN)
    expect(events().length).toBeLessThanOrEqual(29)
    expect(total()).toBe(144)
  })

  it('a group quiet for an hour is sent at once on return', async () => {
    await call()
    await vi.advanceTimersByTimeAsync(2 * 60 * MIN)
    await call()
    expect(events().map((p) => p.report)).toEqual(['first', 'first'])
  })

  it('page hide sends what is still counted', async () => {
    await failEvery(1000, 4)
    sendEvent.mockClear()
    window.dispatchEvent(new Event('pagehide'))
    expect(sendEvent).toHaveBeenCalledWith(
      'api_request_failed',
      expect.objectContaining({ report: 'page_hidden', calls: 3 }),
      { unloading: true },
    )
  })

  it('a count telemetry could not take is sent later', async () => {
    sendEvent.mockReturnValue(false)
    await failEvery(1000, 3)
    sendEvent.mockReset().mockReturnValue(true)
    await vi.advanceTimersByTimeAsync(5 * MIN)
    expect(events()).toEqual([
      expect.objectContaining({ report: 'ongoing', calls: 3 }),
    ])
  })
})
