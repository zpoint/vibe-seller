/**
 * The sidebar's ads-workspace entry: shown while the ads service's latest
 * `workspace.available`, as the server last heard it, is true — never
 * derived from which stores are authorized right now — re-read when the server
 * says the ads authorization changed, and a click opens the one-time
 * link in a new window or shows the refusal's reason in a toast.
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { fireEvent, screen, waitFor, act } from '@testing-library/react'
import { bootApp } from '../test/appHarness'
import { makeStore } from '../test/factories'
import { ADS_RECHECK_EVENT } from '../lib/adsAuth'
import enTranslation from '../i18n/locales/en/translation.json'

vi.mock('../lib/telemetry', () => ({
  sendEvent: vi.fn(), lengthBucket: () => 'small', ageBucket: () => 'new',
  registerUserHash: vi.fn(), unregisterUserHash: vi.fn(),
}))

function fakePopup() {
  return {
    opener: {} as unknown,
    closed: false,
    location: { href: '' },
    close: vi.fn(),
  }
}

const stores = [makeStore({ id: 'store-a', name: 'Demo A' })]

describe('sidebar ads workspace entry', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('is hidden when the workspace is not available', async () => {
    window.history.pushState({}, '', '/tasks')
    await bootApp({
      route: url => {
        if (url === '/api/stores') return stores
        if (url === '/api/ads/workspace') return { available: false }
        return undefined
      },
    })
    expect(screen.getByRole('button', { name: /demo a/i })).toBeTruthy()
    expect(screen.queryByTestId('nav-ads-workspace')).toBeNull()
  })

  it('is shown when the workspace is available, even with no store authorized now', async () => {
    window.history.pushState({}, '', '/tasks')
    await bootApp({
      route: url => {
        if (url === '/api/stores') return stores
        if (url === '/api/ads/workspace') return { available: true }
        return undefined
      },
    })
    expect(await screen.findByTestId('nav-ads-workspace')).toBeTruthy()
  })

  it('mints a one-time link and opens it in a new window', async () => {
    window.history.pushState({}, '', '/tasks')
    const url = 'https://ads.example/console/#t=one-time&chrome=none'
    const popup = fakePopup()
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
    const { fetchMock } = await bootApp({
      route: u => {
        if (u === '/api/stores') return stores
        if (u === '/api/ads/workspace') return { available: true }
        if (u === '/api/ads/workspace-link') return { url }
        return undefined
      },
    })

    const entry = await screen.findByTestId('nav-ads-workspace')
    expect(entry).toHaveTextContent(enTranslation.navigation.adsWorkspace)
    fireEvent.click(entry)

    await waitFor(() => expect(popup.location.href).toBe(url))
    expect(openSpy).toHaveBeenCalledWith('', '_blank')
    const linkCall = fetchMock.mock.calls.find(
      ([u]) => String(u) === '/api/ads/workspace-link',
    )
    expect((linkCall?.[1] as RequestInit | undefined)?.method).toBe('POST')
  })

  it('shows the reason in a toast when the service refuses or is down', async () => {
    window.history.pushState({}, '', '/tasks')
    const popup = fakePopup()
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
    await bootApp({
      route: u => {
        if (u === '/api/stores') return stores
        if (u === '/api/ads/workspace') return { available: true }
        if (u === '/api/ads/workspace-link') {
          return new Response(
            JSON.stringify({
              detail: {
                code: 'ads_service_unavailable',
                message: 'ads service unreachable',
              },
            }),
            { status: 503, headers: { 'Content-Type': 'application/json' } },
          )
        }
        return undefined
      },
    })

    fireEvent.click(await screen.findByTestId('nav-ads-workspace'))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      enTranslation.ads.workspaceServiceUnavailable,
    )
    expect(popup.close).toHaveBeenCalled()
  })

  it('appears when the server reports an ads authorization change that unlocks it', async () => {
    window.history.pushState({}, '', '/tasks')
    let available = false
    const { emit } = await bootApp({
      route: u => {
        if (u === '/api/stores') return stores
        if (u === '/api/ads/workspace') return { available }
        return undefined
      },
    })
    expect(screen.queryByTestId('nav-ads-workspace')).toBeNull()

    available = true
    emit({ type: 'ads_auth', result: 'changed' })

    expect(await screen.findByTestId('nav-ads-workspace')).toBeTruthy()
  })

  it('disappears when the server reports the service hid it', async () => {
    window.history.pushState({}, '', '/tasks')
    let available = true
    const { emit } = await bootApp({
      route: u => {
        if (u === '/api/stores') return stores
        if (u === '/api/ads/workspace') return { available }
        return undefined
      },
    })
    expect(await screen.findByTestId('nav-ads-workspace')).toBeTruthy()

    available = false
    emit({ type: 'ads_auth', result: 'changed' })

    await waitFor(() =>
      expect(screen.queryByTestId('nav-ads-workspace')).toBeNull(),
    )
  })

  it('re-reads the availability on the reconnect nudge (ADS_RECHECK_EVENT)', async () => {
    window.history.pushState({}, '', '/tasks')
    let available = false
    await bootApp({
      route: u => {
        if (u === '/api/stores') return stores
        if (u === '/api/ads/workspace') return { available }
        return undefined
      },
    })
    expect(screen.queryByTestId('nav-ads-workspace')).toBeNull()

    // The workspace was unlocked while the stream was down; the
    // reconnect catch-up fires the nudge instead of a page reload.
    available = true
    await act(async () => {
      window.dispatchEvent(new Event(ADS_RECHECK_EVENT))
    })

    expect(await screen.findByTestId('nav-ads-workspace')).toBeTruthy()
  })
})
