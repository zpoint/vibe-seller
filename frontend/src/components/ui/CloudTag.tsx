import { useTranslation } from 'react-i18next'
import { Tooltip } from './Tooltip'

/**
 * Beside a card's title: the feature is a service Vibe Seller hosts, not
 * something running on this computer. The tooltip says so in words.
 */
export function CloudTag() {
  const { t } = useTranslation()
  return (
    <Tooltip label={t('common.cloudTagHint')}>
      <span
        tabIndex={0}
        data-testid="cloud-tag"
        className="inline-flex h-5 cursor-default items-center gap-1 rounded-full bg-indigo-50 px-2 text-[11px] font-medium leading-none text-indigo-700"
      >
        <svg aria-hidden="true" className="h-3 w-3" viewBox="0 0 20 20" fill="currentColor">
          <path d="M5.5 16a3.5 3.5 0 01-.369-6.98 4 4 0 117.753-1.977A4.5 4.5 0 1113.5 16h-8z" />
        </svg>
        {t('common.cloudTag')}
      </span>
    </Tooltip>
  )
}
