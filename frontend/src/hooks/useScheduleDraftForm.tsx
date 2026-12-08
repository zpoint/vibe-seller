import { useRef, useState } from 'react'
import { api } from '../api'
import { CreateScheduleModal } from '../components/CreateScheduleModal'
import type { Schedule, ScheduleDraft, Store } from '../types'

/** The create-schedule form opened from a chat draft — by the
 *  `schedule_draft` SSE push or the draft card's button. Saving keeps
 *  the user in the conversation (the card then links the schedule), so
 *  only the schedule list is refreshed. Closing it without saving
 *  dismisses the draft: the card says so, and the agent hears it at its
 *  next turn (app/routers/schedule_drafts.py). `openSchedule` opens a
 *  schedule by id (the card's and the header's links, a stale form's
 *  "view the schedule"). */
export function useScheduleDraftForm(
  stores: Store[],
  onCreated: () => void,
  goToSchedule: (schedule: Schedule) => void,
) {
  const [form, setForm] = useState<{ taskId: string; draft: ScheduleDraft } | null>(null)
  const saved = useRef(false)
  const open = (taskId: string, draft: ScheduleDraft) => {
    saved.current = false
    setForm({ taskId, draft })
  }
  const openSchedule = (scheduleId: string) => {
    api.get(`/api/schedules/${scheduleId}`).then(goToSchedule).catch(() => {})
  }
  const close = () => {
    if (form && !saved.current) {
      api
        .post(`/api/tasks/${form.taskId}/schedule-draft/${form.draft.draft_id}/dismiss`)
        .catch(() => {})
    }
    setForm(null)
  }
  const element = form && (
    <CreateScheduleModal
      key={form.draft.draft_id}
      storeId={form.draft.store_id}
      storeName={form.draft.store_name ?? undefined}
      stores={stores}
      draft={form}
      onClose={close}
      onCreated={() => {
        saved.current = true
        onCreated()
      }}
      onOpenSchedule={id => {
        setForm(null)
        openSchedule(id)
      }}
    />
  )
  return { open, openSchedule, element }
}

export type ScheduleDraftForm = ReturnType<typeof useScheduleDraftForm>
