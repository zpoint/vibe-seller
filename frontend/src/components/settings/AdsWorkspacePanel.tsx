import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api'
import { useAdsWorkspaceEnabled } from '../../hooks/useAdsWorkspaceEnabled'
import { useAdsWorkspaceLink } from '../../hooks/useAdsWorkspaceLink'
import { ADS_AUTH_EVENT } from '../../lib/adsAuth'
import { adsWorkspaceError } from '../../lib/adsWorkspace'
import { LONG_TIMEOUT_MS } from '../../lib/requestDeadline'
import { DocsIconButton } from '../ui/DocsHelpLink'
import { CloudTag } from '../ui/CloudTag'
import { Toast } from '../ui/Toast'

/**
 * The ads workspace's own card: an admin turns it on or off for everyone
 * here. It is separate from the Ads API card and needs no authorized
 * store.
 */
export function AdsWorkspacePanel({ isAdmin = false }: { isAdmin?: boolean }) {
  const { t } = useTranslation()
  const enabled = useAdsWorkspaceEnabled()
  const workspace = useAdsWorkspaceLink()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const toggle = async () => {
    setSaving(true)
    setError(null)
    try {
      await api.put('/api/ads/workspace', { enabled: !enabled }, { timeoutMs: LONG_TIMEOUT_MS })
      window.dispatchEvent(new Event(ADS_AUTH_EVENT))
    } catch (e) {
      setError(adsWorkspaceError(e, t))
    } finally {
      setSaving(false)
    }
  }

  const button =
    'inline-flex items-center rounded border px-2.5 py-1.5 text-xs font-medium text-gray-700 hover:border-indigo-500 hover:bg-indigo-50 hover:text-indigo-700 cursor-pointer transition-colors disabled:cursor-not-allowed disabled:opacity-50'

  return (
    <section data-testid="ads-workspace-card" className="bg-white rounded-lg border border-gray-200 p-4 space-y-3">
      <div className="flex items-center gap-1">
        <h3 className="mr-1.5 font-semibold">{t('ads.workspaceTitle')}</h3>
        <CloudTag />
        <DocsIconButton topic="adsWorkspace" />
      </div>
      <p className="text-xs text-gray-500">{t('ads.workspaceBlurb')}</p>
      <div className="flex items-center gap-2">
        {enabled && (
          <button
            data-testid="ads-open-workspace"
            disabled={workspace.busy}
            onClick={workspace.open}
            className={button}
          >
            {workspace.busy ? t('ads.openingWorkspace') : t('ads.openWorkspace')}
          </button>
        )}
        {isAdmin ? (
          <button
            data-testid="ads-workspace-toggle"
            disabled={saving}
            onClick={toggle}
            className={button}
          >
            {enabled ? t('ads.workspaceTurnOff') : t('ads.workspaceTurnOn')}
          </button>
        ) : (
          !enabled && <p className="text-xs text-gray-500">{t('ads.workspaceAskAdmin')}</p>
        )}
      </div>
      {(error || workspace.error) && (
        <Toast
          message={error ?? workspace.error ?? ''}
          onClose={() => { setError(null); workspace.clearError() }}
        />
      )}
    </section>
  )
}
