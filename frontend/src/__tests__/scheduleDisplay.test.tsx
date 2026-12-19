/**
 * ScheduleList component tests: scope filtering.
 *
 * The list mirrors the onetime task list exactly: a store scope shows
 * only that store's schedules, the 全部店铺 scope only its own
 * (no-store) ones. Nothing from any other scope is appended.
 */
import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { ScheduleList } from '../components/ScheduleList'
import { i18nTestInstance } from '../test/helpers'
import type { Schedule, Store } from '../types'
import { makeSchedule as baseSchedule } from '../test/factories'

function makeSchedule(overrides: Partial<Schedule> = {}): Schedule {
  return baseSchedule({ title: 'Test Schedule', ...overrides })
}

function makeStore(id: string, name: string): Store {
  return { id, name, browser_backend: 'chrome', browser_config: {}, ziniao_account_id: null, browser_oauth: null, platforms: [], countries: [], platform_countries: {}, ads_authorized: false, created_at: '', updated_at: '' }
}

const baseProps = {
  selectedSchedule: null,
  selectSchedule: vi.fn(),
  setShowCreateSchedule: vi.fn(),
  getScheduleBadge: (s: Schedule) => `Daily ${s.schedule_time?.slice(0, 5) || ''}`,
}

function renderScheduleList(overrides: Record<string, unknown> = {}) {
  return render(
    <I18nextProvider i18n={i18nTestInstance}>
      <ScheduleList
        schedules={(overrides.schedules as Schedule[]) || []}
        selectedSchedule={(overrides.selectedSchedule as Schedule | null) ?? baseProps.selectedSchedule}
        showAllTasks={(overrides.showAllTasks as boolean) ?? true}
        selectedStore={(overrides.selectedStore as Store | null) ?? null}
        selectSchedule={baseProps.selectSchedule}
        setShowCreateSchedule={baseProps.setShowCreateSchedule}
        getScheduleBadge={baseProps.getScheduleBadge}
      />
    </I18nextProvider>,
  )
}

describe('all-stores view (showAllTasks=true)', () => {
  it('shows the 全部店铺 scope\'s own schedules only', () => {
    const schedules = [
      makeSchedule({ title: 'All Stores Sched', store_id: null }),
      makeSchedule({ title: 'Store Sched', store_id: 'store1' }),
    ]

    renderScheduleList({ schedules, showAllTasks: true })

    expect(screen.getByText('All Stores Sched')).toBeInTheDocument()
    // Store-specific schedules never appear in the 全部店铺 scope —
    // same filtering as the onetime task list.
    expect(screen.queryByText('Store Sched')).not.toBeInTheDocument()
  })

  it('renders cards without any store identity marker', () => {
    const schedules = [
      makeSchedule({ title: 'My All Stores', store_id: null }),
    ]

    const { container } = renderScheduleList({ schedules, showAllTasks: true })

    expect(screen.getByText('My All Stores')).toBeInTheDocument()
    // No 全部店铺 badge and no store-name footnote — the card carries
    // only the schedule's own info, like an onetime task card.
    expect(container.querySelector('.bg-indigo-100')).not.toBeInTheDocument()
  })

  it('shows runs count for all-stores schedules', () => {
    const schedules = [
      makeSchedule({ title: 'Daily All Stores', store_id: null, child_task_count: 5 }),
    ]

    const { container } = renderScheduleList({ schedules, showAllTasks: true })

    // "5 Runs" rendered as children in a div
    const runsDiv = Array.from(container.querySelectorAll('div'))
      .find(el => el.textContent?.includes('5') && el.textContent?.includes('Runs'))
    expect(runsDiv).toBeTruthy()
  })
})

describe('store view (showAllTasks=false)', () => {
  const store1 = makeStore('store1', 'Amazon US')

  it('shows only the selected store\'s schedules', () => {
    const schedules = [
      makeSchedule({ title: 'Mine Sched', store_id: 'store1' }),
      makeSchedule({ title: 'Other Sched', store_id: 'store2' }),
      makeSchedule({ title: 'All Stores Sched', store_id: null }),
    ]

    renderScheduleList({ schedules, showAllTasks: false, selectedStore: store1 })

    expect(screen.getByText('Mine Sched')).toBeInTheDocument()
    // Other stores' AND the 全部店铺 scope's schedules are both gone —
    // nothing unrelated to this store is appended.
    expect(screen.queryByText('Other Sched')).not.toBeInTheDocument()
    expect(screen.queryByText('All Stores Sched')).not.toBeInTheDocument()
  })

  it('a store with no schedules shows the empty CTA, not other scopes\' tasks', () => {
    const schedules = [
      makeSchedule({ title: 'Other Sched', store_id: 'store2' }),
      makeSchedule({ title: 'All Stores Sched', store_id: null }),
    ]

    renderScheduleList({ schedules, showAllTasks: false, selectedStore: store1 })

    expect(screen.getByText('No scheduled tasks yet')).toBeInTheDocument()
    expect(screen.queryByText('Other Sched')).not.toBeInTheDocument()
    expect(screen.queryByText('All Stores Sched')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /\+ New Schedule/ })).toBeInTheDocument()
  })
})

describe('empty list', () => {
  it('renders the create-first-schedule CTA when nothing exists', () => {
    renderScheduleList({ schedules: [], showAllTasks: true })

    expect(screen.getByText('No scheduled tasks yet')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /\+ New Schedule/ })).toBeInTheDocument()
  })
})
