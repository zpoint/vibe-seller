import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useRouter } from '@tanstack/react-router'
import {
  claimExecuteReturn,
  postExecuteReturn,
  readExecuteReturn,
  withoutExecuteParams,
} from '../lib/adsRunWorkspace'
import { CONVERSATION_STALE_EVENT } from '../lib/conversation'
import { Toast } from './ui/Toast'

/**
 * The workspace's 执行 sent the person back to this task with
 * `?ads_workspace=<id>&ads_action=execute&ads_return=<token>`. The
 * service answers the token once with the go-ahead, posted into the task
 * as their own message; the params come off the URL so a reload does
 * not even ask again. When the task is gone or did not open that workspace, say
 * that the approved changes are kept and the store's own task applies
 * them.
 */
/** Mounted with the tasks view, which only a signed-in person sees. */
export function AdsExecuteReturn() {
  const { t } = useTranslation()
  const [notice, setNotice] = useState<string | null>(null)
  const router = useRouter()

  useEffect(() => {
    const ret = readExecuteReturn(window.location.pathname, window.location.search)
    if (!ret) return
    // Through the router's history, so its own location follows.
    router.history.replace(withoutExecuteParams(window.location.href))
    if (!claimExecuteReturn(ret)) return
    void postExecuteReturn(ret).then(outcome => {
      if (outcome === 'posted') {
        // The page is still opening the task; re-read its conversation
        // now that the go-ahead is saved (lib/conversation.ts).
        window.dispatchEvent(new CustomEvent(CONVERSATION_STALE_EVENT, { detail: { taskId: ret.taskId } }))
      } else if (outcome === 'waiting') setNotice(t('adsRun.waitingForAgent'))
      else if (outcome === 'failed') setNotice(t('adsRun.executeFailed'))
    })
  }, [router, t])

  if (!notice) return null
  return <Toast message={notice} onClose={() => setNotice(null)} />
}
