import { useTranslation } from 'react-i18next'

interface ModeSwitchProps {
  /** true = Review (plan first), false = Auto. */
  planMode: boolean
  onChange: (planMode: boolean) => void
  /** A save is in flight: dim the switch and mark it busy. */
  busy?: boolean
  /** Hide the one-line hint on narrow screens (the task footer). */
  compact?: boolean
  testId?: string
}

/**
 * The one Auto / Review switch, with its one-line hint. The task
 * footer, Settings → task defaults and the schedule form all render
 * this: the control, its two words and its hint come from here and
 * from the `runMode` translations only.
 */
export function ModeSwitch({
  planMode,
  onChange,
  busy,
  compact,
  testId,
}: ModeSwitchProps) {
  const { t } = useTranslation()
  const option = (value: boolean, label: string) => {
    const active = planMode === value
    return (
      <button
        type="button"
        aria-pressed={active}
        onClick={() => {
          if (!active) onChange(value)
        }}
        className={`px-2.5 py-1 text-xs rounded transition-colors ${active ? 'bg-white text-gray-800 shadow-sm' : 'text-gray-500 hover:text-gray-700'}`}
      >
        {label}
      </button>
    )
  }
  return (
    <div className="inline-flex items-center gap-2 flex-shrink-0">
      <div
        role="group"
        aria-busy={busy || undefined}
        data-testid={testId}
        className={`inline-flex items-center rounded-md border border-gray-200 bg-gray-50 p-0.5${busy ? ' opacity-60 cursor-wait animate-pulse' : ''}`}
      >
        {option(false, t('runMode.auto'))}
        {option(true, t('runMode.review'))}
      </div>
      <span
        className={`text-xs text-gray-500${compact ? ' hidden md:inline' : ''}`}
      >
        {planMode ? t('runMode.reviewHint') : t('runMode.autoHint')}
      </span>
    </div>
  )
}
