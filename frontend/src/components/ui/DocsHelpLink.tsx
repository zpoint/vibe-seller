import { useTranslation } from 'react-i18next'
import { docsHelpUrl, type DocsHelpTopic } from '../../lib/docsHelp'
import type { VendorDocsLink } from '../../types'
import { Tooltip } from './Tooltip'

/**
 * "How to fix this ↗": opens the docs section for a failure the page is
 * showing, in the UI's language. Every in-app error that the docs
 * explain carries one, next to the error text. Links come either from
 * the shared topic table (lib/docsHelp.ts) or — for browser vendors —
 * from the vendor's spec (``urls``), so a vendor's docs links are
 * declared with the vendor, not in a shared map.
 */
export function DocsHelpLink({ topic, urls, label, className = '' }: {
  topic?: DocsHelpTopic
  urls?: VendorDocsLink
  label?: string
  className?: string
}) {
  const { t, i18n } = useTranslation()
  const zh = (i18n.language || 'en').startsWith('zh')
  const href = urls ? (zh ? urls.zh : urls.en)
    : topic ? docsHelpUrl(topic, i18n.language)
    : ''
  if (!href) return null
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      data-testid="docs-help-link"
      data-topic={urls ? urls.topic : topic}
      className={`inline-flex shrink-0 items-center gap-0.5 whitespace-nowrap text-xs font-medium text-indigo-600 underline underline-offset-2 hover:text-indigo-800 ${className}`}
    >
      {label ?? t('common.docsHelp')}
      <svg aria-hidden="true" className="w-3 h-3" viewBox="0 0 20 20" fill="currentColor">
        <path d="M11 3a1 1 0 100 2h2.586l-6.293 6.293a1 1 0 101.414 1.414L15 6.414V9a1 1 0 102 0V4a1 1 0 00-1-1h-5z" />
        <path d="M5 5a2 2 0 00-2 2v8a2 2 0 002 2h8a2 2 0 002-2v-3a1 1 0 10-2 0v3H5V7h3a1 1 0 000-2H5z" />
      </svg>
    </a>
  )
}

/** The top-nav action-button look (Sidebar's docs / settings icons):
 *  a quiet gray square that gains a background and darkens on hover.
 *  Duplicated from Sidebar's TOP_NAV_ACTION_CLASS rather than shared,
 *  because Sidebar styles icon buttons for the top bar and this one
 *  for card titles — if they drift apart, that is by design. */
const ICON_BUTTON_CLASS =
  'inline-flex h-6 w-6 items-center justify-center rounded-md text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-1'

/**
 * The icon-button twin of DocsHelpLink: the docs jump beside an
 * integration card's title (Settings → Integrations), styled like the
 * homepage top-nav docs icon. Opens the topic's docs page, in the
 * UI's language, in a new tab.
 */
export function DocsIconButton({ topic, className = '' }: {
  topic: DocsHelpTopic
  className?: string
}) {
  const { t, i18n } = useTranslation()
  return (
    <Tooltip label={t('common.openDocs')}>
      <a
        href={docsHelpUrl(topic, i18n.language)}
        target="_blank"
        rel="noopener noreferrer"
        data-testid="docs-icon-button"
        data-topic={topic}
        aria-label={t('common.openDocs')}
        className={`${ICON_BUTTON_CLASS} ${className}`}
      >
        <svg aria-hidden="true" className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8.228 9c.549-1.165 2.03-2 3.772-2 2.21 0 4 1.343 4 3 0 1.4-1.278 2.575-3.006 2.907-.542.104-.992.54-.992 1.093m0 3h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>
      </a>
    </Tooltip>
  )
}
