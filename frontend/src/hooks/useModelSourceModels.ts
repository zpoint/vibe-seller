import { useEffect, useState } from 'react'

/** A preset's live model list (its ``model_source``), for the picker.
 *
 *  Loads ``/api/profiles/model-sources/{source}/models`` for the source
 *  a preset declares. ``loading`` is true while that request is in
 *  flight — the picker renders its disabled placeholder, never the
 *  static chips (they are the FAILED fallback, not a loading state).
 *  ``null`` models with ``loading: false`` = no source declared: the
 *  static chips are that preset's intended picker. An empty array =
 *  loaded but empty; ``failed`` = the request errored (chips again,
 *  with a hint). The free-text model field accepts any id regardless —
 *  the picker is a convenience.
 */
export interface DynamicModel {
  id: string
  name: string
  context_length?: number
  vision?: boolean
}

type Loaded = { source: string; models: DynamicModel[] | null; failed: boolean }

/** The live-catalog entry a preset's seeded default resolves to: its
 *  id with any Claude Code bracket suffix (``[1m]``) stripped — the
 *  suffix is a client-side context hint, never part of a catalog id —
 *  or null when the list holds no such model. */
export function findCatalogEntry(
  models: DynamicModel[] | null,
  id: string,
): DynamicModel | null {
  const want = id.trim().replace(/\[[^\]]*\]$/, '')
  if (!want) return null
  return models?.find((m) => m.id === want) ?? null
}

export function useModelSourceModels(
  modelSource: string | undefined,
): { models: DynamicModel[] | null; failed: boolean; loading: boolean } {
  // State is keyed by the source it belongs to; while it lags the
  // current source (a switch, or no source at all) the hook reports
  // "not loaded" — derived at render, never via a sync setState.
  const [loaded, setLoaded] = useState<Loaded>({
    source: '',
    models: null,
    failed: false,
  })

  useEffect(() => {
    if (!modelSource) return
    let cancelled = false
    fetch(
      `/api/profiles/model-sources/${encodeURIComponent(modelSource)}/models`,
      { credentials: 'include' },
    )
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error('http'))))
      .then((data) => {
        if (!cancelled) {
          setLoaded({
            source: modelSource,
            models: data.models || [],
            failed: false,
          })
        }
      })
      .catch(() => {
        if (!cancelled) {
          setLoaded({ source: modelSource, models: null, failed: true })
        }
      })
    return () => {
      cancelled = true
    }
  }, [modelSource])

  if (loaded.source !== modelSource || !modelSource) {
    // A declared source whose result hasn't arrived yet (for this
    // source) is LOADING — not "no source". Only the latter means the
    // static chips are the intended picker.
    return { models: null, failed: false, loading: !!modelSource }
  }
  return { models: loaded.models, failed: loaded.failed, loading: false }
}
