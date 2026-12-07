/**
 * Frontend tests for the AI-provider config modal (ProfileModal).
 *
 * Covers the behaviors that make the UX changes real:
 * - API key is required to submit (button gated).
 * - Save runs the endpoint validation first: a bad config blocks the
 *   save and shows the reason; a good config proceeds.
 * - "Set as default" is on by default and flows through onSave.
 * - Custom (no preset): a user can type base URL + key + model.
 * - Preset: model options render as chips with context/vision badges,
 *   and picking one auto-names the profile "Provider - Model".
 */
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { I18nextProvider, initReactI18next } from 'react-i18next'
import i18n from 'i18next'
import enTranslation from '../i18n/locales/en/translation.json'

// Mock the api client so validation + save are controllable per test.
vi.mock('../api', () => ({
  api: { post: vi.fn(), get: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  AUTH_EXPIRED_EVENT: 'auth:expired',
}))
import { api } from '../api'
import { ProfileModal } from '../components/ProfileModal'

const makeI18n = () => {
  const inst = i18n.createInstance()
  inst.use(initReactI18next).init({
    resources: { en: { translation: enTranslation } },
    lng: 'en',
    fallbackLng: 'en',
    interpolation: { escapeValue: false },
  })
  return inst
}

const WINDOW_PLACEHOLDER = enTranslation.profiles.windowPlaceholder

const DEEPSEEK_PRESET = {
  name: 'DeepSeek',
  description: 'DeepSeek Flash',
  load_global_mcp: false,
  env: {
    ANTHROPIC_BASE_URL: 'https://api.deepseek.com/anthropic',
    ANTHROPIC_MODEL: 'deepseek-flash[1m]',
    ANTHROPIC_DEFAULT_OPUS_MODEL: 'deepseek-flash[1m]',
    ANTHROPIC_DEFAULT_HAIKU_MODEL: 'deepseek-flash',
    CLAUDE_CODE_AUTO_COMPACT_WINDOW: '786432',
  },
  models: [
    { id: 'deepseek-flash[1m]', label: 'Flash V4.1 (1M, vision)', window: 786432, context: '1M', vision: true },
    { id: 'deepseek-v4-pro[1m]', label: 'V4 Pro (1M context)', window: 786432, context: '1M', vision: false },
  ],
}

// A vision-capable fixture (Qwen — live-verified as vision) used to
// assert the Vision / context badges render. Not MiniMax: MiniMax is
// text-only, and the fixtures shouldn't imply otherwise.
const VISION_PRESET = {
  name: 'Qwen',
  description: 'Qwen',
  env: {
    ANTHROPIC_BASE_URL: 'https://dashscope.aliyuncs.com/apps/anthropic',
    ANTHROPIC_MODEL: 'qwen3.7-plus',
  },
  models: [
    { id: 'qwen3.7-plus', label: 'Plus (vision)', context: '1M', vision: true },
    { id: 'qwen3-vl-plus', label: 'VL-Plus (vision)', vision: true },
  ],
}

const ALIBABA_PAYGO = {
  name: 'Qwen (Pay-as-you-go, China)',
  group: 'Alibaba Cloud',
  variant: 'Pay-as-you-go (China)',
  env: {
    ANTHROPIC_BASE_URL: 'https://dashscope.aliyuncs.com/apps/anthropic',
    ANTHROPIC_MODEL: 'qwen3.7-max',
  },
  models: [{ id: 'qwen3.7-max', label: 'Qwen3.7-Max', context: '1M', vision: false }],
}

const ALIBABA_CODING = {
  name: 'Qwen (Coding Plan)',
  group: 'Alibaba Cloud',
  variant: 'Coding Plan',
  env: {
    ANTHROPIC_BASE_URL: 'https://coding.dashscope.aliyuncs.com/apps/anthropic',
    ANTHROPIC_MODEL: 'qwen3.7-plus',
  },
  models: [{ id: 'qwen3.7-plus', label: 'Qwen3.7-Plus', context: '1M', vision: false }],
}

const INTL_PRESET = {
  name: 'Qwen Intl',
  env: {
    ANTHROPIC_BASE_URL:
      'https://{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com/apps/anthropic',
    ANTHROPIC_MODEL: 'qwen3.7-max',
  },
  models: [{ id: 'qwen3.7-max', label: 'Qwen3.7-Max', context: '1M', vision: false }],
}

// A catalog as the auto-sync can deliver it: a GROUP the bundled set
// never had, with variants + model dropdowns. Must render and apply
// exactly like a bundled one — nothing about the UI may assume a
// hardcoded provider list.
const ACME_STANDARD = {
  name: 'Acme Standard',
  group: 'Acme Cloud',
  variant: 'Standard',
  env: {
    ANTHROPIC_BASE_URL: 'https://api.acme.example/anthropic',
    ANTHROPIC_MODEL: 'acme-1',
    CLAUDE_CODE_AUTO_COMPACT_WINDOW: '1000000',
  },
  models: [{ id: 'acme-1', label: 'Acme One', window: 1000000, context: '1M', vision: true }],
}

const ACME_PRO = {
  name: 'Acme Pro',
  group: 'Acme Cloud',
  variant: 'Pro',
  env: {
    ANTHROPIC_BASE_URL: 'https://api.acme.example/pro/anthropic',
    ANTHROPIC_MODEL: 'acme-2',
    CLAUDE_CODE_AUTO_COMPACT_WINDOW: '1000000',
  },
  models: [{ id: 'acme-2', label: 'Acme Two', window: 1000000, context: '1M', vision: true }],
}

function mockPresets(presets: Record<string, unknown>) {
  ;(global.fetch as unknown) = vi.fn().mockResolvedValue({
    json: async () => ({ presets }),
  })
}

function renderModal(props: Partial<React.ComponentProps<typeof ProfileModal>> = {}) {
  const onSave = vi.fn().mockResolvedValue(undefined)
  const onClose = vi.fn()
  render(
    <I18nextProvider i18n={makeI18n()}>
      <ProfileModal isOpen onClose={onClose} onSave={onSave} {...props} />
    </I18nextProvider>
  )
  return { onSave, onClose }
}

beforeEach(() => {
  vi.clearAllMocks()
  mockPresets({})
})

describe('ProfileModal', () => {
  it('gates the create button on a non-empty API key', async () => {
    renderModal()
    const createBtn = screen.getByRole('button', { name: 'Create' })
    expect(createBtn).toBeDisabled()

    fireEvent.change(screen.getByPlaceholderText('e.g., MiniMax'), {
      target: { value: 'My Provider' },
    })
    // Still disabled without a key.
    expect(createBtn).toBeDisabled()

    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-abc' } }
    )
    expect(createBtn).toBeEnabled()
  })

  it('toggles the API key between masked and plaintext via the eye button', () => {
    renderModal()
    const keyInput = screen.getByPlaceholderText(
      'Paste your provider API key'
    ) as HTMLInputElement
    expect(keyInput.type).toBe('password')

    fireEvent.click(screen.getByRole('button', { name: 'Show API key' }))
    expect(keyInput.type).toBe('text')

    fireEvent.click(screen.getByRole('button', { name: 'Hide API key' }))
    expect(keyInput.type).toBe('password')
  })

  it('validates a good config then saves with setAsDefault=true (custom)', async () => {
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave, onClose } = renderModal()

    fireEvent.change(screen.getByPlaceholderText('e.g., MiniMax'), {
      target: { value: 'Custom Co' },
    })
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-good' } }
    )
    fireEvent.change(
      screen.getByPlaceholderText('https://api.example.com/anthropic'),
      { target: { value: 'https://api.custom.com/anthropic' } }
    )
    fireEvent.change(
      screen.getByPlaceholderText('e.g., deepseek-flash[1m]'),
      { target: { value: 'my-model' } }
    )
    // A model the catalog does not know needs its window from the user.
    fireEvent.click(screen.getByText('Advanced environment variables'))
    fireEvent.change(screen.getByPlaceholderText(WINDOW_PLACEHOLDER), {
      target: { value: '200000' },
    })

    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() => expect(api.post).toHaveBeenCalledWith(
      '/api/profiles/validate',
      expect.objectContaining({
        env: expect.objectContaining({
          ANTHROPIC_AUTH_TOKEN: 'sk-good',
          ANTHROPIC_BASE_URL: 'https://api.custom.com/anthropic',
          ANTHROPIC_MODEL: 'my-model',
        }),
      })
    ))
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1))
    expect(onSave.mock.calls[0][1]).toEqual({ setAsDefault: true })
    expect(onClose).toHaveBeenCalled()
  })

  it('blocks the save and shows the reason when validation fails', async () => {
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({
      ok: false,
      code: 'auth',
      error: 'Authentication failed (HTTP 401).',
    })
    const { onSave, onClose } = renderModal()

    fireEvent.change(screen.getByPlaceholderText('e.g., MiniMax'), {
      target: { value: 'Bad Key Co' },
    })
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-bad' } }
    )
    fireEvent.change(
      screen.getByPlaceholderText('https://api.example.com/anthropic'),
      { target: { value: 'https://api.custom.com/anthropic' } }
    )

    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() =>
      expect(screen.getByText(/Authentication failed/)).toBeInTheDocument()
    )
    expect(onSave).not.toHaveBeenCalled()
    expect(onClose).not.toHaveBeenCalled()
  })

  it('a not-Claude key with no base URL gets the plain sentence ALONE', async () => {
    // The keyed-native-Claude outcomes (no base URL in the form) show
    // their own translated sentence, without the "connection test
    // failed" prefix — the sentence already says what happened and
    // what to do, and the raw server error names env vars a seller has
    // never seen. This is the broken first-run profile (a provider key
    // pasted without its service address), caught at save time.
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({
      ok: false,
      code: 'not_claude_key',
      error:
        'This key is not a Claude key. A key from another provider only works together with that provider\'s ANTHROPIC_BASE_URL.',
    })
    const { onSave } = renderModal()

    fireEvent.change(screen.getByPlaceholderText('e.g., MiniMax'), {
      target: { value: 'My Model' },
    })
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-test-123' } }
    )
    // No base URL — the Custom template's row stays empty and is
    // dropped on save.

    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    // Exactly the sentence — no prefix, no env-var-named server string.
    await waitFor(() => {
      const box = screen.getByText(
        enTranslation.profiles.validationNotClaudeKey
      )
      expect(box).not.toHaveTextContent('Connection test failed')
      expect(box).not.toHaveTextContent('ANTHROPIC_BASE_URL')
    })
    expect(onSave).not.toHaveBeenCalled()
  })

  it('a rejected Claude key with no base URL shows its sentence ALONE', async () => {
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({
      ok: false,
      code: 'claude_key_rejected',
      error: 'Authentication failed (HTTP 401). Check the API key.',
    })
    renderModal()

    fireEvent.change(screen.getByPlaceholderText('e.g., MiniMax'), {
      target: { value: 'My Model' },
    })
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-ant-fake-invalid-key-12345' } }
    )

    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() => {
      const box = screen.getByText(
        enTranslation.profiles.validationClaudeKeyRejected
      )
      expect(box).not.toHaveTextContent('Connection test failed')
    })
  })

  it('unreachable Claude with no base URL shows its sentence ALONE', async () => {
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({
      ok: false,
      code: 'claude_unreachable',
      error: 'Could not reach https://api.anthropic.com: timeout',
    })
    renderModal()

    fireEvent.change(screen.getByPlaceholderText('e.g., MiniMax'), {
      target: { value: 'My Model' },
    })
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-ant-fake-key-unreachable' } }
    )

    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() => {
      const box = screen.getByText(
        enTranslation.profiles.validationClaudeUnreachable
      )
      expect(box).not.toHaveTextContent('Connection test failed')
    })
  })

  it('a relay rejection with no base URL in the form keeps the prefix', async () => {
    // An empty base URL field can still inherit a relay from the
    // server env; a rejection there is the relay's ``auth``, not
    // "your Claude key is invalid" — prefix + the relay's message.
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({
      ok: false,
      code: 'auth',
      error: 'bad relay key',
    })
    renderModal()

    fireEvent.change(screen.getByPlaceholderText('e.g., MiniMax'), {
      target: { value: 'My Model' },
    })
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'relay-token' } }
    )

    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() =>
      expect(
        screen.getByText(/Connection test failed.*bad relay key/)
      ).toBeInTheDocument()
    )
    expect(
      screen.queryByText(enTranslation.profiles.validationClaudeKeyRejected)
    ).not.toBeInTheDocument()
  })

  it('another validation failure keeps the "connection test failed" prefix', async () => {
    // A base-URL profile whose endpoint rejects the key: the provider's
    // own message, prefixed as before — the plain-sentence cases are
    // only the keyed-native-Claude outcomes.
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({
      ok: false,
      code: 'auth',
      error: 'Authentication failed (HTTP 401). Check the API key.',
    })
    renderModal()

    fireEvent.change(screen.getByPlaceholderText('e.g., MiniMax'), {
      target: { value: 'Bad Key Co' },
    })
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-bad' } }
    )
    fireEvent.change(
      screen.getByPlaceholderText('https://api.example.com/anthropic'),
      { target: { value: 'https://api.custom.com/anthropic' } }
    )

    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() => {
      const box = screen.getByText(/Connection test failed:/)
      expect(box).toHaveTextContent('Authentication failed (HTTP 401)')
    })
  })

  it('lets the user turn off set-as-default', async () => {
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave } = renderModal()

    // With Advanced collapsed the set-as-default checkbox is the only
    // one in the form (the global-MCP one lives inside Advanced).
    const checkboxes = screen.getAllByRole('checkbox')
    const setDefault = checkboxes[checkboxes.length - 1]
    expect(setDefault).toBeChecked()
    fireEvent.click(setDefault)

    fireEvent.change(screen.getByPlaceholderText('e.g., MiniMax'), {
      target: { value: 'No Default' },
    })
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-x' } }
    )
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() => expect(onSave).toHaveBeenCalled())
    expect(onSave.mock.calls[0][1]).toEqual({ setAsDefault: false })
  })

  it('hides the global-MCP choice inside Advanced and still submits it', async () => {
    // The MCP toggle lives in its own schedule-style "Advanced settings"
    // block (separate from the env-vars section): off by default and
    // only rendered once expanded; ticking it must still reach the
    // backend through the saved profile's load_global_mcp.
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave } = renderModal()

    // Collapsed: the choice is not rendered at all.
    expect(screen.queryByTestId('load-global-mcp-toggle')).toBeNull()

    fireEvent.click(screen.getByText('Advanced settings'))
    const mcpBox = screen
      .getByTestId('load-global-mcp-toggle')
      .querySelector('input') as HTMLInputElement
    expect(mcpBox).not.toBeChecked()
    fireEvent.click(mcpBox)
    expect(mcpBox).toBeChecked()

    fireEvent.change(screen.getByPlaceholderText('e.g., MiniMax'), {
      target: { value: 'MCP Co' },
    })
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-m' } }
    )
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() => expect(onSave).toHaveBeenCalled())
    expect(onSave.mock.calls[0][0].load_global_mcp).toBe(true)
  })

  it('renders model chips with context + vision badges from a preset', async () => {
    mockPresets({ qwen: VISION_PRESET })
    renderModal()

    const presetBtn = await screen.findByRole('button', { name: 'Qwen' })
    fireEvent.click(presetBtn)

    // Model chips + metadata badges.
    expect(await screen.findByText('Plus (vision)')).toBeInTheDocument()
    expect(screen.getByText('VL-Plus (vision)')).toBeInTheDocument()
    expect(screen.getAllByText('Vision').length).toBeGreaterThan(0)
    // The window badge is what Claude Code will use, not the model's
    // documented 1M: a bare id with no CLAUDE_CODE_MAX_CONTEXT_TOKENS
    // gets the 200K default.
    expect(screen.getByTestId('context-badge-qwen3.7-plus')).toHaveTextContent('200K')

    // Auto-named "Provider - <default model label>".
    expect((screen.getByPlaceholderText('e.g., MiniMax') as HTMLInputElement).value)
      .toBe('Qwen - Plus (vision)')
  })

  it('links to the provider console and the key guide for the chosen preset', async () => {
    mockPresets({
      qwen: {
        ...VISION_PRESET,
        purchase_url: 'https://console.example.com/buy',
        guide_url: {
          zh: 'https://docs.example.com/llm-keys/#qwen-zh',
          en: 'https://docs.example.com/en/llm-keys/#qwen',
        },
      },
      deepseek: DEEPSEEK_PRESET,
    })
    renderModal()

    // No preset chosen yet, and a preset without links: nothing shown.
    fireEvent.click(await screen.findByRole('button', { name: 'DeepSeek' }))
    expect(screen.queryByTestId('profile-modal-links')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Qwen' }))
    const buy = await screen.findByRole('link', { name: /official site/ })
    expect(buy).toHaveAttribute('href', 'https://console.example.com/buy')
    expect(buy).toHaveAttribute('target', '_blank')
    expect(buy).toHaveAttribute('rel', 'noopener noreferrer')
    expect(screen.getByRole('link', { name: /guide/ })).toHaveAttribute(
      'href',
      'https://docs.example.com/en/llm-keys/#qwen',
    )
  })

  it('badges the window Claude Code uses: [1m] vs bare twin, and the env override', async () => {
    mockPresets({
      minimax: {
        name: 'MiniMax',
        env: {
          ANTHROPIC_BASE_URL: 'https://api.minimax.example/anthropic',
          ANTHROPIC_MODEL: 'M-Flash[1m]',
        },
        models: [
          { id: 'M-Flash[1m]', label: 'M Flash (1M context)', context: '1M', vision: true },
          { id: 'M-Flash', label: 'M Flash (200K context)', context: '1M', vision: true },
        ],
      },
    })
    renderModal()
    fireEvent.click(await screen.findByRole('button', { name: 'MiniMax' }))

    expect(await screen.findByTestId('context-badge-M-Flash[1m]')).toHaveTextContent('1M')
    expect(screen.getByTestId('context-badge-M-Flash')).toHaveTextContent('200K')
    expect(screen.getByText(/1M \/ 200K is how much the AI can keep in mind/)).toBeInTheDocument()
  })

  it('shows a text-only badge and syncs model + name when another chip is picked', async () => {
    mockPresets({ deepseek: DEEPSEEK_PRESET })
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave } = renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'DeepSeek' }))
    expect(screen.getAllByText('Text only').length).toBeGreaterThan(0)

    // Pick the text-only flagship model.
    fireEvent.click(await screen.findByText('V4 Pro (1M context)'))
    expect((screen.getByPlaceholderText('e.g., MiniMax') as HTMLInputElement).value)
      .toBe('DeepSeek - V4 Pro (1M context)')

    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-ds' } }
    )
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() => expect(onSave).toHaveBeenCalled())
    const savedEnv = onSave.mock.calls[0][0].env
    expect(savedEnv.ANTHROPIC_MODEL).toBe('deepseek-v4-pro[1m]')
    // The opus alias mirrored the old flagship, so it follows along.
    expect(savedEnv.ANTHROPIC_DEFAULT_OPUS_MODEL).toBe('deepseek-v4-pro[1m]')
    // The distinct haiku tier is left untouched.
    expect(savedEnv.ANTHROPIC_DEFAULT_HAIKU_MODEL).toBe('deepseek-flash')
  })

  it('collapses grouped providers under one button with a variant sub-row', async () => {
    mockPresets({ qwen: ALIBABA_PAYGO, qwen_coding: ALIBABA_CODING })
    renderModal()

    // Top level shows the GROUP, not the individual plans.
    const groupBtn = await screen.findByRole('button', { name: /Alibaba Cloud/ })
    expect(screen.queryByRole('button', { name: 'Coding Plan' })).toBeNull()

    // Selecting the group reveals its variant sub-buttons AND applies
    // the first variant immediately (fields populate, not left stale).
    fireEvent.click(groupBtn)
    expect(
      await screen.findByRole('button', { name: 'Pay-as-you-go (China)' })
    ).toBeInTheDocument()
    const nameInput = screen.getByPlaceholderText('e.g., MiniMax') as HTMLInputElement
    expect(nameInput.value).toBe('Qwen (Pay-as-you-go, China) - Qwen3.7-Max')

    // Switching to another variant re-applies that preset.
    fireEvent.click(screen.getByRole('button', { name: 'Coding Plan' }))
    expect(nameInput.value).toBe('Qwen (Coding Plan) - Qwen3.7-Plus')
    expect(screen.getByText('Qwen3.7-Plus')).toBeInTheDocument()
  })

  it('renders and applies a preset delivered with a new group + variants', async () => {
    mockPresets({ acme_test: ACME_STANDARD, acme_test_pro: ACME_PRO })
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave } = renderModal()

    // The unknown group shows up as its own top-level entry...
    const groupBtn = await screen.findByRole('button', { name: /Acme Cloud/ })
    fireEvent.click(groupBtn)

    // ...its first variant applies immediately (fields + model chip)...
    const nameInput = screen.getByPlaceholderText('e.g., MiniMax') as HTMLInputElement
    expect(nameInput.value).toBe('Acme Standard - Acme One')
    expect(await screen.findByText('Acme One')).toBeInTheDocument()

    // ...and the other variant re-applies that preset.
    fireEvent.click(screen.getByRole('button', { name: 'Pro' }))
    expect(nameInput.value).toBe('Acme Pro - Acme Two')

    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-acme' } }
    )
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))

    await waitFor(() => expect(onSave).toHaveBeenCalled())
    const env = onSave.mock.calls[0][0].env
    expect(env.ANTHROPIC_BASE_URL).toBe('https://api.acme.example/pro/anthropic')
    expect(env.ANTHROPIC_MODEL).toBe('acme-2')
  })

  it('seeds the Custom advanced template and drops blank rows on save', async () => {
    // The selector (and its Custom button) render only when presets exist.
    mockPresets({ deepseek: DEEPSEEK_PRESET })
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave } = renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'Custom' }))

    // Advanced expands with the common env keys pre-seeded (empty).
    expect(
      await screen.findByDisplayValue('API_TIMEOUT_MS')
    ).toBeInTheDocument()
    expect(screen.getByDisplayValue('CLAUDE_CODE_SUBAGENT_MODEL')).toBeInTheDocument()

    // Fill the primary fields...
    fireEvent.change(screen.getByPlaceholderText('e.g., MiniMax'), {
      target: { value: 'My Custom' },
    })
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-c' } }
    )
    fireEvent.change(
      screen.getByPlaceholderText('https://api.example.com/anthropic'),
      { target: { value: 'https://api.c.com/anthropic' } }
    )
    fireEvent.change(
      screen.getByPlaceholderText('e.g., deepseek-flash[1m]'),
      { target: { value: 'my-model' } }
    )
    // ...and exactly one advanced value (API_TIMEOUT_MS is the first row).
    fireEvent.change(screen.getAllByPlaceholderText('value')[0], {
      target: { value: '3000000' },
    })
    // The window an unknown model needs (its own row, not a template key).
    fireEvent.change(screen.getByPlaceholderText(WINDOW_PLACEHOLDER), {
      target: { value: '200000' },
    })

    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(onSave).toHaveBeenCalled())

    const env = onSave.mock.calls[0][0].env
    expect(env.ANTHROPIC_AUTH_TOKEN).toBe('sk-c')
    expect(env.ANTHROPIC_BASE_URL).toBe('https://api.c.com/anthropic')
    expect(env.ANTHROPIC_MODEL).toBe('my-model')
    expect(env.API_TIMEOUT_MS).toBe('3000000')
    // Untouched (blank) template keys are dropped, not persisted empty.
    expect(env.CLAUDE_CODE_SUBAGENT_MODEL).toBeUndefined()
    expect(env.ANTHROPIC_DEFAULT_OPUS_MODEL).toBeUndefined()
  })

  it('keeps the model an editable text field that chips only fill', async () => {
    mockPresets({ deepseek: DEEPSEEK_PRESET })
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave } = renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'DeepSeek' }))
    // The chip pre-filled the always-visible model text field.
    const modelInput = screen.getByPlaceholderText(
      'e.g., deepseek-flash[1m]'
    ) as HTMLInputElement
    expect(modelInput.value).toBe('deepseek-flash[1m]')

    // Typing your own model id is allowed and is what gets saved.
    fireEvent.change(modelInput, { target: { value: 'deepseek-v4-custom' } })
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-z' } }
    )
    // An id the catalog does not list: the user supplies its window.
    fireEvent.click(screen.getByText('Advanced environment variables'))
    fireEvent.change(screen.getByPlaceholderText(WINDOW_PLACEHOLDER), {
      target: { value: '200000' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(onSave).toHaveBeenCalled())
    expect(onSave.mock.calls[0][0].env.ANTHROPIC_MODEL).toBe('deepseek-v4-custom')
  })

  it('blocks save until a {placeholder} in the Base URL is replaced', async () => {
    mockPresets({ intl: INTL_PRESET })
    renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'Qwen Intl' }))
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-i' } }
    )

    // Name + key are set, but the {WorkspaceId} placeholder blocks save.
    const createBtn = screen.getByRole('button', { name: 'Create' })
    expect(createBtn).toBeDisabled()
    // ...and the reason is discoverable: a hint naming the placeholder
    // (so the disabled button isn't a mystery).
    expect(screen.getByText(/\{WorkspaceId\}/)).toBeInTheDocument()

    // Replace the placeholder with a real host -> save unblocks + hint gone.
    const baseInput = screen.getByDisplayValue(/\{WorkspaceId\}/)
    fireEvent.change(baseInput, {
      target: {
        value: 'https://ws-abc.ap-southeast-1.maas.aliyuncs.com/apps/anthropic',
      },
    })
    expect(createBtn).toBeEnabled()
  })

  // ── masked secrets on edit (every caller receives masks) ──

  const EDITING_PROFILE = {
    id: 'minimax',
    name: 'MiniMax',
    description: '',
    env: {
      ANTHROPIC_BASE_URL: 'https://api.minimax.chat/anthropic',
      ANTHROPIC_MODEL: 'minimax-m2',
      CLAUDE_CODE_AUTO_COMPACT_WINDOW: '200000',
      // the server returns the MASK, never the stored key
      ANTHROPIC_AUTH_TOKEN: '****abcd',
    },
  }

  it('editing sends profile_id with the validate probe (mask restored server-side)', async () => {
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave } = renderModal({ editingProfile: EDITING_PROFILE })

    // the masked key counts as "present" — save is enabled
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/profiles/validate', {
        env: expect.objectContaining({
          ANTHROPIC_AUTH_TOKEN: '****abcd',
          ANTHROPIC_BASE_URL: 'https://api.minimax.chat/anthropic',
        }),
        profile_id: 'minimax',
      })
    )
    await waitFor(() => expect(onSave).toHaveBeenCalled())
    // the untouched mask is saved back (the server keeps the stored key)
    expect(onSave.mock.calls[0][0].env.ANTHROPIC_AUTH_TOKEN).toBe('****abcd')
  })

  it('admins get the Show/Copy reveal on the key field when editing; members do not', async () => {
    renderModal({ editingProfile: EDITING_PROFILE, isAdmin: true })
    expect(
      screen.getByTestId('secret-reveal-profile-ANTHROPIC_AUTH_TOKEN'),
    ).toBeInTheDocument()

    cleanup()
    renderModal({ editingProfile: EDITING_PROFILE })
    expect(
      screen.queryByTestId('secret-reveal-profile-ANTHROPIC_AUTH_TOKEN'),
    ).not.toBeInTheDocument()

    // and never on create (there is no stored secret to reveal yet)
    cleanup()
    renderModal({ isAdmin: true })
    expect(
      screen.queryByTestId('secret-reveal-profile-ANTHROPIC_AUTH_TOKEN'),
    ).not.toBeInTheDocument()
  })

})
