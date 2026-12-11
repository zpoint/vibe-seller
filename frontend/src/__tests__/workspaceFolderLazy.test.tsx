/**
 * Run data loads lazily on the knowledge page: the top listing
 * carries folders + counts only; a folder's files are fetched when
 * the user expands it (exactly once — the in-flight guard), refetched
 * when the listing reloads (old files stay on screen until the new list
 * arrives), and the two expand failures have fixed
 * behaviours: a fetch failure shows the row-local message with a
 * Retry (nothing else on the page changes); a 404 (folder vanished
 * between list and expand) shows NO message and silently refreshes
 * the top list, after which the folder is gone.
 *
 * On origin/main none of this exists (data_files render eagerly, no
 * folder endpoint call) — the negative control.
 */
import { describe, it, expect, beforeEach, vi } from 'vitest'
import { act, fireEvent, screen, waitFor } from '@testing-library/react'

const FOLDER = 'ads/amazon/2026-06'
const STORE = {
  slug: 'acme',
  path: 'stores/acme',
  files: [{ path: 'stores/acme/notes.md', name: 'notes.md', size: 120 }],
  file_count: 1,
  has_content: true,
  data_path: 'store-data/acme',
  data_folders: [{ folder: FOLDER, file_count: 3 }],
  data_root_file_count: 0,
  data_file_count: 3,
}
const LAZY = {
  skills: [],
  store_profiles: [STORE],
  project_knowledge: [],
  local_knowledge: [],
  root_files: [],
  errors: [],
}
const FOLDER_FILES = {
  path: `store-data/acme/${FOLDER}`,
  files: [
    { path: `store-data/acme/${FOLDER}/report-1.csv`, name: 'report-1.csv', size: 90, mtime: 2 },
    { path: `store-data/acme/${FOLDER}/report-2.csv`, name: 'report-2.csv', size: 90, mtime: 1 },
  ],
}

const folderUrl = `/api/workspace/store-data/files?path=${encodeURIComponent(`store-data/acme/${FOLDER}`)}`
const structuredCalls = (view: { fetchMock: { mock: { calls: unknown[][] } } }) =>
  view.fetchMock.mock.calls.filter(([u]) =>
    String(u).startsWith('/api/workspace/structured'),
  ).length

// The store is open on load; its run data (Task Files) is folded.
async function expandRunData() {
  fireEvent.click(await screen.findByText('Task Files'))
}

describe('lazy run-data folders', () => {
  beforeEach(() => {
    window.history.pushState({}, '', '/workspace')
  })

  it('renders folder counts and fetches a folder once on expand', async () => {
    const { bootApp } = await import('../test/appHarness')
    const view = await bootApp({
      route: url =>
        url.split('?')[0] === '/api/workspace/structured'
          ? LAZY
          : url.split('?')[0] === '/api/workspace/store-data/files'
            ? FOLDER_FILES
            : undefined,
    })
    await expandRunData()

    // The folder button shows with its count (no files yet).
    expect(await screen.findByText(`${FOLDER}/`)).toBeInTheDocument()
    expect(screen.getByText('3')).toBeInTheDocument()
    expect(screen.queryByText('report-1.csv')).not.toBeInTheDocument()

    // Expand: exactly ONE fetch, then the files render.
    fireEvent.click(screen.getByText(`${FOLDER}/`))
    await screen.findByText('report-1.csv')
    expect(screen.getByText('report-2.csv')).toBeInTheDocument()
    await waitFor(() => {
      const calls = view.fetchMock.mock.calls.filter(([u]) =>
        String(u) === folderUrl,
      )
      expect(calls.length).toBe(1)
    })
  })

  it('shows the row-local message with Retry when a folder fails', async () => {
    const { bootApp } = await import('../test/appHarness')
    const view = await bootApp({
      route: url =>
        url.split('?')[0] === '/api/workspace/structured'
          ? LAZY
          : url.split('?')[0] === '/api/workspace/store-data/files'
            ? new Response(JSON.stringify({ detail: 'boom' }), { status: 500 })
            : undefined,
    })
    await expandRunData()
    fireEvent.click(await screen.findByText(`${FOLDER}/`))

    // The row says so, with a Retry; the rest of the page is untouched.
    expect(
      await screen.findByText("This folder won't open right now."),
    ).toBeInTheDocument()
    expect(screen.getByText('notes.md')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    await waitFor(() => {
      expect(view.fetchMock.mock.calls.filter(([u]) => String(u) === folderUrl).length).toBe(2)
    })
  })

  it('silently refreshes the top list when a folder 404s (vanished)', async () => {
    const { bootApp } = await import('../test/appHarness')
    let structured = 0
    const view = await bootApp({
      route: url => {
        if (url.split('?')[0] === '/api/workspace/structured') {
          structured += 1
          // After the 404-triggered refresh, the folder is gone.
          return structured <= 1
            ? LAZY
            : { ...LAZY, store_profiles: [{ ...STORE, data_folders: [], data_file_count: 0 }] }
        }
        if (url.split('?')[0] === '/api/workspace/store-data/files') {
          return new Response(JSON.stringify({ detail: 'gone' }), { status: 404 })
        }
        return undefined
      },
    })
    await expandRunData()
    fireEvent.click(await screen.findByText(`${FOLDER}/`))

    // No error surface anywhere — the top list is refreshed once and
    // the folder disappears from it.
    await waitFor(() => {
      expect(structuredCalls(view)).toBe(2)
    })
    await waitFor(() =>
      expect(screen.queryByText(`${FOLDER}/`)).not.toBeInTheDocument(),
    )
    expect(screen.queryByText("This folder won't open right now.")).not.toBeInTheDocument()
    expect(screen.queryByText(/won't open right now/)).not.toBeInTheDocument()
  })
})

describe('lazy run-data folders stay current', () => {
  beforeEach(() => {
    window.history.pushState({}, '', '/workspace')
  })

  it('refetches an expanded folder when the listing reloads', async () => {
    const { bootApp } = await import('../test/appHarness')
    let folderCalls = 0
    const view = await bootApp({
      route: url => {
        if (url.split('?')[0] === '/api/workspace/structured') return LAZY
        if (url.split('?')[0] === '/api/workspace/store-data/files') {
          folderCalls += 1
          // The second fetch: report-2 was deleted meanwhile.
          return folderCalls === 1
            ? FOLDER_FILES
            : { ...FOLDER_FILES, files: FOLDER_FILES.files.slice(0, 1) }
        }
        return undefined
      },
    })
    await expandRunData()
    fireEvent.click(await screen.findByText(`${FOLDER}/`))
    await screen.findByText('report-2.csv')

    // A task finished: the listing reloads, the open folder follows.
    view.emit({ type: 'ws_assistant_turn_done' })
    await waitFor(() =>
      expect(screen.queryByText('report-2.csv')).not.toBeInTheDocument(),
    )
    expect(screen.getByText('report-1.csv')).toBeInTheDocument()
    expect(view.fetchMock.mock.calls.filter(([u]) => String(u) === folderUrl).length).toBe(2)
  })

  it('shows the row, without looping, when a still-listed folder keeps 404ing', async () => {
    const { bootApp } = await import('../test/appHarness')
    const view = await bootApp({
      route: url =>
        url.split('?')[0] === '/api/workspace/structured'
          ? LAZY
          : url.split('?')[0] === '/api/workspace/store-data/files'
            ? new Response(JSON.stringify({ detail: 'gone' }), { status: 404 })
            : undefined,
    })
    await expandRunData()
    fireEvent.click(await screen.findByText(`${FOLDER}/`))

    // One silent reload; the reloaded listing still names the folder,
    // its second 404 is a failure, and nothing loops.
    expect(
      await screen.findByText("This folder won't open right now."),
    ).toBeInTheDocument()
    await new Promise(r => setTimeout(r, 300))
    expect(structuredCalls(view)).toBe(2)
    expect(view.fetchMock.mock.calls.filter(([u]) => String(u) === folderUrl).length).toBe(2)
  })
})

describe('lazy run-data folder expand timeout', () => {
  beforeEach(() => {
    window.history.pushState({}, '', '/workspace')
  })

  it('shows the inline message at 10 s, not before, on a hung fetch', async () => {
    const { bootApp } = await import('../test/appHarness')
    // Boot with real timers (the harness settles on real setTimeout);
    // the folder request below starts its own 10 s deadline.
    const view = await bootApp({
      route: (url, init) =>
        url.split('?')[0] === '/api/workspace/structured'
          ? LAZY
          : url.split('?')[0] === '/api/workspace/store-data/files'
          ? new Promise((_, reject) => {
              // A fetch that never answers — but still honours the
              // abort a deadline fires, the way the real one does.
              init?.signal?.addEventListener('abort', () =>
                reject(new DOMException('Aborted', 'AbortError')),
              )
            })
          : undefined,
    })
    await expandRunData()
    vi.useFakeTimers()
    try {
      fireEvent.click(screen.getByText(`${FOLDER}/`))

      // In flight: the loading state, no message.
      expect(screen.getByText('Loading...')).toBeInTheDocument()
      await act(async () => { vi.advanceTimersByTime(9_900) })
      expect(
        screen.queryByText("This folder won't open right now."),
      ).not.toBeInTheDocument()

      // At the 10 s deadline the row-local message appears.
      await act(async () => { vi.advanceTimersByTime(200) })
      expect(
        screen.getByText("This folder won't open right now."),
      ).toBeInTheDocument()
      expect(view.fetchMock.mock.calls.some(([u]) => String(u) === folderUrl)).toBe(true)
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('lazy run-data folders recover', () => {
  beforeEach(() => {
    window.history.pushState({}, '', '/workspace')
  })

  it('refetches a folder whose listing reloaded while its fetch was in flight', async () => {
    const { bootApp } = await import('../test/appHarness')
    let release: (v: unknown) => void = () => {}
    let folderCalls = 0
    const view = await bootApp({
      route: url => {
        if (url.split('?')[0] === '/api/workspace/structured') return LAZY
        if (url.split('?')[0] === '/api/workspace/store-data/files') {
          folderCalls += 1
          // The first answer is held back; the second is current.
          return folderCalls === 1
            ? new Promise(r => { release = r }).then(() => FOLDER_FILES)
            : { ...FOLDER_FILES, files: FOLDER_FILES.files.slice(0, 1) }
        }
        return undefined
      },
    })
    await expandRunData()
    fireEvent.click(await screen.findByText(`${FOLDER}/`))
    await waitFor(() => expect(folderCalls).toBe(1))

    // The listing reloads while the first fetch is still out…
    const before = structuredCalls(view)
    view.emit({ type: 'ws_assistant_turn_done' })
    await waitFor(() => expect(structuredCalls(view)).toBe(before + 1))
    await new Promise(r => setTimeout(r, 200)) // the reload has settled
    const settled = structuredCalls(view)
    // …then the stale answer lands, and nothing else reloads the list.
    release(undefined)
    await new Promise(r => setTimeout(r, 200))
    expect(structuredCalls(view)).toBe(settled)

    // The folder fetches again for the new listing: report-2 is gone.
    await waitFor(() => expect(folderCalls).toBe(2))
    await waitFor(() =>
      expect(screen.queryByText('report-2.csv')).not.toBeInTheDocument(),
    )
    expect(screen.getByText('report-1.csv')).toBeInTheDocument()
  })

  it('shows the row when the reload after a vanished folder fails', async () => {
    const { bootApp } = await import('../test/appHarness')
    let structured = 0
    await bootApp({
      route: url => {
        if (url.split('?')[0] === '/api/workspace/structured') {
          structured += 1
          return structured === 1
            ? LAZY
            : new Response(JSON.stringify({ detail: 'boom' }), { status: 500 })
        }
        if (url.split('?')[0] === '/api/workspace/store-data/files') {
          return new Response(JSON.stringify({ detail: 'gone' }), { status: 404 })
        }
        return undefined
      },
    })
    await expandRunData()
    fireEvent.click(await screen.findByText(`${FOLDER}/`))

    // The listing could not be reloaded: the row says so, with Retry,
    // instead of loading forever.
    expect(
      await screen.findByText("This folder won't open right now."),
    ).toBeInTheDocument()
    expect(screen.queryByText('Loading...')).not.toBeInTheDocument()
  })

  it('lets a failed folder recover when the listing reloads', async () => {
    const { bootApp } = await import('../test/appHarness')
    let folderCalls = 0
    const view = await bootApp({
      route: url => {
        if (url.split('?')[0] === '/api/workspace/structured') return LAZY
        if (url.split('?')[0] === '/api/workspace/store-data/files') {
          folderCalls += 1
          return folderCalls === 1
            ? new Response(JSON.stringify({ detail: 'busy' }), { status: 500 })
            : FOLDER_FILES
        }
        return undefined
      },
    })
    await expandRunData()
    fireEvent.click(await screen.findByText(`${FOLDER}/`))
    expect(
      await screen.findByText("This folder won't open right now."),
    ).toBeInTheDocument()

    // A later listing reload retries the open folder on its own.
    view.emit({ type: 'ws_assistant_turn_done' })
    expect(await screen.findByText('report-1.csv')).toBeInTheDocument()
    expect(screen.queryByText("This folder won't open right now.")).not.toBeInTheDocument()
  })
})
