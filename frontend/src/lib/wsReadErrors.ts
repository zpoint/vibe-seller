import type { WsReadError } from '../types'

/** The folders under ``base`` the listing could not read, as paths
 *  relative to ``base`` — ``''`` when ``base`` itself could not be
 *  read. Sorted, no duplicates. */
export function unreadableUnder(errors: WsReadError[] | undefined, base: string): string[] {
  const out = new Set<string>()
  for (const e of errors ?? []) {
    if (e.path === base) out.add('')
    else if (e.path.startsWith(base + '/')) out.add(e.path.slice(base.length + 1))
  }
  return [...out].sort()
}
