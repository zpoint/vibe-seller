/**
 * Wide markdown tables can be read in full.
 *
 * Observed: a task's report had a SKU table whose last column — one
 * sentence of reasons per row — was cut off at the card's right edge.
 * Every cell was `nowrap`, so the sentence stretched the table, and the
 * only sideways scroll box was the WHOLE report, whose scrollbar sat
 * under its last line, out of sight.
 *
 * Now a long cell wraps (short ones — numbers, names, SKUs — stay on
 * one line), each table scrolls in its own box, and the table can be
 * opened full screen, copied, or downloaded. All of it works on the
 * table already on the page: no request is made.
 *
 * On origin/main there is no table box or long-cell mark and the result
 * card scrolls as one — the first tests fail there (negative control).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, within, waitFor } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'

const xlsx = vi.hoisted(() => ({
  aoa_to_sheet: vi.fn((rows: unknown) => ({ rows })),
  book_new: vi.fn(() => ({})),
  book_append_sheet: vi.fn(),
  writeFile: vi.fn(),
}))
const sendEvent = vi.hoisted(() => vi.fn())
vi.mock('../lib/telemetry', async (orig) => ({
  ...(await orig<typeof import('../lib/telemetry')>()),
  sendEvent: (...args: unknown[]) => sendEvent(...args),
}))
vi.mock('xlsx', () => ({
  utils: { aoa_to_sheet: xlsx.aoa_to_sheet, book_new: xlsx.book_new, book_append_sheet: xlsx.book_append_sheet },
  writeFile: xlsx.writeFile,
}))

import { AppMarkdown } from '../components/markdown/AppMarkdown'
import { MessageBubble } from '../components/conversation/MessageBubble'
import { MarkdownView } from '../components/FileViewers'
import { renderConversationStream, i18nTestInstance, makeConversationItem, makeTask } from '../test/helpers'
import { textWidth, WRAP_CELL_CLASS } from '../lib/markdownPlugins'
import { toSheetRows, toTsv } from '../lib/tableData'

const REASON = '断货 10 天（上月 0 天），库存告警 20 天；销量 100 → 50 件（50%↓）；采购单价 40.0 RMB/件（高位），单件利润空间有限'
const REPORT = [
  '## 利润下降 TOP',
  '',
  '| # | 站点 | SKU | 本月 | 上月 | 原因 |',
  '|---:|---|---|---:|---:|---|',
  `| 1 | acme amazon SA | WIDGET-006 | 1,200 | 2,500 | ${REASON} |`,
  '| 2 | acme noon AE | WIDGET-007 | -700 | 300 | 销量未下滑 |',
  '| 3 | acme amazon AE | 007 | 60/100 | 0 | — |',
].join('\n')

function renderMd(md: string) {
  return render(
    <I18nextProvider i18n={i18nTestInstance}>
      <AppMarkdown>{md}</AppMarkdown>
    </I18nextProvider>,
  )
}

let fetchSpy: ReturnType<typeof vi.fn>
beforeEach(() => {
  fetchSpy = vi.fn()
  vi.stubGlobal('fetch', fetchSpy)
})
afterEach(() => {
  vi.unstubAllGlobals()
  sendEvent.mockClear()
  xlsx.aoa_to_sheet.mockClear()
  xlsx.writeFile.mockClear()
})

describe('a wide table in a task result', () => {
  it('scrolls in its own box, not as part of the whole report', () => {
    const { container } = renderConversationStream({
      task: makeTask({ status: 'completed' }),
      items: [makeConversationItem('result', { result: REPORT })],
      isActive: false,
    })
    const table = container.querySelector('table')!
    const box = table.parentElement!
    expect(box.className).toContain('overflow-x-auto')
    expect(box.closest('.md-table')).not.toBeNull()
    // The report itself is no sideways scroll box: its scrollbar would
    // sit under the last line, where nobody sees it.
    const prose = container.querySelector('.prose')!
    expect(prose.className).not.toContain('overflow-x-auto')
  })

  it('shades the side that has more table out of view', () => {
    // jsdom has no layout: give the box a width and the table more.
    const width = (el: Element, client: number, scroll: number) => {
      Object.defineProperty(el, 'clientWidth', { configurable: true, value: client })
      Object.defineProperty(el, 'scrollWidth', { configurable: true, value: scroll })
    }
    const { container } = renderMd(REPORT)
    const box = container.querySelector('table')!.parentElement!
    expect(container.querySelector('[data-more]')).toBeNull()

    width(box, 400, 1000)
    fireEvent.scroll(box)
    expect(container.querySelector('[data-more="right"]')).not.toBeNull()
    expect(container.querySelector('[data-more="left"]')).toBeNull()

    box.scrollLeft = 600
    fireEvent.scroll(box)
    expect(container.querySelector('[data-more="left"]')).not.toBeNull()
    expect(container.querySelector('[data-more="right"]')).toBeNull()
  })

  it('wraps the long reason cell and keeps short cells on one line', () => {
    const { container } = renderMd(REPORT)
    const cells = Array.from(container.querySelectorAll('tbody tr:first-child td'))
    const reason = cells[cells.length - 1]
    expect(reason.classList.contains(WRAP_CELL_CLASS)).toBe(true)
    for (const short of cells.slice(0, -1)) {
      expect(short.classList.contains(WRAP_CELL_CLASS)).toBe(false)
    }
    // Headers are short: none wraps.
    expect(container.querySelector(`th.${WRAP_CELL_CLASS}`)).toBeNull()
  })

  it('counts a CJK character as two columns', () => {
    expect(textWidth('abc')).toBe(3)
    expect(textWidth('利润')).toBe(4)
    expect(textWidth('（41%↓）')).toBe(2 + 3 + 1 + 2)
    // 20 Han characters = 40 columns: not long; 21 is.
    const { container } = renderMd(`| a | b |\n|---|---|\n| ${'利'.repeat(20)} | ${'利'.repeat(21)} |`)
    const [a, b] = Array.from(container.querySelectorAll('tbody td'))
    expect(a.classList.contains(WRAP_CELL_CLASS)).toBe(false)
    expect(b.classList.contains(WRAP_CELL_CLASS)).toBe(true)
  })
})

describe('every markdown surface renders tables the same way', () => {
  it('an agent message', () => {
    const { container } = render(
      <I18nextProvider i18n={i18nTestInstance}>
        <MessageBubble role="assistant" content={REPORT} />
      </I18nextProvider>,
    )
    expect(container.querySelector('.md-table table')).not.toBeNull()
    expect(container.querySelector(`td.${WRAP_CELL_CLASS}`)).not.toBeNull()
  })

  it('a workspace markdown file', () => {
    const { container } = render(
      <I18nextProvider i18n={i18nTestInstance}>
        <MarkdownView content={REPORT} />
      </I18nextProvider>,
    )
    expect(container.querySelector('.md-table table')).not.toBeNull()
  })
})

describe('full screen', () => {
  it('opens the same table over the page and closes with Esc', () => {
    renderMd(REPORT)
    fireEvent.click(screen.getByRole('button', { name: /full screen/i }))
    // Titled after the heading the table sits under.
    const dialog = screen.getByRole('dialog', { name: '利润下降 TOP' })
    expect(within(dialog).getByText('利润下降 TOP')).toBeTruthy()
    expect(within(dialog).getByText(REASON)).toBeTruthy()
    expect(within(dialog).getAllByRole('row')).toHaveLength(4)
    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('closes from its close button and from the backdrop', () => {
    renderMd(REPORT)
    fireEvent.click(screen.getByRole('button', { name: /full screen/i }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: /close/i }))
    expect(screen.queryByRole('dialog')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /full screen/i }))
    fireEvent.click(screen.getByRole('dialog'))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('keeps its clicks from reaching the card the table sits in', () => {
    const onCardClick = vi.fn()
    render(
      <I18nextProvider i18n={i18nTestInstance}>
        <div onClick={onCardClick}>
          <AppMarkdown>{REPORT}</AppMarkdown>
        </div>
      </I18nextProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: /full screen/i }))
    onCardClick.mockClear()
    fireEvent.click(within(screen.getByRole('dialog')).getByText(REASON))
    expect(onCardClick).not.toHaveBeenCalled()
  })
})

describe('copy and download', () => {
  it('copies the table as tab-separated text', async () => {
    const writeText = vi.fn<(text: string) => Promise<void>>(async () => {})
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    renderMd(REPORT)
    fireEvent.click(screen.getByRole('button', { name: /^copy$/i }))
    await waitFor(() => expect(screen.getByRole('button', { name: /copied/i })).toBeTruthy())
    const text = writeText.mock.calls[0][0] as string
    const lines = text.split('\n')
    expect(lines[0]).toBe('#\t站点\tSKU\t本月\t上月\t原因')
    expect(lines[1].split('\t')[5]).toBe(REASON)
    expect(lines).toHaveLength(4)
  })

  it('downloads an Excel file named after the heading, numbers as numbers', async () => {
    renderMd(REPORT)
    fireEvent.click(screen.getByRole('button', { name: /download excel/i }))
    await waitFor(() => expect(xlsx.writeFile).toHaveBeenCalled())
    expect(xlsx.writeFile.mock.calls[0][1]).toBe('利润下降 TOP.xlsx')
    expect(sendEvent).toHaveBeenCalledWith('markdown_table_action', { action: 'download' })
    const rows = xlsx.aoa_to_sheet.mock.calls[0][0] as (string | number)[][]
    expect(rows[1].slice(3, 5)).toEqual([1200, 2500])
    expect(rows[2][3]).toBe(-700)
    // A code with leading zeros and a ratio stay the exact text.
    expect(rows[3][2]).toBe('007')
    expect(rows[3][3]).toBe('60/100')
  })

  it('falls back to a plain name when no heading precedes the table', async () => {
    renderMd('| a |\n|---|\n| 1 |')
    fireEvent.click(screen.getByRole('button', { name: /download excel/i }))
    await waitFor(() => expect(xlsx.writeFile).toHaveBeenCalled())
    expect(xlsx.writeFile.mock.calls[0][1]).toBe('table.xlsx')
  })

  it('converts only plain numbers', () => {
    expect(toSheetRows([['1,234', '+12', '3.5', '1,23', '0', '0.5', '41%', '10/11', '1e3']])).toEqual([
      [1234, 12, 3.5, '1,23', 0, 0.5, '41%', '10/11', '1e3'],
    ])
    expect(toTsv([['a', 'b'], ['1', '2']])).toBe('a\tb\n1\t2')
  })
})

describe('no cost beyond the page', () => {
  it('rendering, full screen and copy make no request', async () => {
    vi.stubGlobal('navigator', { clipboard: { writeText: vi.fn(async () => {}) } })
    renderMd(REPORT)
    fireEvent.click(screen.getByRole('button', { name: /full screen/i }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: /^copy$/i }))
    await waitFor(() => expect(screen.getAllByRole('button', { name: /copied/i }).length).toBeGreaterThan(0))
    expect(fetchSpy).not.toHaveBeenCalled()
    // Usage events carry the action only, never the table's content.
    expect(sendEvent.mock.calls).toEqual([
      ['markdown_table_action', { action: 'fullscreen' }],
      ['markdown_table_action', { action: 'copy', ok: true }],
    ])
  })
})
