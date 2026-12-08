import { useCallback, useState, type DragEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { PendingFile } from '../types'
import { usePasteFiles } from './usePasteFiles'
import { formatUploadLimit, getMaxUploadSize } from '../uploadLimits'
import { uuid } from '../uuid'
import { isPreviewImage } from '../lib/attachmentKind'

const EXT_BY_TYPE: Record<string, string> = {
  'image/png': 'png',
  'image/jpeg': 'jpg',
  'image/gif': 'gif',
  'image/webp': 'webp',
  'application/pdf': 'pdf',
}

/** Give a nameless clipboard file a real name.
 *
 *  The upload sends `PendingFile.file`, and the server derives the
 *  stored extension from `File.name` alone
 *  (`app/routers/attachments.py`) — a blank name lands in the agent's
 *  cwd as `uploads/upload.bin`, so the screenshot the user pasted no
 *  longer reads as an image. A display-only label cannot fix that: it
 *  never reaches the wire. Rename the File itself and let the label
 *  derive from it, so what is shown and what is uploaded cannot drift
 *  apart. ASCII on purpose — the server strips anything else out of
 *  the stem. */
function withFilename(file: File): File {
  if (file.name) return file
  return new File([file], `pasted.${EXT_BY_TYPE[file.type] ?? 'bin'}`, {
    type: file.type,
    lastModified: file.lastModified,
  })
}

/** True when a drag carries files. `dataTransfer.files` is empty
 *  during dragover for security reasons, so `types` is the only
 *  signal available that early. */
export function dragHasFiles(e: DragEvent): boolean {
  return Array.from(e.dataTransfer?.types ?? []).includes('Files')
}

/** The files a dialog is about to attach (the new-task and schedule
 *  forms): picked, dropped or pasted (Ctrl/Cmd+V anywhere in the open
 *  dialog — see `usePasteFiles`), each checked against the upload cap. */
export function useAttachmentPicker() {
  const { t } = useTranslation()
  const [files, setFiles] = useState<PendingFile[]>([])
  /** Why the last batch of files did not all make it in. Silent
   *  skipping reads as "attachments are broken" — the user has no way
   *  to tell a rejected file from a dead drop zone. */
  const [rejected, setRejected] = useState<string[]>([])

  const addFiles = useCallback((list: FileList | File[]) => {
    const newPending: PendingFile[] = []
    const skipped: string[] = []
    for (const original of Array.from(list)) {
      // A pasted screenshot can arrive nameless; say something about
      // it rather than opening the complaint with an empty string.
      const label = original.name || t('tasks.attachmentClipboardItem')
      if (original.size > getMaxUploadSize()) {
        skipped.push(t('tasks.attachmentTooLarge', {
          name: label,
          size: formatUploadLimit(),
        }))
        continue
      }
      // Any type is accepted. Name it before staging: `file.name` is
      // what gets uploaded.
      const file = withFilename(original)
      newPending.push({
        id: uuid(),
        file,
        // Only raster images get a thumbnail; the rest show a file chip.
        preview: isPreviewImage(file.name, file.type) ? URL.createObjectURL(file) : '',
        name: file.name,
      })
    }
    setFiles(prev => [...prev, ...newPending])
    setRejected(skipped)
  }, [t])

  // Ctrl/Cmd+V anywhere in the dialog — including right after clicking
  // the drop zone, which leaves focus on `document.body` and so never
  // reaches a React `onPaste`. See `usePasteFiles`.
  usePasteFiles(addFiles)

  const removeFile = (id: string) => {
    setFiles(prev => {
      const f = prev.find(p => p.id === id)
      if (f?.preview) URL.revokeObjectURL(f.preview)
      return prev.filter(p => p.id !== id)
    })
  }

  /** Free the thumbnails' object URLs (on close). */
  const revokeAll = () => {
    files.forEach(f => { if (f.preview) URL.revokeObjectURL(f.preview) })
  }

  /** A file dropped anywhere else over the open dialog. Without this
   *  the browser navigates the tab to the dropped file and the
   *  half-typed form is gone, so a near-miss attaches instead.
   *
   *  Files only. Cancelling every drop would also cancel dragging
   *  selected text into the title or description, which the browser
   *  handles natively and which this dialog has no business eating. */
  const dialogDropProps = {
    onDragOver: (e: DragEvent) => { if (dragHasFiles(e)) e.preventDefault() },
    onDrop: (e: DragEvent) => {
      if (!e.dataTransfer.files.length) return
      e.preventDefault()
      addFiles(e.dataTransfer.files)
    },
  }

  return { files, rejected, addFiles, removeFile, revokeAll, dialogDropProps }
}

export type AttachmentPickerState = ReturnType<typeof useAttachmentPicker>
