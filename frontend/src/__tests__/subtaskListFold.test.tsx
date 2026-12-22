/**
 * A long sub-task list folds, so the parent's result stays readable.
 *
 * The list sits in the task's fixed header: an all-stores task with a
 * dozen stores unfolded it to the full height of the screen and left the
 * conversation (the parent's result table) a single row.
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'

const get = vi.hoisted(() => vi.fn())
vi.mock('../api', () => ({ api: { get } }))

import { SUBTASKS_FOLD_OVER, SubtaskList } from '../components/SubtaskList'

const child = (i: number, status: string) => ({
  id: `c${i}`,
  title: `store ${i} check`,
  status,
  store_id: null,
})

async function renderWith(children: unknown[]) {
  get.mockResolvedValue(children)
  render(<SubtaskList parentTaskId="p1" onSelect={() => {}} stores={[]} />)
  await act(async () => {})
}

describe('SubtaskList folding', () => {
  afterEach(() => { get.mockReset() })

  it('starts folded when there are many children, with a count per state', async () => {
    await renderWith([
      ...Array.from({ length: 10 }, (_, i) => child(i, 'completed')),
      child(10, 'failed'),
      child(11, 'running'),
    ])

    const toggle = screen.getByTestId('subtask-list-toggle')
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByTestId('subtask-list-items')).toBeNull()
    const summary = screen.getByTestId('subtask-list-summary').textContent
    expect(summary).toContain('Completed 10')
    expect(summary).toContain('Failed 1')
    expect(summary).toContain('Running 1')
  })

  it('unfolds on click into a list that scrolls inside a bounded height', async () => {
    await renderWith(Array.from({ length: 12 }, (_, i) => child(i, 'completed')))

    fireEvent.click(screen.getByTestId('subtask-list-toggle'))

    const items = screen.getByTestId('subtask-list-items')
    expect(items.className).toContain('max-h-48')
    expect(items.className).toContain('overflow-y-auto')
    expect(items.querySelectorAll('button')).toHaveLength(12)

    fireEvent.click(screen.getByTestId('subtask-list-toggle'))
    expect(screen.queryByTestId('subtask-list-items')).toBeNull()
  })

  it('shows a short list unfolded', async () => {
    await renderWith(
      Array.from({ length: SUBTASKS_FOLD_OVER }, (_, i) => child(i, 'running')),
    )

    expect(screen.getByTestId('subtask-list-toggle')).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByTestId('subtask-list-items').querySelectorAll('button')).toHaveLength(
      SUBTASKS_FOLD_OVER,
    )
  })
})
