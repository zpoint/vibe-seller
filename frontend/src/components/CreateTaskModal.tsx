import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { PendingFile, Store } from '../types'
import { AttachmentPicker } from './AttachmentPicker'
import { useAttachmentPicker } from '../hooks/useAttachmentPicker'

interface CreateTaskModalProps {
  showAllTasks: boolean
  storeName: string | undefined
  selectedStore: Store | null
  /** What the prompt starts with — a suggested first task (the Amazon
   *  Ads panel's "create an ads task" after an authorization). */
  initialPrompt?: string
  onClose: () => void
  /** One prompt box: `title` is always '' and the server derives it
   *  from `description` (app/task_title.py). */
  onSubmit: (title: string, description: string, files: PendingFile[], platform?: string, country?: string) => Promise<void>
}

export function CreateTaskModal({ showAllTasks, storeName, selectedStore, initialPrompt, onClose, onSubmit }: CreateTaskModalProps) {
  const { t } = useTranslation()
  const [modalPrompt, setModalPrompt] = useState(initialPrompt ?? '')
  const [modalCreating, setModalCreating] = useState(false)
  const [selectedPlatform, setSelectedPlatform] = useState('')
  const [selectedCountry, setSelectedCountry] = useState('')
  const picker = useAttachmentPicker()
  const modalFiles = picker.files

  const handleClose = () => {
    picker.revokeAll()
    onClose()
  }

  const handleSubmit = async () => {
    if (!modalPrompt.trim() || modalCreating) return
    setModalCreating(true)
    try {
      await onSubmit('', modalPrompt.trim(), modalFiles, selectedPlatform || undefined, selectedCountry || undefined)
      handleClose()
    } finally {
      setModalCreating(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-black/40"
      onClick={(e) => { if (e.target === e.currentTarget) handleClose() }}
      onDragOver={picker.dialogDropProps.onDragOver}
      onDrop={picker.dialogDropProps.onDrop}
    >
      <div className="bg-white rounded-t-2xl sm:rounded-xl shadow-2xl w-full sm:max-w-lg sm:mx-4 max-h-[92vh] overflow-y-auto" onClick={e => e.stopPropagation()}>
        <div className="px-6 py-4 border-b border-gray-200">
          <h3 className="text-lg font-semibold">
            {showAllTasks ? t('tasks.newTask') : t('tasks.newTaskFor', { storeName })}
          </h3>
          <p className="text-sm text-gray-500 mt-0.5">
            {t('tasks.newTaskSubtitle')}
          </p>
        </div>
        <div className="px-6 py-4 space-y-4">
          <div>
            <label htmlFor="task-prompt" className="sr-only">{t('tasks.promptLabel')}</label>
            <textarea
              id="task-prompt"
              value={modalPrompt}
              onChange={e => setModalPrompt(e.target.value)}
              onKeyDown={e => {
                if (e.key === 'Escape') handleClose()
                // Enter is a newline (prompts are multi-line);
                // Ctrl/Cmd+Enter submits, as in chat-style agents.
                if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !e.nativeEvent.isComposing) {
                  e.preventDefault()
                  void handleSubmit()
                }
              }}
              placeholder={showAllTasks ? t('tasks.promptPlaceholderAll') : t('tasks.promptPlaceholderStore')}
              rows={6}
              className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:border-transparent resize-y min-h-[8rem]"
              autoFocus
            />
            <p className="text-xs text-gray-400 mt-1">{t('tasks.promptHint')}</p>
          </div>
          {selectedStore && selectedStore.platform_countries && Object.keys(selectedStore.platform_countries).length > 0 && (
            <div className="flex gap-3">
              <div className="flex-1">
                <label className="block text-sm font-medium text-gray-700 mb-1">{t('stores.platform')} <span className="text-gray-400 font-normal">({t('common.optional')})</span></label>
                <select
                  value={selectedPlatform}
                  onChange={e => { setSelectedPlatform(e.target.value); setSelectedCountry('') }}
                  className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm bg-white"
                >
                  <option value="">{t('stores.anyPlatform')}</option>
                  {Object.keys(selectedStore.platform_countries).map(p => (
                    <option key={p} value={p}>{p}</option>
                  ))}
                </select>
              </div>
              {selectedPlatform && (selectedStore.platform_countries[selectedPlatform]?.length ?? 0) > 0 && (
                <div className="flex-1">
                  <label className="block text-sm font-medium text-gray-700 mb-1">{t('stores.country')} <span className="text-gray-400 font-normal">({t('common.optional')})</span></label>
                  <select
                    value={selectedCountry}
                    onChange={e => setSelectedCountry(e.target.value)}
                    className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm bg-white"
                  >
                    <option value="">{t('stores.anyCountry')}</option>
                    {selectedStore.platform_countries[selectedPlatform].map(c => (
                      <option key={c} value={c}>{c}</option>
                    ))}
                  </select>
                </div>
              )}
            </div>
          )}
          <AttachmentPicker picker={picker} />
        </div>
        <div className="px-6 py-4 border-t border-gray-200 flex justify-end gap-3">
          <button
            onClick={handleClose}
            className="px-4 py-2 text-sm text-gray-700 hover:text-gray-900 bg-gray-100 hover:bg-gray-200 rounded-lg transition-colors"
          >
            {t('common.cancel')}
          </button>
          <button
            onClick={handleSubmit}
            disabled={!modalPrompt.trim() || modalCreating}
            className="px-4 py-2 text-sm font-medium text-white bg-indigo-600 hover:bg-indigo-700 rounded-lg disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
          >
            {modalCreating ? t('common.loading') : showAllTasks ? t('common.create') : t('tasks.createAndRun')}
          </button>
        </div>
      </div>
    </div>
  )
}
