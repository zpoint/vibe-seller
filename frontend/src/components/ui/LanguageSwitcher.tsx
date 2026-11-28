import { useTranslation } from 'react-i18next'
import { saveLanguagePreference } from '../../i18n'
import { Tooltip } from './Tooltip'

export function LanguageSwitcher() {
  const { i18n, t } = useTranslation()
  const currentLang = i18n.language

  const toggleLanguage = () => {
    const newLang = currentLang === 'zh' ? 'en' : 'zh'
    i18n.changeLanguage(newLang)
    saveLanguagePreference(newLang)
  }

  return (
    <Tooltip label={t('language.title')}>
      <button
        type="button"
        onClick={toggleLanguage}
        className="inline-flex h-6 min-w-6 items-center justify-center whitespace-nowrap rounded-md bg-gray-100 px-2 text-xs font-medium text-gray-600 transition-colors hover:bg-gray-200 hover:text-gray-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-1"
      >
        {currentLang === 'zh' ? 'EN' : '中文'}
      </button>
    </Tooltip>
  )
}
