/**
 * Settings → Remote Control (ChatChannelsPanel): the help icons, the
 * "How to fix this" link beside every failure, and the unbind button
 * sitting in the row's button group like the Amazon Ads card's.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { I18nextProvider, initReactI18next } from 'react-i18next'
import i18n from 'i18next'
import enTranslation from '../i18n/locales/en/translation.json'
import zhTranslation from '../i18n/locales/zh/translation.json'
import { CHAT_CHANNEL_ERROR_HELP, DOCS_HELP, type DocsHelpTopic } from '../lib/docsHelp'

const mockApi = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  patch: vi.fn(),
}))
vi.mock('../api', () => ({ api: mockApi }))

import { ChatChannelsPanel, type ChatChannelView } from '../components/settings/ChatChannelsPanel'

function i18nFor(lng: 'en' | 'zh') {
  const inst = i18n.createInstance()
  inst.use(initReactI18next).init({
    resources: { en: { translation: enTranslation }, zh: { translation: zhTranslation } },
    lng, fallbackLng: 'en', interpolation: { escapeValue: false },
  })
  return inst
}

function channel(over: Partial<ChatChannelView> = {}): ChatChannelView {
  return {
    platform: 'wecom',
    fields: [
      { key: 'bot_id', label: 'Bot ID', secret: false },
      { key: 'secret', label: 'Secret', secret: true },
    ],
    configured: false,
    state: 'stopped',
    error: null,
    bindings: [],
    ...over,
  }
}

function renderPanel(channels: ChatChannelView[], lng: 'en' | 'zh' = 'en', isAdmin = true) {
  mockApi.get.mockResolvedValue(channels)
  return render(
    <I18nextProvider i18n={i18nFor(lng)}>
      <ChatChannelsPanel isAdmin={isAdmin} />
    </I18nextProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('Remote Control panel', () => {
  it('gives the card and every platform row their own docs help icon', async () => {
    renderPanel([
      channel({ platform: 'wecom' }),
      channel({ platform: 'feishu' }),
      channel({ platform: 'dingtalk' }),
      channel({ platform: 'slack' }),
    ], 'zh')
    await screen.findByTestId('chat-channel-slack')
    const wecomRow = screen.getByTestId('chat-channel-wecom')
    expect((screen.getByTestId('chat-channel-status-wecom')).textContent)
      .toBe(zhTranslation.chatChannels.state.notConnected)
    expect((wecomRow.querySelector('button') as HTMLButtonElement).className)
      .toContain('bg-indigo-600')
    const icons = screen.getAllByTestId('docs-icon-button')
    const topics = icons.map(el => el.dataset.topic) as DocsHelpTopic[]
    expect(topics).toEqual(expect.arrayContaining([
      'chatChannels', 'chatChannelsWecom', 'chatChannelsFeishu',
      'chatChannelsDingtalk', 'chatChannelsSlack',
    ]))
    const wecom = icons.find(el => el.dataset.topic === 'chatChannelsWecom') as HTMLAnchorElement
    expect(wecom.href).toBe(new URL(DOCS_HELP.chatChannelsWecom.zh).href)
    const slack = icons.find(el => el.dataset.topic === 'chatChannelsSlack') as HTMLAnchorElement
    expect(slack.href).toBe(new URL(DOCS_HELP.chatChannelsSlack.zh).href)
  })

  it.each<[string, DocsHelpTopic]>([
    ['bad_credentials', 'chatChannelsBadCredentials'],
    ['connection_limit', 'chatChannelsConnectionLimit'],
    ['bot_not_enabled', 'chatChannelsBotNotEnabled'],
    ['replaced', 'chatChannelsReplaced'],
    ['socket_mode_off', 'chatChannelsSocketModeOff'],
    ['send_permission_denied', 'chatChannelsSendPermissionDenied'],
  ])('links the docs fix beside the %s failure', async (error, topic) => {
    expect(CHAT_CHANNEL_ERROR_HELP[error]).toBe(topic)
    renderPanel([channel({ platform: 'slack', configured: true, error })])
    const line = await screen.findByTestId('chat-channel-error-slack')
    expect(line.textContent).toContain(enTranslation.chatChannels.error[error as keyof typeof enTranslation.chatChannels.error])
    const link = line.querySelector('[data-testid="docs-help-link"]') as HTMLAnchorElement
    expect(link.dataset.topic).toBe(topic)
    expect(link.href).toBe(new URL(DOCS_HELP[topic].en).href)
  })

  it('links the generic fix for an error code the docs do not name', async () => {
    renderPanel([channel({ configured: true, error: 'something_new' })])
    const line = await screen.findByTestId('chat-channel-error-wecom')
    expect((line.querySelector('[data-testid="docs-help-link"]') as HTMLAnchorElement).dataset.topic)
      .toBe('chatChannelsActionFailed')
  })

  it('links the network fix while the bot is retrying', async () => {
    renderPanel([channel({ configured: true, state: 'retrying', error: null })])
    const line = await screen.findByTestId('chat-channel-retrying-wecom')
    expect(line.textContent).toContain(enTranslation.chatChannels.retryingHint)
    const link = line.querySelector('[data-testid="docs-help-link"]') as HTMLAnchorElement
    expect(link.dataset.topic).toBe('chatChannelsRetrying')
    expect(link.href).toBe(new URL(DOCS_HELP.chatChannelsRetrying.en).href)
  })

  it('links the generic fix when saving, linking or unlinking fails', async () => {
    mockApi.del.mockRejectedValueOnce(new Error('Request failed (500)'))
    renderPanel([channel({
      configured: true,
      state: 'connected',
      bindings: [{ id: 'b1', username: 'admin', account: '…1234' }],
    })])
    const binding = await screen.findByTestId('chat-binding-b1')
    fireEvent.click(binding.querySelector('button')!)
    const line = await screen.findByTestId('chat-channel-failure-wecom')
    expect(line.textContent).toContain('Request failed (500)')
    const link = line.querySelector('[data-testid="docs-help-link"]') as HTMLAnchorElement
    expect(link.dataset.topic).toBe('chatChannelsActionFailed')
    expect(link.href).toBe(new URL(DOCS_HELP.chatChannelsActionFailed.en).href)
  })

  it('puts the unbind button in the row buttons, styled like the ads card', async () => {
    renderPanel([channel({
      configured: true,
      state: 'connected',
      bindings: [{ id: 'b1', username: 'admin', account: '…1234' }],
    })])
    const row = await screen.findByTestId('chat-channel-wecom')
    const binding = await screen.findByTestId('chat-binding-b1')
    const unlink = binding.querySelector('button') as HTMLButtonElement
    expect(unlink.textContent).toBe(enTranslation.chatChannels.unlink)
    expect(unlink.className).toContain('border-red-300')
    expect(unlink.className).toContain('text-red-600')
    // Side by side with the row's other buttons, not a list row below.
    const buttons = row.querySelectorAll(':scope > div:first-child > div:last-child button')
    expect(Array.from(buttons)).toContain(unlink)
    expect(screen.queryByRole('list')).toBeNull()
  })
})
