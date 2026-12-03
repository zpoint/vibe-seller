import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { WsFile } from '../types'

/** How long one folder may take before its row says it won't open.
 *  One folder is a handful of files; the page-level requests keep the
 *  global 30 s default. */
export const FOLDER_TIMEOUT_MS = 10_000

/** What a folder row renders from. */
export interface FolderView {
  /** The files last fetched (kept on screen while a refetch runs). */
  files?: WsFile[]
  /** The fetch failed or timed out: show the message with a Retry. */
  failed: boolean
  /** The row should fetch now. */
  needsLoad: boolean
}

/** ``record`` without ``key`` (the same object when it has none). */
function withoutKey<T>(record: Record<string, T>, key: string): Record<string, T> {
  if (!(key in record)) return record
  const next = { ...record }
  delete next[key]
  return next
}

/** Run-data folders for the knowledge page, fetched one folder at a
 *  time when the user expands it.
 *
 * The top listing carries folders and counts only. A folder's files
 * are fetched when its row is shown (expanded), never in the
 * background. Every successful top-listing load bumps the generation.
 * A shown folder whose files are from an older generation is
 * refetched, so a file a task wrote or the user deleted shows up; the
 * old list stays on screen until the new one arrives.
 *
 * Failures:
 * - any error or the 10 s timeout marks the folder failed, and the row
 *   shows its message with a Retry. The next successful listing load
 *   clears the mark, so an open folder recovers on its own;
 * - a 404 (the folder vanished between list and expand) shows nothing
 *   and reloads the top listing once, after which the folder is gone.
 *   The row waits for that reload. If the reload fails, or the new
 *   listing still names the folder and it 404s again, that is a
 *   failure, so the row never waits forever and the two never loop.
 *
 * ``reloadTopList`` resolves true when the listing loaded.
 */
export function useWsFolders(reloadTopList: () => Promise<boolean>) {
  const [generation, setGeneration] = useState(0)
  const [files, setFiles] = useState<Record<string, { gen: number; files: WsFile[] }>>({})
  const [failed, setFailed] = useState<Record<string, true>>({})
  /** Folder → the generation whose listing it 404'd under. */
  const [vanished, setVanished] = useState<Record<string, number>>({})
  const vanishedRef = useRef<Record<string, number>>({})
  const inflight = useRef<Set<string>>(new Set())
  /** Folder → a newer generation asked for while its fetch was out. */
  const wanted = useRef<Record<string, number>>({})
  const reloadRef = useRef(reloadTopList)
  useEffect(() => { reloadRef.current = reloadTopList })
  useEffect(() => { vanishedRef.current = vanished }, [vanished])

  const loadFolder = useCallback(async function load(path: string, gen: number): Promise<void> {
    if (inflight.current.has(path)) {
      // The listing moved on while this folder's fetch is out: fetch
      // again for the newer generation as soon as that one returns.
      wanted.current[path] = Math.max(wanted.current[path] ?? 0, gen)
      return
    }
    inflight.current.add(path)
    try {
      const r = await api.get(
        `/api/workspace/store-data/files?path=${encodeURIComponent(path)}`,
        { timeoutMs: FOLDER_TIMEOUT_MS },
      ) as { files?: WsFile[]; error?: string }
      if (r.error) {
        setFailed(prev => ({ ...prev, [path]: true }))
        return
      }
      setFiles(prev => ({ ...prev, [path]: { gen, files: r.files ?? [] } }))
      setFailed(prev => withoutKey(prev, path))
      setVanished(prev => withoutKey(prev, path))
    } catch (e) {
      const gone = (e as { status?: number })?.status === 404
      if (gone && !(path in vanishedRef.current)) {
        vanishedRef.current = { ...vanishedRef.current, [path]: gen }
        setVanished(prev => ({ ...prev, [path]: gen }))
        setFiles(prev => withoutKey(prev, path))
        if (!(await reloadRef.current())) setFailed(prev => ({ ...prev, [path]: true }))
      } else {
        setFailed(prev => ({ ...prev, [path]: true }))
      }
    } finally {
      inflight.current.delete(path)
      const next = wanted.current[path]
      delete wanted.current[path]
      if (next !== undefined && next > gen) void load(path, next)
    }
  }, [])

  /** Retry after a failure: the row refetches on its next render. */
  const retryFolder = useCallback((path: string) => {
    setFailed(prev => withoutKey(prev, path))
    setVanished(prev => withoutKey(prev, path))
  }, [])

  /** Called after every successful top-listing load: open folders
   *  refetch, failed ones included. */
  const invalidateFolders = useCallback(() => {
    setGeneration(g => g + 1)
    setFailed({})
  }, [])

  const viewFolder = (path: string): FolderView => {
    const entry = files[path]
    const isFailed = path in failed
    const waitingForReload = path in vanished && vanished[path] >= generation
    return {
      files: entry?.files,
      failed: isFailed,
      needsLoad: !isFailed && !waitingForReload && (entry === undefined || entry.gen < generation),
    }
  }

  return { generation, viewFolder, loadFolder, retryFolder, invalidateFolders }
}

export type WsFolders = ReturnType<typeof useWsFolders>
