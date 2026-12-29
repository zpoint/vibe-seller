/**
 * Regression: switching tasks must not be clobbered by a slower earlier
 * load. Selecting a task fans out several awaited fetches; if the user
 * clicks a second task before the first resolves, the first (slower)
 * load's responses used to land LAST and revert the selection — the
 * detail pane snapped back to the task you navigated away from
 * ("clicking the other task does nothing"), most visibly when leaving a
 * running task whose message load is heavy.
 *
 * loadTaskById claims a monotonic seq and drops its state writes once a
 * newer load has superseded it. These tests pin that guard.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { loadTaskById, type LoadTaskDeps } from '../handlers/loadTaskById'

function deferred<T>() {
  let resolve!: (v: T) => void
  const promise = new Promise<T>(r => { resolve = r })
  return { promise, resolve }
}

function makeDeps(getImpl: (url: string) => Promise<unknown>) {
  const seqRef = { current: 0 }
  // The two values the load merges into are held, so a functional update
  // applies the way React applies it.
  const state = { items: [] as { id: string; type: string }[], question: null as unknown }
  const apply = <T,>(cur: T, v: unknown): T =>
    typeof v === 'function' ? (v as (p: T) => T)(cur) : v as T
  const fns = {
    setSelectedTask: vi.fn(),
    setAgentMessages: vi.fn(), setTodoItems: vi.fn(), setSelectedAnswers: vi.fn(),
    setOtherInputs: vi.fn(), setShowOtherInput: vi.fn(), setChatInput: vi.fn(),
    setChatAttachments: vi.fn(),
    setPendingQuestions: vi.fn((v: unknown) => { state.question = apply(state.question, v) }),
    setConversationItems: vi.fn((v: unknown) => { state.items = apply(state.items, v) }),
  }
  const deps = { api: { get: getImpl }, seqRef, ...fns } as unknown as LoadTaskDeps
  return { deps, seqRef, fns, state }
}

// Immediate responses for the secondary fetches; the task GET is routed
// per-id so a specific task can be made slow.
function router(taskGet: (id: string) => Promise<unknown>) {
  return (url: string): Promise<unknown> => {
    if (/\/api\/tasks\/[^/]+$/.test(url)) return taskGet(url.split('/').pop() as string)
    if (url.endsWith('/questions/pending')) return Promise.resolve({ pending: false })
    if (url.endsWith('/messages')) return Promise.resolve([])
    return Promise.resolve({})
  }
}

describe('loadTaskById stale-response guard', () => {
  beforeEach(() => vi.clearAllMocks())

  it('a slow earlier load does NOT clobber a newer selection', async () => {
    const slowA = deferred<unknown>()
    const { deps, fns } = makeDeps(router(id =>
      id === 'A' ? slowA.promise : Promise.resolve({ id, todos: null }),
    ))

    // Click A (its task GET hangs), then click B (resolves immediately).
    const pA = loadTaskById('A', deps)
    const pB = loadTaskById('B', deps)
    await pB

    // B is fully applied.
    expect(fns.setSelectedTask).toHaveBeenLastCalledWith(
      expect.objectContaining({ id: 'B' }))

    // Now A finally resolves — it must apply NOTHING (superseded).
    fns.setSelectedTask.mockClear()
    fns.setConversationItems.mockClear()
    slowA.resolve({ id: 'A', todos: null })
    await pA

    expect(fns.setSelectedTask).not.toHaveBeenCalled()
    expect(fns.setConversationItems).not.toHaveBeenCalled()
  })

  it('the latest selection always wins regardless of resolve order', async () => {
    const slowA = deferred<unknown>()
    const { deps, fns } = makeDeps(router(id =>
      id === 'A' ? slowA.promise : Promise.resolve({ id, todos: null }),
    ))
    const pA = loadTaskById('A', deps)
    const pB = loadTaskById('B', deps)
    await pB
    slowA.resolve({ id: 'A', todos: null })
    await pA
    // Every setSelectedTask call that happened was for B, never A.
    for (const call of fns.setSelectedTask.mock.calls) {
      expect(call[0]).toEqual(expect.objectContaining({ id: 'B' }))
    }
    expect(fns.setSelectedTask).toHaveBeenCalled()
  })

  it('a single (uncontested) load applies its full state', async () => {
    const { deps, fns } = makeDeps(router(id => Promise.resolve({ id, todos: null })))
    await loadTaskById('solo', deps)
    expect(fns.setSelectedTask).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'solo' }))
    expect(fns.setConversationItems).toHaveBeenCalled()
  })

  it('recovers a pending image-confirm card on load', async () => {
    const get = (url: string): Promise<unknown> => {
      if (url.endsWith('/image/pending')) return Promise.resolve({
        pending: true, request_id: 'r9', prompt: 'white bg',
        model: 'nano-banana-pro',
        models: [{ id: 'nano-banana-pro', provider: 'kie', label: 'Nano Banana Pro', usd: 0.1, cny: 0.7 }],
        reference_images: ['uploads/a.png'], kind: 'main',
      })
      if (/\/api\/tasks\/[^/]+$/.test(url)) return Promise.resolve({ id: 'T', todos: null })
      if (url.endsWith('/questions/pending')) return Promise.resolve({ pending: false })
      return Promise.resolve([])  // messages
    }
    const { deps, state } = makeDeps(get)
    await loadTaskById('T', deps)
    // The final conversation set includes the re-rendered confirm card.
    const items = state.items as unknown as { type: string; imageRequest?: { requestId: string; resolved?: boolean; referenceImages?: string[] } }[]
    const card = items.find(i => i.type === 'image_request')
    expect(card).toBeTruthy()
    expect(card!.imageRequest!.requestId).toBe('r9')
    expect(card!.imageRequest!.resolved).toBe(false)
    expect(card!.imageRequest!.referenceImages).toEqual(['uploads/a.png'])
  })

  it('does not add a card when no image is pending', async () => {
    const { deps, state } = makeDeps(router(id => Promise.resolve({ id, todos: null })))
    await loadTaskById('none', deps)
    const items = state.items
    expect(items.some(i => i.type === 'image_request')).toBe(false)
  })

  it('clears the previous task detail up front so the switch is instant', async () => {
    const { deps, fns } = makeDeps(router(id => Promise.resolve({ id, todos: null })))
    await loadTaskById('X', deps)
    // The conversation is cleared to [] before the (async) refill,
    // so a slow link never shows the old task's content under the new head.
    expect(fns.setConversationItems).toHaveBeenNthCalledWith(1, [])
  })
})

describe('loadTaskById keeps cards that arrive while it loads', () => {
  // Observed in CI: /image/pending answered (nothing pending) before the
  // agent's image request reached the server; the SSE card was appended,
  // then the slower transcript fetch resolved and its set replaced the
  // conversation — the card vanished and the agent waited forever.
  it('a live image card and question survive the load', async () => {
    const msgs = deferred<unknown>()
    const get = (url: string): Promise<unknown> => {
      if (/\/api\/tasks\/[^/]+$/.test(url)) return Promise.resolve({ id: 'T', todos: null })
      if (url.endsWith('/questions/pending')) return Promise.resolve({ pending: false })
      if (url.endsWith('/image/pending')) return Promise.resolve({ pending: false })
      if (url.endsWith('/messages')) return msgs.promise
      return Promise.resolve([])
    }
    const { deps, state } = makeDeps(get)
    // The previous task's card is on screen when the load starts.
    state.items = [{ id: 'imgreq-old', type: 'image_request' }]
    const liveQ = { request_id: 'q1', questions: [{ question: 'Which?' }] }

    const p = loadTaskById('T', deps)
    await new Promise(r => setTimeout(r, 0))
    state.items = [
      ...state.items,
      { id: 'imgreq-r1', type: 'image_request' },
      { id: 'question-q1', type: 'question' },
    ]
    state.question = liveQ
    msgs.resolve([])
    await p

    const ids = state.items.map(i => i.id)
    expect(ids).toContain('imgreq-r1')
    expect(ids).toContain('question-q1')
    expect(ids).not.toContain('imgreq-old')
    expect(state.question).toEqual(liveQ)
  })
})
