/**
 * A long sub-task list shows its first few rows, so the parent's result
 * stays readable.
 *
 * The list sits in the task's fixed header: an all-stores task with a
 * dozen stores listed every child and left the conversation (the parent's
 * result table) a single row.
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'

const get = vi.hoisted(() => vi.fn())
vi.mock('../api', () => ({ api: { get } }))

import { SUBTASKS_PREVIEW, SubtaskList } from '../components/SubtaskList'

const child = (i: number, status: string) => ({
  id: `c${i}`,
  title: `store ${i} check`,
  status,
  store_id: null,
})

const rows = () => screen.getByTestId('subtask-list-items').querySelectorAll('button')

async function renderWith(children: unknown[]) {
  get.mockResolvedValue(children)
  render(<SubtaskList parentTaskId="p1" onSelect={() => {}} stores={[]} />)
  await act(async () => {})
}

describe('SubtaskList preview', () => {
  afterEach(() => { get.mockReset() })

  it('shows the first few children and a count per state when there are many', async () => {
    await renderWith([
      ...Array.from({ length: 10 }, (_, i) => child(i, 'completed')),
      child(10, 'failed'),
      child(11, 'running'),
    ])

    expect(rows()).toHaveLength(SUBTASKS_PREVIEW)
    const toggle = screen.getByTestId('subtask-list-toggle')
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(toggle.textContent).toContain('12')
    const summary = screen.getByTestId('subtask-list-summary')
    const count = (st: string) => summary.querySelector(`[data-status="${st}"]`)?.textContent
    expect(count('completed')).toBe('Completed10')
    expect(count('failed')).toBe('Failed1')
    expect(count('running')).toBe('Running1')
  })

  it('shows every child on "Show all", scrolling inside a bounded height, and back', async () => {
    await renderWith(Array.from({ length: 12 }, (_, i) => child(i, 'completed')))

    fireEvent.click(screen.getByTestId('subtask-list-toggle'))

    expect(rows()).toHaveLength(12)
    const items = screen.getByTestId('subtask-list-items')
    expect(items.className).toContain('max-h-48')
    expect(items.className).toContain('overflow-y-auto')
    expect(screen.getByTestId('subtask-list-toggle')).toHaveAttribute('aria-expanded', 'true')

    fireEvent.click(screen.getByTestId('subtask-list-toggle'))
    expect(rows()).toHaveLength(SUBTASKS_PREVIEW)
  })

  it('shows a short list whole, with no toggle', async () => {
    await renderWith(Array.from({ length: SUBTASKS_PREVIEW }, (_, i) => child(i, 'running')))

    expect(rows()).toHaveLength(SUBTASKS_PREVIEW)
    expect(screen.queryByTestId('subtask-list-toggle')).toBeNull()
  })
})
