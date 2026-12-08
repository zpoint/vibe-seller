import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, stagedScheduleFileUrl, stageScheduleAttachment } from '../api'
import type { Schedule, ScheduleDraft, Store } from '../types'
import { ScheduleAdvanced } from './ScheduleAdvanced'
import { AttachmentChip, AttachmentPicker } from './AttachmentPicker'
import { useAttachmentPicker } from '../hooks/useAttachmentPicker'
import {
  ScheduleForm,
  type ScheduleFormState,
} from './ScheduleForm'

interface CreateScheduleModalProps {
  storeId: string | null
  storeName?: string
  onClose: () => void
  onCreated: (schedule: Schedule) => void
  /** Opened from a chat draft (app/routers/schedule_drafts.py): the form
   *  starts from it, and saving links the draft to the new schedule. */
  draft?: { taskId: string; draft: ScheduleDraft }
  /** A draft from a task across all stores can be saved for all
   *  stores or for any one store; these are the choices. */
  stores?: Store[]
  /** Open an existing schedule (a draft that was already saved). */
  onOpenSchedule?: (scheduleId: string) => void
}

interface SaveError {
  message: string
  scheduleId?: string
}

function saveError(e: unknown, fallback: string): SaveError {
  const detail = (e as { detail?: unknown } | null)?.detail
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    const d = detail as { message?: unknown; schedule_id?: unknown }
    return {
      message: typeof d.message === 'string' ? d.message : fallback,
      scheduleId: typeof d.schedule_id === 'string' ? d.schedule_id : undefined,
    }
  }
  return { message: e instanceof Error && e.message ? e.message : fallback }
}

function initialState(
  defaultTimezone: string,
  draft?: ScheduleDraft,
): ScheduleFormState {
  const day = draft?.schedule_day ?? null
  return {
    prompt: draft?.prompt ?? '',
    scheduleType: draft?.schedule_type ?? 'days',
    intervalValue: draft?.interval_value ?? 1,
    scheduleTime: draft?.schedule_time ?? '09:00',
    dayOfWeek: draft?.schedule_type === 'weekly' && day ? day : 1,
    dayOfMonth: draft?.schedule_type === 'monthly' && day ? day : 1,
    timezone: draft?.timezone || defaultTimezone,
    reviewPlan: false,
  }
}

export function CreateScheduleModal({
  storeId: initialStoreId,
  storeName,
  onClose,
  onCreated,
  draft,
  stores,
  onOpenSchedule,
}: CreateScheduleModalProps) {
  const { t } = useTranslation()
  // Start with the browser zone so the picker isn't empty while settings load.
  const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  const [form, setForm] = useState<ScheduleFormState>(
    initialState(browserZone, draft?.draft),
  )
  // The draft's files (staged by the agent) the user kept, and new
  // files the user adds here.
  const [draftFiles, setDraftFiles] = useState(draft?.draft.files ?? [])
  const picker = useAttachmentPicker()
  // An all-stores schedule is one task unless "one task for each
  // store" is ticked under Advanced. A store-bound schedule has no
  // such choice (the server makes it 'single').
  const [fanout, setFanout] = useState(!!draft?.draft.per_store)
  const [fanoutSerial, setFanoutSerial] = useState(false)
  const [creating, setCreating] = useState(false)
  const [error, setError] = useState<SaveError | null>(null)
  // Where it runs: the scope the form was opened in (it follows the
  // prop, which can arrive after the form opens), unless a draft from a
  // task across all stores lets the user pick. Saving keeps them where
  // they are either way.
  const canPickStore = !!draft && !draft.draft.store_locked && !!stores?.length
  const [pickedStoreId, setStoreId] = useState<string | null>(initialStoreId)
  const storeId = canPickStore ? pickedStoreId : initialStoreId
  const pickedName = stores?.find(s => s.id === storeId)?.name ?? storeName

  const allStores = storeId === null

  // The workspace's default timezone, applied while the picker is still
  // on the browser-zone seed.
  useEffect(() => {
    if (draft?.draft.timezone) return // the user named the zone
    api
      .get('/api/settings')
      .then((s: Record<string, string>) => {
        const tz = s.default_schedule_timezone
        if (tz) {
          setForm(prev =>
            prev.timezone === browserZone ? { ...prev, timezone: tz } : prev,
          )
        }
      })
      .catch(() => {})
    // browserZone is captured at mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const close = () => {
    picker.revokeAll()
    onClose()
  }

  const handleSubmit = async () => {
    if (!form.prompt.trim() || creating) return
    setCreating(true)
    setError(null)
    // Every new file is staged first; the schedule is created with them
    // attached in one commit. A file that failed to upload stops it.
    const staged: string[] = []
    try {
      for (const pf of picker.files) staged.push((await stageScheduleAttachment(pf.file)).id)
    } catch {
      setError({ message: t('schedules.attachmentUploadFailed') })
      setCreating(false)
      return
    }
    try {
      const body: Record<string, unknown> = {
        store_id: storeId,
        // No title: the server derives it from the prompt
        // (app/task_title.py), as for a task.
        description: form.prompt.trim(),
        schedule_type: form.scheduleType,
        schedule_time: form.scheduleTime,
        interval_value: form.intervalValue,
        schedule_day:
          form.scheduleType === 'weekly'
            ? form.dayOfWeek
            : form.scheduleType === 'monthly'
              ? form.dayOfMonth
              : null,
        timezone: form.timezone,
        plan_mode: form.reviewPlan,
        attachment_ids: [...draftFiles.map(f => f.id), ...staged],
      }
      if (draft) {
        body.title = draft.draft.title
        body.draft = { task_id: draft.taskId, draft_id: draft.draft.draft_id }
      }
      if (allStores) body.phase_mode = fanout ? 'fanout' : 'single'
      if (allStores && fanout) body.fanout_serial = fanoutSerial
      const schedule = await api.post('/api/schedules', body)
      // schedule_created is emitted server-side, on commit of the new
      // row (app/telemetry_actions.py) — no client copy here.
      onCreated(schedule)
      close()
    } catch (e) {
      setError(saveError(e, t('schedules.draft.saveFailed')))
    }
    setCreating(false)
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-black/40"
      onClick={e => {
        if (e.target === e.currentTarget) close()
      }}
      onDragOver={picker.dialogDropProps.onDragOver}
      onDrop={picker.dialogDropProps.onDrop}
    >
      <div
        className="bg-white rounded-t-2xl sm:rounded-xl shadow-2xl w-full sm:max-w-lg sm:mx-4 max-h-[92vh] overflow-y-auto"
        onClick={e => e.stopPropagation()}
      >
        <div className="px-6 py-4 border-b border-gray-200">
          <h3 className="text-lg font-semibold">
            {storeId && pickedName && !canPickStore
              ? t('schedules.newScheduleFor', { storeName: pickedName })
              : t('schedules.newSchedule')}
          </h3>
          <p className="text-sm text-gray-500 mt-0.5">
            {draft
              ? t('schedules.draft.formSubtitle')
              : t('schedules.newScheduleSubtitle')}
          </p>
        </div>
        {canPickStore && (
          <div className="px-6 pt-4">
            <label className="block text-sm font-medium text-gray-700 mb-1" htmlFor="schedule-draft-store">
              {t('schedules.draft.runsOn')}
            </label>
            <select
              id="schedule-draft-store"
              data-testid="schedule-draft-store"
              value={storeId ?? ''}
              onChange={e => setStoreId(e.target.value || null)}
              className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm bg-white"
            >
              <option value="">{t('tasks.allStores')}</option>
              {stores!.map(s => (
                <option key={s.id} value={s.id}>{s.name}</option>
              ))}
            </select>
          </div>
        )}
        <ScheduleForm
          value={form}
          onChange={setForm}
          beforeMode={
            <div data-testid="schedule-attachments-field">
              <AttachmentPicker
                picker={picker}
                before={draftFiles.length ? draftFiles.map(f => (
                  <AttachmentChip
                    key={f.id}
                    testId="schedule-draft-file"
                    name={f.file_name}
                    href={stagedScheduleFileUrl(f.id)}
                    onRemove={() => setDraftFiles(prev => prev.filter(p => p.id !== f.id))}
                  />
                )) : undefined}
              />
            </div>
          }
        />
        {allStores && (
          <ScheduleAdvanced
            fanout={fanout}
            onFanoutChange={setFanout}
            serial={fanoutSerial}
            onSerialChange={setFanoutSerial}
          />
        )}
        {error && (
          <div role="alert" data-testid="schedule-save-error" className="mx-6 mt-3 px-3 py-2 rounded-lg bg-red-50 text-sm text-red-700">
            {error.message}
            {error.scheduleId && onOpenSchedule && (
              <button
                type="button"
                onClick={() => onOpenSchedule(error.scheduleId!)}
                className="ml-2 font-medium underline"
              >
                {t('schedules.draft.viewExisting')}
              </button>
            )}
          </div>
        )}
        <div className="px-6 py-4 border-t border-gray-200 flex justify-end gap-3">
          <button
            onClick={close}
            className="px-4 py-2 text-sm text-gray-700 hover:text-gray-900 bg-gray-100 hover:bg-gray-200 rounded-lg transition-colors"
          >
            {t('common.cancel')}
          </button>
          <button
            onClick={handleSubmit}
            disabled={!form.prompt.trim() || creating}
            className="px-4 py-2 text-sm font-medium text-white bg-indigo-600 hover:bg-indigo-700 rounded-lg disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
          >
            {creating ? t('common.loading') : t('common.create')}
          </button>
        </div>
      </div>
    </div>
  )
}
