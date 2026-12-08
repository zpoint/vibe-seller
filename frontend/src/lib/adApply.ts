/**
 * The assistant message the server writes when an ad task's execution
 * starts (app/routers/tasks_ad_declaration.py `_with_approval`): the
 * frozen approval, shown in the conversation before any change is made.
 *
 * The server has no per-user language, so the row's first line is a
 * machine marker (`<!--vibe:ad-apply confirmed-->` /
 * `... unconfirmed-->`) and the UI words the heading in the user's
 * language, listing the change rows under it. The English sentence on
 * the row's second line stays for the agent: its rebuilt history
 * (task_runner.coalesce_history) keeps assistant rows verbatim, so the
 * changes it was held to keep being stated to it.
 */
import type { TaskNotice } from '../types'

const MARKER = /^<!--vibe:ad-apply (confirmed|unconfirmed)-->\n/

/** The notice an ad-apply assistant row carries, or null when the
 *  message is a plain agent message. */
export function parseAdApply(content: string): TaskNotice | null {
  const m = MARKER.exec(content)
  if (!m) return null
  // Line 0 is the marker, line 1 the English heading for the agent;
  // every line after it is one change, `- ` prefixed. An approval that
  // froze nothing lists the single row `- (none)`.
  const rows = content.split('\n').slice(2).map(l => l.replace(/^- /, ''))
  const changes = rows.length === 1 && rows[0] === '(none)' ? [] : rows
  return { kind: 'ad_apply', confirmed: m[1] === 'confirmed', changes }
}
