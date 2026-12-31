import { useTranslation } from 'react-i18next'
import { taskErrorHelp } from '../lib/docsHelp'
import { camelCase, vendorText } from '../lib/vendorText'
import { DocsHelpLink } from './ui/DocsHelpLink'
import { settingsLinkForCategory, settingsLinksIn } from '../lib/settingsLinks'
import type { SettingsTab } from '../views/SettingsView'
import { useIntegrationAttention } from '../hooks/useIntegrationAttention'
import type { BrowserVendor } from '../types'

/** The failed store-browser starts (app/browser/start_failure.py)
 *  that render as the card: NEEDS_HUMAN_LOGIN with its known fix, and
 *  the kinds with no known cause, which quote the client's reply. The
 *  taxonomy codes that name their own fix (kernel, plan, local API…)
 *  keep their sentence and docs link in the banner below. */
const BROWSER_START_CATEGORIES = new Set([
  'needs_human_login',
  'browser_start_failed',
  'browser_busy',
  'cdp_unreachable',
])

/** Why a task failed, under its header: the sentence for its error
 *  category (the raw error when it has none), the launcher download when
 *  WSL could not reach Ziniao, the docs section that says how to fix it
 *  when the docs have one, and — when the agent linked a Settings page
 *  (an expired workplace sign-in: #integrations) — a button to it.
 *
 *  When the task's store uses a REGISTRY vendor, the sentence speaks
 *  THAT vendor — the same vendor-first chain the settings vendor panel
 *  uses (lib/vendorText), so an API-key vendor never tells the user to
 *  add a saved login it does not have — and the help link goes to the
 *  vendor's own errors page when its spec declares one. Non-vendor
 *  stores (plain browsers, no store) keep the shared category text and
 *  link exactly as before.
 *
 *  A failed store-browser start (app/browser/start_failure.py) gets the
 *  same card for every backend: the shared sentence for its category
 *  names the store and the client ({{store}} / {{vendor}}), says what a
 *  person does, and quotes the client's own words ({{detail}}) when it
 *  gave no finer reason. */
export function TaskErrorNote({
  error,
  category,
  vendor,
  storeName,
  onOpenSettings,
}: {
  error: string
  category?: string | null
  vendor?: BrowserVendor | null
  storeName?: string | null
  onOpenSettings?: (tab: SettingsTab, anchor?: string) => void
}) {
  const { t, i18n } = useTranslation()
  const help = taskErrorHelp(category, error)
  const { text, links } = settingsLinksIn(error)
  const platforms = useIntegrationAttention()
  // Only a vendor with its own text namespace (a non-empty
  // i18n_prefix) makes the banner speak vendor-first. Plain browsers
  // and legacy backends sit in the registry without one — they keep
  // the shared category text and link exactly as before.
  const speakingVendor = vendor && vendor.i18n_prefix ? vendor : null
  // The vendor's display name in the UI's language — the {{vendor}}
  // slot of the shared browserVendor.* keys.
  const zh = (i18n.language || 'en').startsWith('zh')
  // Task context: the banner may only name what the task view offers
  // (「重试」), never a store-form button — and only a category the
  // vendor-start taxonomy covers resolves vendor-first at all, so an
  // AI-provider failure (billing, rate limit, …) keeps its generic
  // text and link.
  const vendorSentence = speakingVendor && category
    ? vendorText(
        t,
        speakingVendor,
        zh ? speakingVendor.display_name_zh : speakingVendor.display_name_en,
        camelCase(category),
        'task',
      )
    : ''
  const vendorName = vendor
    ? (zh ? vendor.display_name_zh : vendor.display_name_en)
    : t('tasks.browserClient')
  const sentence = vendorSentence || (category
    ? t(`tasks.error_${category}`, {
        defaultValue: text,
        vendor: vendorName,
        store: storeName ?? '',
        // model_cannot_see_images: the error names the model in backticks.
        model: /`([^`]+)`/.exec(error)?.[1] ?? '',
        // The error text without its stable [CODE] prefix.
        detail: error.replace(/^\[[A-Z_]+\]\s*/, ''),
      })
    : text)
  // The vendor's own errors page goes with the vendor's own sentence —
  // a vendor store's billing failure keeps the billing doc link.
  const vendorDocs = vendorSentence ? speakingVendor?.docs.errors : undefined
  // The agent may say "re-authorize" in prose without writing the link.
  // Offer it only for an enabled platform the server says is expired,
  // and only when this error names that platform and says it expired.
  const named = /expired|过期/i.test(error) ? platforms.find(item => {
    const names = item.title.split(/[()/]/).map(n => n.trim()).filter(n => n.length > 1)
    return names.some(name => error.toLowerCase().includes(name.toLowerCase()))
  }) : undefined
  if (named && !links.some(link => link.anchor === `cli-${named.key}`)) {
    links.push({ label: t('integrationBanner.action'), tab: 'integrations', anchor: `cli-${named.key}` })
  }
  // The category's own Settings button — the same indigo button the
  // expired-sign-in pattern renders (e.g. "Set up AI →" for a native
  // Claude run with no usable credential), keyed by the STABLE
  // category, never matched out of the error text.
  const categoryLink = settingsLinkForCategory(category)
  if (
    categoryLink &&
    !links.some(
      link =>
        link.tab === categoryLink.tab && link.anchor === categoryLink.anchor
    )
  ) {
    links.push({
      tab: categoryLink.tab,
      anchor: categoryLink.anchor,
      label: t(categoryLink.labelKey),
    })
  }
  const trailing = (
    <>
      {onOpenSettings && links.map(link => (
        <button
          key={`${link.tab}${link.anchor ?? ''}`}
          type="button"
          onClick={() => onOpenSettings(link.tab, link.anchor)}
          data-testid={`task-error-settings-${link.tab}`}
          className="ml-2 inline-flex items-center gap-1 px-2 py-0.5 bg-indigo-600 text-white rounded text-xs hover:bg-indigo-700"
        >
          {link.label}
          <span aria-hidden="true">→</span>
        </button>
      ))}
      {error.includes('/api/ziniao/launcher') && (
        <a href="/api/ziniao/launcher" download className="ml-2 inline-block px-2 py-0.5 bg-indigo-600 text-white rounded text-xs hover:bg-indigo-700">{t('settings.ziniaoDownloadLauncher')}</a>
      )}
      {vendorDocs
        ? <DocsHelpLink urls={vendorDocs} className="ml-2" />
        : help && <DocsHelpLink topic={help} className="ml-2" />}
    </>
  )
  if (category && BROWSER_START_CATEGORIES.has(category)) {
    // One card for every failed store-browser start, whatever the
    // backend: the store and client as data, then either the known fix
    // (turn the login check off) or "cause unknown" with the client's own
    // reply and the docs section listing the real cases.
    const known = category === 'needs_human_login'
    return (
      <div
        data-testid="task-error"
        data-kind={category}
        className="mt-2 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700"
      >
        <div className="font-semibold text-red-800">
          {known
            ? t('tasks.browserStartCard.title_needs_human_login', { vendor: vendorName })
            : t('tasks.browserStartCard.title_unknown')}
        </div>
        <div className="mt-0.5 text-xs text-red-500">
          {t('tasks.browserStartCard.meta', { store: storeName ?? '', vendor: vendorName })}
        </div>
        <div className="mt-2 whitespace-pre-line">
          {known
            ? t('tasks.error_needs_human_login', { vendor: vendorName })
            : t('tasks.browserStartCard.unknown_body', {
                vendor: vendorName,
                detail: error.replace(/^\[[A-Z_]+\]\s*/, ''),
              })}
          <DocsHelpLink
            topic={known ? 'ziniaoTwoStepVerification' : 'browserStartFailed'}
            className="ml-2"
          />
        </div>
      </div>
    )
  }
  return (
    <div data-testid="task-error" className="mt-2 text-sm text-red-600 bg-red-50 px-3 py-2 rounded whitespace-pre-line">
      {named
        ? t('integrationBanner.taskError', {
            name: t(`integrations.cli.platform.${named.key}`, { defaultValue: named.title }),
          })
        : sentence}
      {trailing}
    </div>
  )
}
