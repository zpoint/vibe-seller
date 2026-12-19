/**
 * The sidebar's ads-workspace entry: shown only while at least one
 * store is ads_authorized, re-read when the server says the ads
 * authorization changed, and a click opens the one-time link in a new
 * window — or shows the refusal's reason in a toast.
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { bootApp } from '../test/appHarness'
import { makeStore } from '../test/factories'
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

const storeWith = (adsAuthorized: boolean) => [
  makeStore({ id: 'store-a', name: 'Demo A', ads_authorized: adsAuthorized }),
]

describe('sidebar ads workspace entry', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('is hidden when no store is ads_authorized', async () => {
    window.history.pushState({}, '', '/tasks')
    await bootApp({
      route: url => (url === '/api/stores' ? storeWith(false) : undefined),
    })
    expect(screen.getByRole('button', { name: /demo a/i })).toBeTruthy()
    expect(screen.queryByTestId('nav-ads-workspace')).toBeNull()
  })

  it('mints a one-time link and opens it in a new window', async () => {
    window.history.pushState({}, '', '/tasks')
    const url = 'https://ads.example/console/#t=one-time&chrome=none'
    const popup = fakePopup()
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
    const { fetchMock } = await bootApp({
      route: u => {
        if (u === '/api/stores') return storeWith(true)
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

  it('shows the reason in a toast when the service refuses', async () => {
    window.history.pushState({}, '', '/tasks')
    const popup = fakePopup()
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
    await bootApp({
      route: u => {
        if (u === '/api/stores') return storeWith(true)
        if (u === '/api/ads/workspace-link') {
          return new Response(
            JSON.stringify({
              detail: {
                code: 'ads_workspace_unavailable',
                message: 'No store is authorized yet.',
              },
            }),
            { status: 409, headers: { 'Content-Type': 'application/json' } },
          )
        }
        return undefined
      },
    })

    fireEvent.click(await screen.findByTestId('nav-ads-workspace'))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      enTranslation.ads.workspaceUnavailable,
    )
    expect(popup.close).toHaveBeenCalled()
  })

  it('appears when the server reports an ads authorization change', async () => {
    window.history.pushState({}, '', '/tasks')
    let authorized = false
    const { emit } = await bootApp({
      route: u => (u === '/api/stores' ? storeWith(authorized) : undefined),
    })
    expect(screen.queryByTestId('nav-ads-workspace')).toBeNull()

    authorized = true
    emit({ type: 'ads_auth', result: 'changed' })

    expect(await screen.findByTestId('nav-ads-workspace')).toBeTruthy()
  })
})
