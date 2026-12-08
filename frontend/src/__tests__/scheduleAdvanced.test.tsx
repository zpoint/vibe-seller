/**
 * The "Advanced" block of an all-stores schedule (ScheduleAdvanced).
 *
 * A new all-stores schedule is one task (`phase_mode: 'single'`) unless
 * "One task for each store" is ticked. "Run in order"
 * (`fanout_serial`) is offered only under that tick, and the request
 * carries it only for a fanout — the server refuses the flag (400) on
 * store-bound and single-phase schedules. A store-bound schedule has no
 * Advanced block at all.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { i18nTestInstance } from '../test/helpers'
import { makeSchedule } from '../test/factories'

const mockApi = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  patch: vi.fn(),
}))
vi.mock('../api', () => ({ api: mockApi }))
vi.mock('../lib/telemetry', () => ({ sendEvent: vi.fn() }))

import { CreateScheduleModal } from '../components/CreateScheduleModal'
import { EditScheduleModal } from '../components/EditScheduleModal'

function wrap(ui: React.ReactElement) {
  return render(<I18nextProvider i18n={i18nTestInstance}>{ui}</I18nextProvider>)
}

const advanced = () => screen.queryByTestId('schedule-advanced')
const openAdvanced = () =>
  fireEvent.click(screen.getByRole('button', { name: 'Advanced' }))
const fanoutBox = () =>
  screen
    .getByTestId('schedule-fanout-toggle')
    .querySelector('input[type="checkbox"]') as HTMLInputElement
const serialRow = () => screen.queryByTestId('fanout-serial-toggle')
const serialBox = () =>
  serialRow()!.querySelector('input[type="checkbox"]') as HTMLInputElement

beforeEach(() => {
  vi.clearAllMocks()
  mockApi.get.mockResolvedValue({})
  mockApi.post.mockImplementation(async (_url, body) => makeSchedule(body))
  mockApi.put.mockImplementation(async (_url, body) => makeSchedule(body))
})

describe('create', () => {
  function renderCreate(storeId: string | null) {
    wrap(
      <CreateScheduleModal
        storeId={storeId}
        storeName={storeId ? 'Store A' : undefined}
        onClose={vi.fn()}
        onCreated={vi.fn()}
      />,
    )
    fireEvent.change(screen.getByLabelText('What should run each time'), {
      target: { value: 'Monthly download' },
    })
  }
  const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Create' }))
  const sent = () => mockApi.post.mock.calls[0][1]

  it('an all-stores schedule is one task by default, its options folded away', async () => {
    renderCreate(null)
    expect(advanced()).toBeTruthy()
    expect(screen.queryByTestId('schedule-fanout-toggle')).toBeNull()

    submit()
    await waitFor(() => expect(mockApi.post).toHaveBeenCalled())
    expect(sent()).toMatchObject({ phase_mode: 'single' })
    expect(sent()).not.toHaveProperty('fanout_serial')
  })

  it('follows a store that arrives after the form opened', async () => {
    // The store page can open the form before its store has loaded.
    const props = { onClose: vi.fn(), onCreated: vi.fn() }
    const { rerender } = wrap(<CreateScheduleModal storeId={null} {...props} />)
    expect(advanced()).toBeTruthy()
    rerender(
      <I18nextProvider i18n={i18nTestInstance}>
        <CreateScheduleModal storeId="s1" storeName="Store A" {...props} />
      </I18nextProvider>,
    )
    expect(advanced()).toBeNull()
    fireEvent.change(screen.getByLabelText('What should run each time'), {
      target: { value: 'Monthly download' },
    })
    submit()
    await waitFor(() => expect(mockApi.post).toHaveBeenCalled())
    expect(sent()).toMatchObject({ store_id: 's1' })
  })

  it('does not take its mode from a workspace setting', async () => {
    mockApi.get.mockResolvedValue({ default_schedule_phase_mode: 'fanout' })
    renderCreate(null)
    await waitFor(() => expect(mockApi.get).toHaveBeenCalled())

    submit()
    await waitFor(() => expect(mockApi.post).toHaveBeenCalled())
    expect(sent()).toMatchObject({ phase_mode: 'single' })
  })

  it('offers "Run in order" only once "One task for each store" is ticked', async () => {
    renderCreate(null)
    openAdvanced()
    expect(fanoutBox().checked).toBe(false)
    expect(serialRow()).toBeNull()

    fireEvent.click(fanoutBox())
    expect(serialBox().checked).toBe(false)
    fireEvent.click(serialBox())
    submit()

    await waitFor(() => expect(mockApi.post).toHaveBeenCalled())
    expect(sent()).toMatchObject({ phase_mode: 'fanout', fanout_serial: true })
  })

  it('unticking the fanout hides "Run in order" and does not send it', async () => {
    renderCreate(null)
    openAdvanced()
    fireEvent.click(fanoutBox())
    fireEvent.click(serialBox())
    fireEvent.click(fanoutBox())
    expect(serialRow()).toBeNull()

    submit()
    await waitFor(() => expect(mockApi.post).toHaveBeenCalled())
    expect(sent()).toMatchObject({ phase_mode: 'single' })
    expect(sent()).not.toHaveProperty('fanout_serial')
  })

  it('a store-bound schedule has no Advanced block and sends neither', async () => {
    renderCreate('store-1')
    expect(advanced()).toBeNull()

    submit()
    await waitFor(() => expect(mockApi.post).toHaveBeenCalled())
    expect(sent()).not.toHaveProperty('phase_mode')
    expect(sent()).not.toHaveProperty('fanout_serial')
  })
})

describe('edit', () => {
  function renderEdit(overrides: Parameters<typeof makeSchedule>[0]) {
    const schedule = makeSchedule({ title: 'Monthly download', ...overrides })
    wrap(
      <EditScheduleModal schedule={schedule} onClose={vi.fn()} onUpdated={vi.fn()} />,
    )
    return schedule
  }
  const save = () => fireEvent.click(screen.getByRole('button', { name: 'Save' }))

  it('a fanout opens Advanced on its saved choice; the fanout itself is locked', () => {
    renderEdit({ store_id: null, phase_mode: 'fanout', fanout_serial: true })
    expect(fanoutBox().checked).toBe(true)
    expect(fanoutBox().disabled).toBe(true)
    expect(serialBox().checked).toBe(true)
  })

  it('turning "Run in order" off sends false', async () => {
    const s = renderEdit({ store_id: null, phase_mode: 'fanout', fanout_serial: true })
    fireEvent.click(serialBox())
    save()

    await waitFor(() => expect(mockApi.put).toHaveBeenCalled())
    expect(mockApi.put.mock.calls[0][0]).toBe(`/api/schedules/${s.id}`)
    expect(mockApi.put.mock.calls[0][1]).toMatchObject({ fanout_serial: false })
  })

  it('turning it on sends true', async () => {
    renderEdit({ store_id: null, phase_mode: 'fanout', fanout_serial: false })
    fireEvent.click(serialBox())
    save()

    await waitFor(() => expect(mockApi.put).toHaveBeenCalled())
    expect(mockApi.put.mock.calls[0][1]).toMatchObject({ fanout_serial: true })
  })

  it.each([
    ['single-phase', { store_id: null, phase_mode: 'single' as const }],
    ['store-bound', { store_id: 'store-1', phase_mode: 'single' as const }],
  ])('a %s schedule has no Advanced block and sends no fanout_serial', async (_label, overrides) => {
    renderEdit(overrides)
    expect(advanced()).toBeNull()

    save()
    await waitFor(() => expect(mockApi.put).toHaveBeenCalled())
    expect(mockApi.put.mock.calls[0][1]).not.toHaveProperty('fanout_serial')
  })
})
