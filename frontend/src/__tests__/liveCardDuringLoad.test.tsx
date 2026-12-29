/**
 * A card that arrives over SSE while a task is opening stays on screen.
 *
 * The event and the last detail response can land back to back, with no
 * render between them: the load then has to merge with the state React
 * holds, not with the state of the last render. Otherwise the confirm
 * card disappears and the agent waits on a card nobody can see.
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { act, screen } from '@testing-library/react'
import { bootApp } from '../test/appHarness'

vi.mock('../lib/telemetry', () => ({
  sendEvent: vi.fn(), lengthBucket: () => 'small', ageBucket: () => 'new',
  registerUserHash: vi.fn(), unregisterUserHash: vi.fn(),
}))

const QUESTION = 'Which marketplace should I check first?'

describe('a card that arrives while the task is opening', () => {
  afterEach(() => { vi.unstubAllGlobals() })

  it('is kept when the load finishes before the next render', async () => {
    window.history.pushState({}, '', '/tasks/task-1')
    let releaseMessages: () => void = () => {}
    const { sources } = await bootApp({
      task: { status: 'running' },
      route: (url) => url === '/api/tasks/task-1/messages'
        ? new Promise(resolve => {
          releaseMessages = () => resolve({ ok: true, status: 200, json: async () => [] })
        })
        : undefined,
    })

    // One act: React renders only when it exits, so the load resumes
    // while both events are still queued state updates.
    await act(async () => {
      for (const data of [
        { type: 'image_request', task_id: 'task-1', request_id: 'r1', prompt: 'white background' },
        { type: 'task_questions', task_id: 'task-1', request_id: 'q1', questions: [{ question: QUESTION }] },
      ]) {
        for (const es of sources) es.onmessage?.({ data: JSON.stringify(data) } as MessageEvent)
      }
      releaseMessages()
      await new Promise(r => setTimeout(r, 0))
    })

    expect(screen.getByTestId('image-request-card')).toBeInTheDocument()
    expect(screen.getAllByText(QUESTION).length).toBeGreaterThan(0)
  })
})
