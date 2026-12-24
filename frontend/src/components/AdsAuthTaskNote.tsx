import { useTranslation } from 'react-i18next'
import { useAdsAttention } from '../hooks/useAdsAttention'
import { adsStoreAnchor } from '../lib/adsAuth'
import type { SettingsTab } from '../views/SettingsView'

/** Under an ad task's title: its store's Amazon Ads authorization ends
 *  soon, or already ended (the task then works in the browser). Worded
 *  from the store's state now — renewed, it is gone — and with the way
 *  to renew for an admin, or who to ask for anyone else. The server
 *  notes the task once, when its ad work starts (app/ads_auth_notice.py).
 *  A note marked `removed` (a person removed the authorization in
 *  Settings while the task ran) says so whenever the store does not
 *  need renewing on the bar. */
export function AdsAuthTaskNote({
  storeId,
  removed = false,
  onOpenSettings,
}: {
  storeId: string
  removed?: boolean
  onOpenSettings?: (tab: SettingsTab, anchor?: string) => void
}) {
  const { t } = useTranslation()
  const { admin, items } = useAdsAttention()
  const item = items.find(i => i.store_id === storeId)
  if (!item && !removed) return null
  const member = admin ? '' : 'Member'
  const state = item ? item.state : 'removed'
  const text = item
    ? t(`adsTaskNote.${item.state}${member}`, {
        name: item.name,
        count: item.days_left ?? 0,
      })
    : t('adsTaskNote.removed')
  return (
    <div
      role="status"
      data-testid="ads-auth-task-note"
      data-state={state}
      className="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm leading-relaxed text-amber-900"
    >
      {text}
      {admin && onOpenSettings && (
        <button
          type="button"
          data-testid="ads-auth-task-note-renew"
          onClick={() => onOpenSettings('integrations', adsStoreAnchor(storeId))}
          className="ml-2 inline-flex items-center gap-1 rounded bg-indigo-600 px-2 py-0.5 text-xs text-white hover:bg-indigo-700"
        >
          {t('adsTaskNote.action')}
          <span aria-hidden="true">→</span>
        </button>
      )}
    </div>
  )
}
