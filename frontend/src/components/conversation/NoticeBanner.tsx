import { useTranslation } from 'react-i18next'
import type { TaskNotice } from '../../types'

const BANNER =
  'flex items-start gap-2 rounded-lg border px-3 py-2 text-[14px] leading-relaxed'
const AMBER =
  'border-amber-200 bg-amber-50 text-amber-900'
const SKY = 'border-sky-200 bg-sky-50 text-sky-900'

/** A notice the backend wrote into the transcript (role `notice`).
 *
 *  Every kind renders its own localized sentence; an unknown kind
 *  renders nothing (forward-compatible: a newer server may emit a
 *  kind this build has not learned yet). */
export function NoticeBanner({ notice }: { notice: TaskNotice }) {
  const { t, i18n } = useTranslation()
  let text: string
  let testId: string
  let palette: string
  let icon: string
  if (notice.kind === 'images_unseen') {
    testId = 'notice-images-unseen'
    palette = AMBER
    icon = '⚠️'
    text = t('tasks.noticeImagesUnseen', {
      model: notice.model || t('tasks.noticeThisModel'),
      files: (notice.files || []).join(', '),
    })
  } else if (notice.kind === 'private_path_output') {
    testId = 'notice-private-path'
    palette = AMBER
    icon = '⚠️'
    if (notice.source === 'profile_db') {
      text = t('tasks.noticePrivatePathProfileDb')
    } else {
      const zh = (i18n.language || 'en').startsWith('zh')
      const vendor =
        (zh ? notice.vendor_name_zh : notice.vendor_name_en) ||
        notice.vendor_name_en ||
        ''
      text = t('tasks.noticePrivatePathVendor', { vendor })
    }
  } else if (notice.kind === 'env_downloading') {
    testId = 'notice-env-downloading'
    palette = SKY
    icon = '⏳'
    text = t('tasks.noticeEnvDownloading')
  } else if (notice.kind === 'ads_auth') {
    // Shown under the task's title, worded live (AdsAuthTaskNote).
    return null
  } else if (notice.kind === 'env_partial') {
    testId = 'notice-env-partial'
    palette = AMBER
    icon = '⚠️'
    text = t('tasks.noticeEnvPartial')
  } else if (notice.kind === 'ad_apply') {
    // What an executing ad task is held to (lib/adApply.ts): the frozen
    // approval, listed before any change is made. Not confirmed by the
    // user is the case to catch while it can still be stopped.
    const changes = notice.changes || []
    return (
      <div
        role="status"
        data-testid="notice-ad-apply"
        className={`${BANNER} ${notice.confirmed ? SKY : AMBER}`}
      >
        <span aria-hidden="true">{notice.confirmed ? '▶️' : '⚠️'}</span>
        <div className="min-w-0">
          <span className="block">
            {notice.confirmed
              ? t('tasks.noticeAdApply')
              : t('tasks.noticeAdApplyUnconfirmed')}
          </span>
          {changes.length === 0 ? (
            <span className="block">{t('tasks.noticeAdApplyNone')}</span>
          ) : (
            <ul className="mt-1 list-disc pl-4">
              {changes.map((c, i) => (
                <li key={`${i}-${c}`}>{c}</li>
              ))}
            </ul>
          )}
        </div>
      </div>
    )
  } else {
    return null
  }
  return (
    <div role="status" data-testid={testId} className={`${BANNER} ${palette}`}>
      <span aria-hidden="true">{icon}</span>
      <span>{text}</span>
    </div>
  )
}
