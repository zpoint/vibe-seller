import { useTranslation } from 'react-i18next'
import { ymd, type AdsAuthInfo } from '../../lib/adsAuth'

const BADGE = 'inline-block rounded-full border px-2 py-px text-xs'
const STYLE = {
  ok: 'border-green-200 bg-green-50 text-green-700',
  expiring: 'border-amber-300 bg-amber-50 text-amber-800',
  lapsed: 'border-red-200 bg-red-50 text-red-700',
  none: 'border-gray-200 bg-gray-100 text-gray-600',
}

/** A store's authorization in the settings table: one badge naming the
 *  state, and one line with the dates that explain it. */
export function AdsAuthStatus({ storeId, info }: { storeId: string; info: AdsAuthInfo | undefined }) {
  const { t } = useTranslation()
  const state = info?.state ?? null
  const from = ymd(info?.authorized_at)
  const to = ymd(info?.expires_at)
  let badge: string
  let style: string
  let line = ''
  let lineStyle = 'text-gray-500'
  if (state === 'ok') {
    badge = t('ads.status.ok')
    style = STYLE.ok
    if (from) line = to ? t('ads.dates.ok', { from, to }) : t('ads.dates.okNoEnd', { from })
  } else if (state === 'expiring') {
    badge = t('ads.status.expiring')
    style = STYLE.expiring
    line = t('ads.dates.expiring', { to, count: info?.days_left ?? 0 })
    lineStyle = 'text-amber-800'
  } else if (state === 'expired') {
    badge = t('ads.status.expired')
    style = STYLE.lapsed
    line = t('ads.dates.expired', { to })
    lineStyle = 'text-red-700'
  } else if (state === 'revoked') {
    badge = t('ads.status.revoked')
    style = STYLE.lapsed
    const at = ymd(info?.lapsed_at)
    line = at ? t('ads.dates.revoked', { at }) : t('ads.dates.revokedNoDate')
    lineStyle = 'text-red-700'
  } else {
    badge = t('ads.notAuthorized')
    style = STYLE.none
  }
  return (
    <div data-testid={`ads-status-${storeId}`} data-state={state ?? 'none'}>
      <span className={`${BADGE} ${style}`}>{badge}</span>
      {line && <p className={`mt-1 text-xs ${lineStyle}`}>{line}</p>}
    </div>
  )
}
