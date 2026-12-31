/**
 * Custom MCP servers that need a browser sign-in: the save turns into
 * the sign-in step, the vendor's page opens from the click, the panel
 * follows it to the end, and an expired one can be signed in to again.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { I18nextProvider, initReactI18next } from 'react-i18next'
import i18n from 'i18next'
import en from '../i18n/locales/en/translation.json'

const t = en.customMcp.signIn
const mockApi = vi.hoisted(() => ({
  get: vi.fn(), post: vi.fn(), put: vi.fn(), del: vi.fn(), patch: vi.fn(),
}))
vi.mock('../api', () => ({ api: mockApi }))

import { CustomMcpPanel } from '../components/settings/CustomMcpPanel'
import { canSignInHere } from '../hooks/useMcpSignIn'

const i18nTest = i18n.createInstance()
i18nTest.use(initReactI18next).init({
  resources: { en: { translation: en } },
  lng: 'en',
  fallbackLng: 'en',
  interpolation: { escapeValue: false },
})

const LIST = '/api/custom-mcp-servers'
const PAGE = 'https://vendor.example/authorize?state=1'
const SERVER = {
  id: 's1', name: 'acme', label: 'Acme ERP', type: 'http',
  url: 'https://mcp.example.com/mcp', enabled: true, valid: true, problem: null,
  signed_in: true, expired: false,
}
const refused = Object.assign(new Error('Request failed (400)'), {
  status: 400, detail: { code: 'sign_in_required', name: 'acme', label: 'Acme ERP' },
})

let servers: object[]
let flow: object
let tab: { opener: unknown; location: { href: string }; close: () => void }

function renderPanel() {
  render(<I18nextProvider i18n={i18nTest}><CustomMcpPanel isAdmin /></I18nextProvider>)
}

async function saveUrl() {
  fireEvent.click(await screen.findByTestId('custom-mcp-add'))
  fireEvent.change(screen.getByTestId('custom-mcp-config'), { target: { value: SERVER.url } })
  fireEvent.change(screen.getByTestId('custom-mcp-name'), { target: { value: 'Acme ERP' } })
  fireEvent.click(screen.getByTestId('custom-mcp-save'))
}

describe('signing in to a custom MCP server', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    servers = []
    flow = { status: 'pending' }
    tab = { opener: window, location: { href: '' }, close: vi.fn() }
    vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window)
    mockApi.get.mockImplementation(async (url: string) => url === LIST ? servers : flow)
    mockApi.post.mockImplementation(async (url: string) => {
      if (url === LIST) throw refused
      return { flow_id: 'f1', url: PAGE }
    })
  })
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('goes from the save to the vendor page to the saved server', async () => {
    renderPanel()
    await saveUrl()
    const box = await screen.findByTestId('custom-mcp-sign-in')
    expect(box).toHaveTextContent('Acme ERP needs you to sign in')
    expect(screen.queryByTestId('custom-mcp-form')).toBeNull()
    expect(window.open).not.toHaveBeenCalled()

    fireEvent.click(screen.getByTestId('custom-mcp-sign-in-open'))
    // Opened in the click itself, before any answer: else it is a pop-up.
    expect(window.open).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(tab.location.href).toBe(PAGE))
    expect(tab.opener).toBeNull()
    expect(await screen.findByTestId('custom-mcp-sign-in-again')).toHaveAttribute('href', PAGE)
    expect(mockApi.post).toHaveBeenLastCalledWith(
      `${LIST}/sign-in?lang=en`,
      { config: SERVER.url, name: 'Acme ERP', replace: false },
      expect.anything(),
    )

    servers = [SERVER]
    flow = { status: 'done', name: 'acme', test: { ok: true, server_name: 'Acme', tool_count: 3 } }
    const row = await screen.findByTestId('custom-mcp-row-acme', {}, { timeout: 4000 })
    await waitFor(() => expect(row).toHaveTextContent('Connected to Acme — 3 tools'))
    expect(screen.queryByTestId('custom-mcp-sign-in')).toBeNull()
  })

  it('says a sign-in was refused and keeps what was typed', async () => {
    renderPanel()
    await saveUrl()
    fireEvent.click(await screen.findByTestId('custom-mcp-sign-in-open'))
    flow = { status: 'failed', reason: 'denied' }
    expect(await screen.findByTestId('custom-mcp-error', {}, { timeout: 4000 }))
      .toHaveTextContent(en.customMcp.reasons.denied)
    expect(screen.getByTestId('custom-mcp-config')).toHaveValue(SERVER.url)
  })

  it('on another device says where to do it, with no button', async () => {
    vi.stubGlobal('location', { ...window.location, hostname: '192.0.2.10' })
    renderPanel()
    await saveUrl()
    expect(await screen.findByTestId('custom-mcp-error')).toHaveTextContent(t.localOnly)
    expect(screen.queryByTestId('custom-mcp-sign-in')).toBeNull()
    expect(window.open).not.toHaveBeenCalled()
    expect(canSignInHere('localhost') && canSignInHere('127.0.0.1')).toBe(true)
  })

  it('shows an expired one and signs in to it again', async () => {
    servers = [{ ...SERVER, expired: true }]
    renderPanel()
    const row = await screen.findByTestId('custom-mcp-row-acme')
    expect(within(row).getByTestId('custom-mcp-state')).toHaveTextContent(t.expired)
    expect(row).toHaveTextContent(t.expiredHint)
    expect(within(row).queryByTestId('custom-mcp-test')).toBeNull()
    fireEvent.click(within(row).getByTestId('custom-mcp-reauthorize'))
    await waitFor(() => expect(mockApi.post).toHaveBeenCalledWith(
      `${LIST}/s1/sign-in?lang=en`, undefined, expect.anything(),
    ))
    servers = [SERVER]
    flow = { status: 'done', name: 'acme', test: { ok: true, tool_count: 3 } }
    await waitFor(
      () => expect(screen.getByTestId('custom-mcp-state')).toHaveTextContent(en.customMcp.enabled),
      { timeout: 4000 },
    )
  })
})
