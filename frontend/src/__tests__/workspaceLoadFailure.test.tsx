/**
 * A failed /api/workspace/structured request must SAY so on the
 * Workspace page — with a Retry — instead of rendering a silently
 * empty knowledge base (loadWsStructured had no error handling, so a
 * 500/timeout left every section blank with no message). The banner
 * shows only when there is NOTHING to show: a failed refetch over the
 * last good listing keeps the data and shows nothing.
 *
 * A listing that LOADS but names parts it could not read (`errors`,
 * the backend's fault isolation) shows one row — "This folder won't
 * open right now." with a Retry — in place of each such part, and
 * everything else as usual.
 *
 * On origin/main none of these surfaces exist, so the tests fail
 * there — the negative control.
 */
import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import i18n from '../i18n'

const HEALTHY = {
  skills: [],
  store_profiles: [
    {
      slug: 'acme',
      path: 'stores/acme',
      files: [
        { path: 'stores/acme/notes.md', name: 'notes.md', size: 120 },
      ],
      file_count: 1,
      has_content: true,
      data_path: 'store-data/acme',
      data_folders: [],
      data_root_file_count: 0,
      data_file_count: 0,
    },
  ],
  project_knowledge: [],
  local_knowledge: [],
  root_files: [],
  errors: [],
}

describe('workspace listing failure surfaces', () => {
  beforeEach(async () => {
    window.history.pushState({}, '', '/workspace')
    await i18n.changeLanguage('en')
  })
  afterEach(async () => {
    await i18n.changeLanguage('en')
  })

  it('shows the load-failed banner with Retry when the request fails', async () => {
    const { bootApp } = await import('../test/appHarness')
    let failures = 0
    const view = await bootApp({
      route: url => {
        if (url.split('?')[0] === '/api/workspace/structured') {
          failures += 1
          if (failures === 1) {
            return new Response(JSON.stringify({ detail: 'boom' }), {
              status: 500,
            })
          }
          return HEALTHY
        }
        return undefined
      },
    })

    // The banner says what happened and offers Retry.
    expect(
      await screen.findByText(
        "The knowledge base won't open right now. Select Retry. " +
          'If it keeps failing, restart Vibe Seller.',
      ),
    ).toBeInTheDocument()
    const retry = screen.getByRole('button', { name: 'Retry' })
    fireEvent.click(retry)

    // Retry re-fetches; a good response clears the banner.
    await waitFor(() => {
      expect(view.fetchMock.mock.calls.filter(([u]) =>
        String(u).startsWith('/api/workspace/structured'),
      ).length).toBeGreaterThanOrEqual(2)
    })
    await waitFor(() =>
      expect(
        screen.queryByText(/won't open right now/),
      ).not.toBeInTheDocument(),
    )
  })

  it('keeps the last good listing, no banner, when a refetch fails', async () => {
    const { bootApp } = await import('../test/appHarness')
    let calls = 0
    const view = await bootApp({
      route: url => {
        if (url.split('?')[0] === '/api/workspace/structured') {
          calls += 1
          return calls === 1
            ? HEALTHY
            : new Response(JSON.stringify({ detail: 'boom' }), {
                status: 500,
              })
        }
        return undefined
      },
    })

    // The store from the good listing is on screen.
    expect(await screen.findByText('acme')).toBeInTheDocument()

    // A background refetch (SSE ws_assistant_turn_done) now fails.
    view.emit({ type: 'ws_assistant_turn_done' })
    await waitFor(() => {
      expect(view.fetchMock.mock.calls.filter(([u]) =>
        String(u).startsWith('/api/workspace/structured'),
      ).length).toBeGreaterThanOrEqual(2)
    })

    // No banner — the data contradicts it — and the data stays.
    await waitFor(() => {
      expect(view.fetchMock.mock.calls.filter(([u]) =>
        String(u).startsWith('/api/workspace/structured'),
      ).length).toBeGreaterThanOrEqual(2)
    })
    expect(screen.queryByText(/won't open right now/)).not.toBeInTheDocument()
    expect(screen.getByText('acme')).toBeInTheDocument()
  })

  it('shows the row in place of each part it could not read; the rest loads', async () => {
    const { bootApp } = await import('../test/appHarness')
    const listing = {
      ...HEALTHY,
      local_knowledge: [
        { path: 'knowledge/note.md', name: 'note.md', size: 80 },
      ],
      errors: [
        { section: 'skills', path: '.claude/skills' },
        { section: 'knowledge', path: 'knowledge/locked' },
      ],
    }
    const view = await bootApp({
      route: url =>
        url.split('?')[0] === '/api/workspace/structured' ? listing : undefined,
    })

    // Skills and My Knowledge start folded; open both.
    fireEvent.click(await screen.findByRole('button', { name: 'Skills' }))
    fireEvent.click(screen.getByRole('button', { name: 'My Knowledge' }))
    // One row for skills, one for local knowledge — in place, with Retry.
    await waitFor(() =>
      expect(screen.getAllByText("This folder won't open right now.")).toHaveLength(2),
    )
    // A folder inside a section is named (it has no row of its own); the
    // whole skills section is the folder itself, so it needs no name.
    expect(screen.getByText('locked/')).toBeInTheDocument()
    expect(screen.queryByText('.claude/skills/')).not.toBeInTheDocument()
    // Everything readable is still there, and no page banner.
    expect(screen.getByText('note.md')).toBeInTheDocument()
    expect(screen.getByText('acme')).toBeInTheDocument()
    expect(screen.queryByText(/knowledge base won't open/)).not.toBeInTheDocument()

    // Retry on a row reloads the listing.
    const before = view.fetchMock.mock.calls.filter(([u]) =>
      String(u).startsWith('/api/workspace/structured')).length
    fireEvent.click(screen.getAllByRole('button', { name: 'Retry' })[0])
    await waitFor(() =>
      expect(view.fetchMock.mock.calls.filter(([u]) =>
        String(u).startsWith('/api/workspace/structured')).length).toBe(before + 1),
    )
  })

  it("shows the row under a store's run data it could not read, in zh", async () => {
    await i18n.changeLanguage('zh')
    const { bootApp } = await import('../test/appHarness')
    await bootApp({
      route: url =>
        url.split('?')[0] === '/api/workspace/structured'
          ? { ...HEALTHY, errors: [{ section: 'store-data', path: 'store-data/acme/ads' }] }
          : undefined,
    })

    // The store is open; its run data (任务文件) starts folded.
    fireEvent.click(await screen.findByText('任务文件'))
    expect(await screen.findByText('这个文件夹暂时打不开。')).toBeInTheDocument()
    // Named relative to the store's run data, like the folder rows.
    expect(screen.getByText('ads/')).toBeInTheDocument()
    expect(screen.getByText('notes.md')).toBeInTheDocument()
  })
})
