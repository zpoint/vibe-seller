import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { DynamicModel } from '../hooks/useModelSourceModels'
import { ModelBadges } from './ModelBadges'

/** The Model field itself for presets that serve a live catalog
 *  (``model_source``, e.g. OpenRouter) — ONE combobox instead of a
 *  separate search box above a separate id field. Opening it (focus
 *  or click) browses the WHOLE live list with the current model
 *  highlighted and scrolled into view; editing the text turns it into
 *  a search (each row: name, id, context + vision badges); picking a
 *  row fills the field, and any free-typed id is accepted (the
 *  save-time probe gates it). Escape or a blur without picking ends
 *  the interaction — the field keeps the committed value and the next
 *  open browses again. While the list loads the same control stays an
 *  editable field — typing works, the dropdown shows a loading row —
 *  and a failed load leaves it a plain free-text field with the
 *  failed hint. Presets with a short static list keep the chips +
 *  plain field.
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
  // The filter text of the CURRENT interaction, separate from the
  // committed value: null until the user edits the field, so opening
  // it browses the whole list (the current model highlighted) instead
  // of filtering to whatever the field holds. Typing turns it into a
  // search; blurring, escaping or picking ends the interaction and
  // the next open browses again.
  const [query, setQuery] = useState<string | null>(null)
  const blurTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const listRef = useRef<HTMLUListElement | null>(null)

  const filtered = useMemo(() => {
    // Browsing (no query): every row — the user clicked to see the
    // list, not to search for the id already in the field. Searching:
    // matches only, capped.
    const q = (query ?? '').trim().toLowerCase()
    if (!q) return models
    const hits = models.filter(
      (m) => m.id.toLowerCase().includes(q) || m.name.toLowerCase().includes(q),
    )
    return hits.slice(0, MAX_SHOWN)
  }, [models, query])

  // A click on an item fires before the input's blur; delay the close
  // so the pick registers. The interaction's query dies with it.
  const scheduleClose = () => {
    if (blurTimer.current) clearTimeout(blurTimer.current)
    blurTimer.current = setTimeout(() => {
      setOpen(false)
      setQuery(null)
    }, 150)
  }
  const cancelClose = () => {
    if (blurTimer.current) clearTimeout(blurTimer.current)
  }

  // The dropdown serves the live list only: a failed load has no rows
  // to offer, so the control is just the free-text field.
  const listOpen = open && status !== 'failed'

  // Cap the dropdown to the space left inside the scrolling modal
  // before paint, so it never opens clipped (see dropdownMaxHeight).
  // While browsing, bring the current model's row into view.
  useLayoutEffect(() => {
    if (!listOpen) return
    const input = inputRef.current
    const list = listRef.current
    if (!input || !list) return
    list.style.maxHeight = `${dropdownMaxHeight(input)}px`
    if (query === null) {
      list
        .querySelector('[aria-selected="true"]')
        ?.scrollIntoView?.({ block: 'nearest' })
    }
  }, [listOpen, query])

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
          setQuery(e.target.value)
          setOpen(true)
        }}
        onKeyDown={(e) => {
          // Escape ends the interaction: close, keep the committed
          // value, browse from scratch next time.
          if (e.key === 'Escape') {
            setOpen(false)
            setQuery(null)
          }
        }}
        onFocus={() => {
          cancelClose()
          setOpen(true)
        }}
        onBlur={scheduleClose}
        className="w-full px-3 py-2 pr-8 border rounded-lg text-sm font-mono focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500"
        placeholder={t('profiles.modelPlaceholder')}
        data-testid="model-search-input"
      />
      {/* The field is a picker: a chevron says so at a glance. It only
          decorates (the input itself opens the list on focus/click) and
          is absent in the failed state, where the control is a plain
          free-text field. */}
      {status !== 'failed' && (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-gray-400 text-xs"
        >
          ▾
        </span>
      )}
      {listOpen && (
        <>
          <div
            className="fixed inset-0 z-10"
            onClick={() => {
              setOpen(false)
              setQuery(null)
            }}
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
                          setQuery(null)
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
