/**
 * The ads workspace card in Settings → Integrations: an admin turns it on
 * or off, separate from the Ads API card. On, it opens a one-time link in
 * a new window; a refusal shows its reason in a toast.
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

import { AdsWorkspacePanel } from '../components/settings/AdsWorkspacePanel'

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

function renderPanel(tr = trEn, isAdmin = true) {
  return render(
    <I18nextProvider i18n={tr}>
      <AdsWorkspacePanel isAdmin={isAdmin} />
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

describe('AdsWorkspacePanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockApi.get.mockImplementation((url: string) => {
      if (url === '/api/ads/workspace') return Promise.resolve({ enabled: false })
      return Promise.resolve({})
    })
  })
  afterEach(() => { vi.restoreAllMocks() })

  it('is off until an admin turns it on, and follows the switch', async () => {
    let enabled = false
    mockApi.get.mockImplementation(() => Promise.resolve({ enabled }))
    mockApi.put.mockImplementation((_u: string, body: { enabled: boolean }) => {
      enabled = body.enabled
      return Promise.resolve({ enabled })
    })
    renderPanel()
    expect(screen.queryByTestId('ads-open-workspace')).toBeNull()

    fireEvent.click(screen.getByTestId('ads-workspace-toggle'))
    await screen.findByTestId('ads-open-workspace')
    expect(mockApi.put).toHaveBeenCalledWith(
      '/api/ads/workspace', { enabled: true }, expect.anything(),
    )

    fireEvent.click(screen.getByTestId('ads-workspace-toggle'))
    await waitFor(() => expect(screen.queryByTestId('ads-open-workspace')).toBeNull())
  })

  it('stays off and says why when it cannot be turned on', async () => {
    mockApi.put.mockRejectedValue(refusal(503, 'ads_service_unavailable'))
    renderPanel()
    fireEvent.click(screen.getByTestId('ads-workspace-toggle'))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      enTranslation.ads.workspaceServiceUnavailable,
    )
    expect(screen.queryByTestId('ads-open-workspace')).toBeNull()
  })

  it('has no switch for a member', async () => {
    renderPanel(trEn, false)
    expect(await screen.findByText(enTranslation.ads.workspaceAskAdmin)).toBeInTheDocument()
    expect(screen.queryByTestId('ads-workspace-toggle')).toBeNull()
  })

  it('says in a tag beside the title that Vibe Seller hosts it', () => {
    renderPanel()
    expect(screen.getByRole('heading', { name: enTranslation.ads.workspaceTitle })).toBeInTheDocument()
    fireEvent.focus(screen.getByTestId('cloud-tag'))
    expect(screen.getByRole('tooltip', { name: enTranslation.common.cloudTagHint })).toBeInTheDocument()
  })

  it('links the workspace docs section', async () => {
    renderPanel()
    const help = screen
      .getAllByTestId('docs-icon-button')
      .find((el) => el.getAttribute('data-topic') === 'adsWorkspace')
    expect(help).toHaveAttribute('href', EN_INTRO)
  })

  it('points the docs help at the Chinese section in the Chinese UI', async () => {
    mockApi.get.mockImplementation((u: string) =>
      Promise.resolve(u === '/api/ads/workspace' ? { enabled: true } : {}),
    )
    renderPanel(trZh)
    await screen.findByTestId('ads-open-workspace')
    const help = screen
      .getAllByTestId('docs-icon-button')
      .find((el) => el.getAttribute('data-topic') === 'adsWorkspace')
    expect(help).toHaveAttribute('href', ZH_INTRO)
  })

  it('mints a one-time link and opens it in a new window once the workspace is available', async () => {
    const url = 'https://ads.example/console/#t=one-time&chrome=none'
    mockApi.get.mockImplementation((u: string) =>
      Promise.resolve(u === '/api/ads/workspace' ? { enabled: true } : {}),
    )
    mockApi.post.mockImplementation((u: string) => {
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

  it('shows the 503 reason in a toast when the link cannot be minted', async () => {
    const popup = fakePopup()
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
    mockApi.get.mockImplementation((u: string) =>
      Promise.resolve(u === '/api/ads/workspace' ? { enabled: true } : {}),
    )
    mockApi.post.mockImplementation((u: string) => {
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
      Promise.resolve(u === '/api/ads/workspace' ? { enabled: true } : {}),
    )
    mockApi.post.mockImplementation((u: string) => {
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
      Promise.resolve(u === '/api/ads/workspace' ? { enabled: true } : {}),
    )
    mockApi.post.mockImplementation((u: string) => {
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
