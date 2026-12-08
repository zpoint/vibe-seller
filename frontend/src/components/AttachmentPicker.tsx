import { useRef, useState, type DragEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { dragHasFiles, type AttachmentPickerState } from '../hooks/useAttachmentPicker'
import { formatUploadLimit } from '../uploadLimits'
import { fileBadge } from '../lib/attachmentKind'

/** One chip of the attachment row: a thumbnail or the file's badge,
 *  its name, and an × to drop it. */
export function AttachmentChip({ name, preview, onRemove, href, testId }: {
  name: string
  preview?: string
  onRemove?: () => void
  /** Open the file (an attachment already on the server). */
  href?: string
  testId?: string
}) {
  const { t } = useTranslation()
  const label = <div className="text-xs text-gray-400 mt-0.5 w-16 truncate text-center">{name}</div>
  return (
    <div className="relative group" data-testid={testId}>
      {preview ? (
        <img src={preview} alt={name} className="w-16 h-16 object-cover rounded-lg border border-gray-200" />
      ) : (
        <div data-testid="attachment-file-chip" className="w-16 h-16 flex items-center justify-center rounded-lg border border-gray-200 bg-gray-50">
          <span className="text-xs font-semibold text-gray-500">{fileBadge(name)}</span>
        </div>
      )}
      {onRemove && (
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); onRemove() }}
          aria-label={`${t('common.remove')} ${name}`}
          className="absolute -top-1.5 -right-1.5 w-5 h-5 bg-red-500 text-white rounded-full text-xs flex items-center justify-center opacity-0 group-hover:opacity-100 transition-opacity"
        >
          x
        </button>
      )}
      {href ? (
        <a href={href} target="_blank" rel="noreferrer" onClick={e => e.stopPropagation()} className="block hover:underline" title={name}>
          {label}
        </a>
      ) : label}
    </div>
  )
}

/** The drop zone, the rejection list and the chips of a dialog's
 *  attachments. *before* are chips of files already attached (on the
 *  server), shown ahead of the new ones. */
export function AttachmentPicker({ picker, before }: { picker: AttachmentPickerState; before?: ReactNode }) {
  const { t } = useTranslation()
  const [dragOver, setDragOver] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const { files, rejected, addFiles, removeFile } = picker

  const handleDragOver = (e: DragEvent) => {
    if (!dragHasFiles(e)) return
    e.preventDefault()
    setDragOver(true)
  }
  const handleDragLeave = (e: DragEvent) => { e.preventDefault(); setDragOver(false) }
  const handleDrop = (e: DragEvent) => {
    setDragOver(false)
    if (!e.dataTransfer.files.length) return
    e.preventDefault()
    // The dialog-wide guard would otherwise attach it twice.
    e.stopPropagation()
    addFiles(e.dataTransfer.files)
  }

  return (
    <div>
      <label className="block text-sm font-medium text-gray-700 mb-1">{t('tasks.attachmentsLabel')} <span className="text-gray-400 font-normal">({t('common.optional')})</span></label>
      <div
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        onClick={() => fileInputRef.current?.click()}
        className={`border-2 border-dashed rounded-lg p-4 text-center cursor-pointer transition-colors ${
          dragOver ? 'border-indigo-500 bg-indigo-50' : 'border-gray-300 hover:border-gray-400'
        }`}
      >
        <p className="text-sm text-gray-500">{t('tasks.attachmentsHint')}</p>
        <p className="text-xs text-gray-400 mt-1">{t('tasks.attachmentsTypes', { size: formatUploadLimit() })}</p>
        <input
          ref={fileInputRef}
          type="file"
          multiple
          className="hidden"
          onChange={e => { if (e.target.files?.length) addFiles(e.target.files); e.target.value = '' }}
        />
      </div>
      {rejected.length > 0 && (
        <ul className="mt-2 space-y-0.5" data-testid="attachment-rejected">
          {rejected.map((msg, i) => (
            <li key={i} className="text-xs text-red-600">{msg}</li>
          ))}
        </ul>
      )}
      {(files.length > 0 || before) && (
        <div className="flex flex-wrap gap-2 mt-3">
          {before}
          {files.map(pf => (
            <AttachmentChip key={pf.id} name={pf.name} preview={pf.preview} onRemove={() => removeFile(pf.id)} />
          ))}
        </div>
      )}
    </div>
  )
}
