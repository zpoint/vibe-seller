/**
 * Frontend tests for the live model picker (presets with a
 * ``model_source``, e.g. OpenRouter).
 *
 * - While the list loads, the picker renders its own disabled control
 *   — never the static chips (they are the FAILED fallback).
 * - A preset that declares a source renders the searchable picker
 *   instead of the static chips once its list loads.
 * - Picking a model fills the id, carries the model's context_length
 *   as the window, auto-names the profile, and keeps its
 *   context/vision badges visible under the id field.
 * - A failed load falls back to the static chips with a hint.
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

const OPENROUTER_PRESET = {
  name: 'OpenRouter',
  description: 'Any model via one key',
  model_source: 'openrouter',
  env: {
    ANTHROPIC_BASE_URL: 'https://openrouter.ai/api',
    ANTHROPIC_MODEL: '~anthropic/claude-sonnet-latest[1m]',
    CLAUDE_CODE_AUTO_COMPACT_WINDOW: '1000000',
  },
  models: [
    { id: '~anthropic/claude-sonnet-latest[1m]', label: 'Claude Sonnet Latest', window: 1000000, context: '1M', vision: true },
  ],
}

const SOURCE_MODELS = [
  { id: 'openai/gpt-5.2', name: 'OpenAI: GPT-5.2', context_length: 400000, vision: true },
  { id: 'z-ai/glm-5.3', name: 'Z.ai: GLM 5.3', context_length: 1048576, vision: false },
]

function mockFetchRoutes(
  presets: Record<string, unknown>,
  sources: Record<
    string,
    { ok: boolean; body?: unknown; pending?: boolean }
  > = {},
) {
  ;(global.fetch as unknown) = vi.fn().mockImplementation((url: string) => {
    if (url.startsWith('/api/profiles/model-sources/')) {
      const key = url.split('/')[4]
      const route = sources[key]
      if (route?.pending) {
        // Never settles: the picker must stay in its loading state.
        return new Promise(() => {})
      }
      if (!route || !route.ok) {
        return Promise.resolve({ ok: false, status: 502 })
      }
      return Promise.resolve({ ok: true, json: async () => route.body })
    }
    return Promise.resolve({ json: async () => ({ presets }) })
  })
}

function renderModal() {
  const onSave = vi.fn().mockResolvedValue(undefined)
  const onClose = vi.fn()
  render(
    <I18nextProvider i18n={makeI18n()}>
      <ProfileModal isOpen onClose={onClose} onSave={onSave} />
    </I18nextProvider>,
  )
  return { onSave, onClose }
}

beforeEach(() => {
  vi.clearAllMocks()
  mockFetchRoutes({})
})

describe('ProfileModal live model picker', () => {
  it('renders the disabled picker, never the chips, while the list loads', async () => {
    mockFetchRoutes({ openrouter: OPENROUTER_PRESET }, {
      openrouter: { ok: true, pending: true },
    })
    renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'OpenRouter' }))
    // First paint: the dropdown control itself, disabled with a
    // loading placeholder — the chips never flash in between.
    const search = await screen.findByPlaceholderText(
      'Loading the model list…',
    )
    expect(search).toBeDisabled()
    expect(search).toHaveAttribute('placeholder', 'Loading the model list…')
    expect(screen.queryByText('Claude Sonnet Latest')).not.toBeInTheDocument()
    // The free-text model id field stays usable throughout.
    const field = screen.getByPlaceholderText('e.g., deepseek-flash[1m]')
    expect(field).toBeEnabled()
    fireEvent.change(field, { target: { value: 'z-ai/glm-5.3' } })
    expect(field).toHaveValue('z-ai/glm-5.3')
    // No details while the list hasn't loaded — never guess.
    expect(screen.queryByTestId('model-details')).not.toBeInTheDocument()
  })

  it('renders the searchable picker instead of chips for a model_source preset', async () => {
    mockFetchRoutes({ openrouter: OPENROUTER_PRESET }, {
      openrouter: { ok: true, body: { models: SOURCE_MODELS } },
    })
    renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'OpenRouter' }))
    const search = await screen.findByPlaceholderText('Search models…')
    expect(search).toBeInTheDocument()
    // The static chips are replaced by the live list.
    expect(screen.queryByText('Claude Sonnet Latest')).not.toBeInTheDocument()

    fireEvent.focus(search)
    fireEvent.change(search, { target: { value: 'gpt' } })
    const list = await screen.findByTestId('model-search-list')
    expect(list.textContent).toContain('openai/gpt-5.2')
    expect(list.textContent).not.toContain('z-ai/glm-5.3')
  })

  it('picking a model fills id + window and auto-names the profile', async () => {
    mockFetchRoutes({ openrouter: OPENROUTER_PRESET }, {
      openrouter: { ok: true, body: { models: SOURCE_MODELS } },
    })
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave } = renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'OpenRouter' }))
    const search = await screen.findByPlaceholderText('Search models…')
    fireEvent.focus(search)
    fireEvent.change(search, { target: { value: 'glm' } })
    fireEvent.click(await screen.findByRole('option', { name: /GLM 5.3/ }))

    expect(screen.getByPlaceholderText('e.g., deepseek-flash[1m]')).toHaveValue(
      'z-ai/glm-5.3',
    )
    expect(screen.getByPlaceholderText('e.g., MiniMax')).toHaveValue(
      'OpenRouter - GLM 5.3',
    )
    fireEvent.change(
      screen.getByPlaceholderText('Paste your provider API key'),
      { target: { value: 'sk-or-v1-x' } },
    )
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(onSave).toHaveBeenCalled())
    const env = onSave.mock.calls[0][0].env
    expect(env.ANTHROPIC_MODEL).toBe('z-ai/glm-5.3')
    // The picker knew the model's context_length, so the window came
    // with it — no manual fill needed for a non-Claude id.
    expect(env.CLAUDE_CODE_AUTO_COMPACT_WINDOW).toBe('1048576')
  })

  it('keeps the picked model\'s details visible after the dropdown closes', async () => {
    mockFetchRoutes({ openrouter: OPENROUTER_PRESET }, {
      openrouter: { ok: true, body: { models: SOURCE_MODELS } },
    })
    renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'OpenRouter' }))
    const search = await screen.findByPlaceholderText('Search models…')
    fireEvent.focus(search)
    fireEvent.change(search, { target: { value: 'glm' } })
    fireEvent.click(await screen.findByRole('option', { name: /GLM 5.3/ }))

    // The dropdown collapsed, but the model's context + text-only
    // badges show under the id field — same badges as the rows had.
    expect(screen.queryByTestId('model-search-list')).not.toBeInTheDocument()
    const details = screen.getByTestId('model-details')
    expect(details.textContent).toContain('1.0M')
    expect(details.textContent).toContain('Text only')
  })

  it('shows a typed known id\'s details, and nothing for an unknown id', async () => {
    mockFetchRoutes({ openrouter: OPENROUTER_PRESET }, {
      openrouter: { ok: true, body: { models: SOURCE_MODELS } },
    })
    renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'OpenRouter' }))
    await screen.findByPlaceholderText('Search models…')
    // A hand-typed id from the live list gets its badges too.
    const field = screen.getByPlaceholderText('e.g., deepseek-flash[1m]')
    fireEvent.change(field, { target: { value: 'openai/gpt-5.2' } })
    const details = screen.getByTestId('model-details')
    expect(details.textContent).toContain('400K')
    expect(details.textContent).toContain('Vision')
    // An id the list doesn't know shows no details — never guess.
    fireEvent.change(field, { target: { value: 'unknown/model-x' } })
    expect(screen.queryByTestId('model-details')).not.toBeInTheDocument()
  })

  it('falls back to the static chips when the source list fails to load', async () => {
    mockFetchRoutes({ openrouter: OPENROUTER_PRESET }, {
      openrouter: { ok: false },
    })
    renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'OpenRouter' }))
    // Chips (the preset's own shortlist) still offer the default.
    await screen.findByText('Claude Sonnet Latest')
    expect(
      await screen.findByText(/Couldn't load the live model list/),
    ).toBeInTheDocument()
  })
})
