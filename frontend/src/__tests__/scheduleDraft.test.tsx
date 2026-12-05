/**
 * A chat becomes a schedule the user saves: the agent's draft
 * (a `schedule_draft` task message) renders as a card in the
 * conversation, and opens the ordinary create form prefilled from it —
 * prompt, timing the user stated, the background README — which sends
 * the draft reference so the card can show what it became.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { CreateScheduleModal } from '../components/CreateScheduleModal'
import { ScheduleDraftCard } from '../components/conversation/ScheduleDraftCard'
import { buildConversationItems } from '../lib/conversation'
import { api } from '../api'
import { i18nTestInstance } from '../test/helpers'
import { makeSchedule, makeTask } from '../test/factories'
import type { ScheduleDraft } from '../types'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
}))
vi.mock('../lib/telemetry', () => ({ sendEvent: vi.fn() }))

const mockGet = api.get as ReturnType<typeof vi.fn>
const mockPost = api.post as ReturnType<typeof vi.fn>

const DRAFT: ScheduleDraft = {
  draft_id: 'd-1',
  title: 'Weekly sales summary',
  prompt: 'Export last week sales, total by SKU, send to the ops group.',
  context: '## Path\nReports > Business Reports\n\n## Rule\nSkip refunds',
  store_id: 'store-a',
  store_name: 'acme',
  per_store: false,
  schedule_type: 'weekly',
  interval_value: null,
  schedule_time: '08:30',
  schedule_day: 1,
  timezone: null,
  schedule_id: null,
}

beforeEach(() => {
  mockGet.mockReset().mockResolvedValue({})
  mockPost.mockReset().mockResolvedValue(makeSchedule())
})

const wrap = (ui: React.ReactNode) =>
  render(<I18nextProvider i18n={i18nTestInstance}>{ui}</I18nextProvider>)

describe('history', () => {
  it('a schedule_draft message becomes a draft item in place', () => {
    const items = buildConversationItems(
      [
        { role: 'user', content: 'make this weekly', created_at: '2026-12-01T00:00:00Z' },
        { role: 'schedule_draft', content: JSON.stringify(DRAFT), created_at: '2026-12-01T00:00:01Z' },
      ],
      makeTask(),
    )
    const draft = items.find(i => i.type === 'schedule_draft')
    expect(draft?.scheduleDraft?.draft_id).toBe('d-1')
    expect(items.indexOf(draft!)).toBe(1)
  })
})

describe('card', () => {
  it('shows the draft and opens the form', () => {
    const onOpen = vi.fn()
    wrap(<ScheduleDraftCard draft={DRAFT} onOpen={onOpen} onView={() => {}} />)
    expect(screen.getByTestId('schedule-draft-title').textContent).toBe(DRAFT.title)
    expect(screen.getByText('acme')).toBeTruthy()
    expect(screen.getByText(/Suggested:/)).toBeTruthy()
    fireEvent.click(screen.getByTestId('schedule-draft-context-toggle'))
    expect(screen.getByText('Skip refunds')).toBeTruthy()
    fireEvent.click(screen.getByTestId('schedule-draft-open'))
    expect(onOpen).toHaveBeenCalledWith(DRAFT)
  })

  it('without timing it leaves the time to the user', () => {
    wrap(<ScheduleDraftCard draft={{ ...DRAFT, schedule_type: null, schedule_day: null, schedule_time: null }}
      onOpen={() => {}} onView={() => {}} />)
    expect(screen.getByText('You choose when it runs')).toBeTruthy()
  })

  it('once saved it links the schedule instead', () => {
    const onView = vi.fn()
    wrap(<ScheduleDraftCard draft={{ ...DRAFT, schedule_id: 's-9' }} onOpen={() => {}} onView={onView} />)
    expect(screen.queryByTestId('schedule-draft-open')).toBeNull()
    expect(screen.getByTestId('schedule-draft-saved')).toBeTruthy()
    fireEvent.click(screen.getByText('View schedule'))
    expect(onView).toHaveBeenCalled()
  })
})

describe('prefilled form', () => {
  const open = (draft: ScheduleDraft = DRAFT) =>
    wrap(<CreateScheduleModal storeId={draft.store_id} storeName={draft.store_name ?? undefined}
      draft={{ taskId: 't-1', draft }} onClose={() => {}} onCreated={() => {}} />)

  it('starts from the draft and sends it back with the draft reference', async () => {
    open()
    const prompt = screen.getByLabelText('What should run each time') as HTMLTextAreaElement
    expect(prompt.value).toBe(DRAFT.prompt)
    expect(screen.getByTestId('schedule-context')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(mockPost).toHaveBeenCalled())
    const [url, body] = mockPost.mock.calls[0]
    expect(url).toBe('/api/schedules')
    expect(body).toMatchObject({
      store_id: 'store-a',
      title: DRAFT.title,
      description: DRAFT.prompt,
      context: DRAFT.context,
      schedule_type: 'weekly',
      schedule_day: 1,
      schedule_time: '08:30',
      draft: { task_id: 't-1', draft_id: 'd-1' },
    })
  })

  it('the background can be edited or removed before saving', async () => {
    open()
    fireEvent.click(screen.getByTestId('schedule-context-toggle'))
    fireEvent.change(screen.getByTestId('schedule-context-editor'), { target: { value: 'edited' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(mockPost).toHaveBeenCalled())
    expect(mockPost.mock.calls[0][1].context).toBe('edited')

    mockPost.mockClear()
    fireEvent.click(screen.getByTestId('schedule-context-remove'))
    expect(screen.queryByTestId('schedule-context')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(mockPost).toHaveBeenCalled())
    expect(mockPost.mock.calls[0][1]).not.toHaveProperty('context')
  })

  it('a per-store draft over all stores starts with one task for each store', async () => {
    open({ ...DRAFT, store_id: null, store_name: null, per_store: true })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(mockPost).toHaveBeenCalled())
    expect(mockPost.mock.calls[0][1]).toMatchObject({ store_id: null, phase_mode: 'fanout' })
  })
})
