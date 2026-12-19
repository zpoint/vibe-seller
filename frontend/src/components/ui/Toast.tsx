import { useEffect } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'

/** How long a toast stays up before it dismisses itself. */
const TOAST_MS = 12000

/**
 * A transient message at the bottom of the screen. Portalled to
 * `document.body`: a fixed child of a transformed ancestor (the mobile
 * sidebar drawer) would otherwise be placed against that ancestor.
 */
export function Toast({
  message,
  onClose,
}: {
  message: string
  onClose: () => void
}) {
  const { t } = useTranslation()
  useEffect(() => {
    const timer = setTimeout(onClose, TOAST_MS)
    return () => clearTimeout(timer)
  }, [message, onClose])

  return createPortal(
    <div
      role="alert"
      data-testid="toast"
      className="fixed bottom-6 left-1/2 z-[100] flex max-w-md -translate-x-1/2 items-start gap-3 rounded-lg bg-gray-900 px-4 py-3 text-sm text-white shadow-lg"
    >
      <span className="break-words">{message}</span>
      <button
        type="button"
        data-testid="toast-close"
        onClick={onClose}
        aria-label={t('common.close', 'Close')}
        className="shrink-0 cursor-pointer text-white/70 hover:text-white"
      >
        ✕
      </button>
    </div>,
    document.body,
  )
}
