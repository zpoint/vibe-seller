/**
 * Over the preview limit (50 MB, decided on the server) the knowledge
 * page offers a download instead of a preview: it asks for the file's
 * size first, and never fetches the content of a file that is too
 * large — reading a 300 MB export into one response stalled the
 * server for seconds and could hang the tab. A file under the limit
 * opens as before.
 *
 * On origin/main there is no size check: clicking the file fetches
 * its whole content and no message exists — the negative control.
 */
import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import i18n from '../i18n'

const LISTING = {
  skills: [],
  store_profiles: [],
  project_knowledge: [],
  local_knowledge: [
    { path: 'knowledge/huge-export.csv', name: 'huge-export.csv', size: 314572800 },
    { path: 'knowledge/note.md', name: 'note.md', size: 20 },
  ],
  root_files: [],
  errors: [],
}

// My Knowledge starts folded; open it to reach its files.
async function openMyKnowledge() {
  fireEvent.click(await screen.findByRole('button', { name: i18n.t('workspace.localKnowledge') }))
}

function route(url: string) {
  const path = url.split('?')[0]
  if (path === '/api/workspace/structured') return LISTING
  if (path === '/api/workspace/file/meta') {
    const big = url.includes('huge-export')
    return { size: big ? 314572800 : 20, previewable: !big, limit: 52428800 }
  }
  if (path === '/api/workspace/file') return { path: 'knowledge/note.md', content: '# hello note' }
  return undefined
}

const contentFetches = (view: { fetchMock: { mock: { calls: unknown[][] } } }) =>
  view.fetchMock.mock.calls.filter(([u]) => String(u).startsWith('/api/workspace/file?'))

describe('files over the preview limit', () => {
  beforeEach(async () => {
    window.history.pushState({}, '', '/workspace')
    await i18n.changeLanguage('en')
  })
  afterEach(async () => {
    await i18n.changeLanguage('en')
  })

  it('offers a download and never fetches the content', async () => {
    const { bootApp } = await import('../test/appHarness')
    const view = await bootApp({ route })

    await openMyKnowledge()
    fireEvent.click(await screen.findByText('huge-export.csv'))

    expect(
      await screen.findByText("File too large. Files over 50 MB can't be previewed. Download it to view."),
    ).toBeInTheDocument()
    const download = screen.getByRole('link', { name: /Download huge-export\.csv/ })
    expect(download.getAttribute('href')).toBe(
      '/api/workspace/file/raw?path=knowledge%2Fhuge-export.csv',
    )
    expect(contentFetches(view)).toHaveLength(0)
  })

  it('says so in zh', async () => {
    await i18n.changeLanguage('zh')
    const { bootApp } = await import('../test/appHarness')
    await bootApp({ route })

    await openMyKnowledge()
    fireEvent.click(await screen.findByText('huge-export.csv'))

    expect(
      await screen.findByText('文件太大，超过 50 MB 无法预览，请下载查看。'),
    ).toBeInTheDocument()
  })

  it('opens a file under the limit as before', async () => {
    const { bootApp } = await import('../test/appHarness')
    const view = await bootApp({ route })

    await openMyKnowledge()
    fireEvent.click(await screen.findByText('note.md'))

    await waitFor(() => expect(contentFetches(view)).toHaveLength(1))
    expect(screen.queryByText(/File too large/)).not.toBeInTheDocument()
  })
})
