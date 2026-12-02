import { useTranslation } from 'react-i18next'
import type { TaskNotice } from '../../types'

const BANNER =
  'flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[14px] leading-relaxed text-amber-900'

/** A notice the backend wrote into the transcript (role `notice`). */
export function NoticeBanner({ notice }: { notice: TaskNotice }) {
  const { t, i18n } = useTranslation()
  let text: string
  let testId: string
  if (notice.kind === 'images_unseen') {
    testId = 'notice-images-unseen'
    text = t('tasks.noticeImagesUnseen', {
      model: notice.model || t('tasks.noticeThisModel'),
      files: (notice.files || []).join(', '),
    })
  } else if (notice.kind === 'private_path_output') {
    testId = 'notice-private-path'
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
  } else {
    return null
  }
  return (
    <div role="status" data-testid={testId} className={BANNER}>
      <span aria-hidden="true">⚠️</span>
      <span>{text}</span>
    </div>
  )
}
