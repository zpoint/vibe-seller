/**
 * The workspace spreadsheet viewer loads the spreadsheet library only
 * when a spreadsheet is opened (it is about a quarter of the app's
 * code, and the page should not pay for it up front), and still shows
 * every sheet's cells.
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { utils, write } from 'xlsx'
import { SpreadsheetViewer } from '../components/FileViewers'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

function workbookBytes(): ArrayBuffer {
  const book = utils.book_new()
  utils.book_append_sheet(book, utils.aoa_to_sheet([['sku', 'units'], ['WIDGET-006', 12]]), 'Sales')
  utils.book_append_sheet(book, utils.aoa_to_sheet([['sku', 'stock'], ['WIDGET-007', 3]]), 'Stock')
  return write(book, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer
}

afterEach(() => vi.unstubAllGlobals())

describe('workspace spreadsheet viewer', () => {
  it('shows the first sheet, then another when its tab is picked', async () => {
    const bytes = workbookBytes()
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, arrayBuffer: async () => bytes }) as Response))
    render(<SpreadsheetViewer path="stores/acme/report.xlsx" />)

    expect(await screen.findByText('WIDGET-006')).toBeTruthy()
    expect(screen.queryByText('WIDGET-007')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Stock' }))
    expect(await screen.findByText('WIDGET-007')).toBeTruthy()
  })

  it('shows the error when the file cannot be read', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 404 }) as Response))
    render(<SpreadsheetViewer path="stores/acme/missing.xlsx" />)
    expect(await screen.findByText('HTTP 404')).toBeTruthy()
  })
})
