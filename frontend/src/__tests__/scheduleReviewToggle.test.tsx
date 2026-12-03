/**
 * The schedule form's Auto / Review switch — the same `ModeSwitch` a
 * task's footer and Settings render: Auto by default (the schedule runs
 * its instructions directly), sent as `plan_mode` on create, and on edit
 * only when it changed.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { CreateScheduleModal } from '../components/CreateScheduleModal'
import { EditScheduleModal } from '../components/EditScheduleModal'
import { api } from '../api'
import { i18nTestInstance } from '../test/helpers'
import { makeSchedule } from '../test/factories'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
}))
vi.mock('../lib/telemetry', () => ({ sendEvent: vi.fn() }))

const mockGet = api.get as ReturnType<typeof vi.fn>
const mockPost = api.post as ReturnType<typeof vi.fn>
const mockPut = api.put as ReturnType<typeof vi.fn>

const auto = () => screen.getByRole('button', { name: 'Auto' })
const review = () => screen.getByRole('button', { name: 'Review' })

beforeEach(() => {
  mockGet.mockReset().mockResolvedValue({})
  mockPost.mockReset().mockResolvedValue(makeSchedule())
  mockPut.mockReset().mockResolvedValue(makeSchedule())
})

function renderCreate() {
  render(
    <I18nextProvider i18n={i18nTestInstance}>
      <CreateScheduleModal storeId="store-a" onClose={() => {}} onCreated={() => {}} />
    </I18nextProvider>,
  )
  // One prompt box; the server derives the title from it.
  const prompt = document.getElementById('schedule-prompt') as HTMLTextAreaElement
  fireEvent.change(prompt, { target: { value: 'Weekly check' } })
}

describe('create', () => {
  it('is the shared Auto / Review switch, with the hint of the current choice', () => {
    renderCreate()
    expect(screen.getByText('Execution mode')).toBeTruthy()
    const autoHint = 'Runs automatically'
    const reviewHint = 'Runs after you approve the plan'
    expect(screen.getByText(autoHint)).toBeTruthy()
    expect(screen.queryByText(reviewHint)).toBeNull()
    fireEvent.click(review())
    expect(screen.getByText(reviewHint)).toBeTruthy()
    expect(screen.queryByText(autoHint)).toBeNull()
  })

  it('is Auto by default and creates an auto schedule', async () => {
    renderCreate()
    expect(auto().getAttribute('aria-pressed')).toBe('true')
    expect(review().getAttribute('aria-pressed')).toBe('false')
    fireEvent.click(screen.getByRole('button', { name: /create/i }))
    await waitFor(() => expect(mockPost).toHaveBeenCalled())
    expect(mockPost.mock.calls[0][1]).toMatchObject({ plan_mode: false })
  })

  it('sends plan_mode true when Review is chosen', async () => {
    renderCreate()
    fireEvent.click(review())
    // A new schedule has nothing running yet — no "pauses" note.
    expect(screen.queryByTestId('schedule-review-plan-note')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /create/i }))
    await waitFor(() => expect(mockPost).toHaveBeenCalled())
    expect(mockPost.mock.calls[0][1]).toMatchObject({ plan_mode: true })
  })
})

describe('edit', () => {
  function renderEdit(planMode: boolean) {
    render(
      <I18nextProvider i18n={i18nTestInstance}>
        <EditScheduleModal
          schedule={makeSchedule({ id: 'sch-1', title: 'Weekly check', plan_mode: planMode })}
          onClose={() => {}}
          onUpdated={() => {}}
        />
      </I18nextProvider>,
    )
  }

  it('leaves plan_mode out when unchanged', async () => {
    renderEdit(false)
    fireEvent.click(screen.getByRole('button', { name: /save/i }))
    await waitFor(() => expect(mockPut).toHaveBeenCalled())
    expect(mockPut.mock.calls[0][1]).not.toHaveProperty('plan_mode')
  })

  it('switching to Review warns that runs pause until approval, and sends it', async () => {
    renderEdit(false)
    fireEvent.click(review())
    expect(screen.getByTestId('schedule-review-plan-note').textContent).toBe(
      'After saving, it pauses and runs only once you approve a plan.',
    )
    fireEvent.click(screen.getByRole('button', { name: /save/i }))
    await waitFor(() => expect(mockPut).toHaveBeenCalled())
    expect(mockPut.mock.calls[0][1]).toMatchObject({ plan_mode: true })
  })

  it('switching to Auto sends plan_mode false', async () => {
    renderEdit(true)
    expect(review().getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(auto())
    fireEvent.click(screen.getByRole('button', { name: /save/i }))
    await waitFor(() => expect(mockPut).toHaveBeenCalled())
    expect(mockPut.mock.calls[0][1]).toMatchObject({ plan_mode: false })
  })
})
