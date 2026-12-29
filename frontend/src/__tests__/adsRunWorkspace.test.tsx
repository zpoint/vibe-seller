/**
 * A task's ads run workspaces: the service's card on the task page, and
 * the workspace's 执行 return (`…&ads_return=<token>`) handing the token
 * to the server, which posts the service's go-ahead once.
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { bootApp } from '../test/appHarness'
import {
  placeRunWorkspaceCards,
  readExecuteReturn,
  resetExecuteReturns,
  withoutExecuteParams,
} from '../lib/adsRunWorkspace'
import type { ConversationItem } from '../types'
import enTranslation from '../i18n/locales/en/translation.json'
import zhTranslation from '../i18n/locales/zh/translation.json'
import i18n from '../i18n'

vi.mock('../lib/telemetry', () => ({
  sendEvent: vi.fn(), lengthBucket: () => 'small', ageBucket: () => 'new',
  registerUserHash: vi.fn(), unregisterUserHash: vi.fn(),
}))

/** The service's card block (its words, shown as they came). */
const card = {
  workspace_id: 'ws-1',
  title: 'SA last week',
  store_id: 's1',
  store_name: 'acme',
  status: 'open',
  status_label: 'Waiting for your review',
  counts: { pending: 3, approved: 2 },
  counts_label: 'Not decided 3 · Approved 2',
  round_label: null,
  expires_at: '2026-12-29T00:00:00+00:00',
  origin_task: 'task-1',
}

const LIST = '/api/tasks/task-1/ads-workspaces?lang='
const RETURN = '?ads_workspace=ws-1&ads_action=execute&ads_return=tok-1'

/** The app on an install whose service shows the ads workspace. */
function bootWithWorkspace(options: Parameters<typeof bootApp>[0] = {}) {
  return bootApp({
    ...options,
    route: (u, ...rest) =>
      u === '/api/ads/workspace' ? { available: true } : options.route?.(u, ...rest),
  })
}

function posts(fetchMock: ReturnType<typeof vi.fn>, suffix: string) {
  return fetchMock.mock.calls.filter(
    ([u, init]) => String(u).endsWith(suffix) && (init as RequestInit | undefined)?.method === 'POST',
  )
}

describe('readExecuteReturn', () => {
  it('reads the task, workspace and token from a return URL', () => {
    expect(readExecuteReturn('/stores/s1/tasks/t-1', RETURN))
      .toEqual({ taskId: 't-1', workspaceId: 'ws-1', token: 'tok-1' })
  })
  it('ignores URLs that are not a return', () => {
    expect(readExecuteReturn('/tasks/t-1', '?ads_workspace=ws-1')).toBeNull()
    expect(readExecuteReturn('/tasks/t-1', '?ads_workspace=ws-1&ads_action=execute')).toBeNull()
    expect(readExecuteReturn('/tasks/t-1', '?ads_action=execute')).toBeNull()
    expect(readExecuteReturn('/settings/ai', '?ads_workspace=ws-1&ads_action=execute')).toBeNull()
  })
  it('strips only its own params', () => {
    expect(withoutExecuteParams('http://h/tasks/t-1?x=1&ads_workspace=ws-1&ads_action=execute&ads_return=t#a'))
      .toBe('/tasks/t-1?x=1#a')
  })
})

const OPEN_CALL = JSON.stringify({
  tool: 'mcp__vibe-seller__vibe_seller_ads_call',
  input: { path: '/v1/workspaces', method: 'POST', body: { title: 'SA last week' } },
})

describe('placeRunWorkspaceCards', () => {
  const item = (id: string, type: ConversationItem['type'], extra: Partial<ConversationItem> = {}) =>
    ({ id, type, timestamp: '', ...extra }) as ConversationItem
  const opens = (id: string) => item(id, 'tool_call', {
    toolCall: { tool: 'mcp__vibe-seller__vibe_seller_ads_call', input: { path: 'v1/workspaces/', method: 'post' } },
  })
  const read = (id: string) => item(id, 'tool_call', {
    toolCall: { tool: 'mcp__vibe-seller__vibe_seller_ads_call', input: { path: '/facts/rollup' } },
  })
  const second = { ...card, workspace_id: 'ws-2' }

  it('puts each card under the reply of the turn that opened it', () => {
    const items = [
      item('u1', 'user_message'), read('t0'), opens('t1'), item('r1', 'result'),
      item('u2', 'user_message'), opens('t2'), item('r2', 'result'),
    ]
    expect(placeRunWorkspaceCards(items, [card, second])).toEqual({
      after: { r1: [card], r2: [second] },
      tail: [],
    })
  })

  it('keeps a card whose turn has not replied yet at the end', () => {
    const placed = placeRunWorkspaceCards([item('u1', 'user_message'), opens('t1')], [card])
    expect(placed).toEqual({ after: {}, tail: [card] })
  })

  it('shows a card no call in view accounts for at the end', () => {
    expect(placeRunWorkspaceCards([item('r1', 'result')], [card]).tail).toEqual([card])
  })
})

describe('run workspace card', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('shows the workspace and opens a link minted on click', async () => {
    window.history.pushState({}, '', '/tasks/task-1')
    const url = 'https://ads.example/run-console/#t=one-time&workspace=ws-1'
    const popup = { opener: {}, closed: false, location: { href: '' }, close: vi.fn() }
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
    const { fetchMock } = await bootWithWorkspace({
      route: u => {
        if (u.startsWith(LIST)) return { workspaces: [card] }
        if (u === '/api/tasks/task-1/ads-workspaces/ws-1/link') return { url }
        return undefined
      },
    })

    const shown = await screen.findByTestId('ads-run-workspace-card')
    expect(shown).toHaveTextContent('SA last week')
    expect(shown).toHaveTextContent('acme')
    expect(shown).toHaveTextContent('Waiting for your review')
    expect(screen.getByTestId('ads-run-workspace-counts')).toHaveTextContent('Not decided 3 · Approved 2')
    expect(shown).toHaveTextContent('Open until 2026-12-29')
    // No link is minted until the click.
    expect(posts(fetchMock, '/link')).toHaveLength(0)

    fireEvent.click(screen.getByTestId('ads-run-workspace-open'))

    await waitFor(() => expect(popup.location.href).toBe(url))
    const [[, init]] = posts(fetchMock, '/link')
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({
      origin_task_url: `${window.location.origin}/tasks/task-1`,
      lang: 'en',
    })
    expect(screen.getByTestId('ads-run-workspace-open')).toHaveTextContent(enTranslation.adsRun.open)
  })

  it('opens the workspace in Chinese from a Chinese page', async () => {
    await i18n.changeLanguage('zh')
    try {
      window.history.pushState({}, '', '/tasks/task-1')
      const popup = { opener: {}, closed: false, location: { href: '' }, close: vi.fn() }
      vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
      const { fetchMock } = await bootWithWorkspace({
        route: u => {
          if (u.startsWith(LIST)) return { workspaces: [card] }
          if (u === '/api/tasks/task-1/ads-workspaces/ws-1/link') return { url: 'https://ads.example/x' }
          return undefined
        },
      })

      fireEvent.click(await screen.findByTestId('ads-run-workspace-open'))

      await waitFor(() => expect(posts(fetchMock, '/link')).toHaveLength(1))
      const [[, init]] = posts(fetchMock, '/link')
      expect(JSON.parse(String((init as RequestInit).body)).lang).toBe('zh')
      expect(screen.getByTestId('ads-run-workspace-open')).toHaveTextContent(zhTranslation.adsRun.open)
      // The page told the server its language on sign-in.
      const reported = fetchMock.mock.calls.filter(
        ([u, init]) => String(u).endsWith('/api/auth/me/language')
          && (init as RequestInit | undefined)?.method === 'PATCH',
      )
      expect(reported.length).toBeGreaterThan(0)
      expect(JSON.parse(String((reported.at(-1)![1] as RequestInit).body))).toEqual({ language: 'zh' })
    } finally {
      await i18n.changeLanguage('en')
    }
  })

  it('sits in the conversation under the reply that opened it', async () => {
    window.history.pushState({}, '', '/tasks/task-1')
    await bootWithWorkspace({
      messages: [
        { role: 'user', content: 'Review last week' },
        { role: 'tool_use', content: OPEN_CALL },
        { role: 'result', content: 'Three changes are ready for your review.' },
        { role: 'user', content: 'Thanks' },
      ],
      route: u => (u.startsWith(LIST) ? { workspaces: [card] } : undefined),
    })

    const shown = await screen.findByTestId('ads-run-workspace-card')
    const reply = screen.getByText('Three changes are ready for your review.')
    const later = screen.getByText('Thanks')
    expect(reply.compareDocumentPosition(shown) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(shown.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('sums failures up in one small line that links to the list', async () => {
    window.history.pushState({}, '', '/tasks/task-1')
    const url = 'https://ads.example/run-console/#t=one-time&workspace=ws-1'
    const popup = { opener: {}, closed: false, location: { href: '' }, close: vi.fn() }
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
    const failed = {
      ...card,
      status: 'approved',
      counts: { applied: 5, failed: 1 },
      counts_label: '已执行 5 · 执行失败 1',
      notice: { summary: '1 条需要重新登录卖家后台', link_label: '打开清单查看' },
    }
    const ok = { ...card, workspace_id: 'ws-2', counts: { applied: 3 }, counts_label: '已执行 3', notice: null }
    const { fetchMock } = await bootWithWorkspace({
      route: u => {
        if (u.startsWith(LIST)) return { workspaces: [ok, failed] }
        if (u.endsWith('/ads-workspaces/ws-1/link')) return { url }
        return undefined
      },
    })
    expect(await screen.findAllByTestId('ads-run-workspace-card')).toHaveLength(2)
    // One line, whatever the failure count; only the failed card has it.
    const [notice] = screen.getAllByTestId('ads-run-workspace-notice')
    expect(screen.getAllByTestId('ads-run-workspace-notice')).toHaveLength(1)
    expect(notice).toHaveTextContent('1 条需要重新登录卖家后台 · 打开清单查看')
    expect(notice.className).toContain('text-xs')
    // The failed count reads in the error colour, the rest as before.
    const counts = notice.closest('[data-testid="ads-run-workspace-card"]')!
      .querySelector('[data-testid="ads-run-workspace-counts"]')!
    expect(counts).toHaveTextContent('已执行 5 · 执行失败 1')
    expect(counts.querySelector('.text-red-600')).toHaveTextContent('执行失败 1')
    // The link opens the list, as 打开清单 does.
    fireEvent.click(screen.getByTestId('ads-run-workspace-notice-link'))
    await waitFor(() => expect(popup.location.href).toBe(url))
    expect(posts(fetchMock, '/ws-1/link')).toHaveLength(1)
  })

  it('adds the plan-kept-stopping line under the summary', async () => {
    window.history.pushState({}, '', '/tasks/task-1')
    const cap = '这份计划连续 3 次没执行完，需要你看一下。'
    const both = {
      ...card,
      notice: { summary: '1 条需要重新登录卖家后台', cap, link_label: '打开清单查看' },
    }
    const capOnly = { ...card, workspace_id: 'ws-2', notice: { summary: null, cap, link_label: '打开清单查看' } }
    await bootWithWorkspace({ route: u => (u.startsWith(LIST) ? { workspaces: [both, capOnly] } : undefined) })
    const notices = await screen.findAllByTestId('ads-run-workspace-notice')
    expect(notices).toHaveLength(2)
    const caps = screen.getAllByTestId('ads-run-workspace-cap')
    expect(caps.map(c => c.textContent)).toEqual([`${cap} · 打开清单查看`, cap])
    expect(notices[1]).toHaveTextContent('1 条需要重新登录卖家后台 · 打开清单查看')
    expect(notices.every(n => n.className.includes('text-xs'))).toBe(true)
    expect(screen.getAllByTestId('ads-run-workspace-notice-link')).toHaveLength(2)
  })

  it('keeps one line for a hundred failures', async () => {
    window.history.pushState({}, '', '/tasks/task-1')
    const many = {
      ...card,
      counts: { applied: 0, failed: 100 },
      counts_label: '执行失败 100',
      notice: { summary: '100 条需要重新登录卖家后台', link_label: '打开清单查看' },
    }
    await bootWithWorkspace({ route: u => (u.startsWith(LIST) ? { workspaces: [many] } : undefined) })
    const notice = await screen.findByTestId('ads-run-workspace-notice')
    expect(notice.tagName).toBe('DIV')
    expect(notice.textContent).toBe('100 条需要重新登录卖家后台 · 打开清单查看')
  })

  it('says a task the ads workspace started came from it', async () => {
    window.history.pushState({}, '', '/tasks/task-1')
    await bootWithWorkspace({ task: { schedule_id: '_ads_plans' } })
    expect(await screen.findByTestId('task-started-by-ads-workspace'))
      .toHaveTextContent(enTranslation.adsRun.startedBy)
  })

  it('is absent when the task opened no workspace', async () => {
    window.history.pushState({}, '', '/tasks/task-1')
    await bootWithWorkspace({
      route: u => (u.startsWith(LIST) ? { workspaces: [] } : undefined),
    })
    expect(screen.queryByTestId('ads-run-workspace-card')).toBeNull()
  })

  it('appears when the server says the task opened one', async () => {
    window.history.pushState({}, '', '/tasks/task-1')
    let list: unknown[] = []
    const { emit } = await bootWithWorkspace({
      route: u => (u.startsWith(LIST) ? { workspaces: list } : undefined),
    })
    expect(screen.queryByTestId('ads-run-workspace-card')).toBeNull()

    list = [card]
    emit({ type: 'ads_run_workspace', task_id: 'task-1', workspace_id: 'ws-1' })

    expect(await screen.findByTestId('ads-run-workspace-card')).toHaveTextContent('SA last week')
  })
})

describe('the 执行 return', () => {
  beforeEach(() => resetExecuteReturns())
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('hands the token over once and takes the params off the URL', async () => {
    window.history.pushState({}, '', `/tasks/task-1${RETURN}`)
    const { fetchMock, unmount } = await bootWithWorkspace({
      route: u => {
        if (u === '/api/tasks/task-1/ads-workspaces/ws-1/execute') return { posted: true }
        return undefined
      },
    })

    await waitFor(() => expect(posts(fetchMock, '/ads-workspaces/ws-1/execute')).toHaveLength(1))
    const [[, init]] = posts(fetchMock, '/ads-workspaces/ws-1/execute')
    // The token, never words of the page's own: the service answers the
    // go-ahead to post.
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ token: 'tok-1', lang: 'en' })
    expect(window.location.search).toBe('')
    expect(window.location.pathname).toBe('/tasks/task-1')

    // The App mounting again in this page (not a reload) sends nothing more.
    unmount()
    window.history.pushState({}, '', `/tasks/task-1${RETURN}`)
    const again = await bootWithWorkspace({
      route: u => (u === '/api/tasks/task-1/ads-workspaces/ws-1/execute' ? { posted: true } : undefined),
    })
    expect(posts(again.fetchMock, '/ads-workspaces/ws-1/execute')).toHaveLength(0)
    expect(window.location.search).toBe('')
  })

  it('shows the go-ahead once it is saved, without waiting for a live event', async () => {
    // The page is still opening the task when the return lands: its
    // transcript answered before the go-ahead was saved, and no live
    // event is sent here. The saved message must still appear.
    window.history.pushState({}, '', `/tasks/task-1${RETURN}`)
    let transcriptServed = false
    let posted = false
    await bootWithWorkspace({
      route: u => {
        if (u === '/api/tasks/task-1/ads-workspaces/ws-1/execute') {
          // Saved only after the opening transcript was answered.
          return new Promise<Response>(resolve => {
            const tick = () => {
              if (!transcriptServed) { setTimeout(tick, 5); return }
              posted = true
              resolve(new Response(JSON.stringify({ posted: true }), { status: 200 }))
            }
            tick()
          })
        }
        if (u === '/api/tasks/task-1/messages') {
          transcriptServed = true
          return posted ? [{ role: 'user', content: '可以执行' }] : []
        }
        return undefined
      },
    })

    expect(await screen.findByText('可以执行')).toBeInTheDocument()
  })

  it('sends the Chinese page\'s language with the token', async () => {
    await i18n.changeLanguage('zh')
    try {
      window.history.pushState({}, '', '/tasks/task-1?ads_workspace=ws-2&ads_action=execute&ads_return=tok-2')
      const { fetchMock } = await bootWithWorkspace({
        route: u => (u === '/api/tasks/task-1/ads-workspaces/ws-2/execute' ? { posted: true } : undefined),
      })

      await waitFor(() => expect(posts(fetchMock, '/ads-workspaces/ws-2/execute')).toHaveLength(1))
      const [[, init]] = posts(fetchMock, '/ads-workspaces/ws-2/execute')
      expect(JSON.parse(String((init as RequestInit).body))).toEqual({ token: 'tok-2', lang: 'zh' })
    } finally {
      await i18n.changeLanguage('en')
    }
  })

  it('says the changes wait for the agent when the task cannot take it', async () => {
    window.history.pushState({}, '', '/tasks/task-1?ads_workspace=ws-9&ads_action=execute&ads_return=tok-9')
    await bootWithWorkspace({
      route: u => {
        if (u === '/api/tasks/task-1/ads-workspaces/ws-9/execute') {
          return new Response(JSON.stringify({ detail: { code: 'ads_workspace_not_for_task' } }), { status: 404 })
        }
        return undefined
      },
    })

    expect(await screen.findByTestId('toast')).toHaveTextContent(enTranslation.adsRun.waitingForAgent)
  })

  it('does nothing on an ordinary task URL', async () => {
    window.history.pushState({}, '', '/tasks/task-1')
    const { fetchMock } = await bootWithWorkspace()
    expect(posts(fetchMock, '/execute')).toHaveLength(0)
  })
})
