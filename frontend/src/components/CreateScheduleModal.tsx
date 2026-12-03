import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../api'
import type { Schedule } from '../types'
import { ScheduleAdvanced } from './ScheduleAdvanced'
import {
  ScheduleForm,
  type ScheduleFormState,
} from './ScheduleForm'

interface CreateScheduleModalProps {
  storeId: string | null
  storeName?: string
  onClose: () => void
  onCreated: (schedule: Schedule) => void
}

function initialState(defaultTimezone: string): ScheduleFormState {
  return {
    prompt: '',
    scheduleType: 'days',
    intervalValue: 1,
    scheduleTime: '09:00',
    dayOfWeek: 1,
    dayOfMonth: 1,
    timezone: defaultTimezone,
    reviewPlan: false,
  }
}

export function CreateScheduleModal({
  storeId,
  storeName,
  onClose,
  onCreated,
}: CreateScheduleModalProps) {
  const { t } = useTranslation()
  // Start with the browser zone so the picker isn't empty while settings load.
  const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  const [form, setForm] = useState<ScheduleFormState>(
    initialState(browserZone),
  )
  // An all-stores schedule is one task unless "one task for each
  // store" is ticked under Advanced. A store-bound schedule has no
  // such choice (the server makes it 'single').
  const [fanout, setFanout] = useState(false)
  const [fanoutSerial, setFanoutSerial] = useState(false)
  const [creating, setCreating] = useState(false)

  const allStores = storeId === null

  // The workspace's default timezone, applied while the picker is still
  // on the browser-zone seed.
  useEffect(() => {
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

  const handleSubmit = async () => {
    if (!form.prompt.trim() || creating) return
    setCreating(true)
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
      }
      if (allStores) body.phase_mode = fanout ? 'fanout' : 'single'
      if (allStores && fanout) body.fanout_serial = fanoutSerial
      const schedule = await api.post('/api/schedules', body)
      // schedule_created is emitted server-side (routers/schedules.py)
      // with the schedule_id join keys — no client copy here.
      onCreated(schedule)
      onClose()
    } catch {
      /* ignore */
    }
    setCreating(false)
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-black/40"
      onClick={e => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div
        className="bg-white rounded-t-2xl sm:rounded-xl shadow-2xl w-full sm:max-w-lg sm:mx-4 max-h-[92vh] overflow-y-auto"
        onClick={e => e.stopPropagation()}
      >
        <div className="px-6 py-4 border-b border-gray-200">
          <h3 className="text-lg font-semibold">
            {storeId && storeName
              ? t('schedules.newScheduleFor', { storeName })
              : t('schedules.newSchedule')}
          </h3>
          <p className="text-sm text-gray-500 mt-0.5">
            {t('schedules.newScheduleSubtitle')}
          </p>
        </div>
        <ScheduleForm value={form} onChange={setForm} />
        {allStores && (
          <ScheduleAdvanced
            fanout={fanout}
            onFanoutChange={setFanout}
            serial={fanoutSerial}
            onSerialChange={setFanoutSerial}
          />
        )}
        <div className="px-6 py-4 border-t border-gray-200 flex justify-end gap-3">
          <button
            onClick={onClose}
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
