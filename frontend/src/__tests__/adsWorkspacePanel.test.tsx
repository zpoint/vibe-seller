/**
 * The ads workspace entry in Settings → Integrations → Amazon Ads:
 * shown only while a store is authorized, mints a one-time link and
 * opens it in a new window, and a refusal shows its reason in a toast.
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

describe('AmazonAdsPanel ads workspace entry', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockApi.post.mockImplementation((url: string) => {
      if (url === '/api/ads/stores/sync') {
        return Promise.resolve({ stores: NOT_AUTHORIZED })
      }
      return Promise.resolve({})
    })
  })
  afterEach(() => { vi.restoreAllMocks() })

  it('is hidden while no store is authorized', async () => {
    renderPanel()
    await screen.findByTestId('ads-stores')
    expect(screen.queryByTestId('ads-open-workspace')).toBeNull()
  })

  it('mints a one-time link and opens it in a new window', async () => {
    const url = 'https://ads.example/console/#t=one-time&chrome=none'
    mockApi.post.mockImplementation((u: string) => {
      if (u === '/api/ads/stores/sync') return Promise.resolve({ stores: AUTHORIZED })
      if (u === '/api/ads/workspace-link') return Promise.resolve({ url })
      return Promise.resolve({})
    })
    const popup = fakePopup()
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)

    renderPanel()
    const button = await screen.findByTestId('ads-open-workspace')
    expect(button.textContent).toBe(enTranslation.ads.openWorkspace)
    fireEvent.click(button)

    await waitFor(() => expect(popup.location.href).toBe(url))
    expect(mockApi.post).toHaveBeenCalledWith('/api/ads/workspace-link', {})
    expect(openSpy).toHaveBeenCalledWith('', '_blank')
    expect(screen.queryByTestId('toast')).toBeNull()
  })

  it('shows the localized reason in a toast when no store is authorized on the service', async () => {
    mockApi.post.mockImplementation((u: string) => {
      if (u === '/api/ads/stores/sync') return Promise.resolve({ stores: AUTHORIZED })
      if (u === '/api/ads/workspace-link') return Promise.reject(refusal(409, 'ads_workspace_unavailable'))
      return Promise.resolve({})
    })
    const popup = fakePopup()
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)

    renderPanel(trZh)
    fireEvent.click(await screen.findByTestId('ads-open-workspace'))

    const toast = await screen.findByRole('alert')
    expect(toast).toHaveTextContent(zhTranslation.ads.workspaceUnavailable)
    expect(popup.close).toHaveBeenCalled()
  })

  it('shows the service-unavailable reason in a toast', async () => {
    mockApi.post.mockImplementation((u: string) => {
      if (u === '/api/ads/stores/sync') return Promise.resolve({ stores: AUTHORIZED })
      if (u === '/api/ads/workspace-link') return Promise.reject(refusal(503, 'ads_service_unavailable'))
      return Promise.resolve({})
    })
    vi.spyOn(window, 'open').mockReturnValue(fakePopup() as unknown as Window)

    renderPanel()
    fireEvent.click(await screen.findByTestId('ads-open-workspace'))

    const toast = await screen.findByRole('alert')
    expect(toast).toHaveTextContent(enTranslation.ads.workspaceServiceUnavailable)
  })

  it('falls back to the error message for an unknown failure', async () => {
    mockApi.post.mockImplementation((u: string) => {
      if (u === '/api/ads/stores/sync') return Promise.resolve({ stores: AUTHORIZED })
      if (u === '/api/ads/workspace-link') return Promise.reject(new Error('gateway timed out'))
      return Promise.resolve({})
    })
    vi.spyOn(window, 'open').mockReturnValue(fakePopup() as unknown as Window)

    renderPanel()
    fireEvent.click(await screen.findByTestId('ads-open-workspace'))

    expect(await screen.findByRole('alert')).toHaveTextContent('gateway timed out')
  })
})
