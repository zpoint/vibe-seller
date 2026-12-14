import { useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { DynamicModel } from '../hooks/useModelSourceModels'
import { ModelBadges } from './ModelBadges'

/** Searchable model picker for presets that serve a live catalog.
 *
 *  Rendered instead of the quick-fill chips when the selected/matched
 *  preset declares a ``model_source`` and its list loaded — a catalog
 *  of hundreds of models cannot be chips. While that list loads the
 *  same control renders disabled with a loading placeholder, so the
 *  picker never flashes a different shape (the chips are the FAILED
 *  fallback, not a loading state). The free-text model field below
 *  stays as-is: any id can be typed, with or without this list.
 */

const MAX_SHOWN = 50

export function ProfileModalModelSearch({
  models,
  value,
  onPick,
  loading = false,
}: {
  models: DynamicModel[]
  value: string
  onPick: (model: DynamicModel) => void
  loading?: boolean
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
        aria-busy={loading}
        aria-label={t('profiles.modelSearchPlaceholder')}
        value={query}
        disabled={loading}
        onChange={(e) => {
          setQuery(e.target.value)
          setOpen(true)
        }}
        onFocus={() => {
          cancelClose()
          setOpen(true)
        }}
        onBlur={scheduleClose}
        className="w-full px-3 py-2 border rounded-lg text-sm focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 disabled:bg-gray-50 disabled:text-gray-400"
        placeholder={
          loading
            ? t('profiles.modelSearchLoading')
            : t('profiles.modelSearchPlaceholder')
        }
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
                      <ModelBadges model={m} />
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
