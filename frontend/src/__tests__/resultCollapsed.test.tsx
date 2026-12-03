/**
 * Only the latest answer is shown in full. An earlier turn's report is
 * one line — its title — the user can open; a task asked four questions
 * otherwise read as four full reports in a row.
 */
import { describe, it, expect } from 'vitest'
import { fireEvent, screen } from '@testing-library/react'
import { conversationStreamElement, makeConversationItem, renderConversationStream } from '../test/helpers'
import { resultTitle } from '../lib/resultTitle'
import type { ConversationItem } from '../types'

const report = (n: number) => `# Report ${n}\n\nbody of report ${n}`
const res = (n: number) => makeConversationItem('result', { result: report(n) })
const asked = (n: number) =>
  makeConversationItem('user_message', { message: { role: 'user', content: `ask ${n}` } })

describe('result cards fold to their title', () => {
  it('opens only the latest report; an earlier one opens and hides on click', () => {
    renderConversationStream({ items: [asked(1), res(1), asked(2), res(2)] })
    expect(screen.getByText('body of report 2')).toBeInTheDocument()
    expect(screen.queryByText('body of report 1')).not.toBeInTheDocument()
    expect(screen.getByText('Report 1')).toBeInTheDocument()

    fireEvent.click(screen.getByText('Report 1'))
    expect(screen.getByText('body of report 1')).toBeInTheDocument()
    // The whole header line folds it again, not only the Hide word.
    const [first] = screen.getAllByRole('button', { name: /Hide/ })
    fireEvent.click(first)
    expect(screen.queryByText('body of report 1')).not.toBeInTheDocument()
  })

  it('folds the latest report too, from its header line', () => {
    renderConversationStream({ items: [asked(1), res(1)] })
    const header = screen.getByRole('button', { name: /Hide/ })
    expect(header).toHaveAttribute('aria-expanded', 'true')
    fireEvent.click(header)
    expect(screen.queryByText('body of report 1')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Report 1/ }))
    expect(screen.getByText('body of report 1')).toBeInTheDocument()
  })

  it('folds the previous report when a new turn answers', () => {
    let items: ConversationItem[] = [asked(1), res(1)]
    const view = renderConversationStream({ items })
    expect(screen.getByText('body of report 1')).toBeInTheDocument()
    items = [...items, asked(2), res(2)]
    view.rerender(conversationStreamElement({ items }))
    expect(screen.queryByText('body of report 1')).not.toBeInTheDocument()
    expect(screen.getByText('body of report 2')).toBeInTheDocument()
  })

  it('keeps a report the user opened open when a new turn answers', () => {
    let items: ConversationItem[] = [asked(1), res(1), asked(2), res(2)]
    const view = renderConversationStream({ items })
    fireEvent.click(screen.getByText('Report 1'))
    items = [...items, asked(3), res(3)]
    view.rerender(conversationStreamElement({ items }))
    expect(screen.getByText('body of report 1')).toBeInTheDocument()
    expect(screen.queryByText('body of report 2')).not.toBeInTheDocument()
  })
})

describe('resultTitle', () => {
  it('is the first heading, as plain text', () => {
    expect(resultTitle('intro line\n\n## **Profit** by `store`\n\ntext')).toBe('Profit by store')
  })

  it('is the first line when there is no heading', () => {
    expect(resultTitle('\n**Done**: see [the report](./r.md)\n\nmore')).toBe('Done: see the report')
  })

  it('is cut on a long line', () => {
    expect(resultTitle('x'.repeat(200))).toBe(`${'x'.repeat(80)}…`)
  })
})
