import { useState } from 'react'
import { CreateScheduleModal } from '../components/CreateScheduleModal'
import type { ScheduleDraft } from '../types'

/** The create-schedule form opened from a chat draft — by the
 *  `schedule_draft` SSE push or the draft card's button. Saving keeps
 *  the user in the conversation (the card then links the schedule), so
 *  only the schedule list is refreshed. */
export function useScheduleDraftForm(onCreated: () => void) {
  const [form, setForm] = useState<{ taskId: string; draft: ScheduleDraft } | null>(null)
  const open = (taskId: string, draft: ScheduleDraft) => setForm({ taskId, draft })
  const element = form && (
    <CreateScheduleModal
      key={form.draft.draft_id}
      storeId={form.draft.store_id}
      storeName={form.draft.store_name ?? undefined}
      draft={form}
      onClose={() => setForm(null)}
      onCreated={onCreated}
    />
  )
  return { open, element }
}
