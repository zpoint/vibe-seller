/**
 * The ads workspace entry in Settings → Integrations → Amazon Ads (the
 * Ads API card): always shown, restyled quiet after the three authorize
 * steps, with a "?" help icon to the workspace docs right after it.
 *
 * - workspace available (ever authorized) → mints a one-time link and
 *   opens it in a new window; a refusal shows its reason in a toast;
 * - not available (never authorized) → opens the workspace introduction
 *   page (today the docs section) instead of asking for a link.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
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
vi.mock('../lib/telemetry', async (orig) => ({
  ...(await orig<typeof import('../lib/telemetry')>()),
  sendEvent: vi.fn(),
}))

import { AmazonAdsPanel } from '../components/settings/AmazonAdsPanel'

const makeTr = (lng: 'en' | 'zh') => {
  const tr = i18n.createInstance()
  tr.use(initReactI18next).init({
    resources: {
      en: { translation: enTranslation },
      zh: { translation: zhTranslation },
    },
    lng,
    interpolation: { escapeValue: false },
  })
  return tr
}
const trEn = makeTr('en')
const trZh = makeTr('zh')

const AUTHORIZED = [
  { local_id: 's1', name: 'Shop A', marketplace: 'SA', store_key: 'sk_sa', authorized: true },
]
const NOT_AUTHORIZED = [
  { local_id: 's2', name: 'Shop B', marketplace: null, store_key: null, authorized: false },
]

function renderPanel(tr = trEn) {
  return render(
    <I18nextProvider i18n={tr}>
      <AmazonAdsPanel />
    </I18nextProvider>,
  )
}

function fakePopup() {
  return {
    opener: {} as unknown,
    closed: false,
    location: { href: '' },
    close: vi.fn(),
  }
}

const refusal = (status: number, code: string) =>
  Object.assign(new Error(`Request failed (${status})`), {
    status,
    detail: { code, message: 'server says no' },
  })

const EN_INTRO = 'https://docs.vibe-sellers.com/en/ads-api/#ads-workspace'
const ZH_INTRO = 'https://docs.vibe-sellers.com/ads-api/#广告工作台'

describe('AmazonAdsPanel ads workspace entry', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockApi.get.mockImplementation((url: string) => {
      if (url === '/api/ads/workspace') return Promise.resolve({ available: false })
      return Promise.resolve({})
    })
    mockApi.post.mockImplementation((url: string) => {
      if (url === '/api/ads/stores/sync') {
        return Promise.resolve({ stores: NOT_AUTHORIZED })
      }
      return Promise.resolve({})
    })
  })
  afterEach(() => { vi.restoreAllMocks() })

  it('is always shown, placed after the authorize steps, with its docs help icon', async () => {
    renderPanel()
    await screen.findByTestId('ads-stores')
    const button = screen.getByTestId('ads-open-workspace')
    const steps = screen.getByTestId('ads-steps')
    expect(
      steps.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()

    // Quiet style: the card's outline button, not a solid primary.
    expect(button.className).not.toContain('bg-indigo-600')
    expect(button.className).toContain('border')

    // The "?" right after the button opens the workspace docs section.
    const help = screen
      .getAllByTestId('docs-icon-button')
      .find((el) => el.getAttribute('data-topic') === 'adsWorkspace')
    expect(help).toBeTruthy()
    expect(help).toHaveAttribute('href', EN_INTRO)
    expect(button.compareDocumentPosition(help!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('opens the workspace introduction while the workspace is not available', async () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null)
    renderPanel()
    const button = await screen.findByTestId('ads-open-workspace')
    fireEvent.click(button)

    expect(openSpy).toHaveBeenCalledWith(EN_INTRO, '_blank', 'noopener,noreferrer')
    expect(mockApi.post).not.toHaveBeenCalledWith('/api/ads/workspace-link', {})
  })

  it('points the introduction at the Chinese docs section in the Chinese UI', async () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null)
    renderPanel(trZh)
    fireEvent.click(await screen.findByTestId('ads-open-workspace'))

    expect(openSpy).toHaveBeenCalledWith(ZH_INTRO, '_blank', 'noopener,noreferrer')
    const help = screen
      .getAllByTestId('docs-icon-button')
      .find((el) => el.getAttribute('data-topic') === 'adsWorkspace')
    expect(help).toHaveAttribute('href', ZH_INTRO)
  })

  it('mints a one-time link and opens it in a new window once the workspace is available', async () => {
    const url = 'https://ads.example/console/#t=one-time&chrome=none'
    mockApi.get.mockImplementation((u: string) =>
      Promise.resolve(u === '/api/ads/workspace' ? { available: true } : {}),
    )
    mockApi.post.mockImplementation((u: string) => {
      if (u === '/api/ads/stores/sync') return Promise.resolve({ stores: AUTHORIZED })
      if (u === '/api/ads/workspace-link') return Promise.resolve({ url })
      return Promise.resolve({})
    })
    const popup = fakePopup()
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)

    renderPanel()
    const button = await screen.findByTestId('ads-open-workspace')
    await waitFor(() => expect(button).not.toBeDisabled())
    fireEvent.click(button)

    await waitFor(() => expect(popup.location.href).toBe(url))
    expect(mockApi.post).toHaveBeenCalledWith('/api/ads/workspace-link', {})
    expect(openSpy).toHaveBeenCalledWith('', '_blank')
    expect(screen.queryByTestId('toast')).toBeNull()
  })

  it('keeps the entry when the service is unreachable and shows the 503 reason in a toast', async () => {
    const popup = fakePopup()
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
    mockApi.get.mockImplementation((u: string) =>
      Promise.resolve(u === '/api/ads/workspace' ? { available: true } : {}),
    )
    mockApi.post.mockImplementation((u: string) => {
      if (u === '/api/ads/stores/sync') return Promise.reject(refusal(400, 'unreachable'))
      if (u === '/api/ads/workspace-link') return Promise.reject(refusal(503, 'ads_service_unavailable'))
      return Promise.resolve({})
    })

    renderPanel()
    const button = await screen.findByTestId('ads-open-workspace')
    await waitFor(() => expect(button).not.toBeDisabled())
    fireEvent.click(button)

    const toast = await screen.findByRole('alert')
    expect(toast).toHaveTextContent(enTranslation.ads.workspaceServiceUnavailable)
    expect(popup.close).toHaveBeenCalled()
  })

  it('shows the localized reason in a toast when the service refuses with 409', async () => {
    mockApi.get.mockImplementation((u: string) =>
      Promise.resolve(u === '/api/ads/workspace' ? { available: true } : {}),
    )
    mockApi.post.mockImplementation((u: string) => {
      if (u === '/api/ads/stores/sync') return Promise.resolve({ stores: AUTHORIZED })
      if (u === '/api/ads/workspace-link') return Promise.reject(refusal(409, 'ads_workspace_unavailable'))
      return Promise.resolve({})
    })
    const popup = fakePopup()
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)

    renderPanel(trZh)
    const button = await screen.findByTestId('ads-open-workspace')
    await waitFor(() => expect(button).not.toBeDisabled())
    fireEvent.click(button)

    const toast = await screen.findByRole('alert')
    expect(toast).toHaveTextContent(zhTranslation.ads.workspaceUnavailable)
    expect(popup.close).toHaveBeenCalled()
  })

  it('falls back to the error message for an unknown failure', async () => {
    mockApi.get.mockImplementation((u: string) =>
      Promise.resolve(u === '/api/ads/workspace' ? { available: true } : {}),
    )
    mockApi.post.mockImplementation((u: string) => {
      if (u === '/api/ads/stores/sync') return Promise.resolve({ stores: AUTHORIZED })
      if (u === '/api/ads/workspace-link') return Promise.reject(new Error('gateway timed out'))
      return Promise.resolve({})
    })
    vi.spyOn(window, 'open').mockReturnValue(fakePopup() as unknown as Window)

    renderPanel()
    const button = await screen.findByTestId('ads-open-workspace')
    await waitFor(() => expect(button).not.toBeDisabled())
    fireEvent.click(button)

    expect(await screen.findByRole('alert')).toHaveTextContent('gateway timed out')
  })
})
