/**
 * Settings → Remote Control's one-time web-access poll.
 *
 * Pins: hidden once the server says the user was already asked (or
 * told telemetry is off); level 2 appears only after "want"; a choice
 * starts the 5–10 s countdown and changing it restarts the countdown;
 * the countdown submits by itself and then shows the thank-you; a
 * pending answer is sent when the page hides (tab close) and when the
 * settings tab unmounts, but a confirmed answer is never sent again.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { I18nextProvider, initReactI18next } from 'react-i18next'
import i18n from 'i18next'
import enTranslation from '../i18n/locales/en/translation.json'
import zhTranslation from '../i18n/locales/zh/translation.json'

const mockApi = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  patch: vi.fn(),
}))
vi.mock('../api', () => ({ api: mockApi }))

import {
  COUNTDOWN_SECONDS,
  THANKS_MS,
  WebAccessPoll,
} from '../components/settings/WebAccessPoll'
import { SETTINGS_CHANGED_EVENT } from '../lib/settingsChanged'

const EN = enTranslation.webAccessPoll
const ZH = zhTranslation.webAccessPoll
const URL = '/api/web-access-poll'

function makeInstance(lng: 'en' | 'zh') {
  const inst = i18n.createInstance()
  inst.use(initReactI18next).init({
    resources: {
      en: { translation: enTranslation },
      zh: { translation: zhTranslation },
    },
    lng,
    fallbackLng: 'en',
    interpolation: { escapeValue: false },
  })
  return inst
}

const beacon = vi.fn()
const fetchMock = vi.fn()

const flush = async () => {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

async function announceSetting(key: string, value: string) {
  await act(async () => {
    window.dispatchEvent(new CustomEvent(SETTINGS_CHANGED_EVENT, {
      detail: { key, value },
    }))
  })
}

async function renderPoll(lng: 'en' | 'zh' = 'en', eligible = true) {
  mockApi.get.mockResolvedValue({ eligible })
  const view = render(
    <I18nextProvider i18n={makeInstance(lng)}>
      <WebAccessPoll />
    </I18nextProvider>,
  )
  await flush()
  return view
}

async function tick(ms: number) {
  // One second at a time: each tick re-arms the next timeout in an
  // effect, which needs a render between timer callbacks.
  for (let left = ms; left > 0; left -= 1000) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(Math.min(1000, left))
    })
  }
}

function button(name: string): HTMLElement {
  return screen.getByRole('button', { name })
}

function blobText(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(blob)
  })
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  beacon.mockReturnValue(true)
  Object.defineProperty(navigator, 'sendBeacon', {
    value: beacon,
    configurable: true,
    writable: true,
  })
  fetchMock.mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => ({ ok: true }),
  })
  vi.stubGlobal('fetch', fetchMock)
  mockApi.post.mockResolvedValue({ ok: true, recorded: true })
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('WebAccessPoll', () => {
  it('stays hidden when the user was already asked or telemetry is off', async () => {
    await renderPoll('en', false)
    expect(mockApi.get).toHaveBeenCalledWith(URL)
    expect(screen.queryByTestId('web-access-poll')).toBeNull()
  })

  it('stays hidden when the server cannot tell', async () => {
    mockApi.get.mockRejectedValue(new Error('offline'))
    render(
      <I18nextProvider i18n={makeInstance('en')}>
        <WebAccessPoll />
      </I18nextProvider>,
    )
    await flush()
    expect(screen.queryByTestId('web-access-poll')).toBeNull()
  })

  it('uses a countdown between 5 and 10 seconds', () => {
    expect(COUNTDOWN_SECONDS).toBeGreaterThanOrEqual(5)
    expect(COUNTDOWN_SECONDS).toBeLessThanOrEqual(10)
  })

  it('asks level 1, ends on "don\'t want", auto-submits and says thanks', async () => {
    await renderPoll()
    expect(screen.getByText(EN.title)).toBeInTheDocument()
    expect(screen.getByText(EN.q1)).toBeInTheDocument()
    expect(screen.queryByTestId('web-access-poll-level2')).toBeNull()
    expect(screen.queryByTestId('web-access-poll-thanks')).toBeNull()

    fireEvent.click(button(EN.dontWant))
    expect(screen.queryByTestId('web-access-poll-level2')).toBeNull()
    expect(screen.getByTestId('web-access-poll-countdown')).toHaveTextContent(
      EN.countdown.replace('{{seconds}}', String(COUNTDOWN_SECONDS)),
    )

    await tick((COUNTDOWN_SECONDS - 1) * 1000)
    expect(mockApi.post).not.toHaveBeenCalled()
    expect(screen.getByTestId('web-access-poll-countdown')).toHaveTextContent(
      EN.countdown.replace('{{seconds}}', '1'),
    )

    await tick(1000)
    await flush()
    expect(mockApi.post).toHaveBeenCalledTimes(1)
    expect(mockApi.post).toHaveBeenCalledWith(URL, {
      wants: false,
      pay: null,
    })
    expect(screen.getByTestId('web-access-poll-thanks')).toHaveTextContent(
      EN.thanks,
    )
    expect(screen.queryByRole('button', { name: EN.want })).toBeNull()

    await tick(THANKS_MS)
    expect(screen.queryByTestId('web-access-poll')).toBeNull()
  })

  it('shows level 2 after "want", waits for the second choice, then submits it', async () => {
    await renderPoll()
    fireEvent.click(button(EN.want))
    expect(screen.getByTestId('web-access-poll-level2')).toBeInTheDocument()
    expect(button(EN.want)).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByTestId('web-access-poll-countdown')).toBeNull()

    // "want" alone does not start the countdown.
    await tick(COUNTDOWN_SECONDS * 1000)
    expect(mockApi.post).not.toHaveBeenCalled()

    fireEvent.click(button(EN.willing))
    expect(button(EN.willing)).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByTestId('web-access-poll-countdown')).toHaveTextContent(
      EN.countdown.replace('{{seconds}}', String(COUNTDOWN_SECONDS)),
    )

    await tick(COUNTDOWN_SECONDS * 1000)
    await flush()
    expect(mockApi.post).toHaveBeenCalledWith(URL, {
      wants: true,
      pay: true,
    })
  })

  it('waits on "want" alone, but leaving then still submits the partial answer', async () => {
    await renderPoll()
    fireEvent.click(button(EN.want))
    await tick(COUNTDOWN_SECONDS * 1000)
    expect(mockApi.post).not.toHaveBeenCalled()

    window.dispatchEvent(new Event('pagehide'))
    expect(beacon).toHaveBeenCalledTimes(1)
    const blob = beacon.mock.calls[0][1] as Blob
    vi.useRealTimers()
    expect(JSON.parse(await blobText(blob))).toEqual({
      wants: true,
      pay: null,
    })
  })

  it('restarts the countdown when the choice changes', async () => {
    await renderPoll()
    fireEvent.click(button(EN.dontWant))
    await tick((COUNTDOWN_SECONDS - 1) * 1000)

    fireEvent.click(button(EN.want))
    // Changing back to the unanswered second level stops the old countdown.
    expect(screen.queryByTestId('web-access-poll-countdown')).toBeNull()
    await tick(2000)
    expect(mockApi.post).not.toHaveBeenCalled()

    fireEvent.click(button(EN.notWilling))
    expect(screen.getByTestId('web-access-poll-countdown')).toHaveTextContent(
      EN.countdown.replace('{{seconds}}', String(COUNTDOWN_SECONDS)),
    )
    await tick((COUNTDOWN_SECONDS - 1) * 1000)
    expect(mockApi.post).not.toHaveBeenCalled()

    await tick(1000)
    await flush()
    expect(mockApi.post).toHaveBeenCalledTimes(1)
    expect(mockApi.post).toHaveBeenCalledWith(URL, {
      wants: true,
      pay: false,
    })
  })

  it('sends the pending answer when the page hides (tab close)', async () => {
    await renderPoll()
    fireEvent.click(button(EN.dontWant))

    window.dispatchEvent(new Event('pagehide'))
    expect(beacon).toHaveBeenCalledTimes(1)
    expect(beacon.mock.calls[0][0]).toBe(URL)
    const blob = beacon.mock.calls[0][1] as Blob
    vi.useRealTimers()
    expect(JSON.parse(await blobText(blob))).toEqual({
      wants: false,
      pay: null,
    })
    expect(mockApi.post).not.toHaveBeenCalled()

    // A repeated hide does not fire another beacon.
    window.dispatchEvent(new Event('pagehide'))
    expect(beacon).toHaveBeenCalledTimes(1)
  })

  it('falls back to a keepalive fetch when sendBeacon refuses', async () => {
    beacon.mockReturnValue(false)
    await renderPoll()
    fireEvent.click(button(EN.want))
    fireEvent.click(button(EN.willing))

    window.dispatchEvent(new Event('pagehide'))
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe(URL)
    expect(init.method).toBe('POST')
    expect(init.keepalive).toBe(true)
    expect(init.credentials).toBe('include')
    expect(JSON.parse(init.body)).toEqual({ wants: true, pay: true })
  })

  it('sends the pending answer when the settings tab unmounts', async () => {
    const view = await renderPoll()
    fireEvent.click(button(EN.want))
    fireEvent.click(button(EN.willing))

    view.unmount()
    expect(beacon).toHaveBeenCalledTimes(1)
    const blob = beacon.mock.calls[0][1] as Blob
    vi.useRealTimers()
    expect(JSON.parse(await blobText(blob))).toEqual({
      wants: true,
      pay: true,
    })
  })

  it('does not send again after the server confirmed the answer', async () => {
    const view = await renderPoll()
    fireEvent.click(button(EN.dontWant))
    await tick(COUNTDOWN_SECONDS * 1000)
    await flush()
    expect(mockApi.post).toHaveBeenCalledTimes(1)

    view.unmount()
    expect(beacon).not.toHaveBeenCalled()
  })

  it('shows an error if the submission fails and lets the user pick again', async () => {
    mockApi.post.mockRejectedValueOnce(new Error('offline'))
    await renderPoll()
    fireEvent.click(button(EN.dontWant))
    await tick(COUNTDOWN_SECONDS * 1000)
    await flush()

    expect(screen.getByTestId('web-access-poll-error')).toHaveTextContent(
      EN.error,
    )
    expect(screen.queryByTestId('web-access-poll-thanks')).toBeNull()

    fireEvent.click(button(EN.want))
    expect(screen.queryByTestId('web-access-poll-error')).toBeNull()
    fireEvent.click(button(EN.willing))
    expect(screen.getByTestId('web-access-poll-countdown')).toBeInTheDocument()
  })

  it('renders the Chinese copy', async () => {
    await renderPoll('zh')
    expect(screen.getByText(ZH.title)).toBeInTheDocument()
    expect(button(ZH.want)).toBeInTheDocument()
    expect(button(ZH.dontWant)).toBeInTheDocument()
    fireEvent.click(button(ZH.want))
    expect(screen.getByText(ZH.q2)).toBeInTheDocument()
    expect(button(ZH.willing)).toBeInTheDocument()
    expect(button(ZH.notWilling)).toBeInTheDocument()
    expect(screen.queryByTestId('web-access-poll-countdown')).toBeNull()
    fireEvent.click(button(ZH.notWilling))
    expect(screen.getByTestId('web-access-poll-countdown')).toHaveTextContent(
      ZH.countdown.replace('{{seconds}}', String(COUNTDOWN_SECONDS)),
    )
  })

  it('hides the open card when telemetry is switched off', async () => {
    await renderPoll()
    expect(screen.getByTestId('web-access-poll')).toBeInTheDocument()

    await announceSetting('telemetry_enabled', 'false')
    expect(screen.queryByTestId('web-access-poll')).toBeNull()
    // Nothing was chosen, so leaving sends nothing either way.
    window.dispatchEvent(new Event('pagehide'))
    expect(beacon).not.toHaveBeenCalled()
    expect(mockApi.post).not.toHaveBeenCalled()
  })

  it('hides the card and cancels the countdown when telemetry is switched off mid-countdown', async () => {
    const view = await renderPoll()
    fireEvent.click(button(EN.want))
    fireEvent.click(button(EN.willing))
    expect(screen.getByTestId('web-access-poll-countdown')).toBeInTheDocument()

    await announceSetting('telemetry_enabled', 'false')
    expect(screen.queryByTestId('web-access-poll')).toBeNull()

    // Neither the countdown, nor a page hide, nor unmounting sends the
    // dropped answer.
    await tick(COUNTDOWN_SECONDS * 1000)
    await flush()
    expect(mockApi.post).not.toHaveBeenCalled()
    window.dispatchEvent(new Event('pagehide'))
    view.unmount()
    expect(beacon).not.toHaveBeenCalled()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('ignores other setting changes', async () => {
    await renderPoll()
    fireEvent.click(button(EN.dontWant))
    await announceSetting('max_agent_concurrency', '4')
    expect(screen.getByTestId('web-access-poll')).toBeInTheDocument()
    expect(screen.getByTestId('web-access-poll-countdown')).toBeInTheDocument()
  })

  it('shows the card again when telemetry is switched back on', async () => {
    await renderPoll('en', false)
    expect(screen.queryByTestId('web-access-poll')).toBeNull()

    mockApi.get.mockResolvedValue({ eligible: true })
    await announceSetting('telemetry_enabled', 'true')
    await flush()
    expect(mockApi.get).toHaveBeenCalledTimes(2)
    expect(screen.getByTestId('web-access-poll')).toBeInTheDocument()
  })

  it('hides the card without thanks when the server says nothing was recorded', async () => {
    mockApi.post.mockResolvedValueOnce({ ok: true, recorded: false })
    const view = await renderPoll()
    fireEvent.click(button(EN.dontWant))
    await tick(COUNTDOWN_SECONDS * 1000)
    await flush()

    expect(mockApi.post).toHaveBeenCalledTimes(1)
    expect(screen.queryByTestId('web-access-poll-thanks')).toBeNull()
    expect(screen.queryByTestId('web-access-poll')).toBeNull()
    window.dispatchEvent(new Event('pagehide'))
    view.unmount()
    expect(beacon).not.toHaveBeenCalled()
  })
})
