import { useState } from 'react'
import { useTranslation } from 'react-i18next'

interface ScheduleAdvancedProps {
  /** "One task for each store" — Schedule.phase_mode === 'fanout'. */
  fanout: boolean
  /** Omit to show the choice locked (edit: the mode is fixed at
   *  creation, the server never changes it). */
  onFanoutChange?: (fanout: boolean) => void
  /** "Finish one store before the next" — Schedule.fanout_serial. */
  serial: boolean
  onSerialChange: (serial: boolean) => void
}

/**
 * The collapsed "Advanced" block of an all-stores schedule. By default
 * a schedule is one task; ticking "one task for each store" fans it
 * out, and only then is "one store at a time" offered — the server
 * refuses that flag on anything but a fanout.
 */
export function ScheduleAdvanced({
  fanout,
  onFanoutChange,
  serial,
  onSerialChange,
}: ScheduleAdvancedProps) {
  const { t } = useTranslation()
  // Open when something in it is not the default, so a saved choice is
  // never hidden.
  const [open, setOpen] = useState(fanout)
  const locked = !onFanoutChange
  return (
    <div className="px-6 pb-4" data-testid="schedule-advanced">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(o => !o)}
        className="flex items-center gap-1 text-sm font-medium text-gray-700 hover:text-gray-900"
      >
        <svg
          className={`w-4 h-4 text-gray-400 transition-transform ${open ? 'rotate-90' : ''}`}
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
        >
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
        </svg>
        {t('schedules.advanced')}
      </button>
      {open && (
        <div className="mt-2 space-y-2">
          <label
            className={`flex items-start gap-2 p-2 border border-gray-200 rounded-lg ${locked ? 'cursor-not-allowed' : 'cursor-pointer hover:bg-gray-50'}`}
            title={locked ? t('schedules.modeLocked') : undefined}
            data-testid="schedule-fanout-toggle"
          >
            <input
              type="checkbox"
              className="mt-1"
              checked={fanout}
              disabled={locked}
              onChange={e => onFanoutChange?.(e.target.checked)}
            />
            <div className="flex-1">
              <div className="text-sm font-medium text-gray-900">
                {t('schedules.fanout')}
              </div>
              <div className="text-xs text-gray-500">
                {t('schedules.fanoutDescription')}
              </div>
            </div>
          </label>
          {fanout && (
            <label
              className="ml-6 flex items-start gap-2 p-2 border border-gray-200 rounded-lg cursor-pointer hover:bg-gray-50"
              data-testid="fanout-serial-toggle"
            >
              <input
                type="checkbox"
                className="mt-1"
                checked={serial}
                onChange={e => onSerialChange(e.target.checked)}
              />
              <div className="flex-1">
                <div className="text-sm font-medium text-gray-900">
                  {t('schedules.fanoutSerial')}
                </div>
                <div className="text-xs text-gray-500">
                  {t('schedules.fanoutSerialDescription')}
                </div>
              </div>
            </label>
          )}
        </div>
      )}
    </div>
  )
}
