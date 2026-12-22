import { useCallback, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ymd } from '../lib/adsAuth'
import { adsWorkspaceError } from '../lib/adsWorkspace'
import { countSegments, requestRunWorkspaceUrl, type AdsRunWorkspaceCard } from '../lib/adsRunWorkspace'
import { Toast } from './ui/Toast'

/**
 * One run workspace, worded by the service (title, store, status, items,
 * round) and shown as it came, plus the expiry and "Open list" — a
 * one-time link minted on the click, never earlier.
 */
export function RunWorkspaceCard({ taskId, card }: { taskId: string; card: AdsRunWorkspaceCard }) {
  const { t } = useTranslation()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const open = useCallback(async () => {
    if (busy) return
    setBusy(true)
    setError(null)
    // Opened inside the click: a window opened after an await is blocked.
    const popup = window.open('', '_blank')
    if (popup) {
      try { popup.opener = null } catch { /* cross-origin window */ }
    }
    try {
      const url = await requestRunWorkspaceUrl(taskId, card.workspace_id)
      if (popup && !popup.closed) popup.location.href = url
      else window.open(url, '_blank', 'noopener,noreferrer')
    } catch (e) {
      if (popup && !popup.closed) popup.close()
      setError(adsWorkspaceError(e, t))
    } finally {
      setBusy(false)
    }
  }, [busy, taskId, card.workspace_id, t])

  const expires = ymd(card.expires_at)
  const closed = card.status === 'expired' || card.status === 'closed'
  const link = card.notice?.link_label && !closed ? (
    <button
      type="button"
      onClick={open}
      disabled={busy}
      className="text-indigo-600 hover:underline disabled:opacity-60"
      data-testid="ads-run-workspace-notice-link"
    >
      {card.notice.link_label}
    </button>
  ) : null
  const meta = [
    card.store_name,
    card.round_label,
    card.status_label,
    expires && !closed ? t('adsRun.expires', { date: expires }) : null,
  ].filter(Boolean)

  return (
    <div
      data-testid="ads-run-workspace-card"
      data-workspace-id={card.workspace_id}
      className="rounded-lg border border-indigo-200 bg-indigo-50/60 px-3 py-2 text-sm"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <div className="min-w-0 flex-1">
          <div className="font-medium text-gray-900 break-words" data-testid="ads-run-workspace-title">
            {card.title}
          </div>
          {meta.length > 0 && (
            <div className="text-xs text-gray-500">{meta.join(' · ')}</div>
          )}
          {card.counts_label && (
            <div className="text-xs text-gray-700" data-testid="ads-run-workspace-counts">
              {countSegments(card).map((seg, i) => (
                <span key={i}>
                  {i > 0 && ' · '}
                  <span className={seg.failed ? 'text-red-600' : undefined}>{seg.text}</span>
                </span>
              ))}
            </div>
          )}
          {(card.notice?.summary || card.notice?.cap) && (
            <div className="text-xs text-gray-500" data-testid="ads-run-workspace-notice">
              {card.notice.summary && (
                <div className="truncate">
                  {card.notice.summary}
                  {link && <>{' · '}{link}</>}
                </div>
              )}
              {card.notice.cap && (
                <div className="truncate" data-testid="ads-run-workspace-cap">
                  {card.notice.cap}
                  {link && !card.notice.summary && <>{' · '}{link}</>}
                </div>
              )}
            </div>
          )}
        </div>
        {!closed && (
          <button
            type="button"
            data-testid="ads-run-workspace-open"
            onClick={open}
            disabled={busy}
            aria-busy={busy}
            className="shrink-0 rounded bg-indigo-600 px-2.5 py-1 text-xs text-white hover:bg-indigo-700 disabled:opacity-60"
          >
            {busy ? t('adsRun.opening') : t('adsRun.open')}
          </button>
        )}
      </div>
      {error && <Toast message={error} onClose={() => setError(null)} />}
    </div>
  )
}
