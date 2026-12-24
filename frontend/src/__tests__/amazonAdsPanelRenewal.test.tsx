/**
 * The Amazon Ads panel through an authorization's whole life: what each
 * state says, opening the consent in the store's own browser (and what
 * happens when it cannot be opened), finding the outcome without a click,
 * and what follows a success.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react'
import { I18nextProvider, initReactI18next } from 'react-i18next'
import i18n from 'i18next'
import enTranslation from '../i18n/locales/en/translation.json'

const mockApi = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  patch: vi.fn(),
}))
vi.mock('../api', () => ({ api: mockApi }))
vi.mock('../lib/telemetry', async (orig) => ({
  ...(await orig<typeof import('../lib/telemetry')>()),
  sendEvent: vi.fn(),
}))

import { AmazonAdsPanel } from '../components/settings/AmazonAdsPanel'
import { ADS_AUTH_EVENT, ADS_CONSENT_EVENT, ADS_RECHECK_EVENT, NEW_TASK_EVENT, type AdsAuthInfo } from '../lib/adsAuth'

const tr = i18n.createInstance()
tr.use(initReactI18next).init({
  resources: { en: { translation: enTranslation } },
  lng: 'en',
  fallbackLng: 'en',
  interpolation: { escapeValue: false },
})

const NOW = Date.now()
const iso = (days: number) => new Date(NOW + days * 86400_000).toISOString()
const info = (state: AdsAuthInfo['state'], extra: Partial<AdsAuthInfo> = {}): AdsAuthInfo => ({
  state, authorized_at: iso(-300), expires_at: iso(65), days_left: 65, lapsed_at: null, ...extra,
})

const row = (id: string, name: string, extra: Record<string, unknown> = {}) => ({
  local_id: id, name, marketplace: 'SA', store_key: `sk_${id}`, authorized: true,
  last_consent: null, authorized_at: iso(-300), expires_at: iso(65), lapsed: null, ...extra,
})
const unauthorized = (id: string, name: string) => ({
  local_id: id, name, marketplace: null, store_key: null, authorized: false,
  last_consent: null, authorized_at: null, expires_at: null, lapsed: null,
})

let answer: { stores: unknown[]; auth: Record<string, AdsAuthInfo> }

function renderPanel() {
  return render(
    <I18nextProvider i18n={tr}>
      <AmazonAdsPanel />
    </I18nextProvider>,
  )
}

async function mint(storeId: string) {
  fireEvent.click(await screen.findByTestId(`ads-authorize-${storeId}`))
  await screen.findByTestId('ads-auth-link')
  await waitFor(() => expect(screen.getByTestId('ads-recheck')).not.toBeDisabled())
}

const look = async () => {
  await act(async () => {
    window.dispatchEvent(new CustomEvent(ADS_AUTH_EVENT, { detail: {} }))
    await new Promise(r => setTimeout(r, 0))
  })
}

describe('AmazonAdsPanel renewal', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    window.location.hash = ''
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn().mockResolvedValue(undefined) },
    })
    answer = {
      stores: [row('s1', 'Shop A'), unauthorized('s2', 'Shop B')],
      auth: { s1: info('ok'), s2: info(null, { authorized_at: null, expires_at: null, days_left: null }) },
    }
    mockApi.post.mockImplementation((url: string) => {
      if (url === '/api/ads/stores/sync') return Promise.resolve(answer)
      if (url.endsWith('/open-consent')) return Promise.resolve({ status: 'opened' })
      return Promise.resolve({})
    })
    mockApi.get.mockImplementation((url: string) => {
      if (url.endsWith('/auth-url'))
        return Promise.resolve({ url: 'https://amazon.example/ap/oa?state=x', expires_in: 1800, open_in: 'ziniao' })
      return Promise.resolve({})
    })
  })
  afterEach(() => { window.location.hash = '' })

  describe('says where each store stands', () => {
    it('active, with the day it ends', async () => {
      renderPanel()
      const cell = await screen.findByTestId('ads-status-s1')
      expect(cell.dataset.state).toBe('ok')
      expect(cell.textContent).toContain('Active')
      expect(cell.textContent).toMatch(/Expires \d{4}-\d{2}-\d{2}$/)
    })

    it('ending soon, with the day it ends, and the button stands out', async () => {
      answer.auth.s1 = info('expiring', { days_left: 45 })
      renderPanel()
      const cell = await screen.findByTestId('ads-status-s1')
      expect(cell.textContent).toContain('Expiring soon, please re-authorize')
      expect(cell.textContent).toMatch(/Expires \d{4}-\d{2}-\d{2}$/)
      expect(screen.getByTestId('ads-authorize-s1').className).toContain('bg-indigo-600')
    })

    it('expired, with its markets struck through and a re-authorize button', async () => {
      answer.stores = [row('s1', 'Shop A', { authorized: false, lapsed: { reason: 'expired', at: iso(-1) } })]
      answer.auth = { s1: info('expired', { expires_at: iso(-1), days_left: 0 }) }
      renderPanel()
      const cell = await screen.findByTestId('ads-status-s1')
      expect(cell.textContent).toContain('Authorization expired')
      expect(cell.textContent).toMatch(/Expired \d{4}-\d{2}-\d{2}$/)
      expect(screen.getByTestId('ads-markets-s1').className).toContain('line-through')
      expect(screen.getByTestId('ads-authorize-s1').textContent).toBe('Re-authorize')
      // Not only re-authorizing: a store nobody wants on the API any more
      // can be let go, and then leaves the bar at the top.
      expect(screen.getByTestId('ads-unbind-s1').textContent).toBe('Revoke')
    })

    it('revoked, saying it is no longer valid', async () => {
      answer.stores = [row('s1', 'Shop A', { authorized: false, lapsed: { reason: 'revoked', at: iso(-1) } })]
      answer.auth = { s1: info('revoked', { lapsed_at: iso(-1) }) }
      renderPanel()
      const cell = await screen.findByTestId('ads-status-s1')
      expect(cell.textContent).toContain('Authorization no longer valid')
      expect(cell.textContent).toMatch(/Invalid since \d{4}-\d{2}-\d{2}$/)
    })

    it('lapsed, and can be unbound through the same confirmation', async () => {
      answer.stores = [row('s1', 'Shop A', { authorized: false, lapsed: { reason: 'revoked', at: iso(-1) } })]
      answer.auth = { s1: info('revoked', { lapsed_at: iso(-1) }) }
      mockApi.post.mockImplementation((url: string) => {
        if (url === '/api/ads/stores/sync') return Promise.resolve(answer)
        if (url === '/api/ads/stores/s1/unbind')
          return Promise.resolve({
            stores: [unauthorized('s1', 'Shop A')],
            auth: { s1: info(null, { authorized_at: null, expires_at: null, days_left: null }) },
            kept_shared: [],
          })
        return Promise.resolve({})
      })
      renderPanel()
      expect((await screen.findByTestId('ads-authorize-s1')).textContent).toBe('Re-authorize')
      fireEvent.click(screen.getByTestId('ads-unbind-s1'))
      expect(screen.getByTestId('ads-unbind-confirm')).toBeTruthy()
      fireEvent.click(screen.getByTestId('ads-unbind-confirm-button'))
      await waitFor(() =>
        expect(mockApi.post).toHaveBeenCalledWith('/api/ads/stores/s1/unbind', { purge: false }),
      )
      // Let go: the row reads not authorized at once, with nothing to unbind.
      await waitFor(() => expect(screen.getByTestId('ads-status-s1').textContent).toContain('Not authorized'))
      expect(screen.queryByTestId('ads-unbind-s1')).toBeNull()
      expect(screen.getByTestId('ads-authorize-s1').textContent).toBe('Authorize')
    })

    it('never authorized', async () => {
      renderPanel()
      expect((await screen.findByTestId('ads-status-s2')).textContent).toContain('Not authorized')
    })
  })

  describe('opening the consent in the store\'s browser', () => {
    it('opens it there and says so', async () => {
      renderPanel()
      await mint('s2')
      fireEvent.click(screen.getByTestId('ads-open-browser'))
      await waitFor(() =>
        expect(screen.getByTestId('ads-tab-status').textContent).toBe(
          'The authorization page is open in the browser.',
        ),
      )
      expect(mockApi.post).toHaveBeenCalledWith('/api/ads/stores/s2/open-consent', {}, expect.anything())
      expect(screen.getByTestId('ads-open-browser').textContent).toBe('Open again')
    })

    it('says only that it could not, and the copied link stays', async () => {
      mockApi.post.mockImplementation((url: string) => {
        if (url === '/api/ads/stores/sync') return Promise.resolve(answer)
        if (url.endsWith('/open-consent')) return Promise.reject(new Error('409'))
        return Promise.resolve({})
      })
      renderPanel()
      await mint('s2')
      fireEvent.click(screen.getByTestId('ads-open-browser'))
      await waitFor(() =>
        expect(screen.getByTestId('ads-tab-status').textContent).toBe('Could not open the browser'),
      )
      expect(screen.getByTestId('ads-open-browser').textContent).toBe('Try again')
      expect(screen.getByTestId('ads-copied-note')).toBeTruthy()
      expect(screen.getByTestId('ads-auth-url')).toBeTruthy()
    })

    it('follows the tab: closed before consenting', async () => {
      renderPanel()
      await mint('s2')
      fireEvent.click(screen.getByTestId('ads-open-browser'))
      await screen.findByTestId('ads-tab-status')
      await act(async () => {
        window.dispatchEvent(new CustomEvent(ADS_CONSENT_EVENT, { detail: { store_id: 's2', status: 'closed' } }))
      })
      expect(screen.getByTestId('ads-tab-status').textContent).toBe(
        'The browser window was closed before authorizing.',
      )
    })

    it('does not repeat the copy instruction once the link is copied', async () => {
      renderPanel()
      await mint('s2')
      expect(screen.getByTestId('ads-copied-note')).toBeTruthy()
      expect(screen.queryByText(enTranslation.ads.openInZiniao)).toBeNull()
    })

    it('still says how to use the link when it could not be copied', async () => {
      Object.defineProperty(navigator, 'clipboard', {
        configurable: true,
        value: { writeText: vi.fn().mockRejectedValue(new Error('no')) },
      })
      document.execCommand = vi.fn().mockReturnValue(false)
      renderPanel()
      await mint('s2')
      expect(screen.queryByTestId('ads-copied-note')).toBeNull()
      expect(screen.getByText(enTranslation.ads.openInZiniao)).toBeTruthy()
    })
  })

  describe('finding the outcome without a click', () => {
    it('a first authorization shows done, then the next step', async () => {
      renderPanel()
      await mint('s2')
      answer.stores = [row('s1', 'Shop A'), row('s2', 'Shop B', { last_consent: { result: 'bound', at: iso(0.001) } })]
      answer.auth.s2 = info('ok')
      await look()
      await screen.findByTestId('ads-authorized-dialog')
      expect(screen.queryByTestId('ads-auth-link')).toBeNull()
      expect(screen.getByTestId('ads-message').textContent).toContain('Shop B')
    })

    it('a renewal is not done until a consent after the link says so', async () => {
      renderPanel()
      await mint('s1')
      // Still authorized, as it was all along: that proves nothing.
      await look()
      expect(screen.getByTestId('ads-auth-link')).toBeTruthy()
      expect(screen.queryByTestId('ads-authorized-dialog')).toBeNull()
      answer.stores = [row('s1', 'Shop A', { last_consent: { result: 'bound', at: iso(0.001) }, authorized_at: iso(0) })]
      await look()
      await screen.findByTestId('ads-authorized-dialog')
    })

    it('a consent with no ad access says so and closes the link', async () => {
      renderPanel()
      await mint('s2')
      answer.stores = [row('s1', 'Shop A'), { ...unauthorized('s2', 'Shop B'), last_consent: { result: 'no_profiles', at: iso(0.001) } }]
      await look()
      const failed = await screen.findByTestId('ads-check-note')
      expect(failed.textContent).toBe(enTranslation.ads.noAdPermission)
      expect(screen.queryByTestId('ads-auth-link')).toBeNull()
      expect(screen.queryByTestId('ads-authorized-dialog')).toBeNull()
    })

    it('looks again when the page gets focus back', async () => {
      renderPanel()
      await mint('s2')
      answer.stores = [row('s1', 'Shop A'), row('s2', 'Shop B', { last_consent: { result: 'bound', at: iso(0.001) } })]
      await act(async () => {
        window.dispatchEvent(new Event('focus'))
        await new Promise(r => setTimeout(r, 0))
      })
      await screen.findByTestId('ads-authorized-dialog')
    })
  })

  describe('after a success', () => {
    it('offers a first task for the store, prefilled', async () => {
      const asked = vi.fn()
      window.addEventListener(NEW_TASK_EVENT, asked)
      renderPanel()
      await mint('s2')
      answer.stores = [row('s1', 'Shop A'), row('s2', 'Shop B', { last_consent: { result: 'bound', at: iso(0.001) } })]
      await look()
      fireEvent.click(await screen.findByTestId('ads-authorized-create-task'))
      const detail = (asked.mock.calls[0][0] as CustomEvent).detail
      expect(detail.storeId).toBe('s2')
      expect(detail.prompt).toContain('Shop B')
      expect(screen.queryByTestId('ads-authorized-dialog')).toBeNull()
      window.removeEventListener(NEW_TASK_EVENT, asked)
    })

    it('links the guide and closes to go on with other stores', async () => {
      renderPanel()
      await mint('s2')
      answer.stores = [row('s1', 'Shop A'), row('s2', 'Shop B', { last_consent: { result: 'bound', at: iso(0.001) } })]
      await look()
      const guide = (await screen.findByTestId('ads-authorized-guide')) as HTMLAnchorElement
      expect(guide.href).toBe('https://docs.vibe-sellers.com/en/ads-api/#4-come-back-and-click-done-authorizing')
      fireEvent.click(screen.getByTestId('ads-authorized-close'))
      expect(screen.queryByTestId('ads-authorized-dialog')).toBeNull()
      expect(screen.getByTestId('ads-authorize-s1')).toBeTruthy()
    })

    it('follows a renewal too', async () => {
      renderPanel()
      await mint('s1')
      answer.stores = [row('s1', 'Shop A', { last_consent: { result: 'bound', at: iso(0.001) } })]
      await look()
      await screen.findByTestId('ads-authorized-dialog')
    })
  })

  it('opens the authorization right under the store being authorized', async () => {
    answer.stores = [unauthorized('s2', 'Shop B'), row('s1', 'Shop A'), unauthorized('s3', 'Shop C')]
    renderPanel()
    await mint('s2')
    const own = screen.getByTestId('ads-auth-link').closest('tr')?.previousElementSibling
    expect(own?.id).toBe('ads-store-s2')
  })

  it('says a failure under the store it happened to', async () => {
    answer.stores = [unauthorized('s2', 'Shop B'), row('s1', 'Shop A')]
    renderPanel()
    await mint('s2')
    answer.stores = [{ ...unauthorized('s2', 'Shop B'), last_consent: { result: 'no_profiles', at: iso(0.001) } }, row('s1', 'Shop A')]
    await look()
    const own = (await screen.findByTestId('ads-check-note')).closest('tr')?.previousElementSibling
    expect(own?.id).toBe('ads-store-s2')
  })

  it('starts the store\'s authorization when Settings opens at its row', async () => {
    window.location.hash = '#ads-store-s1'
    renderPanel()
    await screen.findByTestId('ads-auth-link')
    expect(mockApi.get).toHaveBeenCalledWith('/api/ads/stores/s1/auth-url')
  })

  it('does not re-check on the page\'s reconnect nudge — only on the server\'s word', async () => {
    renderPanel()
    await screen.findByTestId('ads-stores')
    const syncs = () =>
      mockApi.post.mock.calls.filter(c => String(c[0]) === '/api/ads/stores/sync').length
    const before = syncs()

    // The page could not hear the server and can again (useSSE's
    // reconnect catch-up fires this nudge). That is not the server
    // saying anything changed, and a check is a call to the ads
    // service — an outage must not set one off from every open panel.
    await act(async () => {
      window.dispatchEvent(new Event(ADS_RECHECK_EVENT))
      await new Promise(r => setTimeout(r, 0))
    })
    expect(syncs()).toBe(before)

    // The server's own word still re-checks.
    await look()
    expect(syncs()).toBeGreaterThan(before)
  })
})
