/**
 * The pending default of a live-catalog preset never overwrites a
 * model the user typed first — checked at WRITE time.
 *
 * The contract lives in useModelEnvSync's resolution effect ("anything
 * the user typed or picked first wins"). A loaded CI runner once
 * produced the interleaving this file pins: the effect ran through a
 * closure captured BEFORE the user's typing committed, so its
 * render-time blank check read a stale empty field and the raw-alias
 * fallback overwrote the typed id. Black-box event order cannot
 * reproduce that reliably (React flushes the effect first in every
 * natural ordering — the window needs scheduler pressure), so these
 * tests hold the write the effect performs, captured from the
 * pre-typing render, and invoke it after the typed state has
 * committed: the stale-closure execution itself, deterministically.
 */
import { useEffect, useState } from 'react'
import { render, act } from '@testing-library/react'
import { describe, it, expect } from 'vitest'
import { useModelEnvSync, type EnvRow } from '../hooks/useModelEnvSync'
import type { DynamicModel } from '../hooks/useModelSourceModels'

const MODEL_KEY = 'ANTHROPIC_MODEL'

/** Everything the harness exposes, at its LATEST render. */
type SyncApi = ReturnType<typeof useModelEnvSync>

type Holder = {
  api?: SyncApi
  setEnvVars?: React.Dispatch<React.SetStateAction<EnvRow[]>>
  envVars?: EnvRow[]
  name?: string
}

const makeHarness = (dynamicModels?: DynamicModel[] | null) => {
  const holder: Holder = {}
  const Harness = () => {
    const [envVars, setEnvVars] = useState<EnvRow[]>([
      { key: MODEL_KEY, value: '' },
    ])
    const [name, setName] = useState('')
    const api = useModelEnvSync({
      envVars,
      setEnvVars,
      staticCatalogs: [],
      dynamicModels: dynamicModels ?? null,
      dynamicLoading: false,
      nameEdited: false,
      setName,
      providerName: 'OpenRouter',
    })
    useEffect(() => {
      holder.api = api
      holder.setEnvVars = setEnvVars
      holder.envVars = envVars
      holder.name = name
    }, [api, envVars, name])
    return null
  }
  render(<Harness />)
  return holder
}

const modelValue = (holder: { envVars?: EnvRow[] }) =>
  holder.envVars!.find((r) => r.key === MODEL_KEY)!.value

const RAW_ALIAS = '~anthropic/claude-sonnet-latest[1m]'
const TYPED = 'z-ai/glm-5.3'
const ENTRY: DynamicModel = {
  id: '~anthropic/claude-sonnet-latest',
  name: 'Anthropic: Claude Sonnet Latest',
  context_length: 1000000,
}

describe('useModelEnvSync pending default (stale-closure invocation)', () => {
  it('a raw-alias fallback invoked after typing leaves the typed model', () => {
    const holder = makeHarness()
    // The write the resolution effect would perform, captured while
    // the field is still blank (the pre-typing render's closure).
    const staleSync = holder.api!.syncModel
    act(() => {
      holder.setEnvVars!([{ key: MODEL_KEY, value: TYPED }])
    })
    expect(modelValue(holder)).toBe(TYPED)
    // The effect fires now — through the closure captured above.
    act(() => {
      staleSync(RAW_ALIAS, undefined, undefined, { onlyIfBlank: true })
    })
    expect(modelValue(holder)).toBe(TYPED)
  })

  it('a matched catalog entry invoked after typing leaves the typed model', () => {
    const holder = makeHarness([ENTRY])
    const staleSync = holder.api!.syncModel
    act(() => {
      holder.setEnvVars!([{ key: MODEL_KEY, value: TYPED }])
    })
    expect(modelValue(holder)).toBe(TYPED)
    act(() => {
      staleSync(ENTRY.id, ENTRY.context_length, undefined, {
        onlyIfBlank: true,
      })
    })
    expect(modelValue(holder)).toBe(TYPED)
  })

  it('a pending rename whose write was skipped never renames', () => {
    // The rename side of the same race: the resolution scheduled its
    // model write (skipped — typed) and its rename together, so the
    // rename arrives at a commit whose field holds the typed id.
    const holder = makeHarness([ENTRY])
    act(() => {
      holder.setEnvVars!([{ key: MODEL_KEY, value: TYPED }])
    })
    // Arm the pending default the way applyPreset does; the typed
    // field is already committed, so the write it schedules skips.
    act(() => {
      holder.api!.setPendingModel(RAW_ALIAS)
    })
    // The pending rename's effect ran with that commit: the field
    // holds the typed id, not the entry's, so no rename fired — the
    // name the typing gave (none in this harness) stays.
    expect(modelValue(holder)).toBe(TYPED)
    expect(holder.name).toBe('')
  })

  it('the same calls on a blank field still fill the default', () => {
    const holder = makeHarness()
    act(() => {
      holder.api!.syncModel(RAW_ALIAS, undefined, undefined, {
        onlyIfBlank: true,
      })
    })
    expect(modelValue(holder)).toBe(RAW_ALIAS)
    const holder2 = makeHarness([ENTRY])
    act(() => {
      holder2.api!.syncModel(ENTRY.id, ENTRY.context_length, undefined, {
        onlyIfBlank: true,
      })
    })
    expect(modelValue(holder2)).toBe(ENTRY.id)
  })

  it('a pending rename whose write landed renames', () => {
    const holder = makeHarness([ENTRY])
    act(() => {
      holder.api!.setPendingModel(RAW_ALIAS)
    })
    // The write landed (blank field), so the rename followed it.
    expect(modelValue(holder)).toBe(ENTRY.id)
    expect(holder.name).toBe('OpenRouter - Claude Sonnet Latest')
  })
})
