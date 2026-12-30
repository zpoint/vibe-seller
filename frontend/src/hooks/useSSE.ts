import { useEffect, useRef } from 'react'
import { api } from '../api'
import type { Task, AgentMessage, TodoItem, ConversationItem, TaskUsage, ScheduleDraft } from '../types'
import { TASK_USAGE_FIELDS } from '../types'
import { uuid } from '../uuid'
import { patchById } from '../lib/patchById'
import { NOTICE_ROLE, parseNotice } from '../lib/notice'
import { parseAdApply } from '../lib/adApply'
import { ATTENTION_EVENT } from './useScheduleAttention'
import { addLiveResult, appendTurnFiles, refreshLatestResult } from '../lib/conversation'
import { FILES_ROLE } from '../lib/turnFiles'
import { ADS_AUTH_EVENT, ADS_CONSENT_EVENT, ADS_RECHECK_EVENT } from '../lib/adsAuth'
import { ADS_RUN_WORKSPACE_EVENT } from '../lib/adsRunWorkspace'
import { INTEGRATION_ATTENTION_EVENT } from './useIntegrationAttention'
import { SETTINGS_CHANGED_EVENT } from '../lib/settingsChanged'
import { CONNECTION_RESTORED_EVENT, noteStreamAlive, reportReachable, reportTrouble } from '../lib/serverConnection'

/** Finalize any streaming thinking block — set isStreaming to false. */
function _finalizeThinking(items: ConversationItem[]): ConversationItem[] {
  const last = items[items.length - 1]
  if (last?.type === 'thinking' && last.thinking?.isStreaming) {
    return [...items.slice(0, -1), {
      ...last,
      thinking: { ...last.thinking, isStreaming: false },
    }]
  }
  return items
}

interface UseSSEParams {
  /** Anonymous/auth-loading renders must not open a private event stream. */
  enabled?: boolean
  selectedTaskId: string | undefined
  appView: string
  /** Currently-selected store id, or null for "All stores" / no store view. */
  selectedStoreId?: string | null
  /** True when the "All stores" (store_id IS NULL) list is on screen. */
  showAllTasks?: boolean
  setTasks: React.Dispatch<React.SetStateAction<Task[]>>
  setSelectedTask: React.Dispatch<React.SetStateAction<Task | null>>
  setAgentMessages: React.Dispatch<React.SetStateAction<AgentMessage[]>>
  setTodoItems: React.Dispatch<React.SetStateAction<TodoItem[]>>
  setConversationItems: React.Dispatch<React.SetStateAction<ConversationItem[]>>
  setPendingQuestions: React.Dispatch<React.SetStateAction<{ request_id: string; questions: { header?: string; question: string; options?: { label: string; description?: string }[] }[] } | null>>
  setSelectedAnswers: React.Dispatch<React.SetStateAction<Record<string, string>>>
  setOtherInputs: React.Dispatch<React.SetStateAction<Record<string, string>>>
  setShowOtherInput: React.Dispatch<React.SetStateAction<Record<string, boolean>>>
  questionBannerRef: React.RefObject<HTMLDivElement | null>
  setScheduleTasks?: React.Dispatch<React.SetStateAction<Task[]>>
  loadScheduleTasks?: () => void
  loadSchedules?: () => void
  loadTasks?: () => void
  setWsAssistantMessages?: React.Dispatch<React.SetStateAction<AgentMessage[]>>
  setWsAssistantRunning?: React.Dispatch<React.SetStateAction<boolean>>
  loadWsStructured?: () => void
  /** The agent drafted a schedule in the open task: open its form. */
  onScheduleDraft?: (taskId: string, draft: ScheduleDraft) => void
}

export function useSSE({
  enabled = true,
  selectedTaskId,
  selectedStoreId = null,
  showAllTasks = false,
  setTasks,
  setSelectedTask,
  setAgentMessages,
  setTodoItems,
  setConversationItems,
  setPendingQuestions,
  setSelectedAnswers,
  setOtherInputs,
  setShowOtherInput,
  questionBannerRef,
  setScheduleTasks,
  loadScheduleTasks,
  loadSchedules,
  loadTasks,
  setWsAssistantMessages,
  setWsAssistantRunning,
  loadWsStructured,
  onScheduleDraft,
}: UseSSEParams) {
  // Use refs so the EventSource connection stays stable across
  // task/schedule/store selections (no reconnect gap that drops
  // SSE events).  Callbacks that capture selectedSchedule,
  // selectedStore etc. would go stale without this.
  const selectedTaskIdRef = useRef(selectedTaskId)
  const selectedStoreIdRef = useRef(selectedStoreId)
  const showAllTasksRef = useRef(showAllTasks)
  const loadScheduleTasksRef = useRef(loadScheduleTasks)
  const loadSchedulesRef = useRef(loadSchedules)
  const loadTasksRef = useRef(loadTasks)
  const onScheduleDraftRef = useRef(onScheduleDraft)
  useEffect(() => { onScheduleDraftRef.current = onScheduleDraft }, [onScheduleDraft])
  useEffect(() => { selectedTaskIdRef.current = selectedTaskId }, [selectedTaskId])
  useEffect(() => { selectedStoreIdRef.current = selectedStoreId }, [selectedStoreId])
  useEffect(() => { showAllTasksRef.current = showAllTasks }, [showAllTasks])
  useEffect(() => { loadScheduleTasksRef.current = loadScheduleTasks }, [loadScheduleTasks])
  useEffect(() => { loadSchedulesRef.current = loadSchedules }, [loadSchedules])
  useEffect(() => { loadTasksRef.current = loadTasks }, [loadTasks])

  useEffect(() => {
    if (!enabled) return
    let active = true
    const es = new EventSource('/api/sse')
    // A dropped stream is the fastest sign the server is out of reach;
    // a (re)opened one proves it answers again.
    es.onerror = () => { if (active) reportTrouble() }
    es.onopen = () => { if (active) { reportReachable(); noteStreamAlive() } }
    // Whatever happened while the page could not hear the server never
    // arrives as an event: ask the lists again once it answers. The ads
    // nudge is the page's own (ADS_RECHECK_EVENT), not the server's
    // ADS_AUTH_EVENT — that one means the server says something changed,
    // and the settings panel answers it with a call to the ads service,
    // which a mere reconnect must not set off.
    const resync = () => {
      loadTasksRef.current?.()
      loadSchedulesRef.current?.()
      window.dispatchEvent(new Event(ATTENTION_EVENT))
      window.dispatchEvent(new Event(INTEGRATION_ATTENTION_EVENT))
      window.dispatchEvent(new Event(ADS_RECHECK_EVENT))
    }
    window.addEventListener(CONNECTION_RESTORED_EVENT, resync)
    es.onmessage = (e) => {
      if (!active) return
      noteStreamAlive()
      try {
        const data = JSON.parse(e.data)
        if (data.type === 'ping') return
        if (data.type === 'task_created' && data.task) {
          // Live update for tasks created in another tab/by another
          // user.  Only insert into the list the user is currently
          // viewing — otherwise a same-store task created elsewhere
          // would pollute an unrelated store's list.  Dedupe by id
          // because the tab that posted this task already prepended
          // it from the POST response.
          const t = data.task as Task
          const matchesView =
            (t.store_id && t.store_id === selectedStoreIdRef.current) ||
            (t.store_id == null && showAllTasksRef.current)
          if (matchesView) {
            setTasks(prev =>
              prev.some(x => x.id === t.id) ? prev : [t, ...prev],
            )
          }
          return
        }
        // The AI-generated title replacing a placeholder (app/task_title.py).
        if (data.type === 'task_title') {
          const patch = (t: Task): Task => ({ ...t, title: data.title })
          setTasks(prev => patchById(prev, data.task_id, patch))
          if (setScheduleTasks) setScheduleTasks(prev => patchById(prev, data.task_id, patch))
          setSelectedTask(prev => (prev && prev.id === data.task_id ? patch(prev) : prev))
          return
        }
        if (data.type === 'task_update') {
          // An error and its category travel together: the view shows the
          // category's message (tasks.error_<category>), so a live update
          // that set only `error` showed the raw backend text until reload.
          const patch: Partial<Task> = { status: data.status, error: data.error, error_category: data.error_category }
          if (data.plan !== undefined) patch.plan = data.plan
          // Null: asking for plan changes withdrew the approval.
          if (data.plan_approved_at !== undefined) patch.plan_approved_at = data.plan_approved_at
          if (typeof data.result === 'string' && data.result) {
            // A result set by the server, not an agent message — e.g. a
            // parent completed with its subtasks' combined answer.
            patch.result = data.result
            if (selectedTaskIdRef.current === data.task_id) {
              const result: string = data.result
              setConversationItems(items => refreshLatestResult(items, result))
            }
          }
          setTasks(prev => patchById(prev, data.task_id, t => ({ ...t, ...patch })))
          if (setScheduleTasks) {
            setScheduleTasks(prev => patchById(prev, data.task_id, t => ({ ...t, ...patch })))
          }
          if (
            (data.status === 'failed' || data.status === 'completed')
            && selectedTaskIdRef.current === data.task_id
          ) {
            // A finished task asks nothing (the server's pending_question_for
            // agrees). A parked question has no agent left to send
            // agent_done, so when the wait runs out or someone stops the
            // task, this is what retires its card — else a dead "Submit
            // Answers" stayed until reload.
            setPendingQuestions(null)
            setSelectedAnswers({})
            setOtherInputs({})
            setShowOtherInput({})
          }
          if (data.status === 'waiting') {
            // The event names the status only; what the task waits for
            // (its subtasks, a reply, an email) lives on the row, and the
            // badge and waiting card are drawn from it.
            const taskId: string = data.task_id
            api.get(`/api/tasks/${taskId}`).then((t: Task) => {
              const wait = { wait_condition: t.wait_condition }
              setTasks(prev => patchById(prev, taskId, x => ({ ...x, ...wait })))
              setSelectedTask(prev => (prev && prev.id === taskId ? { ...prev, ...wait } : prev))
            }).catch(() => {})
          }

          setSelectedTask(prev => {
            if (!prev || prev.id !== data.task_id) return prev

            // Plan update → append plan card to conversation
            if (data.plan !== undefined && selectedTaskIdRef.current === data.task_id) {
              setConversationItems(items => {
                const maxVersion = items.reduce((max, i) => i.type === 'plan' && i.plan ? Math.max(max, i.plan.version) : max, 0)
                const newVersion = maxVersion + 1
                const updated = items.map(item =>
                  item.type === 'plan' ? { ...item, plan: { ...item.plan!, isCurrent: false } } : item
                )
                return [...updated, {
                  id: `plan-${newVersion}-${Date.now()}`,
                  type: 'plan' as const,
                  timestamp: new Date().toISOString(),
                  plan: { version: newVersion, content: data.plan, isCurrent: true },
                }]
              })
            }

            // Status transition to running → append execution separator
            if (data.status === 'running' && prev.status !== 'running' && selectedTaskIdRef.current === data.task_id) {
              setConversationItems(items => {
                if (items.some(i => i.type === 'execution_separator')) return items
                return [...items, {
                  id: `exec-sep-${Date.now()}`,
                  type: 'execution_separator' as const,
                  timestamp: new Date().toISOString(),
                }]
              })
            }

            return { ...prev, ...patch }
          })
        }
        if (data.type === 'ads_run_workspace') {
          // A task's agent opened an ads run workspace: its card appears.
          window.dispatchEvent(new CustomEvent(ADS_RUN_WORKSPACE_EVENT, { detail: data }))
          return
        }
        if (data.type === 'ads_auth' || data.type === 'ads_consent') {
          // A store's Amazon Ads authorization changed, or its consent
          // tab moved: every view showing it re-reads (lib/adsAuth.ts).
          window.dispatchEvent(new CustomEvent(
            data.type === 'ads_auth' ? ADS_AUTH_EVENT : ADS_CONSENT_EVENT,
            { detail: data },
          ))
          return
        }
        if (data.type === 'settings_changed') {
          // An admin saved an app setting: every view that the setting
          // gates re-reads it (lib/settingsChanged.ts).
          window.dispatchEvent(new CustomEvent(
            SETTINGS_CHANGED_EVENT,
            { detail: data },
          ))
          return
        }
        if (data.type === 'task_usage') {
          // Live usage meter: one event per API call update. Patch only
          // the usage fields, wherever the task is on screen.
          const patch: Partial<TaskUsage> = {}
          for (const k of TASK_USAGE_FIELDS) {
            if (k in data) (patch as Record<string, unknown>)[k] = data[k]
          }
          const apply = (t: Task) => ({ ...t, ...patch })
          setTasks(prev => patchById(prev, data.task_id, apply))
          if (setScheduleTasks) setScheduleTasks(prev => patchById(prev, data.task_id, apply))
          setSelectedTask(prev => prev && prev.id === data.task_id ? { ...prev, ...patch } : prev)
          return
        }
        if (data.type === 'task_message') {
          // Invariant: a task emitting session messages is actively
          // executing — it can never legitimately be 'queued'/'pending'
          // while streaming output. Reconcile defensively so a missed,
          // late, or clobbered task_update(running) (the race class in
          // retryTaskRace/sseCreateTaskRace) doesn't leave the badge
          // stuck on 'queued' — which disables the input bar and, on
          // the backend, hides the task from the RUNNING-only stall
          // reaper. Only promotes FROM the not-started states, so
          // completed/waiting/failed tasks are never disturbed.
          const promoteActive = (t: Task): Task =>
            t.status === 'queued' || t.status === 'pending'
              ? { ...t, status: t.plan_mode ? 'designing' : 'running' }
              : t
          // Per streamed token: keep the lists' identity unless a row
          // was actually promoted (see patchById).
          setTasks(prev => patchById(prev, data.task_id, promoteActive))
          if (setScheduleTasks) {
            setScheduleTasks(prev => patchById(prev, data.task_id, promoteActive))
          }
          setSelectedTask(prev => (prev && prev.id === data.task_id ? promoteActive(prev) : prev))
          setSelectedTask(prev => {
            if (prev && prev.id === data.task_id) {
              // Update agentMessages (for debug mode)
              if (data.role === 'delta') {
                setAgentMessages(p => {
                  const last = p[p.length - 1]
                  if (last && last.role === '_streaming') {
                    return [...p.slice(0, -1), { role: '_streaming', content: last.content + data.content }]
                  }
                  return [...p, { role: '_streaming', content: data.content }]
                })
                // Update conversation stream
                if (selectedTaskIdRef.current === data.task_id) {
                  setConversationItems(items => {
                    const last = items[items.length - 1]
                    if (last && last.type === 'streaming') {
                      return [...items.slice(0, -1), {
                        ...last,
                        message: { role: '_streaming', content: (last.message?.content || '') + data.content },
                      }]
                    }
                    return [...items, {
                      id: `streaming-${Date.now()}`,
                      type: 'streaming' as const,
                      timestamp: new Date().toISOString(),
                      message: { role: '_streaming', content: data.content },
                    }]
                  })
                }
              } else if (data.role === 'assistant') {
                setAgentMessages(p => {
                  const last = p[p.length - 1]
                  if (last && last.role === '_streaming') {
                    return [...p.slice(0, -1), { role: data.role, content: data.content }]
                  }
                  return [...p, { role: data.role, content: data.content }]
                })
                // Replace streaming with agent_message + finalize thinking.
                // The server's ad-apply row (a machine marker in front of
                // agent-readable text) becomes a notice worded in the UI's
                // language, as on reload (lib/conversation.ts).
                if (selectedTaskIdRef.current === data.task_id) {
                  const adApply = parseAdApply(data.content)
                  setConversationItems(items => {
                    const updated = _finalizeThinking(items)
                    const item: ConversationItem = adApply
                      ? { id: `ad-apply-${uuid()}`, type: 'notice', timestamp: new Date().toISOString(), notice: adApply }
                      : { id: `msg-${uuid()}`, type: 'agent_message', timestamp: new Date().toISOString(), message: { role: 'assistant', content: data.content } }
                    const last = updated[updated.length - 1]
                    if (last && last.type === 'streaming') {
                      return [...updated.slice(0, -1), item]
                    }
                    return [...updated, item]
                  })
                }
              } else if (data.role === 'answer') {
                if (selectedTaskIdRef.current === data.task_id) {
                  setConversationItems(items => [...items, {
                    id: `answer-${uuid()}`,
                    type: 'answer' as const,
                    timestamp: new Date().toISOString(),
                    message: { role: 'answer', content: data.content },
                  }])
                }
              } else if (data.role === 'user') {
                setAgentMessages(p => [...p, { role: data.role, content: data.content }])
                // Append user message if not already there (optimistic add)
                if (selectedTaskIdRef.current === data.task_id) {
                  setConversationItems(items => {
                    const hasRecent = items.some(i =>
                      i.type === 'user_message' && i.message?.content === data.content &&
                      Date.now() - new Date(i.timestamp).getTime() < 5000
                    )
                    if (hasRecent) return items
                    return [...items, {
                      id: `user-${uuid()}`,
                      type: 'user_message' as const,
                      timestamp: new Date().toISOString(),
                      message: { role: 'user', content: data.content },
                    }]
                  })
                }
              } else if (data.role === 'result') {
                setAgentMessages(p => [...p, { role: data.role, content: data.content }])
                if (selectedTaskIdRef.current === data.task_id) {
                  // Every turn's result is a result card, as on reload
                  // (lib/conversation.ts); it replaces the same text
                  // just shown as a plain message.
                  setConversationItems(items => addLiveResult(_finalizeThinking(items), {
                    id: `result-${uuid()}`,
                    type: 'result' as const,
                    timestamp: new Date().toISOString(),
                    result: data.content,
                  }, data.provisional === true))
                }
              } else if (data.role === FILES_ROLE) {
                // The turn's files, right after its result (as on reload).
                if (selectedTaskIdRef.current === data.task_id) {
                  setConversationItems(items => appendTurnFiles(
                    items, data.content, `files-${uuid()}`, new Date().toISOString(),
                  ))
                }
              } else if (data.role === NOTICE_ROLE) {
                const notice = parseNotice(data.content)
                if (notice && selectedTaskIdRef.current === data.task_id) {
                  setConversationItems(items => [...items, {
                    id: `notice-${uuid()}`,
                    type: 'notice' as const,
                    timestamp: new Date().toISOString(),
                    notice,
                  }])
                }
              } else if (data.role === 'tool_use') {
                setAgentMessages(p => [...p, { role: data.role, content: data.content }])
                if (selectedTaskIdRef.current === data.task_id) {
                  try {
                    const toolInfo = JSON.parse(data.content)
                    setConversationItems(items => {
                      const updated = _finalizeThinking(items)
                      return [...updated, {
                        id: `tool-${uuid()}`,
                        type: 'tool_call' as const,
                        timestamp: new Date().toISOString(),
                        toolCall: toolInfo,
                      }]
                    })
                  } catch {
                    // Malformed JSON — keep in debug only
                  }
                }
              } else if (data.role === 'thinking_delta') {
                if (selectedTaskIdRef.current === data.task_id) {
                  setConversationItems(items => {
                    const last = items[items.length - 1]
                    if (last?.type === 'thinking' && last.thinking?.isStreaming) {
                      return [...items.slice(0, -1), {
                        ...last,
                        thinking: {
                          content: (last.thinking.content || '') + data.content,
                          isStreaming: true,
                        },
                      }]
                    }
                    return [...items, {
                      id: `thinking-${uuid()}`,
                      type: 'thinking' as const,
                      timestamp: new Date().toISOString(),
                      thinking: { content: data.content, isStreaming: true },
                    }]
                  })
                }
              } else if (data.role === 'thinking') {
                setAgentMessages(p => [...p, { role: data.role, content: data.content }])
                if (selectedTaskIdRef.current === data.task_id) {
                  setConversationItems(items => {
                    const last = items[items.length - 1]
                    if (last?.type === 'thinking' && last.thinking?.isStreaming) {
                      return [...items.slice(0, -1), {
                        ...last,
                        thinking: { content: data.content, isStreaming: false },
                      }]
                    }
                    return [...items, {
                      id: `thinking-${uuid()}`,
                      type: 'thinking' as const,
                      timestamp: new Date().toISOString(),
                      thinking: { content: data.content, isStreaming: false },
                    }]
                  })
                }
              } else {
                // agent_event, system → debug only
                setAgentMessages(p => [...p, { role: data.role, content: data.content }])
              }
            }
            return prev
          })
        }
        if (data.type === 'task_todos') {
          setSelectedTask(prev => {
            if (prev && prev.id === data.task_id) setTodoItems(data.todos || [])
            return prev
          })
        }
        // The top banner counts planners waiting on an answer: a new
        // question, or a status change (answered, ended), may change it.
        if (data.type === 'task_questions' || (data.type === 'task_update' && data.status)) {
          window.dispatchEvent(new Event(ATTENTION_EVENT))
        }
        if (data.type === 'task_questions') {
          setSelectedTask(prev => {
            if (prev && prev.id === data.task_id) {
              setPendingQuestions({ request_id: data.request_id, questions: data.questions || [] })
              setSelectedAnswers({})
              setOtherInputs({})
              setShowOtherInput({})
              // Add question item to conversation
              if (selectedTaskIdRef.current === data.task_id) {
                setConversationItems(items => [...items, {
                  id: `question-${data.request_id}`,
                  type: 'question' as const,
                  timestamp: new Date().toISOString(),
                  questions: { request_id: data.request_id, questions: data.questions || [] },
                }])
              }
              setTimeout(() => questionBannerRef.current?.scrollIntoView({ behavior: 'smooth' }), 100)
            }
            return prev
          })
        }
        // The question went unanswered and the task parked in WAITING:
        // the agent's exit (agent_done) cleared the banner, but the
        // question is still answerable — answering resumes the task.
        // Re-arm the banner; the question item is already in the list.
        if (data.type === 'task_question_parked') {
          if (selectedTaskIdRef.current === data.task_id) {
            setPendingQuestions({ request_id: data.request_id, questions: data.questions || [] })
            setConversationItems(items =>
              items.some(it => it.id === `question-${data.request_id}`)
                ? items
                : [...items, {
                    id: `question-${data.request_id}`,
                    type: 'question' as const,
                    timestamp: new Date().toISOString(),
                    questions: { request_id: data.request_id, questions: data.questions || [] },
                  }])
          }
        }
        // The user sent a chat follow-up instead of answering — retire
        // the question card as "you replied instead" (not "answered"):
        // drop the pending banner and mark the question item interrupted.
        if (data.type === 'task_question_interrupted') {
          if (selectedTaskIdRef.current === data.task_id) {
            setPendingQuestions(prev =>
              prev && prev.request_id === data.request_id ? null : prev)
            setConversationItems(items => items.map(it =>
              it.type === 'question' && it.questions?.request_id === data.request_id
                ? { ...it, questionInterrupted: true }
                : it))
          }
        }
        // Image generation: the agent's tool call is paused server-side
        // waiting for the user to review/edit the prompt+model. Append a
        // confirm card; when the generated image arrives, mark the card
        // resolved and append the image inline.
        if (data.type === 'image_request') {
          if (selectedTaskIdRef.current === data.task_id) {
            setConversationItems(items => [...items, {
              id: `imgreq-${data.request_id}`,
              type: 'image_request' as const,
              timestamp: new Date().toISOString(),
              imageRequest: {
                requestId: data.request_id,
                prompt: data.prompt || '',
                model: data.model || 'nano-banana-pro',
                models: data.models || [],
                referenceImages: data.reference_images || [],
                outputName: data.output_name,
                kind: data.kind,
                resolved: false,
              },
            }])
          }
        }
        // A newer request superseded this card (single-pending-per-task
        // invariant) — kill its controls so a late click can't 404.
        if (data.type === 'image_request_expired') {
          if (selectedTaskIdRef.current === data.task_id) {
            setConversationItems(items => items.map(it =>
              it.type === 'image_request' && it.imageRequest?.requestId === data.request_id
                ? { ...it, imageRequest: { ...it.imageRequest!, resolved: true, expired: true, generating: false } }
                : it))
          }
        }
        // User sent a chat message instead of confirming — retire the
        // card (non-actionable) with a truthful "you replied instead"
        // footer; the image was NOT generated. Distinct from _expired
        // (which means a newer request replaced it).
        if (data.type === 'image_request_interrupted') {
          if (selectedTaskIdRef.current === data.task_id) {
            setConversationItems(items => items.map(it =>
              it.type === 'image_request' && it.imageRequest?.requestId === data.request_id
                ? { ...it, imageRequest: { ...it.imageRequest!, resolved: true, interrupted: true, generating: false } }
                : it))
          }
        }
        // User confirmed; the (minutes-long) generation is now running.
        // Flip the card into a "generating…" state so the user sees real
        // progress instead of the generic "agent is working" spinner.
        if (data.type === 'image_generating') {
          if (selectedTaskIdRef.current === data.task_id) {
            setConversationItems(items => items.map(it =>
              it.type === 'image_request' && it.imageRequest?.requestId === data.request_id
                ? { ...it, imageRequest: { ...it.imageRequest!, resolved: true, generating: true } }
                : it))
          }
        }
        if (data.type === 'image_generated') {
          if (selectedTaskIdRef.current === data.task_id) {
            setConversationItems(items => {
              const marked = items.map(it =>
                it.type === 'image_request' && it.imageRequest?.requestId === data.request_id
                  ? { ...it, imageRequest: { ...it.imageRequest!, resolved: true, generating: false } }
                  : it)
              return [...marked, {
                id: `imggen-${data.request_id}`,
                type: 'generated_image' as const,
                timestamp: new Date().toISOString(),
                generatedImage: {
                  requestId: data.request_id,
                  path: data.path,
                  url: data.url,
                  prompt: data.prompt,
                  model: data.model,
                  kind: data.kind,
                },
              }]
            })
          }
        }
        // The agent drafted a schedule from this conversation: show its
        // card and open the prefilled form (app/routers/schedule_drafts.py).
        if (data.type === 'schedule_draft') {
          if (selectedTaskIdRef.current === data.task_id) {
            const fields: Record<string, unknown> = { ...data }
            delete fields.type
            delete fields.task_id
            const draft = fields as unknown as ScheduleDraft
            setConversationItems(items =>
              items.some(it => it.scheduleDraft?.draft_id === draft.draft_id)
                ? items
                : [...items, {
                    id: `draft-${draft.draft_id}`,
                    type: 'schedule_draft' as const,
                    timestamp: new Date().toISOString(),
                    scheduleDraft: draft,
                  }])
            onScheduleDraftRef.current?.(data.task_id, draft)
          }
        }
        // A draft changed state (saved / dismissed / superseded).
        if (data.type === 'schedule_draft_updated') {
          if (selectedTaskIdRef.current === data.task_id) {
            const fields: Record<string, unknown> = { ...data }
            delete fields.type
            delete fields.task_id
            const draft = fields as unknown as ScheduleDraft
            setConversationItems(items => items.map(it =>
              it.scheduleDraft?.draft_id === draft.draft_id
                ? { ...it, scheduleDraft: draft }
                : it))
          }
          if (data.status === 'saved') loadSchedulesRef.current?.()
        }
        // A schedule's AI title replacing its placeholder
        // (app/task_title.py); the reload refreshes list + detail.
        if (data.type === 'schedule_title') {
          loadSchedulesRef.current?.()
        }
        // A fire started a task, or (the ads plans check) only ran its
        // check: the list's run count and last-checked time move.
        if (data.type === 'schedule_triggered' || data.type === 'schedule_checked') {
          loadSchedulesRef.current?.()
          loadScheduleTasksRef.current?.()
        }
        if (data.type === 'fanout_triggered') {
          loadSchedulesRef.current?.()
          loadTasksRef.current?.()
          loadScheduleTasksRef.current?.()
        }
        // Plan-lifecycle events: a plan proposed (waits for approval),
        // approved, changed, failed, or invalidated. Without these the
        // left-panel badge (ScheduleList.PlanStatusBadge), the
        // SchedulePlanPanel and the top approval banner (which refetches
        // when `schedules` reloads) remain stale.
        if (
          data.type === 'schedule_plan_pending_approval' ||
          data.type === 'schedule_plan_ready' ||
          data.type === 'schedule_plan_changed' ||
          data.type === 'schedule_plan_failed'
        ) {
          loadSchedulesRef.current?.()
          loadScheduleTasksRef.current?.()
        }
        // Workspace assistant events
        if (data.type === 'ws_assistant_message' && setWsAssistantMessages) {
          if (data.role === 'delta') {
            setWsAssistantMessages(p => {
              const last = p[p.length - 1]
              if (last && last.role === '_streaming') {
                return [...p.slice(0, -1), { role: '_streaming', content: last.content + data.content }]
              }
              return [...p, { role: '_streaming', content: data.content }]
            })
          } else if (data.role === 'assistant') {
            setWsAssistantMessages(p => {
              const last = p[p.length - 1]
              if (last && last.role === '_streaming') {
                return [...p.slice(0, -1), { role: data.role, content: data.content }]
              }
              return [...p, { role: data.role, content: data.content }]
            })
          } else {
            setWsAssistantMessages(p => [...p, { role: data.role, content: data.content }])
          }
        }
        // Turn end and process end are different events, and BOTH
        // clear the running state: the live session's per-turn
        // `ws_assistant_turn_done` normally ends a turn, and
        // `ws_assistant_done` (process exit — stop, crash, or an
        // older backend) is the backstop so the flag has one clear
        // rule. `loadWsStructured` refreshes the file view after the
        // assistant's edits — with a live session the process-exit
        // event may never come, so the turn event must refresh too.
        if (
          data.type === 'ws_assistant_turn_done' ||
          data.type === 'ws_assistant_done'
        ) {
          if (setWsAssistantRunning) setWsAssistantRunning(false)
          if (loadWsStructured) loadWsStructured()
        }
        if (data.type === 'agent_done') {
          setSelectedTask(prev => {
            if (!prev || prev.id !== data.task_id) return prev
            setPendingQuestions(null)
            setSelectedAnswers({})
            setOtherInputs({})
            setShowOtherInput({})
            // Refresh task state for both success and failure
            api.get(`/api/tasks/${data.task_id}`).then((t: Task) => {
              // Only while it is still the open task: the user may have
              // opened another one while this fetch was in flight, and a
              // late reply must not swap the header back (observed: the
              // header showed the finished task over the conversation of
              // the one just clicked).
              setSelectedTask(cur => (cur && cur.id === t.id ? t : cur))
              setTasks(p => patchById(p, t.id, () => t))
              if (setScheduleTasks) {
                setScheduleTasks(p => patchById(p, t.id, () => t))
              }
              // Update current plan card content if plan changed
              if (t.plan && selectedTaskIdRef.current === data.task_id) {
                setConversationItems(items => {
                  const currentPlan = items.find(i => i.type === 'plan' && i.plan?.isCurrent)
                  if (currentPlan && currentPlan.plan?.content !== t.plan) {
                    return items.map(i =>
                      i.id === currentPlan.id
                        ? { ...i, plan: { ...i.plan!, content: t.plan! } }
                        : i
                    )
                  }
                  return items
                })
              }
            }).catch(() => {})
            return prev
          })
        }
      } catch { /* ignore */ }
    }
    return () => {
      active = false
      window.removeEventListener(CONNECTION_RESTORED_EVENT, resync)
      es.onmessage = null
      es.onerror = null
      es.onopen = null
      es.close()
    }
  // Selection/callback refs keep this connection stable for the whole session.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled])
}
