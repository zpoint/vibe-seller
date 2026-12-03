const TITLE_MAX = 80

/** A one-line title for a report: its first heading, else its first line,
 *  as plain text (markdown marks dropped). */
export function resultTitle(result: string): string {
  const lines = result.split('\n').map(l => l.trim()).filter(Boolean)
  const heading = lines.find(l => /^#{1,6}\s/.test(l))
  const line = (heading ?? lines[0] ?? '')
    .replace(/^#{1,6}\s+/, '')
    .replace(/^[-*>|]\s*/, '')
    .replace(/[*_`]/g, '')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .trim()
  return line.length > TITLE_MAX ? `${line.slice(0, TITLE_MAX)}…` : line
}
