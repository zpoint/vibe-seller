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
import { utils, write } from 'xlsx'

// pdf.js needs a real canvas and worker (jsdom has neither): the card's
// wiring is checked here with the renderer stubbed, the drawing itself
// in tests/e2e/test_turn_files_mock.py in a real browser.
const { renderFirstPage } = vi.hoisted(() => ({ renderFirstPage: vi.fn(async () => 3) }))
vi.mock('../lib/pdfThumb', () => ({ renderFirstPage }))

/** A two-sheet workbook; the first sheet has 30 data rows. */
function workbook(): ArrayBuffer {
  const book = utils.book_new()
  const rows = [['sku', 'units'], ...Array.from({ length: 30 }, (_, i) => [`widget-${i}`, i])]
  utils.book_append_sheet(book, utils.aoa_to_sheet(rows), 'Sales')
  utils.book_append_sheet(book, utils.aoa_to_sheet([['other', 'sheet']]), 'Stock')
  return write(book, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer
}
const PDF_BYTES = new TextEncoder().encode('%PDF-1.4 tiny').buffer

const file = (name: string, over: Partial<TurnFile> = {}): TurnFile => ({
  name,
  path: name,
  size: 2048,
  mime: 'application/octet-stream',
  url: `/api/tasks/t1/turn-files/${'a'.repeat(32)}/${encodeURIComponent(name)}`,
  snapshot: true,
  ...over,
})

const BODIES: Record<string, string | ArrayBuffer> = {
  'book.xlsx': workbook(),
  'invoice.pdf': PDF_BYTES,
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
  items.map(i => (i.turnFiles ? `${i.type}+files:${i.turnFiles.map(f => f.name).join('+')}` : i.type))

describe('turn files in the conversation', () => {
  it('rebuild into the result of the turn that made them', () => {
    const items = buildConversationItems(HISTORY, makeTask({ id: 't1', status: 'completed', result: 'Turn 3 answer' }))
    expect(shape(items)).toEqual([
      'user_message', 'result+files:sales.csv',
      'user_message', 'result+files:report.md+chart.png',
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

  it('render inside each turn\'s own result card', () => {
    const items = buildConversationItems(HISTORY, makeTask({ id: 't1', status: 'completed', result: 'Turn 3 answer' }))
    const { container } = renderConversationStream({ items, task: { id: 't1', status: 'completed' } })
    // One card per answer; no card of files beside it.
    const cards = container.querySelectorAll('[data-testid="result-card"]')
    expect(cards).toHaveLength(3)
    expect(Array.from(cards).map(c => c.getAttribute('data-file-count'))).toEqual(['1', '2', null])
    const names = (g: Element) =>
      Array.from(g.querySelectorAll('[data-testid="turn-file-row"]')).map(e => e.getAttribute('data-file-name'))
    // Only the latest answer opens by default (turn 3, no files); an
    // earlier one folds to its title and its file count, and opens on a
    // click of the line with its files under the answer.
    const toggle = (g: Element) => within(g as HTMLElement).getAllByRole('button')[0]
    expect(toggle(cards[0])).toHaveAttribute('aria-expanded', 'false')
    expect(cards[0]).toHaveTextContent('Turn 1 answer· 1 file')
    expect(cards[1]).toHaveTextContent('Turn 2 answer· 2 files')
    expect(names(cards[0])).toEqual([])
    fireEvent.click(toggle(cards[0]))
    fireEvent.click(toggle(cards[1]))
    expect(names(cards[0])).toEqual(['sales.csv'])
    expect(names(cards[1])).toEqual(['report.md', 'chart.png'])
    expect(cards[1]).toHaveTextContent('Turn 2 answer')
    fireEvent.click(toggle(cards[1]))
    expect(names(cards[1])).toEqual([])
    // Document order: turn 1's card comes before turn 2's question.
    const ask2 = screen.getByText('Add a summary and a chart')
    expect(cards[0].compareDocumentPosition(ask2) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(ask2.compareDocumentPosition(cards[1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('get a card of their own when the turn\'s answer has no text', () => {
    const items = buildConversationItems(
      [msg('user', 'Export', 't'), msg('result', '', 't'), filesRow([file('a.csv')], 't')],
      makeTask({ id: 't1', status: 'completed' }),
    )
    expect(shape(items)).toEqual(['user_message', 'result+files:a.csv'])
  })
})

function show(files: TurnFile[]) {
  const items: ConversationItem[] = [
    { id: 'r', type: 'result', timestamp: 't', result: 'Done', turnFiles: files },
  ]
  return renderConversationStream({ items, task: { id: 't1', status: 'running' } })
}

/** A file as the user reaches it: a file with a preview is its card in
 *  the popup its row opens; any other is its row. */
const card = (name: string) => {
  const open = screen.queryAllByTestId('turn-file').find(e => e.getAttribute('data-file-name') === name)
  if (open) return open
  const row = screen.getAllByTestId('turn-file-row').find(e => e.getAttribute('data-file-name') === name)!
  const opener = within(row).queryByTestId('turn-file-open')
  if (!opener) return row
  fireEvent.click(opener)
  return within(screen.getByTestId('turn-file-dialog')).getByTestId('turn-file')
}

describe('a file card', () => {
  it('opens with the latest answer', () => {
    show([file('orders.xlsx')])
    const answer = screen.getByTestId('result-card')
    expect(within(answer).getAllByRole('button')[0]).toHaveAttribute('aria-expanded', 'true')
    // The answer and its file are one card.
    expect(within(answer).getByTestId('turn-file-row')).toHaveAttribute('data-file-name', 'orders.xlsx')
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
    expect(md.className).toContain('max-h-28')
    fireEvent.click(within(card('report.md')).getByRole('button', { name: 'Show more' }))
    expect(md.className).not.toContain('max-h-28')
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
    const full = screen.getByTestId('turn-file-full')
    expect(full).toHaveFocus()
    fireEvent.click(full)
    expect(screen.queryByTestId('turn-file-full')).toBeNull()
  })

  it('closes the full-size image on Escape and gives focus back', () => {
    show([file('chart.png')])
    const thumb = within(card('chart.png')).getByTestId('turn-file-thumb')
    fireEvent.click(thumb)
    expect(screen.getByTestId('turn-file-full')).toHaveFocus()
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByTestId('turn-file-full')).toBeNull()
    expect(thumb.closest('button')).toHaveFocus()
  })

  it('leaves out the report the result card already shows', () => {
    // The declared report is the card's own text, rendered in full: it is
    // not listed again under it (the task's working files still hold it).
    const alone = buildConversationItems(
      [msg('user', 'Report', 't'), msg('result', '# Weekly', 't'), filesRow([file('report.md', { report: true })], 't')],
      makeTask({ id: 't1', status: 'completed' }),
    )
    expect(shape(alone)).toEqual(['user_message', 'result'])
    const withMore = buildConversationItems(
      [msg('user', 'Report', 't'), msg('result', '# Weekly', 't'),
        filesRow([file('report.md', { report: true }), file('chart.png')], 't')],
      makeTask({ id: 't1', status: 'completed' }),
    )
    expect(shape(withMore)).toEqual(['user_message', 'result+files:chart.png'])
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

describe('a workbook or PDF card', () => {
  it('shows the first sheet\'s first rows, with its name', async () => {
    show([file('book.xlsx')])
    const c = card('book.xlsx')
    const table = await within(c).findByTestId('turn-file-table')
    expect(within(table).getAllByRole('columnheader').map(h => h.textContent)).toEqual(['sku', 'units'])
    expect(within(table).getAllByRole('row')).toHaveLength(20)
    expect(c).toHaveTextContent('Sheet: Sales')
    expect(c).toHaveTextContent('First 20 rows')
    expect(c).not.toHaveTextContent('other')
  })

  it('draws a PDF\'s first page from its bytes', async () => {
    renderFirstPage.mockClear()
    show([file('invoice.pdf')])
    const canvas = await within(card('invoice.pdf')).findByTestId('turn-file-pdf')
    await waitFor(() => expect(canvas).toHaveAttribute('data-rendered', 'true'))
    expect(card('invoice.pdf')).toHaveTextContent('Page 1 of 3')
    const [data, target] = renderFirstPage.mock.calls[0] as unknown as [ArrayBuffer, HTMLCanvasElement]
    expect(new TextDecoder().decode(data)).toBe('%PDF-1.4 tiny')
    expect(target).toBe(canvas)
  })

  it.each([
    ['book.xlsx', 6 * 1024 * 1024],
    ['invoice.pdf', 16 * 1024 * 1024],
  ])('is download-only when %s is too big to read whole', async (name, size) => {
    show([file(name, { size })])
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    const c = card(name)
    expect(within(c).queryByTestId('turn-file-table')).toBeNull()
    expect(within(c).queryByTestId('turn-file-pdf')).toBeNull()
    expect(within(c).getByTestId('turn-file-download')).toBeInTheDocument()
  })
})

describe('a heavy file card', () => {
  it.each(['deck.pptx', 'brief.docx', 'bundle.zip'])('%s is icon, name, size and download only', async name => {
    show([file(name)])
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    const c = card(name)
    for (const id of ['turn-file-md', 'turn-file-table', 'turn-file-text', 'turn-file-thumb', 'turn-file-pdf']) {
      expect(within(c).queryByTestId(id)).toBeNull()
    }
    expect(c).toHaveTextContent(name.split('.')[1].toUpperCase())
    expect(c).toHaveTextContent('2.0 KB')
    expect(within(c).getByTestId('turn-file-download')).toHaveAttribute('href', file(name).url)
  })
})

describe('a turn of hundreds of files', () => {
  const TURN = 'b'.repeat(32)
  const KINDS = ['png', 'xlsx', 'txt', 'csv', 'pdf', 'jpg', 'md', 'zip']
  // 300 files of mixed kinds, in the order the agent listed them.
  const many = Array.from({ length: 300 }, (_, i) =>
    file(`item-${String(i).padStart(3, '0')}.${KINDS[i % KINDS.length]}`, { turn: TURN }))

  const rowNames = () => screen.queryAllByTestId('turn-file-row').map(r => r.getAttribute('data-file-name'))

  it('lists the first few with no previews; the rest open and close', async () => {
    show(many)
    expect(screen.queryAllByTestId('turn-file')).toHaveLength(0)
    expect(rowNames()).toEqual(many.slice(0, 5).map(f => f.name))
    // No preview is read: a row is its name, size and download.
    await new Promise(r => setTimeout(r, 20))
    expect(fetch).not.toHaveBeenCalled()

    const toggle = screen.getByTestId('turn-files-more')
    expect(toggle).toHaveTextContent('295 more files')
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    const rows = screen.getAllByTestId('turn-file-row')
    expect(rows.map(r => r.getAttribute('data-file-name'))).toEqual(many.map(f => f.name))
    // The open list scrolls inside the card instead of growing the page.
    expect(rows[0].closest('ul')!.className).toMatch(/max-h-\S+ overflow-y-auto/)
    // An image row's thumbnail loads only when scrolled to; every row downloads.
    const png = rows.find(r => r.getAttribute('data-file-name')!.endsWith('.png'))!
    expect(png.querySelector('img')).toHaveAttribute('loading', 'lazy')
    for (const r of rows) {
      const name = r.getAttribute('data-file-name')!
      expect(within(r).getByTestId('turn-file-download')).toHaveAttribute('href', file(name).url)
    }
    expect(toggle).toHaveTextContent('Show less')
    fireEvent.click(toggle)
    expect(rowNames()).toEqual(many.slice(0, 5).map(f => f.name))
  })

  it('previews nothing when a turn has two files', async () => {
    show([file('report.md', { turn: TURN }), file('chart.png', { turn: TURN })])
    expect(screen.queryAllByTestId('turn-file')).toHaveLength(0)
    expect(rowNames()).toEqual(['report.md', 'chart.png'])
    expect(screen.queryByTestId('turn-files-more')).toBeNull()
    for (const id of ['turn-file-md', 'turn-file-thumb']) expect(screen.queryByTestId(id)).toBeNull()
    await new Promise(r => setTimeout(r, 20))
    expect(fetch).not.toHaveBeenCalled()
  })

  it('offers the whole turn as one ZIP', () => {
    show(many)
    expect(screen.getByTestId('turn-files-zip')).toHaveAttribute('href', `/api/tasks/t1/turn-files/${TURN}.zip`)
  })

  it('folds with its answer to the title and the count', () => {
    show(many)
    const header = within(screen.getByTestId('result-card')).getAllByRole('button')[0]
    fireEvent.click(header)
    expect(header).toHaveAttribute('aria-expanded', 'false')
    expect(header).toHaveTextContent('Done· 300 files')
    expect(screen.queryAllByTestId('turn-file-row')).toHaveLength(0)
  })

  it('shows a lone file as the same row, its preview open under it', () => {
    show([file('one.png', { turn: TURN })])
    // The same list and row as several files have; no ZIP for one.
    const list = screen.getByTestId('turn-files-list')
    expect(within(list).getAllByTestId('turn-file-row').map(r => r.getAttribute('data-file-name'))).toEqual(['one.png'])
    expect(within(list).getByTestId('turn-file-thumb')).toBeInTheDocument()
    expect(screen.queryByTestId('turn-files-zip')).toBeNull()
    expect(screen.queryByTestId('turn-files-more')).toBeNull()
  })
})

describe('a listed file', () => {
  const TURN = 'c'.repeat(32)
  const LIST = ['sales.csv', 'book.xlsx', 'invoice.pdf', 'chart.png', 'deck.pptx', 'bundle.zip'].map(n => file(n, { turn: TURN }))
  const row = (name: string) =>
    screen.getAllByTestId('turn-file-row').find(r => r.getAttribute('data-file-name') === name)!

  it('with a preview opens it in a popup on a click of the row', async () => {
    show(LIST)
    expect(screen.queryByTestId('turn-file-dialog')).toBeNull()
    fireEvent.click(within(row('sales.csv')).getByTestId('turn-file-open'))
    const dialog = screen.getByTestId('turn-file-dialog')
    // The same card a lone file shows: name, download and its preview.
    const card = within(dialog).getByTestId('turn-file')
    expect(card).toHaveAttribute('data-file-name', 'sales.csv')
    expect(within(card).getByTestId('turn-file-download')).toHaveAttribute('href', file('sales.csv').url)
    await waitFor(() => expect(within(dialog).getByRole('cell', { name: 'widget-0' })).toBeInTheDocument())
    fireEvent.click(screen.getByTestId('turn-file-dialog-close'))
    expect(screen.queryByTestId('turn-file-dialog')).toBeNull()
  })

  it('previews a workbook, a PDF and an image the same way', async () => {
    show(LIST)
    fireEvent.click(within(row('book.xlsx')).getByTestId('turn-file-open'))
    await waitFor(() => expect(within(screen.getByTestId('turn-file-dialog')).getByText('Sheet: Sales')).toBeInTheDocument())
    fireEvent.keyDown(screen.getByTestId('turn-file-dialog'), { key: 'Escape' })
    expect(screen.queryByTestId('turn-file-dialog')).toBeNull()

    fireEvent.click(within(row('invoice.pdf')).getByTestId('turn-file-open'))
    await waitFor(() => expect(within(screen.getByTestId('turn-file-dialog')).getByTestId('turn-file-pdf')).toBeInTheDocument())
    // A click outside the card closes it.
    fireEvent.click(screen.getByTestId('turn-file-dialog'))
    expect(screen.queryByTestId('turn-file-dialog')).toBeNull()

    fireEvent.click(within(row('chart.png')).getByTestId('turn-file-open'))
    expect(within(screen.getByTestId('turn-file-dialog')).getByTestId('turn-file-thumb')).toBeInTheDocument()
  })

  it('with no preview does nothing on a click', () => {
    show(LIST)
    fireEvent.click(screen.getByTestId('turn-files-more'))
    for (const name of ['deck.pptx', 'bundle.zip']) {
      expect(within(row(name)).queryByTestId('turn-file-open')).toBeNull()
      fireEvent.click(row(name))
      expect(screen.queryByTestId('turn-file-dialog')).toBeNull()
    }
  })

  it('downloads without opening the popup', () => {
    show(LIST)
    fireEvent.click(within(row('sales.csv')).getByTestId('turn-file-download'))
    expect(screen.queryByTestId('turn-file-dialog')).toBeNull()
  })
})

describe('parseDelimited', () => {
  it('reads quoted fields and TSV', () => {
    expect(parseDelimited('a,"b,c"\r\n"x ""y""",2\n', 'f.csv', 10)).toEqual([['a', 'b,c'], ['x "y"', '2']])
    expect(parseDelimited('a\tb\n1\t2', 'f.tsv', 10)).toEqual([['a', 'b'], ['1', '2']])
    expect(parseDelimited('1\n2\n3\n', 'f.csv', 2)).toEqual([['1'], ['2']])
  })
})
