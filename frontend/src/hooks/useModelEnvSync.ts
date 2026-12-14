import { useEffect, useState } from 'react'
import type { Dispatch, SetStateAction } from 'react'
import {
  MAX_CONTEXT_KEY,
  modelWindow,
  WINDOW_KEY,
} from '../components/contextWindow'
import {
  findCatalogEntry,
  type DynamicModel,
} from './useModelSourceModels'

/** The model field's env-row bookkeeping, extracted from ProfileModal
 *  to keep that file under the 800-line limit.
 *
 *  Owns the main model row (``ANTHROPIC_MODEL``), the per-tier rows
 *  that mirror it, and the auto-compact window row that follows the
 *  model — plus the deferred default of a live-catalog preset (see
 *  the resolution effect).
 */

export type EnvRow = { key: string; value: string }

// The per-tier model aliases a preset points at the flagship. When the
// user switches the main model, every slot that mirrored the previous
// main value follows it (so e.g. Kimi's all-same slots stay coherent),
// while a distinct fast/haiku tier (e.g. deepseek-flash) is left be.
// ANTHROPIC_SMALL_FAST_MODEL is legacy but kept so editing an older
// profile that still sets it stays coherent.
const MODEL_TIER_KEYS = [
  'ANTHROPIC_DEFAULT_OPUS_MODEL',
  'ANTHROPIC_DEFAULT_SONNET_MODEL',
  'ANTHROPIC_DEFAULT_HAIKU_MODEL',
  'ANTHROPIC_DEFAULT_FABLE_MODEL',
  'ANTHROPIC_SMALL_FAST_MODEL',
  'CLAUDE_CODE_SUBAGENT_MODEL',
]

const MODEL_KEY = 'ANTHROPIC_MODEL'

/** One preset's static catalog, for window lookups. */
type StaticCatalog = { id: string; window?: number }[] | undefined

export function useModelEnvSync({
  envVars,
  setEnvVars,
  staticCatalogs,
  dynamicModels,
  dynamicLoading,
  nameEdited,
  setName,
  providerName,
}: {
  envVars: EnvRow[]
  setEnvVars: Dispatch<SetStateAction<EnvRow[]>>
  staticCatalogs: StaticCatalog[]
  dynamicModels: DynamicModel[] | null
  dynamicLoading: boolean
  nameEdited: boolean
  setName: (name: string) => void
  providerName: string | undefined
}) {
  const getEnvValue = (key: string) =>
    envVars.find((e) => e.key === key)?.value ?? ''

  // A live-catalog preset's seeded default, waiting for its list (see
  // the resolution effect below). Null = nothing pending.
  const [pendingModel, setPendingModel] = useState<string | null>(null)

  const applyAutoName = (modelLabel: string) => {
    if (nameEdited) return
    if (providerName && modelLabel) setName(`${providerName} - ${modelLabel}`)
  }

  // Switch the main model, dragging along any per-tier alias that
  // mirrored the previous main value (see MODEL_TIER_KEYS) so a
  // provider whose slots are all-the-same stays coherent. Each model
  // has its own context window, so the window follows the model: the
  // catalog's value for a known id (1M for a `[1m]` id) — the STATIC
  // catalogs or the LIVE list (a typed or pasted id that matches the
  // loaded list carries its context_length too) — else blank for the
  // user to fill. A picker that already knows the model's window (a
  // live-catalog entry carries its context_length) passes it
  // explicitly. The max-context row is cleared rather than copied — it
  // sizes every tier, and the server sets it only when every tier
  // holds the window.
  //
  // ``onlyIfBlank`` serves the pending default: when the model row
  // already holds a model AT UPDATE TIME the whole write is skipped —
  // the user typed or picked one first. The check reads the state the
  // functional update sees (``prev``), never the render's closure: a
  // pending-default effect can carry a closure from before the user's
  // edit landed, and a render-time read would let it overwrite the
  // typed model (observed once in CI; see
  // modelEnvSyncPendingDefault.test.tsx).
  const syncModel = (
    newModel: string,
    windowOverride?: number,
    liveModels?: DynamicModel[] | null,
    opts?: { onlyIfBlank?: boolean },
  ) => {
    const window =
      windowOverride ??
      modelWindow(newModel, [
        ...staticCatalogs,
        ...(liveModels
          ? [liveModels.map((m) => ({ id: m.id, window: m.context_length }))]
          : []),
      ])
    // The next env rows for a model switch, pure in its inputs.
    const nextVars = (prev: EnvRow[]): EnvRow[] => {
      const oldModel = prev.find((e) => e.key === MODEL_KEY)?.value ?? ''
      let found = false
      let next = prev.map((row) => {
        if (row.key === MODEL_KEY) {
          found = true
          return { ...row, value: newModel }
        }
        if (
          MODEL_TIER_KEYS.includes(row.key) &&
          oldModel !== '' &&
          row.value === oldModel
        ) {
          return { ...row, value: newModel }
        }
        return row
      })
      if (!found) next.push({ key: MODEL_KEY, value: newModel })
      // The window follows the model on every change. A pick that
      // lands on the id already in the field (typed in full, or
      // re-picked) still applies its window — but only to a BLANK
      // row, so a window the user set by hand survives a re-pick of
      // the same model.
      const windowBlank = !(
        next.find((row) => row.key === WINDOW_KEY)?.value ?? ''
      ).trim()
      if (newModel !== oldModel || (windowOverride !== undefined && windowBlank)) {
        // The max-context row sizes every tier at once, so a value the
        // picked model does not hold must go. But when the picked
        // model's window EQUALS it — a provider whose models all share
        // one window (e.g. Qwen's 983616) — the value is exactly right:
        // keep it, and with it the context badge the preset showed
        // (the badge reads MAX_CONTEXT, never AUTO_COMPACT).
        const currentMax = parseInt(
          (next.find((row) => row.key === MAX_CONTEXT_KEY)?.value ?? '').trim(),
          10,
        )
        if (!Number.isInteger(currentMax) || currentMax !== window) {
          next = next.filter((row) => row.key !== MAX_CONTEXT_KEY)
        }
        const value = window ? String(window) : ''
        if (next.some((row) => row.key === WINDOW_KEY)) {
          next = next.map((row) =>
            row.key === WINDOW_KEY ? { ...row, value } : row,
          )
        } else {
          next.push({ key: WINDOW_KEY, value })
        }
      }
      return next
    }
    if (!opts?.onlyIfBlank) {
      setEnvVars(nextVars)
      return
    }
    setEnvVars((prev) => {
      const current = prev.find((e) => e.key === MODEL_KEY)?.value ?? ''
      if (current !== '') return prev
      return nextVars(prev)
    })
  }

  // Chips are a quick-fill for the always-editable model text field.
  const chooseModel = (opt: { id: string; label: string }) => {
    syncModel(opt.id)
    applyAutoName(opt.label)
  }

  // A live-catalog pick: same effect as a chip, but the window comes
  // from the catalog entry itself (its context_length), and the auto
  // name drops the vendor prefix OpenRouter puts in display names
  // ("Anthropic: Claude Sonnet Latest" -> "Claude Sonnet Latest").
  const chooseDynamic = (m: DynamicModel) => {
    syncModel(m.id, m.context_length)
    applyAutoName(m.name.replace(/^[^:]+:\s*/, '') || m.id)
  }

  // The auto name the pending resolution wants, waiting for its model
  // write's verdict (the effect below applies it). Null = none.
  const [pendingRename, setPendingRename] = useState<{
    id: string
    label: string
  } | null>(null)

  // Resolve a live-catalog preset's default once its list settles: the
  // catalog entry the seeded alias points at (its id minus any Claude
  // Code bracket suffix) fills the field as if picked — a real catalog
  // id with its display name, badges and context window. No such entry,
  // or a failed load, falls back to the raw alias (it still works
  // server-side). Anything the user typed or picked first wins — never
  // overwrite them — and editing an existing profile never runs this:
  // applyPreset is the only thing that arms it. The blank check runs
  // at WRITE time (onlyIfBlank): this effect's closure can predate the
  // user's edit, and the render-time check below is only a fast path.
  useEffect(() => {
    if (!pendingModel || dynamicLoading) return
    setPendingModel(null)
    if (getEnvValue(MODEL_KEY) !== '') return
    const entry = findCatalogEntry(dynamicModels, pendingModel)
    if (entry) {
      syncModel(entry.id, entry.context_length, undefined, {
        onlyIfBlank: true,
      })
      // The rename follows the write, not the call: whether the write
      // landed is only knowable at the commit both schedule together,
      // where the effect below compares the field against this id.
      setPendingRename({
        id: entry.id,
        label: entry.name.replace(/^[^:]+:\s*/, '') || entry.id,
      })
      return
    }
    syncModel(pendingModel, undefined, undefined, { onlyIfBlank: true })
    // The closures above are recreated every render; only the pending
    // default and the list's arrival may re-arm resolution.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingModel, dynamicLoading, dynamicModels])

  // Apply the pending resolution's auto name only when its model write
  // landed: the field, at the commit this rename arrived with, must
  // hold the id the write resolved to. A typed model left the write
  // skipped (the field holds the typed id instead), so the name the
  // typing gave stays. (A user typing AFTER the write landed renames
  // in their own event, which runs after this — their name wins.)
  useEffect(() => {
    if (!pendingRename) return
    setPendingRename(null)
    if (getEnvValue(MODEL_KEY) === pendingRename.id) {
      applyAutoName(pendingRename.label)
    }
    // The closures above are recreated every render; only the pending
    // rename may re-arm this.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingRename])

  return {
    pendingModel,
    setPendingModel,
    syncModel,
    chooseModel,
    chooseDynamic,
    applyAutoName,
  }
}
