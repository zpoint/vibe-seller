import { useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { DynamicModel } from '../hooks/useModelSourceModels'

/** Searchable model picker for presets that serve a live catalog.
 *
 *  Rendered instead of the quick-fill chips when the selected/matched
 *  preset declares a ``model_source`` and its list loaded — a catalog
 *  of hundreds of models cannot be chips. The free-text model field
 *  below stays as-is: any id can be typed, with or without this list.
 */

const MAX_SHOWN = 50

/** 1,000,000 -> "1M"; 400,000 -> "400K". */
function formatContext(tokens?: number): string {
  if (!tokens || tokens <= 0) return ''
  if (tokens >= 1_000_000) {
    const m = tokens / 1_000_000
    return `${Number.isInteger(m) ? m : m.toFixed(1)}M`
  }
  return `${Math.round(tokens / 1000)}K`
}

export function ProfileModalModelSearch({
  models,
  value,
  onPick,
}: {
  models: DynamicModel[]
  value: string
  onPick: (model: DynamicModel) => void
}) {
  const { t } = useTranslation()
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const blurTimer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    const hits = q
      ? models.filter(
          (m) =>
            m.id.toLowerCase().includes(q) ||
            m.name.toLowerCase().includes(q),
        )
      : models
    return hits.slice(0, MAX_SHOWN)
  }, [models, query])

  // A click on an item fires before the input's blur; delay the close
  // so the pick registers.
  const scheduleClose = () => {
    if (blurTimer.current) clearTimeout(blurTimer.current)
    blurTimer.current = setTimeout(() => setOpen(false), 150)
  }
  const cancelClose = () => {
    if (blurTimer.current) clearTimeout(blurTimer.current)
  }

  return (
    <div className="relative" data-testid="model-search">
      <input
        type="text"
        role="combobox"
        aria-expanded={open}
        aria-label={t('profiles.modelSearchPlaceholder')}
        value={query}
        onChange={(e) => {
          setQuery(e.target.value)
          setOpen(true)
        }}
        onFocus={() => {
          cancelClose()
          setOpen(true)
        }}
        onBlur={scheduleClose}
        className="w-full px-3 py-2 border rounded-lg text-sm focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500"
        placeholder={t('profiles.modelSearchPlaceholder')}
        data-testid="model-search-input"
      />
      {open && (
        <>
          <div
            className="fixed inset-0 z-10"
            onClick={() => setOpen(false)}
            aria-hidden="true"
          />
          <ul
            role="listbox"
            data-testid="model-search-list"
            className="absolute z-20 left-0 right-0 mt-1 max-h-64 overflow-y-auto bg-white border rounded-lg shadow-lg"
          >
            {filtered.length === 0 && (
              <li className="px-3 py-2 text-sm text-gray-500">
                {t('profiles.modelSearchNoMatches')}
              </li>
            )}
            {filtered.map((m) => {
              const active = m.id === value
              return (
                <li key={m.id}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={active}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => {
                      onPick(m)
                      setQuery('')
                      setOpen(false)
                    }}
                    className={`w-full text-left px-3 py-2 text-sm transition-colors flex items-center justify-between gap-2 ${
                      active
                        ? 'bg-indigo-50 text-indigo-900'
                        : 'hover:bg-gray-50 text-gray-700'
                    }`}
                  >
                    <span className="flex-1 min-w-0">
                      <span className="block truncate font-medium">
                        {m.name}
                      </span>
                      <span className="block truncate text-xs text-gray-400 font-mono">
                        {m.id}
                      </span>
                    </span>
                    <span className="flex items-center gap-1 shrink-0">
                      {m.context_length ? (
                        <span
                          className="text-[10px] px-1 rounded bg-gray-100 text-gray-600"
                          title={t('profiles.contextBadgeTitle')}
                        >
                          {formatContext(m.context_length)}
                        </span>
                      ) : null}
                      {m.vision === true && (
                        <span className="text-[10px] px-1 rounded bg-emerald-100 text-emerald-700">
                          {t('profiles.vision')}
                        </span>
                      )}
                      {m.vision === false && (
                        <span className="text-[10px] px-1 rounded bg-gray-100 text-gray-500">
                          {t('profiles.textOnly')}
                        </span>
                      )}
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        </>
      )}
    </div>
  )
}
