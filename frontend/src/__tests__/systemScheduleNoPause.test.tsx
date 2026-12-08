/**
 * A system schedule always runs: its page offers no pause (the server
 * refuses one too). A user's schedule keeps its pause button.
 */
import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { ScheduleDetailView } from '../components/ScheduleDetailView'
import { i18nTestInstance } from '../test/helpers'
import { makeSchedule } from '../test/factories'
import type { Schedule } from '../types'

function detail(schedule: Schedule) {
  const fn = vi.fn()
  render(
    <I18nextProvider i18n={i18nTestInstance}>
      <ScheduleDetailView
        schedule={schedule}
        scheduleTasks={[]}
        stores={[]}
        selectedStore={null}
        showAllTasks
        hasProgressingScheduleTask={false}
        selectTask={fn}
        toggleSchedulePause={fn}
        triggerSchedule={fn}
        replanSchedule={fn}
        setEditingSchedule={fn}
        deleteSchedule={fn}
        getScheduleBadge={() => ''}
        formatDate={s => s}
      />
    </I18nextProvider>,
  )
}

describe('pausing a schedule', () => {
  const t = i18nTestInstance.t
  it('a system schedule has no pause button', () => {
    detail(makeSchedule({ id: '_catalog_sync', is_system: true, is_active: true }))
    expect(screen.queryByRole('button', { name: t('schedules.pause') })).toBeNull()
    expect(screen.queryByRole('button', { name: t('schedules.resume') })).toBeNull()
    expect(screen.getByRole('button', { name: t('schedules.trigger') })).toBeTruthy()
  })

  it('a user schedule keeps it', () => {
    detail(makeSchedule({ is_active: true }))
    expect(screen.getByRole('button', { name: t('schedules.pause') })).toBeTruthy()
  })
})
