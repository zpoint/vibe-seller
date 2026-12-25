/**
 * Render tests for the email accounts settings panel.
 *
 * The "Test Connection" API returns the provider's real failure
 * reason (``{ok: false, message: 'IMAP login failed: …'}``) and save
 * failures carry a ``detail`` string. Both must reach the user: a
 * bare "Connection failed" leaves them guessing between a wrong
 * authorization code and a mistyped server.
 *
 * The save failures come back as fixed English strings; the known
 * ones are mapped to i18n keys so the zh UI never shows raw English.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react'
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

import { EmailAccountsPanel } from '../components/settings/EmailAccountsPanel'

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

function renderPanel(lng: 'en' | 'zh' = 'en') {
  return render(
    <I18nextProvider i18n={makeInstance(lng)}>
      <EmailAccountsPanel
        emailAccounts={[]}
        loadEmailAccounts={vi.fn()}
        stores={[]}
        isAdmin={false}
      />
    </I18nextProvider>,
  )
}

const ADD_LABEL = { en: '+ Add Email', zh: '+ 添加邮箱' }
const SAVE_LABEL = { en: 'Save', zh: '保存' }
const PASSWORD_PLACEHOLDER = {
  en: 'Password/App Key',
  zh: '密码/授权码',
}

async function openAddForm(lng: 'en' | 'zh' = 'en') {
  renderPanel(lng)
  fireEvent.click(screen.getByText(ADD_LABEL[lng]))
  fireEvent.change(screen.getByPlaceholderText('user@example.com'), {
    target: { value: 'demo@example.com' },
  })
  fireEvent.change(screen.getByPlaceholderText('imap.gmail.com'), {
    target: { value: 'imap.example.com' },
  })
  fireEvent.change(
    screen.getAllByPlaceholderText(PASSWORD_PLACEHOLDER[lng])[0],
    { target: { value: 'abcd efgh ijkl mnop' } },
  )
}

describe('EmailAccountsPanel failure reasons', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    // Default: store-link lookups etc. succeed.
    mockApi.get.mockResolvedValue([])
  })

  it('shows the provider error text when Test Connection fails', async () => {
    mockApi.post.mockResolvedValue({
      ok: false,
      message: "IMAP login failed: b'LOGIN Login error or password error'",
    })
    await openAddForm()
    fireEvent.click(screen.getByText('Test Connection'))
    await waitFor(() =>
      screen.getByText((content) => content.includes('LOGIN Login error')),
    )
  })

  it('surfaces the API error when saving fails', async () => {
    mockApi.post.mockRejectedValue(new Error('Email account already exists'))
    await openAddForm()
    fireEvent.click(screen.getByText('Save'))
    await waitFor(() =>
      screen.getByText((content) =>
        content.includes('already added'),
      ),
    )
  })

  it('localizes known save errors instead of raw English (zh UI)', async () => {
    mockApi.post.mockRejectedValue(new Error('Email account already exists'))
    await openAddForm('zh')
    fireEvent.click(screen.getByText(SAVE_LABEL.zh))
    await waitFor(() => screen.getByText('这个邮箱已经添加过了'))
    // The raw API string must not leak into the zh UI.
    expect(
      screen.queryByText((content) =>
        content.includes('Email account already exists'),
      ),
    ).toBeNull()
  })
})

describe('EmailAccountsPanel server detection', () => {
  const FOUND = {
    imap_host: 'imap.exmail.qq.com',
    imap_port: 993,
    smtp_host: 'smtp.exmail.qq.com',
    smtp_port: 465,
    smtp_use_starttls: false,
    source: 'mx',
  }

  function leaveAddressField() {
    renderPanel()
    fireEvent.click(screen.getByText(ADD_LABEL.en))
    const address = screen.getByPlaceholderText('user@example.com')
    fireEvent.change(address, { target: { value: 'ops@example.com' } })
    fireEvent.blur(address)
  }
  const imapField = () =>
    screen.getByPlaceholderText<HTMLInputElement>('imap.gmail.com')
  const smtpField = () =>
    screen.getByPlaceholderText<HTMLInputElement>('smtp.gmail.com')

  beforeEach(() => vi.clearAllMocks())

  it('fills both servers from one lookup', async () => {
    mockApi.get.mockResolvedValue(FOUND)
    leaveAddressField()
    await waitFor(() => expect(imapField().value).toBe('imap.exmail.qq.com'))
    expect(smtpField().value).toBe('smtp.exmail.qq.com')
    expect(mockApi.get).toHaveBeenCalledTimes(1)
  })

  it('keeps a server typed while the lookup was running', async () => {
    let answer: (found: typeof FOUND) => void = () => {}
    mockApi.get.mockReturnValue(
      new Promise<typeof FOUND>((resolve) => { answer = resolve }),
    )
    leaveAddressField()
    fireEvent.change(imapField(), { target: { value: 'mail.example.com' } })
    await act(async () => answer(FOUND))
    expect(imapField().value).toBe('mail.example.com')
    expect(smtpField().value).toBe('')
  })
})

const ACCOUNT = {
  id: 'acct-1',
  email: 'shop@example.com',
  imap_host: 'imap.example.com',
  imap_port: 993,
  use_ssl: true,
  smtp_host: 'smtp.example.com',
  smtp_port: 465,
  smtp_use_tls: false,
  // What the API returns for a new mailbox: sending on by default.
  allow_send: true,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

function renderWithAccount(
  account: typeof ACCOUNT,
  lng: 'en' | 'zh' = 'en',
  loadEmailAccounts = vi.fn(),
) {
  return render(
    <I18nextProvider i18n={makeInstance(lng)}>
      <EmailAccountsPanel
        emailAccounts={[account]}
        loadEmailAccounts={loadEmailAccounts}
        stores={[]}
        isAdmin={false}
      />
    </I18nextProvider>,
  )
}

describe('EmailAccountsPanel send permission switch', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockApi.get.mockResolvedValue([])
    mockApi.put.mockResolvedValue({ ...ACCOUNT, allow_send: false })
  })

  it('renders on by default with label and hint', () => {
    renderWithAccount(ACCOUNT)
    const sw = screen.getByRole('switch', {
      name: 'Email sending permission',
    })
    expect(sw.getAttribute('aria-checked')).toBe('true')
    screen.getByText((c) => c.startsWith('On by default'))
  })

  it('renders the zh label and hint', () => {
    renderWithAccount(ACCOUNT, 'zh')
    screen.getByRole('switch', { name: '发邮件权限' })
    screen.getByText((c) => c.startsWith('默认开启'))
  })

  it('turning it off PUTs allow_send=false and reloads', async () => {
    const reload = vi.fn()
    renderWithAccount(ACCOUNT, 'en', reload)
    fireEvent.click(screen.getByRole('switch'))
    await waitFor(() =>
      expect(mockApi.put).toHaveBeenCalledWith(
        '/api/email-accounts/acct-1/send-permission',
        { allow_send: false },
      ),
    )
    // Once on mount, once after the save.
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(2))
  })

  it('turning it back on PUTs allow_send=true', async () => {
    renderWithAccount({ ...ACCOUNT, allow_send: false })
    const sw = screen.getByRole('switch')
    expect(sw.getAttribute('aria-checked')).toBe('false')
    fireEvent.click(sw)
    await waitFor(() =>
      expect(mockApi.put).toHaveBeenCalledWith(
        '/api/email-accounts/acct-1/send-permission',
        { allow_send: true },
      ),
    )
  })

  it('shows the server error when the save is refused', async () => {
    mockApi.put.mockRejectedValue(new Error('Admin access required'))
    renderWithAccount(ACCOUNT)
    fireEvent.click(screen.getByRole('switch'))
    await waitFor(() => screen.getByText('Admin access required'))
  })
})
