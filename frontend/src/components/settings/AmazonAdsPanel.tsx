import { useState, useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api'
import { LONG_TIMEOUT_MS } from '../../lib/requestDeadline'
import { DocsHelpLink, DocsIconButton } from '../ui/DocsHelpLink'
import { sendEvent } from '../../lib/telemetry'
import { FrontendEvent } from '../../lib/telemetryEvents'

/** How the service says the store's last Amazon consent ended. Amazon
 *  accepts a consent from a login with no Ads access and hands back zero
 *  advertising profiles — 'no_profiles' is that outcome, and without it
 *  the panel would tell a user who DID finish the consent to go finish
 *  it. Absent entirely on services that predate the field. */
interface LastConsent {
  result: 'bound' | 'no_profiles' | 'failed'
  at: string
}

interface AdsStoreRow {
  local_id: string
  name: string
  marketplace: string | null
  store_key: string | null
  authorized: boolean
  last_consent?: LastConsent | null
}

interface AuthUrlResponse {
  url: string
  expires_in: number
  /** Non-secret correlation id for this consent attempt. Older services
   *  omit it; the recheck outcome does not depend on it. */
  attempt_id?: string
  /** 'ziniao' when the consent link must be opened inside the
   *  anti-detect browser's store window — that is where the seller's
   *  own Amazon session lives. Opening it anywhere else authorizes
   *  whichever account the operator happens to be signed into. */
  open_in: 'ziniao' | 'browser'
}

/** The consent outcome the service reported for a store, when it can be
 *  about the link in hand: one stamped before that link was minted
 *  describes an earlier attempt, not the consent just made, and must not
 *  explain it. A missing or unparseable `at` says nothing either. */
function consentAfter(rows: AdsStoreRow[], mintedAt: number): LastConsent | null {
  for (const row of rows) {
    const consent = row.last_consent
    if (!consent) continue
    const at = typeof consent.at === 'string' ? Date.parse(consent.at) : Number.NaN
    if (!Number.isNaN(at) && at > mintedAt) return consent
  }
  return null
}

/** The store check under way, shared by every mounted panel. Opening
 *  the settings, switching away and back, and the "I've authorized it"
 *  recheck each asked for its own check; calls that overlap now join the
 *  one already running instead of sending another. */
let storeCheck: Promise<{ stores: AdsStoreRow[] }> | null = null

function checkStores(): Promise<{ stores: AdsStoreRow[] }> {
  if (!storeCheck) {
    storeCheck = (api.post('/api/ads/stores/sync', {}, { timeoutMs: LONG_TIMEOUT_MS }) as Promise<{ stores: AdsStoreRow[] }>)
      .finally(() => { storeCheck = null })
  }
  return storeCheck
}

export function AmazonAdsPanel() {
  const { t } = useTranslation()
  const [stores, setStores] = useState<AdsStoreRow[]>([])
  const [loaded, setLoaded] = useState(false)
  /** The store whose authorization is about to be withdrawn, and whether
   *  its history goes too. Asked in place: withdrawing is a click away
   *  from authorizing, and must not happen on a misclick. */
  const [unbinding, setUnbinding] = useState<{ id: string; name: string; purge: boolean } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [link, setLink] = useState<(AuthUrlResponse & { store: string; storeId: string; mintedAt: number }) | null>(null)
  const [copied, setCopied] = useState(false)

  /** Copy to the clipboard, falling back to a selected-text copy when the
   *  async Clipboard API is refused (some embedded browsers do). Returns
   *  whether it worked so the UI never claims a copy that did not happen. */
  const copyText = async (text: string): Promise<boolean> => {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      const el = document.querySelector<HTMLInputElement>('[data-testid="ads-auth-url"]')
      if (!el) return false
      el.focus()
      el.select()
      try { return document.execCommand('copy') } catch { return false }
    }
  }

  const refresh = async (): Promise<AdsStoreRow[] | null> => {
    setError(null)
    try {
      // Nothing to configure: the first sync registers this installation
      // with the service, and a store's owner authorizes it from its row.
      const body = await checkStores()
      const rows = body.stores ?? []
      setStores(rows)
      return rows
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setLoaded(true)
    }
    return null
  }

  /** "I've authorized it": look now, and say what we found. The consent
   *  finishes on the service's own domain and nothing calls back here, so
   *  this click is the only moment the page can learn the outcome — it
   *  must report it, not silently redraw a list. When the service says
   *  why a finished consent did not bind, that reason is the report:
   *  "go finish the consent" sends a user who did finish it into a
   *  loop. Whatever the recheck has to say — not completed, or why it
   *  failed — is said in the panel's own failure red, like the
   *  wrong-account warning above. */
  const [checkNote, setCheckNote] = useState<'noAdPermission' | 'consentFailed' | 'notYetAuthorized' | null>(null)
  const confirmAuthorized = async () => {
    if (!link) return
    setBusy(true); setCheckNote(null)
    try {
      const rows = await refresh()
      if (rows === null) {
        // A transport failure is not evidence that Amazon has not
        // authorized the store. Keep the existing panel error and note,
        // but do not turn it into a consent outcome.
        setCheckNote('notYetAuthorized')
        return
      }
      const storeRows = rows.filter(r => r.local_id === link.storeId)
      const markets = storeRows
        .filter(r => r.authorized)
        .map(r => r.marketplace)
        .filter(Boolean)
        .sort()
      let result: LastConsent['result'] | 'not_yet_authorized'
      if (markets.length) {
        result = 'bound'
        setLink(null)
        setMessage(t('ads.authorizedDone', { store: link.store, markets: markets.join(' · ') }))
      } else {
        const consent = consentAfter(storeRows, link.mintedAt)
        result = consent?.result ?? 'not_yet_authorized'
        setCheckNote(
          consent?.result === 'no_profiles' ? 'noAdPermission'
          : consent?.result === 'failed' ? 'consentFailed'
          : 'notYetAuthorized',
        )
      }
      sendEvent(FrontendEvent.ADS_STORE_BIND_RECHECKED, {
        ...(link.attempt_id ? { attempt_id: link.attempt_id } : {}),
        result,
        open_in: link.open_in,
      })
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => { refresh() }, [])

  const unbind = async () => {
    if (!unbinding) return
    setBusy(true); setError(null); setMessage(null)
    try {
      const body = (await api.post(
        `/api/ads/stores/${unbinding.id}/unbind`,
        { purge: unbinding.purge }
      )) as { stores: AdsStoreRow[]; kept_shared?: string[] }
      setStores(body.stores ?? [])
      setMessage(
        unbinding.purge && body.kept_shared?.length
          ? t('ads.unboundKeptShared', { store: unbinding.name })
          : t('ads.unbound', { store: unbinding.name })
      )
      setUnbinding(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const authorize = async (storeId: string, storeName: string) => {
    setBusy(true); setError(null); setLink(null); setCopied(false); setCheckNote(null); setMessage(null)
    try {
      const body = (await api.get(
        `/api/ads/stores/${storeId}/auth-url`
      )) as AuthUrlResponse
      // When this link was minted, on this clock. A consent outcome the
      // service stamps earlier than this belongs to a previous attempt
      // and must not be read as the verdict on this one.
      setLink({ ...body, store: storeName, storeId, mintedAt: Date.now() })
      // The next thing anyone does with this link is paste it into the
      // store's browser window, so copy it now rather than make them
      // select a 300-character URL by hand. Deferred one frame so the
      // fallback path can find the input it selects from.
      await new Promise(r => requestAnimationFrame(() => r(null)))
      setCopied(await copyText(body.url))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  /** One row per (store, marketplace). A store advertising on two
   *  marketplaces is two rows — an Ads profile is per marketplace. */
  const byStore = stores.reduce<Record<string, AdsStoreRow[]>>((acc, row) => {
    (acc[row.local_id] ??= []).push(row)
    return acc
  }, {})

  return (
    /* A card like every other integration, so the panel reads as one
       family of sections rather than loose text on the page. */
    <div
      data-testid="ads-card"
      className="bg-white rounded-lg border border-gray-200 p-4 space-y-6"
    >
      <section className="space-y-3">
        {/* The heading stays pure text: the docs icon sits beside it,
            so the heading's accessible name (what tests and screen
            readers see) is just the card's title. */}
        <div className="flex items-center gap-1 mb-1">
          <h3 className="font-semibold">{t('ads.title')}</h3>
          <DocsIconButton topic="adsApiPage" />
        </div>
        <p className="text-xs text-gray-500">{t('ads.blurb')}</p>
        <ol
          data-testid="ads-steps"
          className="list-decimal space-y-1 pl-5 text-xs text-muted-foreground"
        >
          <li>{t('ads.step1')}</li>
          <li>{t('ads.step2')}</li>
          <li>{t('ads.step3')}</li>
        </ol>

      </section>

      {loaded && (
        <section className="space-y-2">
          <h4 className="text-sm font-medium text-gray-600">{t('ads.stores')}</h4>
          <div className="overflow-x-auto">
            <table className="w-full text-sm" data-testid="ads-stores">
              <tbody>
                {Object.entries(byStore).map(([localId, rows]) => {
                  const authorized = rows.filter(r => r.authorized)
                  // The cell states a fact — where the store advertises,
                  // or that it is not authorized — and nothing else; the
                  // recheck note below is where a failed authorization is
                  // explained.
                  return (
                    <tr key={localId} className="border-t">
                      <td className="py-2">{rows[0].name}</td>
                      <td className="py-2 text-xs text-muted-foreground">
                        {authorized.length
                          ? authorized.map(r => r.marketplace).join(' · ')
                          : t('ads.notAuthorized')}
                      </td>
                      <td className="space-x-2 whitespace-nowrap py-2 text-right">
                        {authorized.length > 0 && (
                          <button
                            data-testid={`ads-unbind-${localId}`}
                            disabled={busy}
                            onClick={() => setUnbinding({ id: localId, name: rows[0].name, purge: false })}
                            className="rounded border border-red-300 px-2 py-1 text-xs text-red-600 hover:border-red-500 hover:bg-red-50 hover:text-red-700 cursor-pointer transition-colors disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {t('ads.unbind')}
                          </button>
                        )}
                        <button
                          data-testid={`ads-authorize-${localId}`}
                          disabled={busy}
                          onClick={() => authorize(localId, rows[0].name)}
                          className="rounded border px-2 py-1 text-xs hover:border-indigo-500 hover:bg-indigo-50 hover:text-indigo-700 cursor-pointer transition-colors disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          {authorized.length ? t('ads.reauthorize') : t('ads.authorize')}
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {unbinding && (
        <section data-testid="ads-unbind-confirm" className="space-y-2 rounded border border-red-300 p-3">
          <h4 className="text-sm font-semibold">{t('ads.unbindTitle', { store: unbinding.name })}</h4>
          <p className="text-xs">{t('ads.unbindExplain')}</p>
          <label className="flex items-center gap-2 text-xs">
            <input
              data-testid="ads-unbind-purge"
              type="checkbox"
              checked={unbinding.purge}
              onChange={e => setUnbinding({ ...unbinding, purge: e.target.checked })}
            />
            {t('ads.unbindPurge')}
          </label>
          <div className="space-x-2">
            <button
              data-testid="ads-unbind-confirm-button"
              disabled={busy}
              onClick={unbind}
              className="rounded bg-red-600 px-3 py-1.5 text-xs text-white hover:bg-red-700 cursor-pointer transition-colors disabled:cursor-not-allowed disabled:opacity-50"
            >
              {t('ads.unbindConfirm')}
            </button>
            <button
              data-testid="ads-unbind-cancel"
              disabled={busy}
              onClick={() => setUnbinding(null)}
              className="rounded border px-3 py-1.5 text-xs hover:bg-gray-100 cursor-pointer transition-colors disabled:cursor-not-allowed disabled:opacity-50"
            >
              {t('ads.cancel')}
            </button>
          </div>
        </section>
      )}

      {link && (
        <section
          data-testid="ads-auth-link"
          className="space-y-2 rounded border p-3"
        >
          <h4 className="text-sm font-semibold">
            {t('ads.authorizeStore', { store: link.store })}
          </h4>
          <p className="text-xs">
            {link.open_in === 'ziniao'
              ? t('ads.openInZiniao')
              : t('ads.openHere')}
          </p>
          {/* Its own line, in red: a wrong-account authorization looks like
              a success and files another seller's spend under this store,
              so it must not read as a footnote. */}
          <p data-testid="ads-wrong-account" className="text-xs font-medium text-red-600">
            {link.open_in === 'ziniao'
              ? t('ads.wrongAccountZiniao')
              : t('ads.wrongAccountHere')}
          </p>
          <div className="flex gap-2">
            <input
              data-testid="ads-auth-url"
              readOnly
              className="min-w-0 flex-1 rounded border px-2 py-1 font-mono text-xs"
              value={link.url}
              onFocus={e => e.currentTarget.select()}
            />
            <button
              data-testid="ads-copy-url"
              onClick={async () => setCopied(await copyText(link.url))}
              className="shrink-0 cursor-pointer rounded bg-indigo-600 px-3 py-1 text-xs text-white transition-colors hover:bg-indigo-700"
            >
              {copied ? t('ads.copied') : t('ads.copy')}
            </button>
          </div>
          {copied && (
            <p data-testid="ads-copied-note" className="text-xs text-green-700">
              {t('ads.copiedNote')}
            </p>
          )}
          <p className="text-xs text-muted-foreground">
            {t('ads.linkExpires', { minutes: Math.round(link.expires_in / 60) })}
          </p>
          {/* Ziniao blocks the consent page's domain until it is
              allowlisted; the docs say how to get that done. */}
          {link.open_in === 'ziniao' && (
            <p data-testid="ads-ziniao-blocked" className="flex flex-wrap items-center gap-x-1 text-xs text-muted-foreground">
              {t('ads.ziniaoBlocked')}
              <DocsHelpLink topic="adsZiniaoBlocked" />
            </p>
          )}
          <button
            data-testid="ads-recheck"
            disabled={busy}
            onClick={confirmAuthorized}
            className="rounded bg-indigo-600 px-3 py-1.5 text-xs text-white hover:bg-indigo-700 cursor-pointer transition-colors disabled:cursor-not-allowed disabled:opacity-50"
          >
            {busy ? t('ads.checking') : t('ads.recheck')}
          </button>
          {checkNote && (
            <div className="space-y-1">
              <p data-testid="ads-check-note" className="text-xs font-medium text-red-600">
                {t(`ads.${checkNote}`)}
              </p>
              {checkNote === 'notYetAuthorized' && <DocsHelpLink topic="adsNotYetAuthorized" />}
            </div>
          )}
        </section>
      )}

      {error && (
        <div>
          <p className="text-xs text-destructive">{error}</p>
          {/* The service unreachable from this machine (app/ads_client.py) */}
          {error.includes('Could not reach the ads service') && <DocsHelpLink topic="adsServiceUnreachable" />}
        </div>
      )}
      {message && <p data-testid="ads-message" className="text-xs font-medium text-green-700">{message}</p>}
    </div>
  )
}
