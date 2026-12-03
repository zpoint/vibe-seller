/**
 * Read a rendered markdown table's cells for copy / download.
 *
 * Runs only when the user clicks Copy or Download — never while
 * rendering — so a long report pays nothing for it.
 */

/** Every row's cell text, header row first, whitespace collapsed. */
export function tableRows(table: HTMLTableElement): string[][] {
  return Array.from(table.rows, (row) =>
    Array.from(row.cells, (cell) => (cell.textContent ?? '').replace(/\s+/g, ' ').trim()),
  )
}

/** Tab-separated text: pastes into Excel / WPS / online sheets as cells. */
export function toTsv(rows: string[][]): string {
  return rows.map((r) => r.join('\t')).join('\n')
}

// 1234, -1,253, 3.5, +12 — but not 007 (a code whose zeros matter).
const PLAIN_NUMBER = /^[-+]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$/

/**
 * Sheet cells: a plain number becomes a number (so it sums and sorts in
 * Excel); everything else stays the exact text — no date or percent
 * guessing, which would turn "10/11" into a date.
 */
export function toSheetRows(rows: string[][]): (string | number)[][] {
  return rows.map((r) =>
    r.map((cell) =>
      PLAIN_NUMBER.test(cell) && !/^[-+]?0\d/.test(cell) ? Number(cell.replace(/,/g, '')) : cell,
    ),
  )
}

/**
 * A download name: the heading the table sits under, else *fallback*.
 * Characters a file name cannot hold are dropped.
 */
export function downloadName(wrapper: Element | null, fallback: string): string {
  let el = wrapper?.previousElementSibling ?? null
  for (let i = 0; el && i < 30; i++, el = el.previousElementSibling) {
    if (/^H[1-6]$/.test(el.tagName)) {
      const name = (el.textContent ?? '')
        .replace(/[\\/:*?"<>|]/g, '')
        .replace(/\s+/g, ' ')
        .trim()
        .slice(0, 60)
      if (name) return name
      break
    }
  }
  return fallback
}
