import { useEffect, useState } from 'react'

/** A preset's live model list (its ``model_source``), for the picker.
 *
 *  Loads ``/api/profiles/model-sources/{source}/models`` for the source
 *  a preset declares. ``null`` = not loaded (or no source): the static
 *  chips stay. An empty array = loaded but empty; ``failed`` = the
 *  request errored (chips again, with a hint). The free-text model
 *  field accepts any id regardless — the picker is a convenience.
 */
export interface DynamicModel {
  id: string
  name: string
  context_length?: number
  vision?: boolean
}

type Loaded = { source: string; models: DynamicModel[] | null; failed: boolean }

export function useModelSourceModels(
  modelSource: string | undefined,
): { models: DynamicModel[] | null; failed: boolean } {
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
    return { models: null, failed: false }
  }
  return { models: loaded.models, failed: loaded.failed }
}
