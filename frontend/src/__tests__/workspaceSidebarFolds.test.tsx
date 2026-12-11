/**
 * The Knowledge sidebar's default folds: the store knowledge and every
 * store in it are open on load — a store that first appears after a
 * reload opens too, while one the user folded stays folded; each
 * store's run data (Task Files) starts folded and fetches nothing
 * until opened; My Knowledge, Official Knowledge and Skills start
 * folded and open on a click.
 */
import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import i18n from '../i18n'

const store = (slug: string) => ({
  slug,
  path: `stores/${slug}`,
  files: [{ path: `stores/${slug}/notes.md`, name: `${slug}-notes.md`, size: 10 }],
  file_count: 1,
  has_content: true,
  data_path: `store-data/${slug}`,
  data_folders: [{ folder: 'reports', file_count: 2 }],
  data_root_file_count: 1,
  data_file_count: 3,
})

const LISTING = {
  skills: [{
    slug: 'my-routine', path: '.claude/skills/my-routine', files: [],
    file_count: 0, description: '', source: 'custom' as const,
  }],
  store_profiles: [store('acme')],
  project_knowledge: [{ path: 'knowledge/project/official.md', name: 'official.md', size: 10 }],
  local_knowledge: [{ path: 'knowledge/mine.md', name: 'mine.md', size: 10 }],
  root_files: [],
  errors: [],
}

const runDataFetches = (view: { fetchMock: { mock: { calls: unknown[][] } } }) =>
  view.fetchMock.mock.calls.filter(([u]) =>
    String(u).startsWith('/api/workspace/store-data/files'),
  ).length

describe('knowledge sidebar default folds', () => {
  beforeEach(async () => {
    window.history.pushState({}, '', '/workspace')
    await i18n.changeLanguage('en')
  })
  afterEach(async () => {
    await i18n.changeLanguage('en')
  })

  it('opens the stores, folds their run data and the other sections', async () => {
    const { bootApp } = await import('../test/appHarness')
    const view = await bootApp({
      route: url => {
        const path = url.split('?')[0]
        if (path === '/api/workspace/structured') return LISTING
        if (path === '/api/workspace/store-data/files') {
          return { path: 'store-data/acme/reports', files: [
            { path: 'store-data/acme/reports/r.csv', name: 'r.csv', size: 1, mtime: 1 },
          ] }
        }
        return undefined
      },
    })

    // The store and its knowledge are on screen without a click.
    expect(await screen.findByText('acme-notes.md')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Store Knowledge' })).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('button', { name: /acme/ })).toHaveAttribute('aria-expanded', 'true')

    // Its run data is folded: the header shows, nothing under it, no fetch.
    const taskFiles = screen.getByRole('button', { name: 'Task Files' })
    expect(taskFiles).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('reports/')).not.toBeInTheDocument()
    expect(runDataFetches(view)).toBe(0)

    // The other sections are folded.
    for (const name of ['Skills', 'Official Knowledge', 'My Knowledge']) {
      expect(screen.getByRole('button', { name })).toHaveAttribute('aria-expanded', 'false')
    }
    expect(screen.queryByText('my-routine')).not.toBeInTheDocument()
    expect(screen.queryByText('official.md')).not.toBeInTheDocument()
    expect(screen.queryByText('mine.md')).not.toBeInTheDocument()

    // Each opens on a click. Skills holds two sub-sections, folded too.
    fireEvent.click(screen.getByRole('button', { name: 'Skills' }))
    for (const name of ['Official Skills', 'My Skills']) {
      expect(screen.getByRole('button', { name })).toHaveAttribute('aria-expanded', 'false')
    }
    expect(screen.queryByText('my-routine')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'My Skills' }))
    fireEvent.click(screen.getByRole('button', { name: 'Official Knowledge' }))
    fireEvent.click(screen.getByRole('button', { name: 'My Knowledge' }))
    expect(screen.getByText('my-routine')).toBeInTheDocument()
    expect(screen.getByText('official.md')).toBeInTheDocument()
    expect(screen.getByText('mine.md')).toBeInTheDocument()

    // Opening the run data lists its folders and loads its loose files.
    fireEvent.click(taskFiles)
    expect(await screen.findByText('reports/')).toBeInTheDocument()
    await waitFor(() => expect(runDataFetches(view)).toBe(1))
  })

  it('opens a store that appears on reload; a folded one stays folded', async () => {
    const { bootApp } = await import('../test/appHarness')
    let calls = 0
    const view = await bootApp({
      route: url => {
        if (url.split('?')[0] !== '/api/workspace/structured') return undefined
        calls += 1
        return calls === 1
          ? LISTING
          : { ...LISTING, store_profiles: [store('acme'), store('globex')] }
      },
    })

    // The user folds acme.
    expect(await screen.findByText('acme-notes.md')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /acme/ }))
    expect(screen.queryByText('acme-notes.md')).not.toBeInTheDocument()

    // A task finished: the listing reloads with a new store.
    view.emit({ type: 'ws_assistant_turn_done' })
    expect(await screen.findByText('globex-notes.md')).toBeInTheDocument()
    expect(screen.queryByText('acme-notes.md')).not.toBeInTheDocument()
  })
})
