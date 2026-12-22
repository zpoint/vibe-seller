/**
 * Run workspaces on a task (app/ads_run_workspaces.py).
 *
 * An ad task's agent opens a run workspace with the ads service, which
 * records the task it came from; the task page shows the service's own
 * card for each, its labels as they came. The one-time link is minted
 * on the click that opens it — the task page it was opened from becomes
 * where the workspace's 执行 returns, with
 * `?ads_workspace=<id>&ads_action=execute&ads_return=<token>` added.
 */
import { api } from '../api'
import i18n from '../i18n'
import type { ConversationItem } from '../types'

/** Fired (from the server's SSE) when a task's agent opened a workspace. */
export const ADS_RUN_WORKSPACE_EVENT = 'vibe:ads-run-workspace'

/** The service's card block, shown as it is. */
export interface AdsRunWorkspaceCard {
  workspace_id: string
  title: string
  store_name?: string | null
  /** open | approved | closed | expired */
  status: string
  status_label: string
  /** Items per status, in the order ``counts_label`` lists them. */
  counts?: Record<string, number>
  counts_label?: string
  /** Set only once a second round exists. */
  round_label?: string | null
  expires_at?: string | null
  /** What failed, summed up by cause in one line ("1 条需要重新登录卖家
   *  后台", null when only ``cap`` is set); ``cap`` when the plan kept
   *  stopping ("这份计划连续 3 次没执行完，需要你看一下。"); the words of
   *  the link to the list where each change's reason is. The whole
   *  notice is null when nothing needs the person. */
  notice?: { summary?: string | null; cap?: string | null; link_label?: string | null } | null
}

export async function fetchRunWorkspaces(taskId: string): Promise<AdsRunWorkspaceCard[]> {
  const lang = encodeURIComponent(i18n.language)
  const body = (await api.get(`/api/tasks/${taskId}/ads-workspaces?lang=${lang}`)) as {
    workspaces?: AdsRunWorkspaceCard[]
  } | null
  // The service lists newest first; the conversation reads oldest first.
  return Array.isArray(body?.workspaces) ? [...body.workspaces].reverse() : []
}

/** This page, as the workspace should return to it: origin + path only. */
export function currentTaskPageUrl(): string {
  return `${window.location.origin}${window.location.pathname}`
}

export async function requestRunWorkspaceUrl(
  taskId: string,
  workspaceId: string,
): Promise<string> {
  const body = (await api.post(
    `/api/tasks/${taskId}/ads-workspaces/${workspaceId}/link`,
    // The workspace page opens in the language this page is in.
    { origin_task_url: currentTaskPageUrl(), lang: i18n.language },
  )) as { url?: unknown }
  if (typeof body?.url !== 'string' || !body.url) {
    throw new Error('The ads workspace link was missing.')
  }
  return body.url
}

export interface ExecuteReturn {
  taskId: string
  workspaceId: string
  /** The one-time token the service answers the go-ahead for. */
  token: string
}

const TASK_PATH = /\/tasks\/([^/?#]+)\/?$/

/** The 执行 return this URL carries, if it carries one. */
export function readExecuteReturn(
  pathname: string,
  search: string,
): ExecuteReturn | null {
  const params = new URLSearchParams(search)
  const workspaceId = params.get('ads_workspace')
  const token = params.get('ads_return')
  if (params.get('ads_action') !== 'execute' || !workspaceId || !token) return null
  const match = TASK_PATH.exec(pathname)
  if (!match) return null
  return { taskId: decodeURIComponent(match[1]), workspaceId, token }
}

/** The same URL without the return params (others are kept). */
export function withoutExecuteParams(href: string): string {
  const url = new URL(href)
  url.searchParams.delete('ads_workspace')
  url.searchParams.delete('ads_action')
  url.searchParams.delete('ads_return')
  return `${url.pathname}${url.search}${url.hash}`
}

/** Returns already handled in this page — a re-mount (StrictMode, a
 *  remount after sign-in) must not post the go-ahead a second time. */
const handledReturns = new Set<string>()

/** True the first time this page sees *ret*; false after. */
export function claimExecuteReturn(ret: ExecuteReturn): boolean {
  const key = `${ret.taskId}/${ret.workspaceId}/${ret.token}`
  if (handledReturns.has(key)) return false
  handledReturns.add(key)
  return true
}

/** For tests: forget which returns this page handled. */
export function resetExecuteReturns(): void {
  handledReturns.clear()
}

export type ExecuteOutcome = 'posted' | 'already' | 'waiting' | 'failed'

/** Hand the return to the service, which answers the go-ahead to post
 *  (once); what happened, for the words the page shows. */
export async function postExecuteReturn(ret: ExecuteReturn): Promise<ExecuteOutcome> {
  try {
    const body = (await api.post(
      `/api/tasks/${ret.taskId}/ads-workspaces/${ret.workspaceId}/execute`,
      { token: ret.token, lang: i18n.language },
    )) as { posted?: unknown }
    return body?.posted ? 'posted' : 'already'
  } catch (e) {
    // The task is gone, or did not open this workspace: the approved
    // changes are kept with the service for the store's own task.
    const status = (e as { status?: unknown } | null)?.status
    return status === 404 ? 'waiting' : 'failed'
  }
}

/** The counts line, split into the service's own segments, each marked
 *  when it is the failed count (shown in the error colour). The served
 *  ``counts_label`` lists ``counts`` in order, one segment each; when
 *  the two do not line up, the line is one plain segment. */
export function countSegments(card: AdsRunWorkspaceCard): { text: string; failed: boolean }[] {
  const label = card.counts_label ?? ''
  if (!label) return []
  const parts = label.split(' · ')
  const keys = Object.keys(card.counts ?? {})
  if (keys.length !== parts.length) return [{ text: label, failed: false }]
  return parts.map((text, i) => ({ text, failed: keys[i] === 'failed' }))
}

/** Whether a tool call is the agent opening a run workspace. */
function opensWorkspace(item: ConversationItem): boolean {
  const call = item.type === 'tool_call' ? item.toolCall : undefined
  if (!call || !call.tool.endsWith('vibe_seller_ads_call')) return false
  const input = call.input ?? {}
  const path = `/${String(input.path ?? '').replace(/^\/+|\/+$/g, '')}`
  return path === '/v1/workspaces' && String(input.method ?? 'GET').toUpperCase() === 'POST'
}

export interface PlacedRunWorkspaceCards {
  /** Cards to show right after the item with this id (its turn's reply). */
  after: Record<string, AdsRunWorkspaceCard[]>
  /** Cards whose reply has not arrived yet (or whose call is not in view). */
  tail: AdsRunWorkspaceCard[]
}

/**
 * Where each card goes in the conversation: under the reply of the turn
 * whose agent opened it. The n-th workspace-opening call is the n-th
 * card, oldest first (`cards` in that order); a card whose turn has not
 * replied yet, or that no call in view accounts for, goes at the end.
 */
export function placeRunWorkspaceCards(
  items: ConversationItem[],
  cards: AdsRunWorkspaceCard[],
): PlacedRunWorkspaceCards {
  const after: Record<string, AdsRunWorkspaceCard[]> = {}
  let next = 0
  let pending: AdsRunWorkspaceCard[] = []
  for (const item of items) {
    if (opensWorkspace(item) && next < cards.length) pending.push(cards[next++])
    else if (item.type === 'result' && pending.length) {
      after[item.id] = pending
      pending = []
    }
  }
  return { after, tail: [...pending, ...cards.slice(next)] }
}
