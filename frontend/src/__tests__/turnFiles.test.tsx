/**
 * The files a turn handed to the user show in that turn, under its
 * result: a card per file with a type badge, name, size and download,
 * and a preview for the kinds that have one. They stay in their own turn
 * after a reload and through live updates, and a file that is gone says
 * so instead of offering a broken link.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, fireEvent, renderHook, screen, waitFor, within } from '@testing-library/react'

import { useSSE } from '../hooks/useSSE'
import { buildConversationItems } from '../lib/conversation'
import { parseDelimited, type TurnFile } from '../lib/turnFiles'
import { makeTask } from '../test/factories'
import { renderConversationStream } from '../test/helpers'
import type { ConversationItem } from '../types'

const file = (name: string, over: Partial<TurnFile> = {}): TurnFile => ({
  name,
  path: name,
  size: 2048,
  mime: 'application/octet-stream',
  url: `/api/tasks/t1/turn-files/${'a'.repeat(32)}/${encodeURIComponent(name)}`,
  snapshot: true,
  ...over,
})

const BODIES: Record<string, string> = {
  'report.md': '# Weekly report\n\nSales went **up**.\n\n' + 'More line.\n\n'.repeat(30),
  'sales.csv': 'sku,qty\n' + Array.from({ length: 40 }, (_, i) => `widget-${i},${i}`).join('\n'),
  'notes.txt': Array.from({ length: 30 }, (_, i) => `line ${i}`).join('\n'),
}

let gone: Set<string>
beforeEach(() => {
  gone = new Set()
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const name = decodeURIComponent(url.split('/').pop() || '')
    if (gone.has(name)) return new Response('nope', { status: 404 })
    return new Response(BODIES[name] ?? 'bytes', { status: 200 })
  }))
})
afterEach(() => { vi.unstubAllGlobals() })

const msg = (role: string, content: string, at: string) => ({ role, content, created_at: at })
const filesRow = (files: TurnFile[], at: string) => msg('files', JSON.stringify(files), at)

/** Three turns: one file, then two, then none. */
const HISTORY = [
  msg('user', 'Export the sales', '2026-01-01T00:00:00Z'),
  msg('result', 'Turn 1 answer', '2026-01-01T00:01:00Z'),
  filesRow([file('sales.csv')], '2026-01-01T00:01:01Z'),
  msg('user', 'Add a summary and a chart', '2026-01-01T00:02:00Z'),
  msg('result', 'Turn 2 answer', '2026-01-01T00:03:00Z'),
  filesRow([file('report.md'), file('chart.png')], '2026-01-01T00:03:01Z'),
  msg('user', 'Thanks', '2026-01-01T00:04:00Z'),
  msg('result', 'Turn 3 answer', '2026-01-01T00:05:00Z'),
]

const shape = (items: ConversationItem[]) =>
  items.map(i => (i.type === 'turn_files' ? `files:${i.turnFiles!.map(f => f.name).join('+')}` : i.type))

describe('turn files in the conversation', () => {
  it('rebuild under the turn that made them', () => {
    const items = buildConversationItems(HISTORY, makeTask({ id: 't1', status: 'completed', result: 'Turn 3 answer' }))
    expect(shape(items)).toEqual([
      'user_message', 'result', 'files:sales.csv',
      'user_message', 'result', 'files:report.md+chart.png',
      'user_message', 'result',
    ])
  })

  it('ignore a malformed row', () => {
    const items = buildConversationItems(
      [msg('result', 'A', 't'), msg('files', 'not json', 't'), msg('files', '[]', 't')],
      makeTask({ id: 't1', status: 'completed' }),
    )
    expect(shape(items)).toEqual(['result'])
  })

  it('arrive live in the same place a reload puts them', () => {
    let esInstance: { onmessage: ((e: MessageEvent) => void) | null } = { onmessage: null }
    vi.stubGlobal('EventSource', vi.fn().mockImplementation(function () {
      esInstance = { onmessage: null, close: vi.fn() } as never
      return esInstance
    }))
    const setConversationItems = vi.fn()
    const p = {
      selectedTaskId: 't1', appView: 'tasks', setTasks: vi.fn(),
      // The open task: message handling runs inside its updater.
      setSelectedTask: vi.fn(u => (typeof u === 'function' ? u(makeTask({ id: 't1', status: 'running' })) : u)),
      setSteps: vi.fn(), setScreenshots: vi.fn(), setAgentMessages: vi.fn(), setTodoItems: vi.fn(),
      setConversationItems, setPendingQuestions: vi.fn(), setSelectedAnswers: vi.fn(),
      setOtherInputs: vi.fn(), setShowOtherInput: vi.fn(), setLogs: vi.fn(),
      questionBannerRef: { current: null },
    } as unknown as Parameters<typeof useSSE>[0]
    renderHook(() => useSSE(p))
    const emit = (data: Record<string, unknown>) =>
      act(() => esInstance.onmessage?.({ data: JSON.stringify({ type: 'task_message', task_id: 't1', ...data }) } as MessageEvent))

    for (const m of HISTORY) {
      if (m.role === 'result') {
        // The recorded result shows first, then the turn's own result.
        emit({ role: 'result', content: m.content, provisional: true })
        emit({ role: 'assistant', content: 'closing words' })
      }
      emit({ role: m.role, content: m.content })
    }
    const live = setConversationItems.mock.calls.reduce(
      (items: ConversationItem[], c) => (typeof c[0] === 'function' ? c[0](items) : items),
      [],
    )
    expect(shape(live).filter(s => s !== 'agent_message')).toEqual(
      shape(buildConversationItems(HISTORY, makeTask({ id: 't1', status: 'completed', result: 'Turn 3 answer' }))),
    )
  })

  it('render each turn\'s cards after its own result', () => {
    const items = buildConversationItems(HISTORY, makeTask({ id: 't1', status: 'completed', result: 'Turn 3 answer' }))
    const { container } = renderConversationStream({ items, task: { id: 't1', status: 'completed' } })
    const groups = container.querySelectorAll('[data-testid="turn-files"]')
    expect(groups).toHaveLength(2)
    const names = (g: Element) =>
      Array.from(g.querySelectorAll('[data-testid="turn-file"]')).map(e => e.getAttribute('data-file-name'))
    // Like the reports: only the latest answer's files open by default
    // (turn 3 made none), an earlier turn's fold to their names and open
    // on a click of the line.
    const toggle = (g: Element) => within(g as HTMLElement).getAllByRole('button')[0]
    expect(toggle(groups[0])).toHaveAttribute('aria-expanded', 'false')
    expect(groups[0]).toHaveTextContent('sales.csv')
    expect(groups[1]).toHaveTextContent('report.md, chart.png')
    expect(names(groups[0])).toEqual([])
    fireEvent.click(toggle(groups[0]))
    fireEvent.click(toggle(groups[1]))
    expect(names(groups[0])).toEqual(['sales.csv'])
    expect(names(groups[1])).toEqual(['report.md', 'chart.png'])
    fireEvent.click(toggle(groups[1]))
    expect(names(groups[1])).toEqual([])
    // Document order: turn 1's cards come before turn 2's question.
    const ask2 = screen.getByText('Add a summary and a chart')
    expect(groups[0].compareDocumentPosition(ask2) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(ask2.compareDocumentPosition(groups[1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })
})

function show(files: TurnFile[]) {
  const items: ConversationItem[] = [
    { id: 'r', type: 'result', timestamp: 't', result: 'Done' },
    { id: 'f', type: 'turn_files', timestamp: 't', turnFiles: files },
  ]
  return renderConversationStream({ items, task: { id: 't1', status: 'running' } })
}

const card = (name: string) =>
  screen.getAllByTestId('turn-file').find(e => e.getAttribute('data-file-name') === name)!

describe('a file card', () => {
  it('opens with the latest answer', () => {
    show([file('orders.xlsx')])
    expect(screen.getByRole('button', { name: /1 file/ })).toHaveAttribute('aria-expanded', 'true')
  })

  it('shows name, size and a download of the turn\'s copy', () => {
    const f = file('orders.xlsx', { size: 3 * 1024 * 1024 })
    show([f])
    const c = card('orders.xlsx')
    expect(c).toHaveTextContent('orders.xlsx')
    expect(c).toHaveTextContent('3.0 MB')
    expect(c).toHaveTextContent('XLSX')
    const a = within(c).getByTestId('turn-file-download')
    expect(a).toHaveAttribute('href', f.url)
    expect(a).toHaveAttribute('download', 'orders.xlsx')
  })

  it('says when it links the live file instead of a copy', () => {
    show([file('big.zip', { snapshot: false, url: '/api/tasks/t1/files/big.zip' })])
    expect(card('big.zip')).toHaveTextContent('links the current file')
    expect(within(card('big.zip')).getByTestId('turn-file-download')).toHaveAttribute('href', '/api/tasks/t1/files/big.zip')
  })

  it('renders markdown folded, and opens it', async () => {
    show([file('report.md')])
    const md = await within(card('report.md')).findByTestId('turn-file-md')
    expect(within(md).getByRole('heading', { name: 'Weekly report' })).toBeInTheDocument()
    expect(md.className).toContain('max-h-24')
    fireEvent.click(within(card('report.md')).getByRole('button', { name: 'Show more' }))
    expect(md.className).not.toContain('max-h-24')
  })

  it('shows the first rows of a CSV as a table', async () => {
    show([file('sales.csv')])
    const table = await within(card('sales.csv')).findByTestId('turn-file-table')
    expect(within(table).getAllByRole('columnheader').map(h => h.textContent)).toEqual(['sku', 'qty'])
    expect(within(table).getAllByRole('row')).toHaveLength(20)
    expect(card('sales.csv')).toHaveTextContent('First 20 rows')
  })

  it('shows the first lines of a text file', async () => {
    show([file('notes.txt')])
    const pre = await within(card('notes.txt')).findByTestId('turn-file-text')
    expect(pre.textContent).toContain('line 0')
    expect(pre.textContent).not.toContain('line 20')
  })

  it('shows an image as a thumbnail that opens full size', () => {
    const f = file('chart.png')
    show([f])
    const thumb = within(card('chart.png')).getByTestId('turn-file-thumb')
    expect(thumb).toHaveAttribute('src', f.url)
    fireEvent.click(thumb)
    expect(screen.getByTestId('turn-file-full')).toBeInTheDocument()
  })

  it('has no second preview for the report the result card shows', async () => {
    show([file('report.md', { report: true })])
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    const c = card('report.md')
    expect(within(c).queryByTestId('turn-file-md')).toBeNull()
    expect(within(c).getByTestId('turn-file-download')).toBeInTheDocument()
  })

  it('has no preview for a pdf', async () => {
    show([file('invoice.pdf')])
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    const c = card('invoice.pdf')
    expect(within(c).queryByTestId('turn-file-md')).toBeNull()
    expect(within(c).queryByTestId('turn-file-table')).toBeNull()
    expect(within(c).getByTestId('turn-file-download')).toBeInTheDocument()
  })

  it.each(['report.md', 'sales.csv', 'invoice.pdf'])('marks %s unavailable once it is gone', async name => {
    gone.add(name)
    show([file(name)])
    await waitFor(() => expect(card(name)).toHaveAttribute('data-unavailable', 'true'))
    expect(card(name)).toHaveTextContent('No longer available')
    expect(within(card(name)).queryByTestId('turn-file-download')).toBeNull()
  })

  it('marks an image unavailable when it fails to load', () => {
    show([file('chart.png')])
    fireEvent.error(within(card('chart.png')).getByTestId('turn-file-thumb'))
    expect(card('chart.png')).toHaveAttribute('data-unavailable', 'true')
    expect(within(card('chart.png')).queryByTestId('turn-file-download')).toBeNull()
  })
})

describe('parseDelimited', () => {
  it('reads quoted fields and TSV', () => {
    expect(parseDelimited('a,"b,c"\r\n"x ""y""",2\n', 'f.csv', 10)).toEqual([['a', 'b,c'], ['x "y"', '2']])
    expect(parseDelimited('a\tb\n1\t2', 'f.tsv', 10)).toEqual([['a', 'b'], ['1', '2']])
    expect(parseDelimited('1\n2\n3\n', 'f.csv', 2)).toEqual([['1'], ['2']])
  })
})
