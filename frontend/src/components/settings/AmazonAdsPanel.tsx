import { Fragment, useState, useEffect, useRef, useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api'
import { LONG_TIMEOUT_MS } from '../../lib/requestDeadline'
import { DocsHelpLink, DocsIconButton } from '../ui/DocsHelpLink'
import { docsHelpUrl } from '../../lib/docsHelp'
import { ADS_WORKSPACE_INTRO_TOPIC } from '../../lib/adsWorkspace'
import { sendEvent } from '../../lib/telemetry'
import { FrontendEvent } from '../../lib/telemetryEvents'
import {
  ADS_AUTH_EVENT,
  ADS_CONSENT_EVENT,
  adsStoreAnchor,
  type AdsAuthInfo,
} from '../../lib/adsAuth'
import { AdsAuthStatus } from './AdsAuthStatus'
import { AdsAuthorizedDialog } from './AdsAuthorizedDialog'
import { Toast } from '../ui'
import { useAdsWorkspaceLink } from '../../hooks/useAdsWorkspaceLink'
import { useAdsWorkspaceAvailable } from '../../hooks/useAdsWorkspaceAvailable'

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
  /** The grant's life (services that report it): when it was given,
   *  when Amazon ends it, and whether Amazon already refused it. */
  authorized_at?: string | null
  expires_at?: string | null
  lapsed?: { reason: string; at: string } | null
}

interface StoresAnswer {
  stores: AdsStoreRow[]
  /** Each store's state, derived by the server (app/ads_auth_state.py). */
  auth?: Record<string, AdsAuthInfo>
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

/** Where the store's consent tab is, as the server reads it (or why it
 *  could not open one). `returned` says nothing: the outcome is the
 *  service's to report, and the panel shows it when it does. */
type TabStatus = 'idle' | 'opening' | 'opened' | 'login' | 'consent' | 'returned' | 'closed' | 'failed'

interface Link extends AuthUrlResponse {
  store: string
  storeId: string
  mintedAt: number
  /** The store was authorized before this link: its consent is a
   *  renewal, which only a consent stamped after the link proves. */
  wasAuthorized: boolean
}

type Outcome =
  | { kind: 'bound'; markets: string[] }
  | { kind: 'failed'; note: 'noAdPermission' | 'consentFailed' }
  | null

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

/** How the consent of *link* ended, from the service's rows, or null
 *  while nothing says it did.
 *
 *  A consent stamped after the link decides. Without one, authorized
 *  marketplaces count only for a store that was not authorized before
 *  the link — a renewal's store is authorized all along — except on a
 *  service that does not report the grant's dates, where the old rule
 *  (and a person's click) is all there is (`trustAuthorized`). */
function outcomeOf(rows: AdsStoreRow[], link: Link, trustAuthorized: boolean): Outcome {
  const storeRows = rows.filter(r => r.local_id === link.storeId)
  const markets = storeRows
    .filter(r => r.authorized)
    .map(r => r.marketplace)
    .filter((m): m is string => Boolean(m))
    .sort()
  const consent = consentAfter(storeRows, link.mintedAt)
  if (consent?.result === 'bound' && markets.length) return { kind: 'bound', markets }
  if (consent?.result === 'no_profiles') return { kind: 'failed', note: 'noAdPermission' }
  if (consent?.result === 'failed') return { kind: 'failed', note: 'consentFailed' }
  const reportsDates = storeRows.some(r => 'authorized_at' in r)
  if (markets.length && (!link.wasAuthorized || (trustAuthorized && !reportsDates))) {
    return { kind: 'bound', markets }
  }
  return null
}

/** The store check under way, shared by every mounted panel. Opening
 *  the settings, switching away and back, and the "I've authorized it"
 *  recheck each asked for its own check; calls that overlap now join the
 *  one already running instead of sending another. */
let storeCheck: Promise<StoresAnswer> | null = null

function checkStores(): Promise<StoresAnswer> {
  if (!storeCheck) {
    storeCheck = (api.post('/api/ads/stores/sync', {}, { timeoutMs: LONG_TIMEOUT_MS }) as Promise<StoresAnswer>)
      .finally(() => { storeCheck = null })
  }
  return storeCheck
}

export function AmazonAdsPanel() {
  const { t, i18n } = useTranslation()
  const [stores, setStores] = useState<AdsStoreRow[]>([])
  const [auth, setAuth] = useState<Record<string, AdsAuthInfo>>({})
  const [loaded, setLoaded] = useState(false)
  /** The store whose authorization is about to be withdrawn, and whether
   *  its history goes too. Asked in place: withdrawing is a click away
   *  from authorizing, and must not happen on a misclick. */
  const [unbinding, setUnbinding] = useState<{ id: string; name: string; purge: boolean } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [link, setLink] = useState<Link | null>(null)
  const linkRef = useRef<Link | null>(null)
  useEffect(() => { linkRef.current = link }, [link])
  const [copied, setCopied] = useState(false)
  const [tab, setTab] = useState<TabStatus>('idle')
  /** A consent that ended without binding: said under the table, and the
   *  store's own button starts again. */
  const [failed, setFailed] = useState<{ storeId: string; note: 'noAdPermission' | 'consentFailed' } | null>(null)
  const [done, setDone] = useState<{ storeId: string; store: string; markets: string } | null>(null)
  /** The ads workspace button is always shown: it opens the workspace
   *  once the installation has had an authorized store, and the
   *  introduction page before that (ADS_WORKSPACE_INTRO_TOPIC). */
  const adsWorkspace = useAdsWorkspaceLink()
  const adsWorkspaceAvailable = useAdsWorkspaceAvailable()
  const openWorkspaceIntro = () => {
    const url = docsHelpUrl(ADS_WORKSPACE_INTRO_TOPIC, i18n.language)
    window.open(url, '_blank', 'noopener,noreferrer')
  }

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

  const refresh = useCallback(async (): Promise<AdsStoreRow[] | null> => {
    setError(null)
    try {
      // Nothing to configure: the first sync registers this installation
      // with the service, and a store's owner authorizes it from its row.
      const body = await checkStores()
      const rows = body.stores ?? []
      setStores(rows)
      setAuth(body.auth ?? {})
      return rows
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setLoaded(true)
    }
    return null
  }, [])

  /** The consent ended: close the link and say how. Success opens the
   *  dialog that offers a first task — after every authorization. */
  const settle = useCallback((outcome: NonNullable<Outcome>, current: Link) => {
    setLink(null)
    setTab('idle')
    if (outcome.kind === 'bound') {
      const markets = outcome.markets.join(' · ')
      setFailed(null)
      setMessage(t('ads.authorizedDone', { store: current.store, markets }))
      setDone({ storeId: current.storeId, store: current.store, markets })
    } else {
      setFailed({ storeId: current.storeId, note: outcome.note })
    }
  }, [t])

  /** "I've authorized it": look now, and say what we found. When the
   *  service says why a finished consent did not bind, that reason is
   *  the report: "go finish the consent" sends a user who did finish it
   *  into a loop. Whatever the recheck has to say — not completed, or
   *  why it failed — is said in the panel's own failure red, like the
   *  wrong-account warning above. */
  const [checkNote, setCheckNote] = useState<'notYetAuthorized' | null>(null)
  const confirmAuthorized = async () => {
    const current = link
    if (!current) return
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
      const outcome = outcomeOf(rows, current, true)
      const result: LastConsent['result'] | 'not_yet_authorized' =
        outcome?.kind === 'bound' ? 'bound'
        : outcome?.note === 'noAdPermission' ? 'no_profiles'
        : outcome?.note === 'consentFailed' ? 'failed'
        : 'not_yet_authorized'
      if (outcome) settle(outcome, current)
      else setCheckNote('notYetAuthorized')
      sendEvent(FrontendEvent.ADS_STORE_BIND_RECHECKED, {
        ...(current.attempt_id ? { attempt_id: current.attempt_id } : {}),
        result,
        open_in: current.open_in,
      })
    } finally {
      setBusy(false)
    }
  }

  /** The silent look: the server watches every open consent and tells
   *  the page when something changed; the page also looks again when it
   *  gets focus back (its owner returning from the store's browser). A
   *  look that finds nothing changes nothing on screen. */
  useEffect(() => {
    const look = async () => {
      const rows = await refresh()
      const current = linkRef.current
      if (!rows || !current) return
      const outcome = outcomeOf(rows, current, false)
      if (outcome) settle(outcome, current)
    }
    const onConsent = (e: Event) => {
      const detail = (e as CustomEvent<{ store_id?: string; status?: TabStatus }>).detail
      if (detail?.store_id && detail.store_id === linkRef.current?.storeId && detail.status) {
        setTab(detail.status)
      }
    }
    const onFocus = () => { if (linkRef.current) look() }
    window.addEventListener(ADS_AUTH_EVENT, look)
    window.addEventListener(ADS_CONSENT_EVENT, onConsent)
    window.addEventListener('focus', onFocus)
    return () => {
      window.removeEventListener(ADS_AUTH_EVENT, look)
      window.removeEventListener(ADS_CONSENT_EVENT, onConsent)
      window.removeEventListener('focus', onFocus)
    }
  }, [refresh, settle])

  useEffect(() => { refresh() }, [refresh])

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

  const authorize = useCallback(async (storeId: string, storeName: string) => {
    setBusy(true); setError(null); setLink(null); setCopied(false); setCheckNote(null); setMessage(null)
    setFailed(null); setTab('idle')
    const wasAuthorized = stores.some(r => r.local_id === storeId && r.authorized)
    try {
      const body = (await api.get(
        `/api/ads/stores/${storeId}/auth-url`
      )) as AuthUrlResponse
      // When this link was minted, on this clock. A consent outcome the
      // service stamps earlier than this belongs to a previous attempt
      // and must not be read as the verdict on this one.
      setLink({ ...body, store: storeName, storeId, mintedAt: Date.now(), wasAuthorized })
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
  }, [stores])

  /** Open the waiting link in the store's own browser. A convenience:
   *  whatever happens, the copied link below stays the way in, and the
   *  outcome is still the service's to report. */
  const openBrowser = async () => {
    const current = link
    if (!current || tab === 'opening') return
    setTab('opening')
    try {
      await api.post(`/api/ads/stores/${current.storeId}/open-consent`, {}, { timeoutMs: LONG_TIMEOUT_MS })
      setTab(prev => (prev === 'opening' ? 'opened' : prev))
      sendEvent(FrontendEvent.ADS_CONSENT_BROWSER_CLICKED, { ok: true, open_in: current.open_in })
    } catch {
      setTab('failed')
      sendEvent(FrontendEvent.ADS_CONSENT_BROWSER_CLICKED, { ok: false, open_in: current.open_in })
    }
  }

  /** Settings opened at a store's row (the bar at the top of the app,
   *  an ad task's note) starts that store's authorization. */
  const started = useRef<string | null>(null)
  useEffect(() => {
    if (!loaded) return
    const startFromHash = () => {
      const prefix = '#ads-store-'
      const hash = window.location.hash
      if (!hash.startsWith(prefix)) return
      const storeId = decodeURIComponent(hash.slice(prefix.length))
      if (started.current === storeId) return
      const row = stores.find(r => r.local_id === storeId)
      if (!row) return
      started.current = storeId
      authorize(storeId, row.name)
    }
    startFromHash()
    window.addEventListener('hashchange', startFromHash)
    return () => window.removeEventListener('hashchange', startFromHash)
  }, [loaded, stores, authorize])

  /** One row per (store, marketplace). A store advertising on two
   *  marketplaces is two rows — an Ads profile is per marketplace. */
  const byStore = stores.reduce<Record<string, AdsStoreRow[]>>((acc, row) => {
    (acc[row.local_id] ??= []).push(row)
    return acc
  }, {})

  /** The authorization in progress, shown right under its store's row. */
  const linkSection = (link: Link) => (
      <section
        data-testid="ads-auth-link"
        className="space-y-2 rounded border p-3"
      >
        <h4 className="text-sm font-semibold">
          {t('ads.authorizeStore', { store: link.store })}
        </h4>
        {/* The one new step: open the link in the store's own browser.
            Everything below it is the copied-link path, unchanged. */}
        <div>
          <button
            data-testid="ads-open-browser"
            disabled={tab === 'opening'}
            onClick={openBrowser}
            className={
              tab === 'idle'
                ? 'rounded bg-indigo-600 px-3 py-1.5 text-xs text-white hover:bg-indigo-700 cursor-pointer transition-colors disabled:cursor-not-allowed disabled:opacity-50'
                : 'rounded border border-indigo-600 bg-white px-3 py-1.5 text-xs text-indigo-600 hover:bg-indigo-50 cursor-pointer transition-colors disabled:cursor-not-allowed disabled:opacity-50'
            }
          >
            {openLabel}
          </button>
        </div>
        {tabLine && (
          <p
            data-testid="ads-tab-status"
            data-status={tab}
            className={
              tab === 'failed'
                ? 'rounded border border-amber-200 bg-amber-50 px-2 py-1 text-xs text-amber-900'
                : 'rounded border border-sky-200 bg-sky-50 px-2 py-1 text-xs text-sky-900'
            }
          >
            {tabLine}
          </p>
        )}
        {!copied && (
          <p className="text-xs">
            {link.open_in === 'ziniao'
              ? t('ads.openInZiniao')
              : t('ads.openHere')}
          </p>
        )}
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
            <DocsHelpLink topic="adsNotYetAuthorized" />
          </div>
        )}
      </section>
  )

  const tabLine =
    tab === 'opening' ? t('ads.tab.opening')
    : tab === 'opened' || tab === 'login' || tab === 'consent' ? t('ads.tab.opened')
    : tab === 'closed' ? t('ads.tab.closed')
    : tab === 'failed' ? t('ads.tab.failed')
    : ''
  const openLabel =
    tab === 'opening' ? t('ads.openingBrowser')
    : tab === 'failed' ? t('ads.retryOpen')
    : tab === 'idle' ? t('ads.openBrowser')
    : t('ads.reopenBrowser')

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
        {/* Quiet entry, matching the sidebar's icon + text item and the
            card's outline buttons; the "?" right after it links the
            workspace docs section. */}
        <div className="flex items-center gap-1">
          <button
            data-testid="ads-open-workspace"
            disabled={adsWorkspaceAvailable && adsWorkspace.busy}
            onClick={adsWorkspaceAvailable ? adsWorkspace.open : openWorkspaceIntro}
            className="inline-flex items-center gap-1.5 rounded border px-2.5 py-1.5 text-xs font-medium text-gray-700 hover:border-indigo-500 hover:bg-indigo-50 hover:text-indigo-700 cursor-pointer transition-colors disabled:cursor-not-allowed disabled:opacity-50"
          >
            <svg aria-hidden="true" className="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z" /></svg>
            {adsWorkspaceAvailable && adsWorkspace.busy
              ? t('ads.openingWorkspace')
              : t('ads.openWorkspace')}
          </button>
          <DocsIconButton topic="adsWorkspace" />
        </div>

      </section>

      {loaded && (
        <section className="space-y-2">
          <h4 className="text-sm font-medium text-gray-600">{t('ads.stores')}</h4>
          <div className="overflow-x-auto">
            <table className="w-full text-sm" data-testid="ads-stores">
              <tbody>
                {Object.entries(byStore).map(([localId, rows]) => {
                  const authorized = rows.filter(r => r.authorized)
                  const info = auth[localId]
                  const lapsed = info?.state === 'expired' || info?.state === 'revoked'
                  // Where the store advertises: its authorized
                  // marketplaces, or — once Amazon refused the grant —
                  // the ones it had, struck through.
                  const markets = (authorized.length ? authorized : lapsed ? rows : [])
                    .map(r => r.marketplace)
                    .filter(Boolean)
                  const urgent = info?.state === 'expiring' || lapsed
                  return (
                    <Fragment key={localId}>
                    <tr id={adsStoreAnchor(localId)} className="border-t align-top">
                      <td className="py-2">{rows[0].name}</td>
                      <td
                        data-testid={`ads-markets-${localId}`}
                        className={`py-2 text-xs ${lapsed ? 'text-gray-400 line-through' : 'text-muted-foreground'}`}
                      >
                        {markets.length ? markets.join(' · ') : authorized.length ? '' : '—'}
                      </td>
                      <td className="py-2">
                        <AdsAuthStatus storeId={localId} info={info ?? (authorized.length ? { state: 'ok', authorized_at: null, expires_at: null, days_left: null, lapsed_at: null } : undefined)} />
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
                          className={
                            urgent
                              ? 'rounded border border-indigo-600 bg-indigo-600 px-2 py-1 text-xs text-white hover:bg-indigo-700 cursor-pointer transition-colors disabled:cursor-not-allowed disabled:opacity-50'
                              : 'rounded border px-2 py-1 text-xs hover:border-indigo-500 hover:bg-indigo-50 hover:text-indigo-700 cursor-pointer transition-colors disabled:cursor-not-allowed disabled:opacity-50'
                          }
                        >
                          {authorized.length || lapsed ? t('ads.reauthorize') : t('ads.authorize')}
                        </button>
                      </td>
                    </tr>
                    {link?.storeId === localId && (
                      <tr>
                        <td colSpan={4} className="pb-3">{linkSection(link)}</td>
                      </tr>
                    )}
                    {failed?.storeId === localId && (
                      <tr>
                        <td colSpan={4} className="pb-2">
                          <p data-testid="ads-check-note" className="text-xs font-medium text-red-600">
                            {t(`ads.${failed.note}`)}
                          </p>
                        </td>
                      </tr>
                    )}
                    </Fragment>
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


      {error && (
        <div>
          <p className="text-xs text-destructive">{error}</p>
          {/* The service unreachable from this machine (app/ads_client.py) */}
          {error.includes('Could not reach the ads service') && <DocsHelpLink topic="adsServiceUnreachable" />}
        </div>
      )}
      {message && <p data-testid="ads-message" className="text-xs font-medium text-green-700">{message}</p>}
      {done && (
        <AdsAuthorizedDialog
          storeId={done.storeId}
          store={done.store}
          markets={done.markets}
          onClose={() => setDone(null)}
        />
      )}
      {adsWorkspace.error && (
        <Toast message={adsWorkspace.error} onClose={adsWorkspace.clearError} />
      )}
    </div>
  )
}
