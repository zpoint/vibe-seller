import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { DynamicModel } from '../hooks/useModelSourceModels'
import { ModelBadges } from './ModelBadges'

/** The Model field itself for presets that serve a live catalog
 *  (``model_source``, e.g. OpenRouter) — ONE combobox instead of a
 *  separate search box above a separate id field. Typing filters the
 *  live list in a dropdown under the field (each row: name, id,
 *  context + vision badges); picking a row fills the field, and any
 *  free-typed id is accepted (the save-time probe gates it). While
 *  the list loads the same control stays an editable field — typing
 *  works, the dropdown shows a loading row — and a failed load
 *  leaves it a plain free-text field with the failed hint. Presets
 *  with a short static list keep the chips + plain field.
 */

const MAX_SHOWN = 50

const DESIGN_MAX_HEIGHT = 256
const MIN_MAX_HEIGHT = 120

/** The nearest ancestor that scrolls vertically, if any. */
function findScrollParent(el: HTMLElement): HTMLElement | null {
  let node = el.parentElement
  while (node) {
    const overflowY = getComputedStyle(node).overflowY
    if (overflowY === 'auto' || overflowY === 'scroll') return node
    node = node.parentElement
  }
  return null
}

/** The max height the dropdown may take. The modal scrolls
 *  (``max-h-[90vh] overflow-y-auto``), and an absolutely-positioned
 *  dropdown below the field is clipped at its visible bottom edge —
 *  so on a short viewport the list is capped to the space actually
 *  left, floored so a tiny gap still yields a usable list and capped
 *  at the design height when space is plentiful. */
function dropdownMaxHeight(input: HTMLElement): number {
  const scroller = findScrollParent(input)
  if (!scroller) return DESIGN_MAX_HEIGHT
  const space =
    scroller.getBoundingClientRect().bottom -
    input.getBoundingClientRect().bottom -
    8
  return Math.max(MIN_MAX_HEIGHT, Math.min(DESIGN_MAX_HEIGHT, space))
}

export type ModelListStatus = 'loading' | 'ready' | 'failed'

export function ProfileModalModelCombobox({
  value,
  onChange,
  models,
  status,
  onPick,
  inputId,
}: {
  value: string
  onChange: (value: string) => void
  models: DynamicModel[]
  status: ModelListStatus
  onPick: (model: DynamicModel) => void
  inputId: string
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const blurTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const listRef = useRef<HTMLUListElement | null>(null)

  // The field's own text is the query — a picked id re-filters to
  // itself, a partial id filters as you type.
  const filtered = useMemo(() => {
    const q = value.trim().toLowerCase()
    const hits = q
      ? models.filter(
          (m) =>
            m.id.toLowerCase().includes(q) ||
            m.name.toLowerCase().includes(q),
        )
      : models
    return hits.slice(0, MAX_SHOWN)
  }, [models, value])

  // A click on an item fires before the input's blur; delay the close
  // so the pick registers.
  const scheduleClose = () => {
    if (blurTimer.current) clearTimeout(blurTimer.current)
    blurTimer.current = setTimeout(() => setOpen(false), 150)
  }
  const cancelClose = () => {
    if (blurTimer.current) clearTimeout(blurTimer.current)
  }

  // The dropdown serves the live list only: a failed load has no rows
  // to offer, so the control is just the free-text field.
  const listOpen = open && status !== 'failed'

  // Cap the dropdown to the space left inside the scrolling modal
  // before paint, so it never opens clipped (see dropdownMaxHeight).
  useLayoutEffect(() => {
    if (!listOpen) return
    const input = inputRef.current
    const list = listRef.current
    if (!input || !list) return
    list.style.maxHeight = `${dropdownMaxHeight(input)}px`
  }, [listOpen])

  return (
    <div className="relative" data-testid="model-search">
      <input
        ref={inputRef}
        id={inputId}
        type="text"
        role="combobox"
        aria-expanded={listOpen}
        aria-busy={status === 'loading'}
        value={value}
        onChange={(e) => {
          onChange(e.target.value)
          setOpen(true)
        }}
        onFocus={() => {
          cancelClose()
          setOpen(true)
        }}
        onBlur={scheduleClose}
        className="w-full px-3 py-2 border rounded-lg text-sm font-mono focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500"
        placeholder={t('profiles.modelPlaceholder')}
        data-testid="model-search-input"
      />
      {listOpen && (
        <>
          <div
            className="fixed inset-0 z-10"
            onClick={() => setOpen(false)}
            aria-hidden="true"
          />
          <ul
            ref={listRef}
            role="listbox"
            data-testid="model-search-list"
            className="absolute z-20 left-0 right-0 mt-1 max-h-64 overflow-y-auto bg-white border rounded-lg shadow-lg"
          >
            {status === 'loading' ? (
              <li className="px-3 py-2 text-sm text-gray-500">
                {t('profiles.modelSearchLoading')}
              </li>
            ) : (
              <>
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
              </>
            )}
          </ul>
        </>
      )}
    </div>
  )
}
