/**
 * A finished task's working files are one quiet line under the answer
 * (their count, then a divider) until the user opens them: a workspace
 * often holds dozens of scratch scripts and data dumps, and they are not
 * the answer. The ZIP download appears with the list.
 */
import { describe, it, expect, vi } from 'vitest'
import { fireEvent, screen, within } from '@testing-library/react'
import { renderConversationStream } from '../test/helpers'

const files = [
  { name: 'report.md', size: 1200, type: 'file', modified_at: '2026-01-01T00:00:00Z' },
  { name: 'build.py', size: 800, type: 'file', modified_at: '2026-01-01T00:00:00Z' },
]

vi.mock('../api', async importOriginal => {
  const mod = await importOriginal<typeof import('../api')>()
  return { ...mod, api: { ...mod.api, get: vi.fn(async () => files) } }
})

describe('the working files', () => {
  it('are folded to one line with their count, and open on click', async () => {
    renderConversationStream({ items: [], task: { id: 't1', status: 'completed' } })
    const header = await screen.findByRole('button', { name: /2 files the AI made while working/ })
    expect(header).toHaveAttribute('aria-expanded', 'false')
    // The same Show/Hide as every card, last on the line (the right).
    expect(header.lastElementChild).toHaveTextContent('Show ›')
    expect(screen.queryByText('report.md')).not.toBeInTheDocument()
    // The ZIP shows up only with the list.
    expect(screen.queryByText('Download All (ZIP)')).not.toBeInTheDocument()

    fireEvent.click(header)
    expect(header).toHaveAttribute('aria-expanded', 'true')
    expect(header.lastElementChild).toHaveTextContent('Hide')
    const box = screen.getByTestId('task-files')
    expect(within(box).getByText('report.md')).toBeInTheDocument()
    expect(within(box).getByText('Download All (ZIP)')).toHaveAttribute('href', '/api/tasks/t1/files-zip')
    fireEvent.click(header)
    expect(screen.queryByText('report.md')).not.toBeInTheDocument()
    expect(screen.queryByText('Download All (ZIP)')).not.toBeInTheDocument()
  })

  it('reads as a line, not a card of its own', async () => {
    renderConversationStream({ items: [], task: { id: 't1', status: 'completed' } })
    await screen.findByRole('button', { name: /files the AI made while working/ })
    expect(screen.getByTestId('task-files').className).not.toMatch(/rounded|shadow|border/)
  })
})
