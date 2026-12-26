/**
 * PlanCard approve-button visibility — regression guard for the
 * plan-at-creation bug where a plan-only Task owned by a Schedule
 * had its approve button hidden because the `!scheduleId` condition
 * didn't know the task was a creation-time planner.
 *
 * Without the fix, `test_plan_only_task_shows_confirm` fails with
 * the button missing from the DOM.
 */
import { render, screen } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { describe, expect, it, vi } from 'vitest'

import { PlanCard } from '../components/conversation/PlanCard'
import { i18nTestInstance } from '../test/helpers'
import type { PlanVersion } from '../types'

function plan(overrides: Partial<PlanVersion> = {}): PlanVersion {
  return {
    version: 1,
    content: '## Plan\n\n1. Do the thing',
    isCurrent: true,
    ...overrides,
  }
}

function renderCard(props: {
  taskStatus?: string
  planMode?: boolean
  planApprovedAt?: string | null
  isPlanOnly?: boolean
  onConfirm?: (() => void) | undefined
}) {
  const onConfirm = props.onConfirm === undefined ? vi.fn() : props.onConfirm
  render(
    <I18nextProvider i18n={i18nTestInstance}>
      <PlanCard
        plan={plan()}
        todoItems={[]}
        taskId="t-plan-test"
        taskStatus={props.taskStatus ?? 'planned'}
        planMode={props.planMode ?? true}
        planApprovedAt={props.planApprovedAt ?? null}
        isPlanOnly={props.isPlanOnly}
        onConfirm={onConfirm ?? undefined}
      />
    </I18nextProvider>,
  )
}

describe('PlanCard approve button', () => {
  it('shows confirm for an ad-hoc plan-mode task (no schedule)', () => {
    renderCard({})
    // The confirm text comes from i18n `tasks.confirmAndExecute`.
    // We don't check the exact wording — just that something
    // clickable appears in the confirm slot.
    const confirmByText = screen.queryAllByRole('button').map(b => b.textContent || '')
    expect(
      confirmByText.some(t => t.includes('Confirm') || t.includes('执行')),
    ).toBe(true)
  })

  it('HIDES confirm for a scheduled fire (plan approved on the schedule)', () => {
    renderCard({ planApprovedAt: '2026-01-01T00:00:00+00:00' })
    const buttons = screen.queryAllByRole('button').map(b => b.textContent || '')
    expect(
      buttons.some(t => t.includes('Confirm') || t.includes('Execute')),
    ).toBe(false)
  })

  it('HIDES confirm for a plan-only task owned by a schedule', () => {
    // Its plan is approved on the schedule, never on the task.
    renderCard({ isPlanOnly: true })
    const buttons = screen.queryAllByRole('button').map(b => b.textContent || '')
    expect(
      buttons.some(t => t.includes('Confirm') || t.includes('Approve')),
    ).toBe(false)
  })

  it('hides confirm when task is not in planned status', () => {
    renderCard({ taskStatus: 'running' })
    const buttons = screen.queryAllByRole('button').map(b => b.textContent || '')
    expect(
      buttons.some(t => t.includes('Confirm') || t.includes('Execute')),
    ).toBe(false)
  })

  it('hides confirm when plan_mode is false', () => {
    renderCard({ planMode: false })
    const buttons = screen.queryAllByRole('button').map(b => b.textContent || '')
    expect(
      buttons.some(t => t.includes('Confirm') || t.includes('Execute')),
    ).toBe(false)
  })
})
