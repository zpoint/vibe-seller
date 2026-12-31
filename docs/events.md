# Events

## SSE Event Bus (`app/events/`)

Real-time event streaming to connected clients using Server-Sent Events (SSE).

### Architecture

```
AI Agent ──emit()──→ EventBus ──queue──→ SSE Endpoint (/api/sse) ──→ Browser (EventSource)
BrowserManager ─────→ (broadcast)──→ Multiple clients
TaskRouter ─────────→
```

### `bus.py` — EventBus

Simple asyncio broadcast pattern:

```python
class EventBus:
    _subscribers: list[asyncio.Queue]

    subscribe() -> asyncio.Queue    # Client connects, gets a queue
    unsubscribe(queue)              # Client disconnects
    emit(event_type, data)          # Broadcast to all subscribers
```

Each subscriber gets its own `asyncio.Queue`. Events are JSON-serialized with `type` field merged into the data payload.

### SSE Event Types

| Event | Fields | Emitted By |
|-------|--------|------------|
| `task_created` | `task_id`, `store_id`, `task` (full `TaskResponse`) | `tasks.py` |
| `task_update` | `task_id`, `status`, `error?`, `error_category?`, `plan_approved_at?` | `tasks.py`, `claude_backend.py`, `scheduler/waiting.py` — a wait stopped at its deadline carries `error_category: wait_timeout`; the SPA patches `error` and `error_category` together, so the localized message shows without a reload. Retry and a request to change a queued plan send `plan_approved_at` (null = withdrawn), which the SPA patches so the Confirm button and badge follow |
| `task_title` | `task_id`, `title` | `task_title.py` — the AI title replaced the placeholder derived from the description (only if the row still held it; a rename wins) |
| `schedule_title` | `schedule_id`, `title` | `task_title.py` — the same upgrade for a schedule saved without a title (create, or an edit that changed the prompt) |
| `task_message` | `task_id`, `role`, `content` | `claude_backend.py` |
| `task_todos` | `task_id`, `todos[]` | `claude_backend.py` |
| `task_usage` | `task_id`, `cost_usd`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `context_tokens`, `context_window`, `usage_model`, `cost_basis`, `num_turns` | `task_usage.py` (one per API-call update; `cost_basis` semantics: [backend.md](backend.md#model-pricing--usage-meter-aimodel_pricingpy)) |
| `task_questions` | `task_id`, `request_id`, `questions[]` | `claude_backend.py` |
| `task_question_interrupted` | `task_id`, `request_id` | `claude_backend_manager.py` |
| `task_question_parked` | `task_id`, `request_id`, `questions[]` | `question_park.py` — the question went unanswered for `VIBE_QUESTION_ANSWER_TIMEOUT_S`, the agent stopped and the task is now WAITING; the question is still answerable (answering resumes the task) |
| `image_request` | `task_id`, `request_id`, `prompt`, `model`, `models[]`, `reference_images[]`, `output_name`, `kind` | `routers/vision.py` |
| `image_generating` | `task_id`, `request_id`, `model`, `kind` | `routers/vision.py` |
| `image_generated` | `task_id`, `request_id`, `path`, `url`, `prompt`, `model`, `kind` | `routers/vision.py` |
| `image_request_expired` | `task_id`, `request_id` | `routers/vision.py` |
| `image_request_interrupted` | `task_id`, `request_id` | `vision.py` |
| `agent_done` | `task_id`, `return_code`, `mode?` | `claude_backend.py` |
| `schedule_draft` | `task_id`, `draft_id`, `title`, `prompt`, `context`, `store_id`, `store_name`, `store_locked`, `per_store`, `schedule_type`, `interval_value`, `schedule_time`, `schedule_day`, `timezone`, `status`, `schedule_id` | `routers/schedule_drafts.py` — the agent drafted a schedule from the chat; the open task shows the card and opens the prefilled form |
| `schedule_draft_updated` | same fields as `schedule_draft` | `routers/schedule_drafts.py` — a draft changed state: `saved` (with `schedule_id`), `dismissed` (form closed) or `superseded` (a newer draft) |
| `schedule_triggered` | `schedule_id`, `task_id`, `title` | `cron.py`, `fanout.py`, `schedules.py` |
| `schedule_checked` | `schedule_id`, `launched` | `ads_plan_tasks.py` — the ads plans system schedule ran its check (started `launched` tasks, maybe none); the schedule list re-reads |
| `fanout_triggered` | `schedule_id`, `batch_id`, `store_count`, `title` | `fanout.py` |
| `schedule_skipped` | `schedule_id`, `reason`, `plan_status` | `cron.py`, `fanout.py` |
| `schedule_waiting_cancelled` | `schedule_id`, `task_id`, `store_id` | `fanout.py` |
| `schedule_plan_pending_approval` | `schedule_id`, `plan_version` | `schedule_plan_review.py` |
| `schedule_plan_ready` | `schedule_id`, `plan_version` | `routers/schedule_review.py` |
| `schedule_plan_changed` | `schedule_id`, `plan_status` | `routers/schedules.py`, `routers/schedule_review.py` |
| `schedule_plan_failed` | `schedule_id`, `task_id` | `plan_reaper.py` |
| `ws_assistant_message` | `session_key`, `role`, `content` | `workspace_assistant.py` |
| `ws_assistant_turn_done` | `session_key` | `workspace_assistant.py` — per turn: the CLI's `result` arrived, the process stays alive |
| `ws_assistant_done` | `session_key`, `return_code`, `interrupted?` | `workspace_assistant.py` — PROCESS exit only (stop, crash, stdin EOF). A session replaced by a model switch exits without it: its successor carries the turn on |
| `ads_auth` | `result` (`changed`, or how a watched consent ended: `bound` / `no_profiles` / `failed`), `store_id?` | `ads_stores.py` (a store sync changed a store's authorization or the ads workspace availability — including a failed sync that hides the entry), `ads_stores.record_lapse` (a typed dead-grant refusal on an agent's call marked a store lapsed), the unbind route in `routers/ads.py` (a store was unbound), `ads_consent.py` (a watched consent ended) — the SPA re-reads the stores and the renewal bar ([subsystems.md § Ads authorization life](subsystems.md#ads-authorization-life)) |
| `ads_consent` | `store_id`, `status` (`opened` / `login` / `consent` / `returned` / `closed`) | `ads_consent_tab.py` — where the consent tab opened in the store's browser is; `returned` also makes the consent watcher look at once |
| `settings_changed` | `key`, `value` | `routers/app_settings.py` — after an admin saved a setting (currently `telemetry_enabled`); every open page re-reads what that setting gates, e.g. the web-access poll hides at once when telemetry is switched off |
| `ads_run_workspace` | `task_id` | `ads_run_workspaces.py` — a task's agent made a workspace or plan call that may have opened or changed one; the task page re-reads its workspace cards |
| `ping` | (empty) | SSE keepalive |

### `task_created` — live task list

Emitted from `POST /api/tasks` after the DB commit and **before** the
task is dispatched. The event carries the full `TaskResponse` so any
subscribed tab can render the row without an extra GET, plus a
top-level `store_id` for cheap filtering against the active view.

The dispatch order matters: `task_created` must precede any
`task_update` for the same task, otherwise a status patch from the
background runner hits a list that doesn't yet contain the row and
gets silently dropped (see `tests/workflow/test_wf_task_created_event.py`
and `frontend/src/__tests__/sseCreateTaskRace.test.tsx`).

The originating tab already adds the task from the POST response;
the SSE handler dedupes by id so it doesn't double-insert.

### Schedule plan lifecycle events

Emitted in addition to the standard `task_update` stream:

- **`schedule_skipped`** — a cron fire was refused by the plan-mode fire-gate. `reason='plan_not_ready'` (plan-mode schedules require `plan_status='ready'`). Frontend can surface a toast for unexpected skips.
- **`schedule_waiting_cancelled`** — a prior `(schedule, store)` task in `waiting` was cancelled so the next fire could create a fresh run. `task_id` is the cancelled task; `store_id` is null for single-mode schedules.
- **`schedule_plan_pending_approval`** — a planner handed its plan to the schedule; it waits for the owner's approval (the top banner refreshes).
- **`schedule_plan_ready`** — the owner approved the pending plan; `plan_version` matches the new bumped counter.
- **`schedule_plan_changed`** — an edit, a review on/off switch or a change request started (or dropped) a plan.
- **`schedule_plan_failed`** — `plan_reaper.py` failed a planner that can no longer progress (its agent died).

All four are emitted **after** the DB commit so consumers never observe an event for state that isn't yet persisted.

### Image confirm-gate lifecycle

The `vibe_seller_generate_image` MCP tool is confirm-gated: every call
emits `image_request` and blocks until the user acts, so the model can
never generate without confirmation. One task shows at most one live
card at a time.

- **`image_request`** — a card is proposed; the tool is parked on a
  per-request future waiting for the user to confirm/edit/cancel.
- **`image_generating`** → **`image_generated`** — the user confirmed;
  the kie.ai call runs (can take a minute) then the saved image lands.
- **`image_request_expired`** — a *newer* image request superseded this
  one (agent retry / task retry). The old card is retired; the newer
  request is the live one.
- **`image_request_interrupted`** — the user sent a chat message instead
  of confirming. The parked tool returns at once telling the agent to
  read that message rather than generate the un-confirmed proposal. This
  is distinct from `expired`: nothing replaced the card — the user
  redirected. `task_question_interrupted` is the exact analogue for a
  pending `AskUserQuestion` retired by a chat follow-up.

### Question Format

The `task_questions` event supports structured questions:

```typescript
{
  header?: string;        // Optional category/tag
  question: string;       // The question text
  options?: Array<{       // Available choices
    label: string;
    description?: string;
  }>;
  multiSelect?: boolean;  // Several picks allowed (set per question by the
                          // agent); the answer is the picks plus any typed
                          // text, joined "A, B, text"
  allow_custom?: boolean; // Allow free-text input (default: true)
}
```

### Design Notes

- The bus is a **singleton** (`event_bus`), shared across the entire application
- All subscribers receive all events (no filtering). Filtering is done client-side
- Events are fire-and-forget: if a subscriber's queue is full, the emitter still continues
- Keepalive pings every 30 seconds to prevent connection timeouts
