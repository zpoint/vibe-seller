import { useTranslation } from 'react-i18next'
import { docsHelpUrl } from '../../lib/docsHelp'
import { requestNewTask } from '../../lib/adsAuth'
import { sendEvent } from '../../lib/telemetry'
import { FrontendEvent } from '../../lib/telemetryEvents'

/** What follows a successful authorization — every one, a renewal too:
 *  a first task that answers at once (it reads the store's ad structure,
 *  which the first sync writes before any report, and Amazon's own
 *  targeting suggestions), the guide, or close to go on with other
 *  stores. */
export function AdsAuthorizedDialog({
  storeId,
  store,
  markets,
  onClose,
}: {
  storeId: string
  store: string
  markets: string
  onClose: () => void
}) {
  const { t, i18n } = useTranslation()
  const guide = docsHelpUrl('adsAfterAuthorizing', i18n.language)
  const choose = (choice: 'create_task' | 'guide' | 'close') =>
    sendEvent(FrontendEvent.ADS_AUTHORIZED_DIALOG_CHOICE, { choice })
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-gray-900/30 pt-40">
      <div
        role="dialog"
        aria-label={t('ads.done.title')}
        data-testid="ads-authorized-dialog"
        className="w-[420px] space-y-3 rounded-lg bg-white p-5 shadow-xl"
      >
        <h4 className="text-base font-semibold">{t('ads.done.title')}</h4>
        <p className="text-sm text-gray-700">{t('ads.done.body', { store, markets })}</p>
        <div className="flex items-center gap-2 pt-1">
          <button
            type="button"
            data-testid="ads-authorized-create-task"
            onClick={() => {
              choose('create_task')
              requestNewTask({ storeId, prompt: t('ads.done.samplePrompt', { store }) })
              onClose()
            }}
            className="rounded bg-indigo-600 px-3 py-1.5 text-sm text-white hover:bg-indigo-700"
          >
            {t('ads.done.createTask')}
          </button>
          <a
            href={guide}
            target="_blank"
            rel="noopener noreferrer"
            data-testid="ads-authorized-guide"
            onClick={() => choose('guide')}
            className="rounded border border-gray-300 px-3 py-1.5 text-sm text-gray-700 hover:bg-gray-50"
          >
            {t('ads.done.guide')} ↗
          </a>
          <button
            type="button"
            data-testid="ads-authorized-close"
            onClick={() => {
              choose('close')
              onClose()
            }}
            className="ml-auto text-sm text-gray-500 hover:text-gray-700"
          >
            {t('ads.done.close')}
          </button>
        </div>
      </div>
    </div>
  )
}
