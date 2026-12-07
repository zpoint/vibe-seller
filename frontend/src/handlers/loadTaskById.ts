import { buildConversationItems } from '../lib/conversation'
import { LONG_TIMEOUT_MS, type RequestOptions } from '../lib/requestDeadline'
import type { Task, TodoItem, AgentMessage, ConversationItem, StagedAttachment, ImageModelOption } from '../types'

interface PendingQuestions {
  request_id: string
  questions: { header?: string; question: string; options?: { label: string; description?: string }[] }[]
}

export interface LoadTaskDeps {
  api: { get(url: string, opts?: RequestOptions): Promise<unknown> }
  // Monotonic token ref shared with App: each call claims the next value;
  // a load only applies its state while it is still the current one.
  seqRef: React.MutableRefObject<number>
  setSelectedTask: React.Dispatch<React.SetStateAction<Task | null>>
  setAgentMessages: (v: AgentMessage[]) => void
  setTodoItems: (v: TodoItem[]) => void
  setSelectedAnswers: (v: Record<string, string>) => void
  setOtherInputs: (v: Record<string, string>) => void
  setShowOtherInput: (v: Record<string, boolean>) => void
  setChatInput: (v: string) => void
  setChatAttachments: (v: StagedAttachment[]) => void
  setPendingQuestions: (v: PendingQuestions | null) => void
  setConversationItems: (v: ConversationItem[]) => void
  /** What is on screen now. The load clears the conversation and the
   *  pending question when it starts, so anything here when its fetches
   *  resolve arrived live (SSE) for this task while they were in flight. */
  liveItems?: () => ConversationItem[]
  livePendingQuestions?: () => PendingQuestions | null
  /** The task and its detail (transcript, pending question / image
   *  card) all loaded. */
  onLoaded?: () => void
  /** The task could not be loaded — error, unreachable, or past the
   *  request deadline. Only reported while this load is still current. */
  onLoadError?: (err: unknown) => void
}

/**
 * Load a task's full detail (task, pending question, messages, pending
 * image card) into App state when its route param appears.
 *
 * Stale-response guard: selecting a task fans out several awaited
 * fetches. If the user switches to another task before they resolve, the
 * slower load's responses would otherwise land LAST and clobber the newer
 * selection — the detail pane snaps back to the task you navigated away
 * from ("clicking the other task does nothing"), most visibly when
 * switching AWAY from a running task whose message load is heavy.
 * Each call claims the next `seqRef` value; after every await we bail
 * unless this load is still the current one. Mirrors the
 * inFlightTasksKeyRef / inFlightScheduleIdRef guards used elsewhere.
 */
export async function loadTaskById(taskId: string, deps: LoadTaskDeps): Promise<void> {
  const { api } = deps
  const seq = ++deps.seqRef.current
  const fresh = () => deps.seqRef.current === seq

  let fullTask: Task
  try {
    fullTask = (await api.get(`/api/tasks/${taskId}`)) as Task
  } catch (err) {
    // Report it: returning silently left the previous task (or the
    // empty hint) on screen, as if the click had done nothing.
    if (fresh()) deps.onLoadError?.(err)
    return
  }
  if (!fresh()) return
  // Switch the selection AND clear ALL of the previous task's detail up
  // front — conversation included. On a high-latency link the
  // follow-up fetches take a moment; without clearing here the OLD task's
  // conversation lingers under the new header, so the switch reads
  // as "nothing happened" until the new data lands. Clear now → the pane
  // flips to the new task immediately and fills in as data arrives.
  deps.setSelectedTask(fullTask)
  const clearedAt = new Date().toISOString()
  deps.setAgentMessages([])
  deps.setConversationItems([])
  if (fullTask.todos) { try { deps.setTodoItems(JSON.parse(fullTask.todos)) } catch { deps.setTodoItems([]) } } else { deps.setTodoItems([]) }
  deps.setSelectedAnswers({}); deps.setOtherInputs({}); deps.setShowOtherInput({}); deps.setChatInput(''); deps.setChatAttachments([])
  deps.setPendingQuestions(null)  // Clear immediately to avoid stale UI

  // Fetch the detail pieces CONCURRENTLY rather than in series — on a
  // slow link three sequential round-trips (question + messages + image)
  // stack up into a visible delay; in parallel it is a single round-trip.
  type PendingImage = {
    pending?: boolean; request_id: string; prompt?: string; model?: string
    models?: ImageModelOption[]; reference_images?: string[]; output_name?: string; kind?: string
  }
  // A failed piece fails the load: substituting [] / null opened the
  // task with an EMPTY conversation (or without its pending question)
  // and no sign anything was missing. The transcript is unpaginated, so
  // on a long task it gets the long deadline.
  let detail: [
    ({ pending?: boolean } & PendingQuestions) | null,
    { role: string; content: string }[],
    PendingImage | null,
  ]
  try {
    detail = await Promise.all([
      api.get(`/api/tasks/${fullTask.id}/questions/pending`) as Promise<({ pending?: boolean } & PendingQuestions) | null>,
      api.get(`/api/tasks/${taskId}/messages`, { timeoutMs: LONG_TIMEOUT_MS }) as Promise<{ role: string; content: string }[]>,
      api.get(`/api/tasks/${taskId}/image/pending`) as Promise<PendingImage | null>,
    ])
  } catch (err) {
    if (fresh()) deps.onLoadError?.(err)
    return
  }
  if (!fresh()) return
  const [q, msgs, pendingImg] = detail

  // A confirm card or question that arrived over SSE while the fetches
  // were in flight is not in their answers (observed: /image/pending
  // answered before the agent's request, the card was appended live, and
  // the set below replaced it — the agent then waited on a card nobody
  // saw). Only cards appended after this load cleared the pane count.
  const live = (deps.liveItems?.() ?? []).filter(it =>
    (it.type === 'image_request' || it.type === 'question') && it.timestamp >= clearedAt)
  const liveQ = deps.livePendingQuestions?.() ?? null
  deps.setPendingQuestions(
    q?.pending
      ? { request_id: q.request_id, questions: q.questions }
      : liveQ && live.some(it => it.id === `question-${liveQ.request_id}`) ? liveQ : null,
  )
  deps.setAgentMessages(msgs.map(m => ({ role: m.role, content: m.content })))
  const convItems = buildConversationItems(msgs, fullTask)
  // Re-render a still-pending image-confirm card (the SSE image_request
  // fired before this client connected — recover it so the task isn't
  // stuck waiting on a confirm the UI never showed).
  if (pendingImg?.pending) {
    convItems.push({
      id: `imgreq-${pendingImg.request_id}`,
      type: 'image_request',
      timestamp: new Date().toISOString(),
      imageRequest: {
        requestId: pendingImg.request_id,
        prompt: pendingImg.prompt || '',
        model: pendingImg.model || 'nano-banana-pro',
        models: pendingImg.models || [],
        referenceImages: pendingImg.reference_images || [],
        outputName: pendingImg.output_name,
        kind: pendingImg.kind,
        resolved: false,
      },
    })
  }
  const have = new Set(convItems.map(i => i.id))
  for (const it of live) if (!have.has(it.id)) convItems.push(it)
  deps.setConversationItems(convItems)
  deps.onLoaded?.()
}
