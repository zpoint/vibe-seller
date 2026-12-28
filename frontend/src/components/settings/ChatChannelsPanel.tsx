import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api'
import { CHAT_CHANNEL_ERROR_HELP, type DocsHelpTopic } from '../../lib/docsHelp'
import { DocsHelpLink, DocsIconButton } from '../ui/DocsHelpLink'

// Bots the user chats with (backend: app/routers/chat_channels.py).
// The panel is generic over the platforms the server lists; secrets
// are write-only, so a saved bot is changed by entering them again.
export interface ChatChannelView {
  platform: string
  fields: { key: string; label: string; secret: boolean }[]
  configured: boolean
  state: 'connecting' | 'connected' | 'retrying' | 'stopped'
  error: string | null
  bindings: { id: string; username: string; account: string }[]
}

const URL = '/api/chat-channels'
const POLL_MS = 3000
// Same button and row styles as the 企业微信 / 飞书 / 钉钉 cards
// (WorkplaceCliPanel) so the Settings pages read as one family.
const BUTTON = 'px-3 py-1.5 text-sm rounded bg-gray-200 text-gray-800 hover:bg-gray-300 disabled:opacity-40'
const PRIMARY = 'px-3 py-1.5 text-sm rounded font-medium bg-indigo-600 text-white hover:bg-indigo-700 disabled:opacity-40'
// The unbind button looks like the Amazon Ads card's: red outline beside
// the row's other buttons.
const UNBIND = 'rounded border border-red-300 px-2 py-1 text-xs text-red-600 hover:border-red-500 hover:bg-red-50 hover:text-red-700 cursor-pointer transition-colors disabled:cursor-not-allowed disabled:opacity-50'
const STATE_TEXT: Record<ChatChannelView['state'], string> = {
  connected: 'text-green-700',
  connecting: 'text-amber-700',
  retrying: 'text-amber-700',
  stopped: 'text-red-700',
}

/** Each platform's own docs page, linked from the help icon on its row. */
const ROW_DOCS: Partial<Record<string, DocsHelpTopic>> = {
  wecom: 'chatChannelsWecom',
  feishu: 'chatChannelsFeishu',
  dingtalk: 'chatChannelsDingtalk',
  slack: 'chatChannelsSlack',
}

export function ChatChannelsPanel({ isAdmin = false }: { isAdmin?: boolean }) {
  const { t } = useTranslation()
  const [channels, setChannels] = useState<ChatChannelView[]>([])

  const refresh = useCallback(async () => {
    try {
      const list = await api.get(URL)
      setChannels(Array.isArray(list) ? list : [])
    } catch { /* a failed list keeps the last one */ }
  }, [])

  useEffect(() => {
    const first = setTimeout(refresh, 0)
    const timer = setInterval(refresh, POLL_MS)
    return () => {
      clearTimeout(first)
      clearInterval(timer)
    }
  }, [refresh])

  return (
    <div className="bg-white rounded-lg border border-gray-200 p-4" data-testid="chat-channels-card">
      <div className="flex items-center gap-1 mb-1">
        <h3 className="font-semibold">{t('chatChannels.title')}</h3>
        <DocsIconButton topic="chatChannels" />
      </div>
      <p className="text-xs text-gray-500 mb-3">{t('chatChannels.description')}</p>
      <div className="space-y-3">
        {channels.map(channel => (
          <ChannelRow key={channel.platform} channel={channel} isAdmin={isAdmin} refresh={refresh} />
        ))}
      </div>
    </div>
  )
}

function ChannelRow({ channel, isAdmin, refresh }: {
  channel: ChatChannelView
  isAdmin: boolean
  refresh: () => Promise<void>
}) {
  const { t } = useTranslation()
  const { platform, configured, state, error } = channel
  const [editing, setEditing] = useState(false)
  const [values, setValues] = useState<Record<string, string>>({})
  const [code, setCode] = useState('')
  const [failure, setFailure] = useState('')
  const [busy, setBusy] = useState(false)
  const name = t(`chatChannels.platform.${platform}`, platform)
  const rowDocs = ROW_DOCS[platform]

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true)
    setFailure('')
    try {
      await action()
      await refresh()
    } catch (e) {
      setFailure(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const save = () => run(async () => {
    await api.put(`${URL}/${platform}`, { credentials: values })
    setEditing(false)
    setValues({})
  })

  return (
    <div className="p-3 bg-gray-50 rounded-lg space-y-2" data-testid={`chat-channel-${platform}`}>
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="min-w-0">
          <div className="flex items-center gap-1">
            <p className="text-sm font-medium">{name}</p>
            {rowDocs && <DocsIconButton topic={rowDocs} />}
          </div>
          <p
            className={`text-xs ${configured ? STATE_TEXT[state] : 'text-gray-500'}`}
            data-testid={`chat-channel-status-${platform}`}
          >
            {configured
              ? t(`chatChannels.state.${state}`)
              : t('chatChannels.state.notConnected')}
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          {channel.bindings.map(binding => (
            <span
              key={binding.id}
              className="inline-flex items-center gap-1.5 text-xs text-gray-600"
              data-testid={`chat-binding-${binding.id}`}
            >
              {t('chatChannels.linked', { user: binding.username, account: binding.account })}
              <button
                className={UNBIND}
                disabled={busy}
                onClick={() => run(() => api.del(`${URL}/bindings/${binding.id}`))}
              >
                {t('chatChannels.unlink')}
              </button>
            </span>
          ))}
          {configured && state === 'connected' && (
            <button
              className={PRIMARY}
              disabled={busy}
              onClick={() => run(async () => {
                const minted = await api.post(`${URL}/${platform}/bind-code`)
                setCode(minted.code)
              })}
            >
              {t('chatChannels.link')}
            </button>
          )}
          {isAdmin && configured && state === 'stopped' && (
            <button className={BUTTON} disabled={busy} onClick={() => run(() => api.post(`${URL}/${platform}/reconnect`))}>
              {t('chatChannels.reconnect')}
            </button>
          )}
          {isAdmin && (
            <button className={configured ? BUTTON : PRIMARY} onClick={() => setEditing(!editing)}>
              {t(configured ? 'chatChannels.change' : 'chatChannels.connect')}
            </button>
          )}
          {isAdmin && configured && (
            <button
              className={BUTTON}
              disabled={busy}
              onClick={() => {
                if (window.confirm(t('chatChannels.removeConfirm', { name }))) {
                  run(() => api.del(`${URL}/${platform}`))
                }
              }}
            >
              {t('chatChannels.remove')}
            </button>
          )}
        </div>
      </div>

      {error && (
        <p className="flex flex-wrap items-center gap-x-1 text-sm text-red-600" data-testid={`chat-channel-error-${platform}`}>
          <span>{t(`chatChannels.error.${error}`, error)}</span>
          <DocsHelpLink topic={CHAT_CHANNEL_ERROR_HELP[error] ?? 'chatChannelsActionFailed'} />
        </p>
      )}
      {state === 'retrying' && !error && (
        <p className="flex flex-wrap items-center gap-x-1 text-sm text-amber-700" data-testid={`chat-channel-retrying-${platform}`}>
          <span>{t('chatChannels.retryingHint')}</span>
          <DocsHelpLink topic="chatChannelsRetrying" />
        </p>
      )}
      {failure && (
        <p className="flex flex-wrap items-center gap-x-1 text-sm text-red-600" data-testid={`chat-channel-failure-${platform}`}>
          <span>{failure}</span>
          <DocsHelpLink topic="chatChannelsActionFailed" />
        </p>
      )}
      {!configured && !isAdmin && (
        <p className="text-xs text-gray-500" data-testid="chat-channel-admin-only">{t('chatChannels.adminOnly')}</p>
      )}

      {editing && (
        <div className="p-3 bg-white rounded border border-indigo-200 space-y-2" data-testid={`chat-channel-form-${platform}`}>
          {channel.fields.map(field => (
            <label key={field.key} className="block text-xs text-gray-600">
              {field.label}
              <input
                type={field.secret ? 'password' : 'text'}
                autoComplete="off"
                value={values[field.key] ?? ''}
                onChange={e => setValues({ ...values, [field.key]: e.target.value })}
                className="mt-1 w-full px-2 py-1.5 text-sm border border-gray-300 rounded font-mono"
              />
            </label>
          ))}
          <button
            className={PRIMARY}
            disabled={busy || channel.fields.some(f => !values[f.key]?.trim())}
            onClick={save}
          >
            {t('chatChannels.save')}
          </button>
        </div>
      )}

      {code && (
        <div className="p-3 bg-white rounded border border-indigo-200 space-y-1 text-sm" data-testid="chat-bind-code-box">
          <p>{t('chatChannels.codeHint')}</p>
          <p className="font-mono text-lg select-all" data-testid="chat-bind-code">{code}</p>
        </div>
      )}
    </div>
  )
}
