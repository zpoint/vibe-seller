/**
 * A chat becomes a schedule the user saves: the agent's draft
 * (a `schedule_draft` task message) renders as a card in the
 * conversation, and opens the ordinary create form prefilled from it —
 * prompt, timing the user stated, the files the agent attached — which sends
 * the draft reference so the card can show what it became. The card
 * shows the draft's state; closing the form dismisses it; a draft from
 * All Stores lets the user pick where it runs; a draft saved elsewhere
 * says so in the late form; the task header lists what it created.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { CreateScheduleModal } from '../components/CreateScheduleModal'
import { CreatedSchedules } from '../components/CreatedSchedules'
import { useScheduleDraftForm } from '../hooks/useScheduleDraftForm'
import { ScheduleDraftCard } from '../components/conversation/ScheduleDraftCard'
import { buildConversationItems } from '../lib/conversation'
import { api } from '../api'
import { i18nTestInstance } from '../test/helpers'
import { makeSchedule, makeTask } from '../test/factories'
import type { ScheduleDraft, Store } from '../types'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
  stageScheduleAttachment: vi.fn(),
  stagedScheduleFileUrl: (id: string) => `/staged/${id}`,
}))
vi.mock('../lib/telemetry', () => ({ sendEvent: vi.fn() }))

const mockGet = api.get as ReturnType<typeof vi.fn>
const mockPost = api.post as ReturnType<typeof vi.fn>

const DRAFT: ScheduleDraft = {
  draft_id: 'd-1',
  title: 'Weekly sales summary',
  prompt: 'Export last week sales, total by SKU, send to the ops group.',
  files: [
    { id: 'f'.repeat(32), file_name: 'sku-list.csv', file_type: 'text/csv', file_size: 120 },
    { id: 'e'.repeat(32), file_name: 'notes.txt', file_type: 'text/plain', file_size: 40 },
  ],
  store_id: 'store-a',
  store_name: 'acme',
  store_locked: true,
  per_store: false,
  schedule_type: 'weekly',
  interval_value: null,
  schedule_time: '08:30',
  schedule_day: 1,
  timezone: null,
  status: 'open',
  schedule_id: null,
}
const STORES = [
  { id: 'store-a', name: 'acme' },
  { id: 'store-b', name: 'globex' },
] as Store[]
const ALL_STORES_DRAFT: ScheduleDraft = {
  ...DRAFT, store_id: null, store_name: null, store_locked: false,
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
    expect(screen.getByTestId('schedule-draft-files').textContent).toMatch(/2 files attached: sku-list\.csv, notes\.txt/)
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
    wrap(<ScheduleDraftCard draft={{ ...DRAFT, status: 'saved', schedule_id: 's-9' }} onOpen={() => {}} onView={onView} />)
    expect(screen.queryByTestId('schedule-draft-open')).toBeNull()
    expect(screen.getByTestId('schedule-draft-saved')).toBeTruthy()
    fireEvent.click(screen.getByText('View schedule'))
    expect(onView).toHaveBeenCalled()
  })

  it('a cancelled draft says so and can be reopened', () => {
    const onOpen = vi.fn()
    wrap(<ScheduleDraftCard draft={{ ...DRAFT, status: 'dismissed' }} onOpen={onOpen} onView={() => {}} />)
    expect(screen.getByTestId('schedule-draft-state').textContent).toMatch(/Cancelled/)
    fireEvent.click(screen.getByTestId('schedule-draft-open'))
    expect(onOpen).toHaveBeenCalled()
    expect(screen.getByTestId('schedule-draft-open').textContent).toBe('Reopen')
  })

  it('a replaced draft cannot be opened', () => {
    wrap(<ScheduleDraftCard draft={{ ...DRAFT, status: 'superseded' }} onOpen={() => {}} onView={() => {}} />)
    expect(screen.queryByTestId('schedule-draft-open')).toBeNull()
    expect(screen.getByTestId('schedule-draft-state').textContent).toMatch(/newer draft/)
  })
})

describe('prefilled form', () => {
  const open = (draft: ScheduleDraft = DRAFT, onOpenSchedule = vi.fn()) =>
    wrap(<CreateScheduleModal storeId={draft.store_id} storeName={draft.store_name ?? undefined}
      draft={{ taskId: 't-1', draft }} stores={STORES} onOpenSchedule={onOpenSchedule}
      onClose={() => {}} onCreated={() => {}} />)

  it('starts from the draft and sends it back with the draft reference', async () => {
    open()
    const prompt = screen.getByLabelText('What should run each time') as HTMLTextAreaElement
    expect(prompt.value).toBe(DRAFT.prompt)
    const chips = screen.getAllByTestId('schedule-draft-file')
    expect(chips.map(c => c.querySelector('a')?.textContent)).toEqual(['sku-list.csv', 'notes.txt'])
    expect(chips[0].querySelector('a')?.getAttribute('href')).toBe(`/staged/${'f'.repeat(32)}`)
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(mockPost).toHaveBeenCalled())
    const [url, body] = mockPost.mock.calls[0]
    expect(url).toBe('/api/schedules')
    expect(body).toMatchObject({
      store_id: 'store-a',
      title: DRAFT.title,
      description: DRAFT.prompt,
      attachment_ids: ['f'.repeat(32), 'e'.repeat(32)],
      schedule_type: 'weekly',
      schedule_day: 1,
      schedule_time: '08:30',
      draft: { task_id: 't-1', draft_id: 'd-1' },
    })
  })

  it('a draft file the user removes is not attached', async () => {
    open()
    const notes = screen.getAllByTestId('schedule-draft-file')[1]
    fireEvent.click(notes.querySelector('button')!)
    expect(screen.getAllByTestId('schedule-draft-file')).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(mockPost).toHaveBeenCalled())
    expect(mockPost.mock.calls[0][1].attachment_ids).toEqual(['f'.repeat(32)])
  })

  it('a per-store draft over all stores starts with one task for each store', async () => {
    open({ ...ALL_STORES_DRAFT, per_store: true })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(mockPost).toHaveBeenCalled())
    expect(mockPost.mock.calls[0][1]).toMatchObject({ store_id: null, phase_mode: 'fanout' })
  })

  it('a store task draft runs on its store; no picker', () => {
    open()
    expect(screen.queryByTestId('schedule-draft-store')).toBeNull()
    expect(screen.getByText('New Schedule for acme')).toBeTruthy()
  })

  it('an all-stores draft can be saved for one store the user picks', async () => {
    open(ALL_STORES_DRAFT)
    const picker = screen.getByTestId('schedule-draft-store') as HTMLSelectElement
    expect(picker.value).toBe('')
    fireEvent.change(picker, { target: { value: 'store-b' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(mockPost).toHaveBeenCalled())
    expect(mockPost.mock.calls[0][1]).toMatchObject({ store_id: 'store-b' })
    expect(mockPost.mock.calls[0][1]).not.toHaveProperty('phase_mode')
  })

  it('a draft already saved elsewhere says so and links the schedule', async () => {
    mockPost.mockRejectedValue(Object.assign(new Error('x'), {
      status: 409,
      detail: { code: 'schedule_draft_saved', message: 'This draft is already saved as a schedule.', schedule_id: 's-1' },
    }))
    const onOpenSchedule = vi.fn()
    open(DRAFT, onOpenSchedule)
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    const error = await screen.findByTestId('schedule-save-error')
    expect(error.textContent).toMatch(/already saved/)
    fireEvent.click(screen.getByText('View the schedule'))
    expect(onOpenSchedule).toHaveBeenCalledWith('s-1')
  })
})

describe('closing the form', () => {
  function Harness({ draft }: { draft: ScheduleDraft }) {
    const form = useScheduleDraftForm(STORES, () => {}, () => {})
    return (
      <>
        <button onClick={() => form.open('t-1', draft)}>open</button>
        {form.element}
      </>
    )
  }

  it('without saving dismisses the draft', async () => {
    wrap(<Harness draft={DRAFT} />)
    fireEvent.click(screen.getByText('open'))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(mockPost).toHaveBeenCalledWith('/api/tasks/t-1/schedule-draft/d-1/dismiss'))
  })

  it('after saving does not', async () => {
    wrap(<Harness draft={DRAFT} />)
    fireEvent.click(screen.getByText('open'))
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    await waitFor(() => expect(screen.queryByLabelText('What should run each time')).toBeNull())
    expect(mockPost.mock.calls.map(c => c[0])).toEqual(['/api/schedules'])
  })
})

describe('task header', () => {
  it('lists the schedules created from this task', () => {
    const onOpen = vi.fn()
    const mine = makeSchedule({ id: 's-1', title: 'Weekly sales summary', source_task_id: 't-1', store_id: 'store-a' })
    const other = makeSchedule({ id: 's-2', title: 'Unrelated', source_task_id: 't-2' })
    wrap(<CreatedSchedules taskId="t-1" schedules={[mine, other]} stores={STORES}
      getScheduleBadge={() => 'Mon 09:00'} onOpen={onOpen} />)
    const strip = screen.getByTestId('created-schedules')
    expect(strip.textContent).toMatch(/Weekly sales summary/)
    expect(strip.textContent).toMatch(/acme/)
    expect(strip.textContent).not.toMatch(/Unrelated/)
    fireEvent.click(screen.getByText('Weekly sales summary'))
    expect(onOpen).toHaveBeenCalledWith(mine)
  })

  it('shows nothing for a task that created none', () => {
    wrap(<CreatedSchedules taskId="t-9" schedules={[]} stores={STORES}
      getScheduleBadge={() => ''} onOpen={() => {}} />)
    expect(screen.queryByTestId('created-schedules')).toBeNull()
  })
})
