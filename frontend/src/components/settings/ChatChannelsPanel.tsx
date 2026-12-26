import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api'
import { DocsIconButton } from '../ui/DocsHelpLink'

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
const BUTTON = 'px-3 py-1.5 border border-gray-300 rounded text-sm hover:bg-gray-50 disabled:opacity-50'
const PRIMARY = 'px-3 py-1.5 bg-indigo-600 text-white rounded text-sm hover:bg-indigo-700 disabled:opacity-50'
const STATE_STYLE: Record<ChatChannelView['state'], string> = {
  connected: 'bg-green-50 text-green-700',
  connecting: 'bg-amber-50 text-amber-700',
  retrying: 'bg-amber-50 text-amber-700',
  stopped: 'bg-red-50 text-red-700',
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
      <div className="flex items-center gap-1">
        <h3 className="font-semibold">{t('chatChannels.title')}</h3>
        <DocsIconButton topic="chatChannels" />
      </div>
      <p className="text-sm text-gray-500 mt-1">{t('chatChannels.description')}</p>
      <div className="mt-3 space-y-2">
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
    <div className="border border-gray-200 rounded-lg p-3" data-testid={`chat-channel-${platform}`}>
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2">
          <span className="text-sm font-medium">{name}</span>
          {configured && (
            <span className={`px-1.5 py-0.5 text-[11px] rounded ${STATE_STYLE[state]}`}>
              {t(`chatChannels.state.${state}`)}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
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
            <button className={BUTTON} onClick={() => setEditing(!editing)}>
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
        <p className="text-sm text-red-700 mt-2">{t(`chatChannels.error.${error}`, error)}</p>
      )}
      {failure && <p className="text-sm text-red-700 mt-2">{failure}</p>}
      {!configured && !isAdmin && (
        <p className="text-xs text-gray-400 mt-2">{t('chatChannels.adminOnly')}</p>
      )}

      {editing && (
        <div className="mt-3 space-y-2">
          {channel.fields.map(field => (
            <label key={field.key} className="block text-xs font-medium text-gray-600">
              {field.label}
              <input
                type={field.secret ? 'password' : 'text'}
                autoComplete="off"
                value={values[field.key] ?? ''}
                onChange={e => setValues({ ...values, [field.key]: e.target.value })}
                className="mt-1 w-full px-3 py-2 border border-gray-300 rounded text-sm font-mono"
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
        <div className="mt-3 bg-indigo-50 border border-indigo-200 rounded-lg p-3 text-sm">
          <p>{t('chatChannels.codeHint')}</p>
          <p className="font-mono text-lg mt-1 select-all" data-testid="chat-bind-code">{code}</p>
        </div>
      )}

      {channel.bindings.length > 0 && (
        <ul className="mt-2 space-y-1">
          {channel.bindings.map(binding => (
            <li key={binding.id} className="flex items-center justify-between text-xs text-gray-600">
              <span>{t('chatChannels.linked', { user: binding.username, account: binding.account })}</span>
              <button
                className="text-red-600 hover:text-red-800"
                onClick={() => run(() => api.del(`${URL}/bindings/${binding.id}`))}
              >
                {t('chatChannels.unlink')}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
