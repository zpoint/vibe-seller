/**
 * The config modal saves each model's own context window.
 *
 * Without CLAUDE_CODE_AUTO_COMPACT_WINDOW Claude Code never compacts a
 * `[1m]` model it does not know, so a non-Claude profile must carry it:
 * a catalog model brings its own window (switching models switches it),
 * an unknown `[1m]` id takes the 1M it declares, and any other unknown
 * id blocks the save until the user fills it.
 */
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { I18nextProvider, initReactI18next } from 'react-i18next'
import i18n from 'i18next'
import enTranslation from '../i18n/locales/en/translation.json'

vi.mock('../api', () => ({
  api: { post: vi.fn(), get: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  AUTH_EXPIRED_EVENT: 'auth:expired',
}))
import { api } from '../api'
import { ProfileModal } from '../components/ProfileModal'

const WINDOW_PLACEHOLDER = enTranslation.profiles.windowPlaceholder

const DEEPSEEK_PRESET = {
  name: 'DeepSeek',
  description: 'DeepSeek Flash',
  load_global_mcp: false,
  env: {
    ANTHROPIC_BASE_URL: 'https://api.deepseek.com/anthropic',
    ANTHROPIC_MODEL: 'deepseek-flash[1m]',
    ANTHROPIC_DEFAULT_HAIKU_MODEL: 'deepseek-flash',
    CLAUDE_CODE_AUTO_COMPACT_WINDOW: '786432',
  },
  models: [
    { id: 'deepseek-flash[1m]', label: 'Flash V4.1 (1M context)', window: 786432, context: '1M', vision: true },
    { id: 'deepseek-flash', label: 'Flash V4.1 (200K context)', window: 200000, context: '1M', vision: true },
  ],
}

// A provider whose models ALL share one window and whose preset ships
// CLAUDE_CODE_MAX_CONTEXT_TOKENS for it (Qwen's real shape: the [1m]
// suffix 400s on DashScope, so the window comes from the env instead).
const QWEN_MAX_PRESET = {
  name: 'Qwen (Pay-as-you-go, China)',
  group: 'Alibaba Cloud',
  variant: 'Pay-as-you-go (China)',
  env: {
    ANTHROPIC_BASE_URL: 'https://dashscope.aliyuncs.com/apps/anthropic',
    ANTHROPIC_MODEL: 'qwen3.7-max',
    ANTHROPIC_DEFAULT_SONNET_MODEL: 'qwen3.7-max',
    ANTHROPIC_DEFAULT_HAIKU_MODEL: 'qwen3.6-flash',
    CLAUDE_CODE_MAX_CONTEXT_TOKENS: '983616',
    CLAUDE_CODE_AUTO_COMPACT_WINDOW: '983616',
  },
  models: [
    { id: 'qwen3.8-max', label: 'Qwen3.8-Max', window: 983616, context: '1M', vision: true },
    { id: 'qwen3.8-flash', label: 'Qwen3.8-Flash', window: 983616, context: '1M', vision: true },
  ],
}

function mockPresets(presets: Record<string, unknown>) {
  ;(global.fetch as unknown) = vi.fn().mockResolvedValue({
    json: async () => ({ presets }),
  })
}

function renderModal(props: Partial<React.ComponentProps<typeof ProfileModal>> = {}) {
  const inst = i18n.createInstance()
  inst.use(initReactI18next).init({
    resources: { en: { translation: enTranslation } },
    lng: 'en',
    fallbackLng: 'en',
    interpolation: { escapeValue: false },
  })
  const onSave = vi.fn().mockResolvedValue(undefined)
  render(
    <I18nextProvider i18n={inst}>
      <ProfileModal isOpen onClose={vi.fn()} onSave={onSave} {...props} />
    </I18nextProvider>
  )
  return { onSave }
}

beforeEach(() => {
  vi.clearAllMocks()
  mockPresets({})
})

describe('ProfileModal context window', () => {

  it('switching models saves the picked model\'s own context window', async () => {
    mockPresets({ deepseek: DEEPSEEK_PRESET })
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave } = renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'DeepSeek' }))
    // The 200K option of the same provider: a different window.
    fireEvent.click(screen.getByText('Flash V4.1 (200K context)'))
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-w' } }
    )
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() => expect(onSave).toHaveBeenCalled())
    const env = onSave.mock.calls[0][0].env
    expect(env.ANTHROPIC_MODEL).toBe('deepseek-flash')
    expect(env.CLAUDE_CODE_AUTO_COMPACT_WINDOW).toBe('200000')
  })

  it('an unknown model blocks the save until its window is filled', async () => {
    mockPresets({ deepseek: DEEPSEEK_PRESET })
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave } = renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'DeepSeek' }))
    fireEvent.change(screen.getByPlaceholderText('e.g., deepseek-flash[1m]'), {
      target: { value: 'relay-model-x' },
    })
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-r' } }
    )
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    // Refused before any probe, with the reason and the field in view.
    expect(
      await screen.findByText(/Set the context window of relay-model-x/)
    ).toBeInTheDocument()
    expect(api.post).not.toHaveBeenCalled()
    expect(onSave).not.toHaveBeenCalled()
    const field = screen.getByPlaceholderText(WINDOW_PLACEHOLDER)
    expect(field).toHaveValue('')

    fireEvent.change(field, { target: { value: '128000' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(onSave).toHaveBeenCalled())
    expect(onSave.mock.calls[0][0].env.CLAUDE_CODE_AUTO_COMPACT_WINDOW).toBe(
      '128000',
    )
  })

  it('an unknown [1m] model takes the 1M it declares', async () => {
    mockPresets({ deepseek: DEEPSEEK_PRESET })
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave } = renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'DeepSeek' }))
    fireEvent.change(screen.getByPlaceholderText('e.g., deepseek-flash[1m]'), {
      target: { value: 'relay-model-x[1m]' },
    })
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-r' } }
    )
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() => expect(onSave).toHaveBeenCalled())
    expect(onSave.mock.calls[0][0].env.CLAUDE_CODE_AUTO_COMPACT_WINDOW).toBe(
      '1000000',
    )
  })

  it('switching models keeps a max-context the picked model still holds', async () => {
    // The preset ships MAX_CONTEXT = the window every model of this
    // provider shares (Qwen's 983616). Picking another model of the
    // SAME window must keep the row — and with it the context badge,
    // which reads MAX_CONTEXT and would otherwise drop to the 200K
    // default while the profile still runs the preset's window.
    mockPresets({ qwen: QWEN_MAX_PRESET })
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave } = renderModal()

    fireEvent.click(await screen.findByRole('button', { name: /Alibaba Cloud/ }))
    expect(
      await screen.findByTestId('context-badge-qwen3.8-max')
    ).toHaveTextContent('984K')

    fireEvent.click(screen.getByText('Qwen3.8-Flash'))
    expect(screen.getByTestId('context-badge-qwen3.8-flash')).toHaveTextContent('984K')

    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-q' } }
    )
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() => expect(onSave).toHaveBeenCalled())
    const env = onSave.mock.calls[0][0].env
    expect(env.ANTHROPIC_MODEL).toBe('qwen3.8-flash')
    expect(env.CLAUDE_CODE_MAX_CONTEXT_TOKENS).toBe('983616')
    expect(env.CLAUDE_CODE_AUTO_COMPACT_WINDOW).toBe('983616')
  })

  it('editing a profile without a window opens with the field in view', () => {
    renderModal({
      editingProfile: {
        id: 'relay',
        name: 'Relay',
        description: '',
        env: {
          ANTHROPIC_BASE_URL: 'https://relay.example/anthropic',
          ANTHROPIC_MODEL: 'relay-model-x',
          ANTHROPIC_AUTH_TOKEN: '****abcd',
        },
      },
    })
    const field = screen.getByPlaceholderText(WINDOW_PLACEHOLDER)
    expect(field).toHaveValue('')
    expect(field).toHaveAttribute('aria-invalid', 'true')
  })
})
