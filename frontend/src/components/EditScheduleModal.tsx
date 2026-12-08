import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, scheduleAttachmentUrl, stageScheduleAttachment } from '../api'
import { sendEvent } from '../lib/telemetry'
import { FrontendEvent } from '../lib/telemetryEvents'
import type { Schedule } from '../types'
import { ScheduleAdvanced } from './ScheduleAdvanced'
import {
  ScheduleForm,
  type ScheduleFormState,
  type ScheduleType,
} from './ScheduleForm'
import { AttachmentChip, AttachmentPicker } from './AttachmentPicker'
import { useAttachmentPicker } from '../hooks/useAttachmentPicker'

interface EditScheduleModalProps {
  schedule: Schedule
  onClose: () => void
  onUpdated: (schedule: Schedule) => void
}

/** What the prompt box shows: the description every fire runs, or —
 *  for a schedule saved with a title only — the title, which is what
 *  its fires run (`description or task_title`, app/scheduler/cron.py). */
function promptOf(s: Schedule): string {
  return s.description || s.title
}

function fromSchedule(s: Schedule): ScheduleFormState {
  return {
    prompt: promptOf(s),
    scheduleType: s.schedule_type as ScheduleType,
    intervalValue: s.interval_value,
    scheduleTime: s.schedule_time || '09:00',
    dayOfWeek:
      s.schedule_type === 'weekly' && s.schedule_day != null
        ? s.schedule_day
        : 1,
    dayOfMonth:
      s.schedule_type === 'monthly' && s.schedule_day != null
        ? s.schedule_day
        : 1,
    timezone:
      s.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
    reviewPlan: !!s.plan_mode,
  }
}

export function EditScheduleModal({
  schedule,
  onClose,
  onUpdated,
}: EditScheduleModalProps) {
  const { t } = useTranslation()
  const [form, setForm] = useState<ScheduleFormState>(fromSchedule(schedule))
  const [saving, setSaving] = useState(false)
  // Only a fanout schedule has siblings to run one at a time; the server
  // refuses the flag on store-bound and single-phase schedules.
  const fansOut = !schedule.store_id && schedule.phase_mode === 'fanout'
  const [fanoutSerial, setFanoutSerial] = useState(!!schedule.fanout_serial)
  // Saved attachments the user removed, and new files to attach.
  const [removed, setRemoved] = useState<string[]>([])
  const picker = useAttachmentPicker()
  const kept = (schedule.attachments ?? []).filter(a => !removed.includes(a.id))
  const [uploadError, setUploadError] = useState(false)

  const close = () => {
    picker.revokeAll()
    onClose()
  }

  const handleSubmit = async () => {
    if (!form.prompt.trim() || saving) return
    setSaving(true)
    setUploadError(false)
    // New files are staged first and attached in the save itself; a
    // file that failed to upload stops the save.
    const staged: string[] = []
    try {
      for (const pf of picker.files) staged.push((await stageScheduleAttachment(pf.file)).id)
    } catch {
      setUploadError(true)
      setSaving(false)
      return
    }
    try {
      const body: Record<string, unknown> = {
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
      }
      // Only a changed prompt is sent, with a blank title so the server
      // re-derives it; an untouched prompt keeps the title (and, on a
      // review schedule, the plan).
      if (form.prompt.trim() !== promptOf(schedule).trim()) {
        body.description = form.prompt.trim()
        body.title = ''
      }
      if (fansOut) body.fanout_serial = fanoutSerial
      if (staged.length) body.attachment_ids = staged
      if (removed.length) body.remove_attachment_ids = removed
      // Only a changed review setting is sent: switching it is what
      // starts (on) or drops (off) the plan on the server.
      if (form.reviewPlan !== !!schedule.plan_mode) {
        body.plan_mode = form.reviewPlan
      }
      const updated = await api.put(
        `/api/schedules/${schedule.id}`,
        body,
      )
      sendEvent(FrontendEvent.SCHEDULE_EDITED, {
        schedule_type: form.scheduleType,
        is_store_scoped: !!schedule.store_id,
      })
      onUpdated(updated)
      close()
    } catch {
      /* ignore */
    }
    setSaving(false)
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
            {t('schedules.editSchedule')}
          </h3>
        </div>
        <ScheduleForm
          value={form}
          onChange={setForm}
          savedReviewPlan={!!schedule.plan_mode}
          beforeMode={
            <div data-testid="schedule-attachments-field">
              <AttachmentPicker
                picker={picker}
                before={kept.length ? kept.map(a => (
                  <AttachmentChip
                    key={a.id}
                    testId="schedule-attachment-saved"
                    name={a.file_name}
                    href={scheduleAttachmentUrl(a.id)}
                    onRemove={() => setRemoved(r => [...r, a.id])}
                  />
                )) : undefined}
              />
              {uploadError && (
                <p role="alert" data-testid="schedule-attachment-error" className="mt-2 text-xs text-red-600">
                  {t('schedules.attachmentUploadFailed')}
                </p>
              )}
            </div>
          }
        />
        {/* The mode is fixed at creation; only a fanout has something
            left to set here. */}
        {fansOut && (
          <ScheduleAdvanced
            fanout
            serial={fanoutSerial}
            onSerialChange={setFanoutSerial}
          />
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
            disabled={!form.prompt.trim() || saving}
            className="px-4 py-2 text-sm font-medium text-white bg-indigo-600 hover:bg-indigo-700 rounded-lg disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
          >
            {saving ? t('common.loading') : t('common.save')}
          </button>
        </div>
      </div>
    </div>
  )
}
