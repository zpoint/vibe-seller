import { useTranslation } from 'react-i18next'
import { MobileMenuButton } from './MobileMenuButton'
import { DocsIconButton } from './ui/DocsHelpLink'

/** The Knowledge page header: the Files / AI-chat mode switch and the
 *  help icon that opens the knowledge docs page. */
export function WorkspaceModeHeader({ assistantActive, setAssistantActive, onOpenMenu }: {
  assistantActive: boolean
  setAssistantActive: (v: boolean) => void
  /** Set on mobile: opens the nav drawer. */
  onOpenMenu?: () => void
}) {
  const { t } = useTranslation()
  return (
    <div className="px-4 py-2.5 bg-white border-b border-gray-100 flex items-center justify-end gap-2">
      {onOpenMenu && (
        <MobileMenuButton onClick={onOpenMenu} label={t('common.menu', 'Menu')} className="mr-auto -ml-1" />
      )}
      <div className="inline-flex rounded-lg border border-gray-200 p-1 gap-1">
        <button
          onClick={() => setAssistantActive(false)}
          className={`px-4 py-1.5 rounded-md transition-colors flex flex-col items-center ${!assistantActive ? 'bg-gray-100 text-gray-800' : 'text-gray-400 hover:text-gray-600 hover:bg-gray-50'}`}
        >
          <span className="text-sm font-medium">{t('workspace.modeFiles')}</span>
          <span className="text-[10px] opacity-60">{t('workspace.modeFilesSub')}</span>
        </button>
        <button
          onClick={() => setAssistantActive(true)}
          className={`px-4 py-1.5 rounded-md transition-colors flex flex-col items-center ${assistantActive ? 'bg-indigo-50 text-indigo-600' : 'text-gray-400 hover:text-gray-600 hover:bg-gray-50'}`}
        >
          <span className="text-sm font-medium">{t('workspace.modeAI')}</span>
          <span className="text-[10px] opacity-60">{t('workspace.modeAISub')}</span>
        </button>
      </div>
      <DocsIconButton topic="knowledgePage" />
    </div>
  )
}
