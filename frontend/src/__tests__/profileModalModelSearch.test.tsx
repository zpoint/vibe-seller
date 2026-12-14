/**
 * Frontend tests for the Model field of the AI profile modal.
 *
 * A preset that declares a ``model_source`` (a live catalog, e.g.
 * OpenRouter) gets ONE combobox — the model field itself:
 *
 * - No quick-fill chips in any state (loading / loaded / failed).
 * - Typing filters the live list in the dropdown; picking fills the
 *   field, carries the model's context_length as the window,
 *   auto-names the profile, and keeps its context/vision badges
 *   visible under the field.
 * - A free-typed unknown id is accepted, with no badges.
 * - While the list loads the field stays editable (loading row in
 *   the dropdown); a failed load leaves a plain free-text field with
 *   the failed hint.
 *
 * A preset with a short static list keeps the chips + plain field.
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

const DEEPSEEK_PRESET = {
  name: 'DeepSeek',
  description: 'Value models',
  env: {
    ANTHROPIC_BASE_URL: 'https://api.deepseek.com',
    ANTHROPIC_MODEL: 'deepseek-v4-pro',
  },
  models: [
    { id: 'deepseek-v4-pro', label: 'V4 Pro', window: 200000, context: '200K', vision: false },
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

/** The merged model field (the combobox IS the id field). */
const modelField = () => screen.getByTestId('model-search-input')

beforeEach(() => {
  vi.clearAllMocks()
  mockFetchRoutes({})
})

describe('ProfileModal model field (live catalog preset)', () => {
  it('stays one editable combobox with no chips while the list loads', async () => {
    mockFetchRoutes({ openrouter: OPENROUTER_PRESET }, {
      openrouter: { ok: true, pending: true },
    })
    renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'OpenRouter' }))
    // One control — the model field itself — pre-filled, editable,
    // with the loading hint. The static chips never render.
    const field = modelField()
    expect(field).toBeEnabled()
    expect(field).toHaveValue('~anthropic/claude-sonnet-latest[1m]')
    expect(screen.queryByText('Claude Sonnet Latest')).not.toBeInTheDocument()
    expect(await screen.findByText('Loading the model list…')).toBeInTheDocument()
    // Typing an id still works while loading.
    fireEvent.change(field, { target: { value: 'z-ai/glm-5.3' } })
    expect(field).toHaveValue('z-ai/glm-5.3')
    // No badges before the list loads — never guess.
    expect(screen.queryByTestId('model-details')).not.toBeInTheDocument()
    // The dropdown opens with a single loading row.
    fireEvent.focus(field)
    const list = await screen.findByTestId('model-search-list')
    expect(list.textContent).toContain('Loading the model list…')
  })

  it('typing in the field filters the live list; no chips when loaded', async () => {
    mockFetchRoutes({ openrouter: OPENROUTER_PRESET }, {
      openrouter: { ok: true, body: { models: SOURCE_MODELS } },
    })
    renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'OpenRouter' }))
    await screen.findByText("The provider's live model list")
    expect(screen.queryByText('Claude Sonnet Latest')).not.toBeInTheDocument()

    const field = modelField()
    fireEvent.focus(field)
    fireEvent.change(field, { target: { value: 'gpt' } })
    const list = await screen.findByTestId('model-search-list')
    expect(list.textContent).toContain('openai/gpt-5.2')
    expect(list.textContent).not.toContain('z-ai/glm-5.3')
  })

  it('picking a model fills the field and keeps its badges after the dropdown closes', async () => {
    mockFetchRoutes({ openrouter: OPENROUTER_PRESET }, {
      openrouter: { ok: true, body: { models: SOURCE_MODELS } },
    })
    ;(api.post as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true })
    const { onSave } = renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'OpenRouter' }))
    await screen.findByText("The provider's live model list")
    const field = modelField()
    fireEvent.focus(field)
    fireEvent.change(field, { target: { value: 'glm' } })
    fireEvent.click(await screen.findByRole('option', { name: /GLM 5.3/ }))

    // The dropdown collapsed, but the field holds the id and the
    // model's context + text-only badges show under it.
    expect(screen.queryByTestId('model-search-list')).not.toBeInTheDocument()
    expect(field).toHaveValue('z-ai/glm-5.3')
    const details = screen.getByTestId('model-details')
    expect(details.textContent).toContain('1.0M')
    expect(details.textContent).toContain('Text only')
    // Auto-name + save carry the pick (id, window, display name).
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

  it('accepts a free-typed unknown id, with no badges', async () => {
    mockFetchRoutes({ openrouter: OPENROUTER_PRESET }, {
      openrouter: { ok: true, body: { models: SOURCE_MODELS } },
    })
    renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'OpenRouter' }))
    await screen.findByText("The provider's live model list")
    const field = modelField()
    fireEvent.change(field, { target: { value: 'unknown/model-x' } })
    expect(field).toHaveValue('unknown/model-x')
    expect(screen.queryByTestId('model-details')).not.toBeInTheDocument()
  })

  it('falls back to a plain free-text field with a hint when the load fails', async () => {
    mockFetchRoutes({ openrouter: OPENROUTER_PRESET }, {
      openrouter: { ok: false },
    })
    renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'OpenRouter' }))
    // No chips in the failed state either — the preset's static
    // shortlist is backend data, not a UI fallback.
    await screen.findByText(/Couldn't load the live model list/)
    expect(screen.queryByText('Claude Sonnet Latest')).not.toBeInTheDocument()
    // The failed hint links the docs section on picking a model.
    expect(screen.getByTestId('docs-help-link')).toHaveAttribute(
      'href',
      'https://docs.vibe-sellers.com/en/llm-keys/#openrouter',
    )
    const field = modelField()
    fireEvent.change(field, { target: { value: 'z-ai/glm-5.3' } })
    expect(field).toHaveValue('z-ai/glm-5.3')
    // A failed load has no rows to offer: focusing opens no dropdown.
    fireEvent.focus(field)
    expect(screen.queryByTestId('model-search-list')).not.toBeInTheDocument()
  })

  it('caps the dropdown to the space left inside the scrolling modal', async () => {
    mockFetchRoutes({ openrouter: OPENROUTER_PRESET }, {
      openrouter: { ok: true, body: { models: SOURCE_MODELS } },
    })
    // Geometry stubs: the modal scrolls (overflow-y-auto) and its
    // visible bottom is only 150px below the field, so an
    // uncapped 256px dropdown would open clipped.
    const realGBCR = HTMLElement.prototype.getBoundingClientRect
    const realGCS = window.getComputedStyle
    const rect = (bottom: number, height = 0): DOMRect =>
      ({ bottom, height, top: bottom - height } as DOMRect)
    HTMLElement.prototype.getBoundingClientRect = function () {
      if (this.getAttribute('data-modal') === 'scroll') return rect(650)
      if (this.getAttribute('data-testid') === 'model-search-input') {
        return rect(500)
      }
      return realGBCR.call(this)
    }
    vi.spyOn(window, 'getComputedStyle').mockImplementation((elt) => {
      const style = realGCS.call(window, elt as Element)
      if (elt instanceof HTMLElement && elt.getAttribute('data-modal') === 'scroll') {
        return { ...style, overflowY: 'auto' } as CSSStyleDeclaration
      }
      return style
    })
    try {
      renderModal()
      // Mark the modal's scroll container for the stubs.
      const modal = await screen.findByText('Add AI Model')
      const scroller = modal.closest('div.max-h-\\[90vh\\]') as HTMLElement
      scroller.setAttribute('data-modal', 'scroll')

      fireEvent.click(screen.getByRole('button', { name: 'OpenRouter' }))
      await screen.findByText("The provider's live model list")
      fireEvent.focus(modelField())
      // 650 - 500 - 8 = 142px of space: the list is capped to it.
      const list = await screen.findByTestId('model-search-list')
      expect(list).toHaveStyle({ maxHeight: '142px' })
    } finally {
      HTMLElement.prototype.getBoundingClientRect = realGBCR
      vi.restoreAllMocks()
    }
  })
})

describe('ProfileModal model field (static-list preset)', () => {
  it('keeps the quick-fill chips and the plain model field', async () => {
    mockFetchRoutes({ deepseek: DEEPSEEK_PRESET })
    renderModal()

    fireEvent.click(await screen.findByRole('button', { name: 'DeepSeek' }))
    // Chips + the plain text field; no combobox.
    expect(await screen.findByText('V4 Pro')).toBeInTheDocument()
    const field = screen.getByPlaceholderText('e.g., deepseek-flash[1m]')
    expect(field).toHaveValue('deepseek-v4-pro')
    expect(screen.queryByTestId('model-search-input')).not.toBeInTheDocument()
  })
})
