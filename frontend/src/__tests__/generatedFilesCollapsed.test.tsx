/**
 * A finished task's generated files are one line (with their count) until
 * the user opens them: a workspace often holds dozens of scratch scripts
 * and data dumps, a page of rows under the answer. The ZIP download stays
 * on that line.
 */
import { describe, it, expect, vi } from 'vitest'
import { fireEvent, screen } from '@testing-library/react'
import { renderConversationStream } from '../test/helpers'

const files = [
  { name: 'report.md', size: 1200, type: 'file', modified_at: '2026-01-01T00:00:00Z' },
  { name: 'build.py', size: 800, type: 'file', modified_at: '2026-01-01T00:00:00Z' },
]

vi.mock('../api', async importOriginal => {
  const mod = await importOriginal<typeof import('../api')>()
  return { ...mod, api: { ...mod.api, get: vi.fn(async () => files) } }
})

describe('generated files', () => {
  it('are folded to one line with their count, and open on click', async () => {
    renderConversationStream({ items: [], task: { id: 't1', status: 'completed' } })
    const header = await screen.findByRole('button', { name: /Generated Files/ })
    // The same Show/Hide wording as a folded report.
    expect(header).toHaveTextContent('2 files')
    expect(header).toHaveTextContent('Show')
    expect(header).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('report.md')).not.toBeInTheDocument()
    expect(screen.getByText('Download All (ZIP)')).toBeInTheDocument()

    fireEvent.click(header)
    expect(screen.getByText('report.md')).toBeInTheDocument()
    expect(header).toHaveTextContent('Hide')
    fireEvent.click(header)
    expect(screen.queryByText('report.md')).not.toBeInTheDocument()
  })
})
