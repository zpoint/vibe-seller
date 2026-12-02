import { useTranslation } from 'react-i18next'
import type { TaskNotice } from '../../types'

/** A notice the backend wrote into the transcript (role `notice`).
 *
 *  Every kind renders its own localized sentence; an unknown kind
 *  renders nothing (forward-compatible: a newer server may emit a
 *  kind this build has not learned yet). */
export function NoticeBanner({ notice }: { notice: TaskNotice }) {
  const { t } = useTranslation()
  if (notice.kind === 'images_unseen') {
    return (
      <div
        role="status"
        data-testid="notice-images-unseen"
        className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[14px] leading-relaxed text-amber-900"
      >
        <span aria-hidden="true">⚠️</span>
        <span>
          {t('tasks.noticeImagesUnseen', {
            model: notice.model || t('tasks.noticeThisModel'),
            files: (notice.files || []).join(', '),
          })}
        </span>
      </div>
    )
  }
  if (notice.kind === 'env_downloading') {
    return (
      <div
        role="status"
        data-testid="notice-env-downloading"
        className="flex items-start gap-2 rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-[14px] leading-relaxed text-sky-900"
      >
        <span aria-hidden="true">⏳</span>
        <span>{t('tasks.noticeEnvDownloading')}</span>
      </div>
    )
  }
  if (notice.kind === 'env_partial') {
    return (
      <div
        role="status"
        data-testid="notice-env-partial"
        className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[14px] leading-relaxed text-amber-900"
      >
        <span aria-hidden="true">⚠️</span>
        <span>{t('tasks.noticeEnvPartial')}</span>
      </div>
    )
  }
  return null
}
