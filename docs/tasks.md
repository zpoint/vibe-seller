# Tasks

> User guide: [Tasks](using-tasks.md) and [Schedules](schedules.md)

## Task Data Persistence

- **Plan** (`task.plan`): Saved by design agent, rendered as markdown in frontend
- **Result** (`task.result`): the deliverable shown to the user. A **derived view** — see [Task outcome](#task-outcome) — written only by `apply_outcome`, never assigned directly
- **Todos** (`task.todos`): JSON-serialized TodoWrite state, persisted on each update
- **Messages** (`task_messages` table): Full agent chat history, reloaded on task select
- On **retry**: all steps, messages, logs, todos, plan, plan_history and every outcome input are cleared (`clear_run_state(task, reset_submissions=True)`); per-task workspace is wiped (`prepare_task_workspace(clean=True)`) for a fresh start
- Plan/result language auto-detected from task title (Chinese → 中文, else English)

## Task outcome

`app/task_outcome.py` owns one question — **what did this run produce?**
Terminal status is a pure function of the answer, and nothing else may
decide it.

It used to be derived instead, by `if task.error:` in a reader that never
looked at `task.result`. Four writers could set that pair at four
different times, so each guard against a contradictory ending reconciled
one writer against one other. A scheduled ad-audit run shipped FAILED
while holding a finished report, showing the agent's chat narration as
its result.

### The four columns

| Column | Written by | Role |
|---|---|---|
| `accepted_result` | result endpoint, on accept | a submission that cleared every gate |
| `submitted_result` | result endpoint, on **every** submit | the last thing the agent submitted, refused or not |
| `review_gaps` | result endpoint / `apply_outcome` / the parked bound (`claude_backend_subagents._record_unfinished`) | JSON `string[]` of unmet items from the last verdict, plus the note on background work a run ended over |
| `transcript_tail` | `_save_result` (end of turn) | streamed assistant prose |
| `result` | **`apply_outcome` only** | the derived view the user sees |

`submission_count` is observability: a high count with no
`accepted_result` is the signature of a gate the agent cannot satisfy.

`task.result` holds one answer, the latest. Each turn's own answer lives
in the transcript: the turn's `role='result'` message is the deliverable
that turn recorded with `set_task_result` (the route hands it to the live
session, `note_recorded_result`, and `_handle_result_event` writes it as
the turn's result card), or the turn's closing text when it recorded
none. A later turn therefore never replaces an earlier turn's report on
the page.

The files a turn hands to the user travel the same way. The agent names
its deliverables in `set_task_result(files=[...])` (a `result_file` is
attached by itself, marked `report`: its text is already the result
card, so the page leaves it out of the turn's file rows and it stays
downloadable with the task's working files). The route copies each into `<task>/.turn-files/<id>/` off the
event loop (`app/turn_files.py`; a file over 25 MB, or past the turn's
200 MB copy budget, is linked live instead, and a path that is missing,
a directory, hidden or outside the workspace is skipped and named in
the reply, never refused). A turn may hand over up to 500 files; the
page shows a lone file with its preview open under its row and lists
several as rows (first five, the rest behind a toggle), each
previewable one opening its preview in a popup, and
`GET /api/tasks/{id}/turn-files/{turn}.zip` packs all of one turn's
files (its copies plus its live-linked ones, listed in the snapshot's
`.live.json`). The live session writes them as one `role='files'`
message right after the turn's result,
`[{name, path, size, mime, url, snapshot, turn}]`, so a later
turn that overwrites the same path never changes what an earlier
turn's card downloads. The page shows the two rows as one result
card: the report, then its files.

### Precedence

`resolve_outcome(task)` picks the best available deliverable:

1. `accepted_result` → **DELIVERED**
2. `submitted_result` → **INCOMPLETE**, with `review_gaps` as caveats
3. `transcript_tail` → **DELIVERED** (a real fallback: most tasks never
   call `set_task_result`, and for a lookup the chat output *is* the answer)
4. nothing → **FAILED**

The CLI's own credential-error line ("Not logged in · Please run /login",
a rejected key's "API Error: 401 …") is never a deliverable: when the
event carries the CLI's error signal (the assistant event's `error`, the
result's `is_error`), that line becomes no result or assistant card and
is not saved as `transcript_tail`. The task fails with the category
`terminal_error_category` derives (`claude_not_logged_in` for the
not-logged-in line), and its banner says what to do. An answer that
merely starts like that line, without the signal, is kept as usual.

An **infra-detected** error (browser launch, stall reaper, stopped-by-user)
outranks all of it. An **agent-reported** error does not — an agent that
produced output and then explained its caveats has not failed, so the
error becomes a caveat on the result. `apply_outcome` then persists the
consumed caveats into `review_gaps` and clears the error pair, which is
what makes re-resolution idempotent (finalizers run more than once).

Launch-phase categories name what failed before the model was ever
contacted, never the SSE-stream text: `env_prepare_failed` — the shared
agent venv could not be created (typed `LaunchError`, `app/errors.py`) —
and `agent_launch_stalled` — a launch that made no progress past the
reaper's bound (see [subsystems.md § System Scheduler
Jobs](subsystems.md#system-scheduler-jobs)); both banners say it is
usually a network problem and to retry. Any other exception while the
task is still pending/queued is a launch failure too
(`errors.launch_error_category`): `launch_cli_missing` (the agent CLI is
not installed), `launch_uv_missing` (`uv` is missing), else
`launch_failed` — never the uncategorised `unhandled_exception`.

The CLI labels an API error it does not recognise `unknown` (and
overloads arrive as `server_error`) while streaming; at the end
`terminal_error_category` lets the final error text decide over those two
generic labels, so a 400 "context window exceeds limit" ends as
`context_limit`, not `unknown`. A specific label from the stream still
stands. A stream of retries that never reach the endpoint at all is
its own terminal category: `CONNECTION_FAILURES_BEFORE_STOP` (5)
consecutive `api_retry` events with **no `error_status`** — the request
never got an HTTP answer (refused / DNS / unreachable) — ends the run as
`connection_failed` instead of riding out the CLI's ~10-minute backoff
schedule (the sibling of the credential-rejection stop; a retry whose
endpoint *answered* — 429/5xx — or any completed request resets the
streak, so a short network blip still recovers). `task_failed` telemetry
carries the provider's HTTP status as a
number (`http_status`), never the error text. A Stop during the launch's
pre-spawn waits unwinds it and releases its agent slot
(`ai/claude_backend_manager.py`), so a stopped cold-start never wedges
the concurrency slots. While the launch or the Skill hook waits on
environment preparation, the task's transcript shows the localized
`env_downloading` / `env_partial` notices (see [workspace.md §
Environment preparation](workspace.md#environment-preparation-env_preparepy)).

`DELIVERED` and `INCOMPLETE` both map to `completed` (`TERMINAL_STATUS`):
a partial deliverable with an honest gap list is something the user can
act on, not a failure.

### Refusal retains the submission

Gates refuse by raising, before `task.result` is assigned, so submission
and verdict are kept as separate facts: `retain_submission` commits what was submitted before any
gate runs, and `refuse` annotates it with the gaps (falling back to the
gate's prose, capped, when a gate has no structured item list). See
`app/routers/task_submission.py`.

### The `incomplete` exit

`vibe_seller_set_task_result(result, incomplete=[...])` lets an agent say
"here is what I got, here is what I could not". The items ride along as
caveats. It **bypasses no gate** — the submission is reviewed exactly as
it would be otherwise. It exists because `set_task_error` means
*unrecoverable failure* and was being used to explain caveats over real
output, simply because it was the only door out.

### Terminal-state writers

A terminal status has exactly two writers, by role:

- the run's OWN outcome → `app/task_finalize.py`
  (`finalize_terminal_state`), which resolves the outcome first, so
  every branch below it — wait-condition, incomplete-todos, Q&A
  parking — reads the same `task.result` the user will see;
- an EXTERNAL stop → `app/task_finalize.py` (`stop_as_failed`), used
  by the user's Stop route, by a terminal browser-start failure
  (`app/browser/start_failure.py`, after its store/status selection
  guard) and by turning the ads workspace off, for the live tasks its
  schedule started (`app/ads_plan_schedule.py`). It commits FAILED first (so the run's own finalizer sees a
  terminal status and bails), emits `task_update`, stops the agent,
  and re-checks a parent waiting on children. The Stop route also
  ends a task that has not started yet (`pending`/`queued` are in
  `STOPPABLE`): it removes the queue entry and commits the same
  FAILED, and every launcher — `auto_run_task`, the planned/woken
  executors, and `ClaudeCodeBackend._launch` itself (which follow-ups
  reach directly, past `auto_run_task`'s guard) — re-reads the row
  before spawning, so a stopped task never runs whatever path was
  about to start it.

Nothing else writes a terminal status. The run's own `completed` write is
`complete_run` (`app/task_children.py`), which the finalizer and both
executors call: it opens the write transaction, reads the sub-task rows
again inside it and writes only if they are the ones it decided on, so a
task never completes past a sub-task. One added after the commit reopens
the completed parent.

## Task Status Lifecycle

**Auto mode** (default): `pending` → `running` → `completed` / `failed` / `waiting`

**Plan mode** (`plan_mode=true`): `pending` → `designing` → `planned` → (user confirms via execute-plan) → `running` → `completed` / `failed` / `waiting`.

The wait at `planned` is decided when the plan is written, not at launch (`plan_auto_accepted`, applied to a live session by `set_auto_approve_plan`):

- **Switched to Auto while `designing`:** the plan is saved with `waits_for_approval=False` and runs at once, `designing` → `running`, with no Confirm. `planned` means a person has a plan to review, so a plan nobody will review never passes through it (that includes a schedule planner, which goes `designing` → `completed`).
- **Switched back to Review before the plan is written:** the plan parks at `planned` for execute-plan.
- **A plan is reviewed once per task:** after approval (`plan_approved_at` / `started_at`), a plan the agent writes again runs the same way, with no Confirm.

**Plan-only tasks** (`is_plan_only=true`): a plan-mode variant that writes the plan for a **review** schedule and ends at `completed` without ever running it. Flow: `pending` → `designing` → (ExitPlanMode) → `completed`. Its ExitPlanMode is only a hand-off: the hook records the plan as the schedule's **proposal** (`Schedule.proposed_plan`, `plan_status='pending_approval'`, `plan_version += 1`), answers `deny` so the agent halts, and the session ends — no agent slot is held while the owner decides. Nothing on the task is approved: the owner approves on the schedule (`POST /api/schedules/{id}/plan/approve`, the web UI's plan panel or top bar, or MCP `review_schedule_plan`), which makes it `Schedule.plan` with `plan_status='ready'`; the wait never expires. A request for changes starts a new plan-only task with the feedback. See [Plan review lifecycle](subsystems.md#plan-at-creation-lifecycle).

**Scheduled fires** (children of a plan-mode Schedule): auto-approve the plan at execution since the human already reviewed it at creation time. They re-inject per-store context (L3 catalog, bookmarks, emails) and reuse `Schedule.plan` as-is. **Nobody is watching them, so they never wait on a person.** An `AskUserQuestion` is declined at once, with an instruction to decide and list the open question in the result. A finished fire cannot park in WAITING for a reply either (a manual wait-condition, incomplete todos, a prose question): it completes instead. The plan-authoring run (`is_plan_only`) is exempt. See [Scheduled Tasks](#scheduled-tasks) and `app/ai/question_policy.py`.

Note: a launch sets `queued` in one of these places. `submit()` moves only `pending`/`waiting`/`failed` rows; a `planned` row enqueued for execution (a schedule fire) stays `planned` until it starts. `POST /tasks/{id}/start` itself sets a `failed` or plan-holding row to `queued`, clearing `error`/`error_category` and emitting `task_update`, so a no-store task launches too. `execute_plan` sets `planned` → `queued` only when the row goes to the queue (a store task with the scheduler running), which rejects a duplicate Confirm; a no-store Confirm records the approval and launches while still `planned`. A reply or wake that starts a new launch (a follow-up on a finished task, a message or met condition waking a `waiting` task, an answered parked question, sub-tasks ended) sets `queued` on the row before dispatch. A fresh no-store task launches directly via `auto_run_task()`; a woken or message-resumed no-store task goes through `submit()` on the `None` lane, like a store task. **Every `queued` row must have an owner** — a queue lane, a launcher (`auto_run_task` / `execute_planned_task` / `execute_woken_task`, marked with `@holds_task`) or a slot wait in `agent_manager.run` (`app/task_owners.py`). `_recover_from_db` re-queues ownerless rows at boot; while the server runs, `app/scheduler/queue_reconciler.py` re-queues any ownerless `queued` row (and scheduled `pending` row, or approved `planned` row) within a minute — see [subsystems.md § System Scheduler Jobs](subsystems.md#system-scheduler-jobs).

**`pending` is a fresh task on its way to a launch — it starts at once on its own; `queued` means "waiting for a free run slot" (the store's lane or the agent-concurrency limit). A task in either state has NOT started and produces no output** (input bar disabled via `TASK_UI`, and the stall reaper — which is RUNNING-only — ignores it). The transition out is owned by `on_start`, which the manager awaits *after* acquiring an agent slot from the process-wide `ResizableLimiter` (`app/ai/concurrency.py`; a runtime change to `max_agent_concurrency` resizes it in place, so queued tasks are admitted as soon as the limit allows) and *before* `session.start()` (`claude_backend_manager.run`), so a live session's status is always RUNNING/DESIGNING by the time it streams. **Invariant enforced two ways so a missed/late/clobbered `task_update(running)` can't strand the badge on `queued` (the `pending→queued→running` SSE race — see `retryTask.ts`, `sseCreateTaskRace`):** (a) backend — `_emit_message` reconciles a still-QUEUED/PENDING task to RUNNING/DESIGNING on its first streamed message (`_status_reconciled` one-shot; a backstop, inert in the normal path); (b) frontend — `useSSE` promotes a `queued`/`pending` task to `running`/`designing` on any streamed `task_message`, never touching terminal/active states. Net: **a task emitting session output is never displayed as `queued`.**

- `waiting`: long-running tasks paused for external events (e.g., marketplace case response, listing approval). Triggered these ways: (1) agent signals via `wait-condition` block in result text, (2) agent exits with incomplete `TodoWrite` items (`has_incomplete_todos` → `mark_waiting_for_input`, `check_strategy: manual`), (3) agent exits while an `AskUserQuestion` is still outstanding (`park_waiting_for_pending_question` in `app/task_runner.py`) — the question payload is persisted into `wait_condition.pending_question` so the operator can answer later via the UI, or (4) **interactive-Q&A prose follow-up**: the agent called `AskUserQuestion`, got answered, then ended its final segment with PROSE ONLY — no follow-up tool action and no explicit `vibe_seller_set_task_result` (itself a tool_use). That shape is "asking again / awaiting more input", not "done" — but the streaming-prose fallback already populated `task.result`, so the empty-result waiting-parks above (all gated on `not task.result`) miss it and the task would silently COMPLETE mid-conversation. `_finalize_terminal_state` detects it structurally via two session signals — `_asked_user_question` (a question was asked this session) AND NOT `_tool_use_since_answer` (no tool other than `AskUserQuestion` ran after the last answer) — and calls `park_waiting_for_text_only_response`. It is deliberately NOT a content heuristic: a single-turn task that never asked anything (`_asked_user_question=False`) always completes, and FakeAgent sessions lack these attrs (getattr default False) so workflow finalizer tests are unaffected. A wait ends when the user answers or replies, the waiting checker matches an email condition, the user wakes it, or its deadline passes (`waiting_since` + `max_wait_days`, see **Deadline** below): then it goes to `failed` with `error_category: wait_timeout` and a message that tells the user to send a message to continue (the session resumes) — Retry starts over. A parent waiting on its sub-tasks (`{"strategy": "children"}`) has no deadline: it ends only when its children are all terminal.

### WAITING with a pending question

**An agent slot is held only by an agent that can make progress.** An agent waiting on an `AskUserQuestion` does no work, but it holds its slot, its process and its browser. So the wait is bounded by `VIBE_QUESTION_ANSWER_TIMEOUT_S` (default 600; `0` waits forever). An answer that arrives in time is delivered in-process, as before. Past the bound, the hook (`_handle_ask_user_question`, using `app/ai/question_wait.py`) records a `QuestionPark` and stops the agent. The orchestrator that owns the session then parks the task in WAITING and frees the slot for whatever is queued.

A plan waiting for Confirm is bounded the same way, by `VIBE_PLAN_REVIEW_TIMEOUT_S` (default 600; `0` waits forever; `app/ai/plan_park.py`). Past it the agent stops and frees its slot; the task stays PLANNED with its plan, and Confirm (or feedback) resumes it in a fresh session.

That orchestrator is `finalize_terminal_state` (auto runs and chat follow-ups), `execute_planned_task` or `execute_woken_task`. Each one calls `settle_question_park` (`app/question_park.py`) first, before any error branch, because a stopped CLI exits non-zero on purpose. It is the one writer of RUNNING/DESIGNING → WAITING for a question. The session never writes status. Observed before the bound existed: a scheduled task's unanswered question held a slot for 31 hours, while the scheduled tasks behind it sat queued.

**Races** are decided in one synchronous block, with no `await`, right after the wait returns. An answer that is present wins, even when the timeout fired in the same tick. After that block, `AgentSession.submit_answer` returns False. The answer route then waits for the park to be written (`wait_question_park_settled`, bounded at 60 s) and takes the parked-answer path below. A user Stop during the wait, or after it timed out, leaves the task FAILED (`stopped_by_user`), and nothing is parked.

An agent that exits by itself while a question is outstanding is also parked. `AgentSession` snapshots `_pending_questions` into `_last_pending_questions` (both in `stop()` and in the stream-finally path in `app/ai/claude_backend_stream.py`), and the finalizer parks on that snapshot. Either way the task gets a `wait_condition` shaped like this:

```json
{
  "reason": "The agent asked a question and paused after waiting 30 s for an answer. Answering resumes the task.",
  "check_strategy": "manual",
  "waiting_since": "...",
  "max_wait_days": 7,
  "pending_question": {
    "request_id": "req-xxx",
    "questions": [{"question": "...", "options": [...]}]
  },
  "parked_reason": "answer_timeout",
  "parked_at": "...", "asked_at": "...", "waited_s": 30.1
}
```

**One source for "is a question pending?"** is `pending_question_for` (`app/question_park.py`). It covers a question that is live in the session, one that is being parked right now, and one parked on the row. `GET /api/tasks/{id}/questions/pending` returns it with `source: live|parked`, and so do the MCP tools. The SPA re-arms the banner on the `task_question_parked` SSE event, which follows the agent's `agent_done`. The question survives a page reload and a server restart, because WAITING rows are left alone by `_recover_from_db`.

The operator answers via `POST /api/tasks/{id}/questions/answer`, exactly as for a live session. The endpoint (`app/routers/tasks_conversation.py`) has two branches:
- **Agent still waiting:** it forwards the answer over IPC.
- **Task WAITING with a matching `request_id`:** it writes the answer to the transcript as the user's turn, persists it into `wait_condition.answers`, flips WAITING → QUEUED and dispatches through `schedule_or_run`. That uses the store queue when it runs, and otherwise the executor the queue would pick: `execute_planned_task` for a task with a plan, `auto_run_task` otherwise.

On re-dispatch, `auto_run_task` and `execute_planned_task` both call `maybe_inject_pending_answers()`. It composes a user turn from `wait_condition.answers` and the stored questions, and adds a note that the agent was stopped while it waited: its browser session and background commands are gone, so it must re-open the page and carry on rather than start over. The original prompt follows, marked as for reference. The call also clears `wait_condition`. The launch passes `resume=True`, so the spawned session runs `claude --resume <task.session_id>` and picks up the transcript, and it persists no second opening bubble. A rejected `--resume` falls back to a fresh session with the same prompt, which still carries the task, the question and the answer. A resumed run that asks again and times out again parks again; it is not mistaken for a resume failure.

**Nobody answers.** A parked question has `max_wait_days: 7`. The waiting card counts down to the exact stop time, and the task is listed in the top bar until then. At the deadline the waiting checker stops it: `failed`, `error_category: wait_timeout` (also on the `task_update` event, so an open page shows the localized message at once), and the error says to send a message to continue. The page keeps the unanswered question visible, read-only, above the reply box and drops its answer card; a message resumes the session (`claude --resume`), Retry starts over. An answer that lands while the checker is stopping the task wins: the stop is one conditional write on the row as the checker read it.
- Transitions: `running` → `waiting` (agent signals wait OR incomplete todos), `waiting` → `queued` (woken / answered / a children wait whose children all ended, so the parent's agent writes the summary) / `failed` (deadline passed: `error_category: wait_timeout`), `failed` → `queued` (retry)
- State machine defined in `app/task_states.py` (backend) and `frontend/src/taskStates.ts` (frontend UI config)
- Backend: `TaskStatus` enum, `TRANSITIONS` table, named groups (`STOPPABLE`, `ACTIVE`, `WAKEABLE`, etc.)
- A status write that can race another coroutine uses `app/task_status_cas.transition_if` — ONE `UPDATE … WHERE status IN (…)` instead of read → `can_transition` → write, so the second writer sees the first's status. Read-check-write lost an update: a schedule delete failed its planner (`pending` → `failed`) while the launcher's slot callback (`_on_start`) moved it `pending` → `designing`, and `designing` landed last. Both writers now go through it; the abort also stops the agent again after its write, in case a launch passed its slot callback in between.
- Frontend: `TASK_UI` config table maps status → which buttons/tabs/panels are visible
- Contract test ensures both sides agree on status values
- Waiting checker: APScheduler interval job (`VIBE_WAITING_CHECK_INTERVAL_S`, default 900 s) in `app/scheduler/waiting.py` checks email conditions, times out stale waits, and wakes a parent whose children have all ended (the backstop for any path that ended the last child without `check_parent_after_run`)
- **Deadline**: `wait_deadline` = `waiting_since` + `max_wait_days` (7 for a parked question, 30 otherwise) is the one definition — the checker fails the task at it and the waiting card's "N days remaining" counts down to it (`frontend/src/lib/waitCondition.ts`). At the deadline the task goes WAITING → FAILED with `error_category: wait_timeout`, in ONE conditional write on the row as the checker read it (`transition_if(..., where=[wait_condition == read])`): an answer, a wake or a Stop that landed since wins, and a task that parked again is not ended by its old wait. The parent of a sub-task is then re-checked. A timed-out task continues with a chat message (it resumes the session); Retry starts over.
- **Top banner — one bar, answers first**: `AttentionBanner` shows ONE full-width bar above every view, never a stack, picking the first kind that has anything: (1) tasks waiting for the user's reply — a question, or a manual wait (`GET /api/tasks/attention`, "N tasks are waiting for your reply"); (2) review-schedule planners with a question; (3) plans waiting for approval (`GET /api/schedules/attention`); then, for admins only, (4) expired workplace authorizations (`GET /api/integrations/cli/attention`) and (5) expired custom MCP authorizations (`GET /api/custom-mcp-servers/attention`). A question holds work already started and stops for good at its deadline; a plan to approve only holds future runs. A click opens the oldest item of its kind, inside its store when it has one (`taskTarget`); when the last one is handled the next kind's bar takes its place. A plan-mode task waiting for review reads **待审批 / Needs your approval** on its status badge, the same words as a schedule plan (`lib/taskBadge.ts`); a fire whose plan its schedule approved, sitting in PLANNED, is waiting for its turn and reads **排队中 / Queued** (one the user asked to change waits for review like any plan). Refreshed on the same SSE nudges (`ATTENTION_EVENT`).
- Waking by hand: a message to a waiting task (`POST /api/tasks/:id/messages`) resumes it with that message

## Parent / Sub-Task Hierarchy

Orchestrator (non-store) tasks can create per-store sub-tasks via `parent_task_id`. This enables cross-store workflows where a single parent task fans out work to individual stores. The parent also has a store-less `web` browser (see [docs/browser.md](browser.md#store-less-web-browser)) for neutral public web work (search, tracking/logistics) it can do directly; anything touching a store's seller center still goes to a sub-task.

- **Parent task**: A non-store task (`store_id=None`) that coordinates the overall workflow
- **Sub-tasks**: Per-store tasks linked via `parent_task_id`. Each sub-task must have a `store_id`
- **The server names the parent**: every task an agent creates with `vibe_seller_create_task` is a sub-task of the task it is running in (the in-task MCP server takes the id from its launch). The tool has no `parent_task_id` argument, so an agent cannot leave it out or point it elsewhere. Only a top-level task can create them, and a per-store fire of a once-per-store schedule cannot; that schedule's finalize task can (to retry failed stores)
- **Same AI as the parent**: a sub-task created without a `profile_id` (every sub-task an agent creates) takes the parent's current AI profile, which carries the model, provider settings and "Load global MCP". An explicit `profile_id` on `POST /api/tasks` or on retry still wins
- **Default fan-out**: One sub-task per store. Country switching happens within a single sub-task's browser session (not via separate sub-tasks per country)
- **Query**: `GET /api/tasks?parent_task_id=` returns all sub-tasks for a given parent
- **Wait-for-children**: When the parent agent finishes creating sub-tasks, the parent transitions to `WAITING` (with `wait_condition: {"strategy": "children"}`) instead of completing immediately. As each sub-task reaches a terminal state (completed/failed), `check_parent_completion()` checks all siblings — when all are terminal, the parent is **woken** (`wake_if_children_done` → `wake_for_children`: WAITING → QUEUED, `wait_condition.woken_by = "children"`), and `execute_woken_task` runs the parent's own agent with every sub-task's outcome (`app/subtask_results.children_done_context`, read from the DB at wake time). The parent's answer is always written by its agent; the server never assembles one. A children wait never times out. The waiting checker owns every WAITING row, so it runs the same check on each children wait it sees: a child ended by a path that skipped the per-run re-check (a server restart marking it failed, or a sub-task stopped at its own wait deadline) still wakes its parent at the next check instead of leaving it WAITING forever
- **A sub-task that ends while its parent is busy** (the parent is still in the turn that created it, or in a follow-up turn): at the end of that run `maybe_wait_for_children` compares the sub-tasks' outcomes with `tasks.children_snapshot`, the fingerprint of the outcomes the parent's agent was last handed in a summary turn (`execute_woken_task` records the outcomes it puts in the turn's prompt as `wait_condition.children_delivered`, and the turn's completion stores their fingerprint in `tasks.children_snapshot`; a parent completed before the column existed has it backfilled at upgrade and stamped when a follow-up or retry reopens it). If the outcomes differ (or none was ever delivered), the run's end queues the summary turn (status QUEUED with the same wake condition) instead of completing; the wait and the queue are conditional SQL writes whose WHERE clause reads the sub-task rows, so a sub-task ending as the run ends cannot be missed by either side. It cannot submit the task from inside its own run (that would start the next turn beside it), so `adopt_once_released` (`app/scheduler/queue_reconciler.py`) hands the row to its lane the moment the run's holders let go; the periodic queue reconciler is the backstop
- **Completing is checked against the same rows** (`complete_run`): deciding that a run may complete and writing `completed` are separate steps, and a sub-task can be added, restart or end between them while its own side still sees a busy parent. So the write opens its transaction first, reads the sub-task rows again inside it, and completes only if they are the ones the decision was made on; otherwise it decides again (wait, or queue the summary turn). A sub-task added after the commit reopens the completed parent (`reopen_parent_if_child_active`)
- **A parent woken while still planning** (`plan_phase_active`; see "A reply is not an approval"): the children wake does not get an executing summary turn. `execute_woken_task` hands it to `auto_run_task`, whose planning turn gets the sub-task outcomes in its prompt (`inject_planning_wake`, `app/task_wake.py`). The launch's status transition stores their fingerprint in `tasks.children_snapshot` and clears `wait_condition`, so no `children_delivered` is recorded; until the run holds its slot the row keeps the wake, and a restart still delivers it

## Execution Pipeline

Tasks execute on creation via `_auto_run_task()`. The mode depends on `plan_mode`:

### Auto Mode (default, `plan_mode=false`)

```
POST /api/tasks → status: "pending"
  → _schedule_or_run(task_id, store): store tasks → TaskQueueScheduler.submit() → "queued"
    No-store tasks (store_id=None) → asyncio.create_task(_auto_run_task()) directly
    Fanout L2 tasks are the exception: submitted to queue with store_id=None, bypass browser/session
  → Queue dispatch infers launcher: plan exists → _execute_planned_task, woken → _execute_woken_task, else → _auto_run_task
  → _auto_run_task():
    1. browser_manager.write_browser_config_for_store() (store tasks) /
       write_web_browser_config() (no-store tasks → bin/_web wrapper)
    2. knowledge_sync.fetch()
    3. agent.run(mode="auto") — bypassPermissions from start:
       a. Agent starts with --permission-mode bypassPermissions
       b. SDK hooks: AskUserQuestion → forwarded to backend, all others auto-approved + circuit breaker
       c. No ExitPlanMode dance — agent has full tool access immediately
       d. status: "running" (set before agent starts)
    4. Done → "completed" / "failed" / "waiting"
    5. Guard: agent exits without result → "failed" (agent_empty_result)
```

### Plan Mode (opt-in, `plan_mode=true`)

```
POST /api/tasks → status: "pending"
  → _auto_run_task():
    1-2. Same setup steps
    3. agent.run(mode="plan_then_execute") — native plan mode:
       a. Agent starts with --permission-mode plan (read-only)
       b. Agent plans → calls ExitPlanMode → status: "designing"
       c. Backend intercepts via hooks, captures plan → status: "planned"
       d. Wait for user approve/reject
       e. Approve sends SetMode → bypassPermissions → status: "running"
       f. Agent continues executing in same session with full access
    4. Done → "completed" / "failed" / "waiting"
```

**A plan is reviewed once per task** (`plan_auto_accepted` in
`app/plan_states.py`). Approval is recorded on the task
(`plan_approved_at`: Confirm, or a plan copied from a schedule that
approved it; a run also stamps `started_at`; a full retry clears both,
and asking a queued fire for changes withdraws it); after that, a follow-up runs auto, and a plan the agent
writes again — in the live session or a new one — runs without another
Confirm. The task's Auto/Review switch also reaches a running session
(`set_auto_approve_plan`): switched to Auto while planning, the plan
runs as soon as it is written.

**A reply is not an approval.** Until then, a task that gets one — a
follow-up, a chat message or answered question on a parked task, or the
same delivered after a restart — runs another planning turn
(`plan_phase_active`, the one rule for all of them). A woken task in
that state goes to `auto_run_task` (`app/task_wake.py`), not to the
execute-mode executor, even when the row holds a rejected or unreviewed
`plan`.

**Only an approved plan runs.** `execute_planned_task` is the one
executor of a saved plan and refuses a task still in its plan phase, so
the Run button (`/start`) on a stopped unapproved task takes a planning
turn, while a stopped fire executes its approved plan. Boot recovery and
the orphan reconciler re-queue a PLANNED task only when its plan is
approved; an unapproved one keeps waiting for review
(`awaits_plan_review`, the same rule the Confirm button and the top bar
follow).

### System Prompt

Both modes use `DESIGN_SYSTEM_PROMPT` (knowledge recall, critical thinking, approach selection, subagent rules). Auto mode strips the `Phase 5 — Plan Output` and `ExitPlanMode Rules` sections via `<!-- PLAN_MODE_ONLY -->` delimiters. There is no post-task knowledge phase: the prompt's "Keeping knowledge correct" section has the agent fix stale `knowledge/` / `stores/` facts in place once its result is recorded, and write nothing when it learned nothing. Claude Code auto-memory is off for every agent (`CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`), so those two trees are the only memory.

Each agent runs in a per-task isolated directory (`~/.vibe-seller/tasks/{task_id}/`) with symlinked shared resources — see [workspace.md](workspace.md#per-task-workspace-isolation).

No manual buttons needed. Users see: progress indicator + Stop button + Retry on failure or completion (RETRIABLE = `{FAILED, PENDING, COMPLETED}`). Toggle "Review Plan" in the task detail footer to switch between modes.

**Stop lives only in the task header** — never in the chat composer. The composer's send slot used to render Send when the box had text and a red Stop when it was empty, but sending is exactly what empties it: the click that sent a message left a destructive button in the same pixels (measured: Send x1110–1176, Stop x1121–1176, identical y/height), so a double-click killed the run with no confirmation. General rule: **a destructive control must never occupy the position a safe control just vacated.**

Retry on a **failed store task** goes `failed` → `queued` (via `submit()`) → dispatched by `_on_start`, which spawns only from `planned`/`queued`/`running`. Those two sets must stay in agreement — when `submit()` left the row `failed`, the retry returned `200 {"status":"queued"}` and was then silently dropped at spawn (`Exec on_start: task … in status failed — aborting spawn`).

### Follow-up on Completed/Failed Tasks

Users can send follow-up messages to tasks that have already completed or failed — to continue incomplete work, ask questions about results, or give additional instructions. The chat input is enabled for both terminal states.

When a message is sent to a `completed` or `failed` task:

1. Backend clears stale `error`/`error_category` (if failed)
2. **Auto mode** (`plan_mode=false`): clears stale result/todos/wait_condition, transitions to `running`, starts agent with `mode='auto'`
3. **Plan mode** (`plan_mode=true`): transitions to `designing`, starts agent with `mode='plan_then_execute'` and `resume=True`
4. If agent fails to start, status reverts to the previous terminal state with error fields restored

This differs from the `waiting` → `queued` wake path: waiting tasks are explicitly paused by the agent for external events, while follow-ups are user-initiated continuation of finished work.

### Fresh-session context-rot guard

`resume=True` is a request, not a guarantee. When the task transcript
exceeds `VIBE_FRESH_SESSION_MSG_LIMIT` (default 400 `task_messages`
rows), the follow-up handler in `tasks_conversation.py` treats the
session as **non-resumable** and starts a **fresh CLI session** seeded
with the compacted context the non-resume branch already builds
(`app/ai/compaction.py`: full raw history → a JSON file under
`~/.vibe-seller/task_history/`, last 5 messages inline, plan inline,
plus an instruction to read the file). The task workspace — files on
disk, markers, reports — is unchanged.

Why fresh instead of resuming-and-summarizing: the observed failure
mode on long transcripts is context **rot**, not size — superseded
conclusions and stale artifact paths persist as "facts" and the agent
re-verifies dead state. A model-written summary *distills* that
narrative; a fresh session re-grounds in current reality (disk state,
live pages) and pulls raw history on demand. Division of labor:
**Claude Code's native auto-compaction handles intra-turn context
pressure inside a session; this guard handles inter-turn rot between
sessions.** The limit is a row-count heuristic — tune via the env var.

### Plan Feedback

Users send feedback via the unified chat input at the bottom of the conversation view — no separate design buttons or plan-editing UI. When a message is sent while the task is in `planned` status:

1. Backend calls `reject_plan()` on the running session — agent stays in plan mode, incorporates the feedback, and re-plans (PLANNED → DESIGNING → PLANNED cycle)
2. If the session has died, a fresh `plan_then_execute` session starts with the feedback injected as the opening prompt

## AI Agent Backend

The primary execution path routes through the `AIAgentBackend` abstraction in `app/ai/`:

- **`base.py`**: `AIAgentBackend` ABC — `run()`, `stop()`, `submit_answer()`, `send_message()`, `is_running()`
- **`claude_backend.py`**: Claude Code CLI subprocess implementation
  - `--add-dir ~/.vibe-seller` — loads workspace skills + knowledge
  - `--output-format stream-json` — structured streaming output
  - `--permission-mode plan|bypass` — native plan mode or full access
  - `--permission-prompt-tool stdio` — hook/control protocol for plan approval
  - **Launch env**: `apply_agent_venv_path` (in `app/ai/claude_backend_utils.py`) builds the agent's PATH (browser-use wrapper → guard → agent venv → enabled CLI integrations → server venv), and `download_sources.apply_agent_sources` adds the quickest package sources to the same env (PyPI index, npm registry, Python-build mirror — never a proxy, which would also carry the model calls). An agent's own mid-task `uv pip install` / `npm install` therefore targets the ranked mirrors, not pypi.org/npmjs direct. See [workspace.md § Environment preparation](workspace.md#environment-preparation-env_preparepy).
  - `approve_plan()` / `reject_plan()` — plan approval within a running session
  - **Control protocol**: ExitPlanMode triggers `hook_callback` → respond `permissionDecision: 'ask'` → CLI sends `can_use_tool` → handler saves plan, sends `{behavior: 'allow', updatedPermissions: [SetMode]}` or `{behavior: 'deny', message: '...'}`. The plan save is a compare-and-set through the one transition table (`task_status_cas.save_agent_plan`, only from `task_states.AGENT_PLAN_SOURCES`: designing or running; a plan that waits for approval moves to `planned`, one accepted at once keeps its status; a session still pending/queued is first moved to designing): a finished, waiting or already-planned task is never moved, and an ExitPlanMode that finds its task no longer planning — a schedule planner calling it again after its hand-off, or a task stopped while the call was in flight — is denied without touching the task. An ExitPlanMode with no plan text is denied and never saved — one round, then the planning run ends as a plan not delivered (see [subsystems.md](subsystems.md#plan-at-creation-lifecycle)).
  - **Turn lifecycle (process-per-turn model)**: a turn is one CLI process, and the turn ends when the process exits. The CLI never exits on its own while stdin is open (spike-verified vs claude 2.1.215), so closing stdin is the turn terminator — owned by the **quiescence watchdog** (`app/ai/claude_backend_turns.py`): stdin closes only when an accepted result exists for the current turn, no tracked async work is pending, no AskUserQuestion is parked, and the stream has been idle for the linger window (`VIBE_TURN_LINGER_S` when async work was launched / `VIBE_TURN_LINGER_QUIET_S` otherwise; `0` = close at the result event, the current default until the flip). **Async work = whatever the CLI's live list names** (`system/background_tasks_changed`, minus `ambient` / `off_host`: shells, `Monitor` watches, subagents, workflows); launch acks of async subagents (Agent tool) and background shell commands (Bash/PowerShell auto-backgrounded or `run_in_background`) are read too. All register in `_async_agents` and are released by any terminal record the CLI reports — `system/task_notification`, `system/task_updated` with a terminal `patch.status`, TaskOutput/TaskStop answers, or the live-task snapshot no longer listing the entry — so a turn does not end while a `find`/export it launched is still running. The turn hold waits for that async work and nothing else: a Stop or a result with work still open is refused **once per wait episode** (the refusal says the agent may end its turn and park, and what wakes it), then the turn parks — the premature result never becomes a card, stdin stays open so the pending work's approvals keep flowing, and the quiescence watchdog is the single owner: the work's completion record or its own timeout wakes the agent, and while parked the watchdog sends a short system heartbeat about every wait cadence (`VIBE_BG_WAIT_HEARTBEAT_MS`, default 120s; see [backend.md § Turn Lifecycle](backend.md#turn-lifecycle-process-per-turn-model)). The parked state is bounded: `_parked_since` is set once and never refreshed by heartbeats, each parked tick verifies liveness from the CLI's live-task snapshot, and past `VIBE_PARKED_WORK_MAX_S` (default 1800s) any remaining entry is released and the held result settles the turn as a success; work the live list still names is stopped explicitly (`stop_task` for each listed task, sent before stdin closes, then stdin closes at once), so the run is marked unfinished (a `review_gaps` caveat, a banner on the result card). Backstops: `VIBE_TURN_HARD_IDLE_S` closes on total stream silence regardless of holds — but never while tracked background work is pending (a parked session is bounded by `VIBE_PARKED_WORK_MAX_S`; detached work is not tracked), and a post-close kill escalation `_force_kill()`s a process that stays alive past the grace (bounds the GLM stall-after-result wedge). A background task that ends with no completion record (a genuine runaway past its own timeout) would poison the next `--resume` with a reconciliation notification, so a follow-up starts a **fresh session** when the prior one has an orphaned background task (`session_has_orphaned_bg_task`). Every ACCEPTED execute-phase result event is a **turn boundary**: it emits its own `role='result'` card (a process hosts many turns — parked-work wakes, task-notification continuations, injected follow-ups) and the LAST non-empty one is the deliverable (`_result_text`, last-wins; explicit `set_task_result` still takes precedence). `_last_result_is_error` is per-result (assigned, not sticky) and folded into `_is_error_result` at exit so a recovered turn ships COMPLETED while forced errors (circuit breaker, rc!=0) stay FAILED. A planning-phase result is conversation, not a turn boundary: it becomes an `assistant` message only when it says something the turn's text blocks did not (the CLI's result repeats the last assistant text, already emitted). During planning stdin always stays open (multi-turn feedback); the plan-skip close (result with no plan saved) is immediate to avoid a deadlock.
  - **Follow-up delivery**: `send_user_message` returns a delivery bool and OPENS A NEW TURN (`_turn_result_seen` reset); the conversation router falls through to the resume/fresh-session spawn when the write misses the live pipe, so a follow-up racing the turn terminator is re-routed instead of silently dropped.
  - **`_emit_lock`**: serializes message persistence per session to prevent seq/timestamp races
  - **Session-end signalling**: each session exposes two `asyncio.Event`s — `done` (idempotent end-of-session signal, typically set from `_stream_output`'s `finally` but also from `stop()`'s defensive early-return path; `asyncio.Event.set()` is idempotent, so extra calls are harmless and waiters observe only the first) and `plan_saved_event` (set when `_save_design_plan` commits a plan, cleared on approve/reject so reuse doesn't short-circuit). `_wait_for_session_end` in `task_runner_auto.py` blocks on these instead of polling `is_running()`. No time-based backstop: `_stream_output`'s `finally` is a Python-level guarantee and `AgentSession.stop()` already caps subprocess-exit latency via signal escalation; `_recover_from_db` in `app/scheduler/task_queue.py` is the absolute restart-time backstop for any task stuck in RUNNING/DESIGNING. Shared by `auto_run_task`, `execute_planned_task`, `execute_woken_task`, and `finalize_followup_session`
  - **Resume-failure retry — owned by the orchestrator**, not the manager. Every lifecycle path (`auto_run_task`, `finalize_followup_session`, `execute_planned_task`'s fresh-session branch, `execute_woken_task`) calls one helper `wait_for_session_with_retry(task_id, session)` in `app/task_session_lifecycle.py` (extracted there so both `task_runner_auto.py` and `task_runner_exec.py` import from one place), which does `_wait_for_session_end → _maybe_retry_without_resume → _wait_for_session_end` in a single coroutine. `_maybe_retry_without_resume` asks `model_switch.resume_failed(session)` ([backend.md § Changing the model](backend.md#changing-the-model-under-a-conversation-aimodel_switchpy)); if matched, it clears stale `task.session_id` / `task.result` / `task.error` (so the post-retry finalizer sees only this attempt's outcome — without this, prior `task.result` from earlier rounds misclassifies the retry as success), then calls `agent_manager.retry_without_resume(task_id)` which creates a fresh `AgentSession` inheriting all args (`prompt`, `system_prompt_extra`, `mode`, `profile_id`, `message_history`, `store_slug`, `task_dir`, `auto_approve_plan`, `no_store`) from the prior session. Single owner per task — eliminates the prior race where the manager's hidden `_release_on_done` retry path could either miss a finalize (orphaned retry) or let the orchestrator finalize on prior-run residue while a retry was still running. The retry's prompt is given the task's conversation as text (`_give_conversation`), since the lost session held it; when the retry fails before the model says anything, `task.session_id` keeps naming the session that holds the whole conversation (`_keep_resumable`), so the next message on a working model still has it

## Agent Context Injection

All agent prompts go through one function: `build_system_extra()` in `app/task_runner.py`. Callers pass a `TaskHeader` enum value and get back a `PromptBundle(prompt, system_extra, mode)`.

| `TaskHeader` | Caller | prompt | mode |
|---|---|---|---|
| `DESIGN` | `_auto_run_task` (plan), `design_task` | "Design an execution plan for this task: {title}" | `plan_then_execute` |
| `AUTO` | `_auto_run_task` (auto) | "{title}\n\nDetails: {desc}" | `auto` |
| `EXECUTE` | `_execute_planned_task` | task description | `execute` or `auto` |
| `WOKEN` | `_execute_woken_task` | task description | `execute` or `auto` |
| `CHAT` | `send_task_message` | task description | varies |

Assembly order (fixed for all task types):
1. Base prompt (`design_system.md` with `{workspace_guidance}` filled)
2. Language hint → 3. Waiting instruction → 4. Store/all-stores context → 5. TickTick → 6. System context (+ vision breadcrumb, scheduled / plan-only blocks) → 7. Header extra (plan text) → 8. Caller extra (conversation history) → 9. Custom MCP servers note (when any are enabled; after the plan, since plans and skills describe pages), then the custom MCP sign-in note (when a server was signed in to: which authorizations expired, and to ask an admin to re-authorize); both skipped for catalog-sync runs → 10. Store ads note (the last word — a fanout plan is shared) → 11. Plugin `system_extra` fragments

The store context always carries a one-line `## Email System` section (`app/email/access.py` → `store_prompt_section`). It names each of the store's mailboxes and what it can do, for example `a@x (read and send)` or `b@y (read only: …)`, or says plainly that this task cannot read or send the store's mail. A no-store task's context gets the same summary for every mailbox (`all_mailboxes_line`). Both come from the function that also answers the email tools and gates sending, so the prompt cannot claim a mailbox sends when the server would refuse it. Details (DB paths, schema) come from `vibe_seller_email_info`, not the prompt. The agent queries those databases with `sqlite3`: they are the only files in the data dir its tool calls may read (`app/ai/tool_call_guards.py` → `tool_call_refusal` asks `readable_mailbox_files` per call), so another store's mailbox stays out of reach.

For signing in, the store context adds only what is special about the store's browser: `BrowserVendorSpec.login_notes`, if it behaves differently, and for an anti-detect browser that cookies can be synced in its client. The rule itself is general and lives in `browser_failure_rules.md`; the script is the `browser-harness` skill's.

**Task dispatch**: All task launch paths (create, retry, continue, execute-plan, scheduled) route through `TaskQueueScheduler`. Store tasks are gated by platform/country compatibility (`RUN`, `RUN_IN_NEW_TAB`, `QUEUE`). No-store tasks (`store_id=None`) always dispatch immediately — they bypass the *per-store* browser config, session tracking, and store CDP proxy. They still get the store-less `web` browser wrapper (`bin/_web`), which lazy-starts its own Chrome + CDP proxy on first use via `POST /api/browser/web/start` (so a no-store task that never browses pays nothing). Per-store tasks can run concurrently when sharing the same platform/country, with CDP-level isolation provided by `CDPMuxProxy`.

## Turn Lifecycle

See [docs/backend.md § Turn Lifecycle](backend.md#turn-lifecycle-process-per-turn-model)
for the full model and configuration. Task-level summary:

- **What starts a turn**: task creation / plan approval (first turn of
  the process), a parked-work wake (the system heartbeat, or a
  background task's completion notice), a `<task-notification>` continuation
  (an async subagent, background shell command or `Monitor` reported and
  the main agent resumes), or a follow-up message injected into the live process.
- **What ends a turn**: an accepted result event (the turn hold has
  nothing left to wait for — no background work pending) emits the turn's
  `role='result'` card. **What
  ends the PROCESS** — and only then the task's RUNNING state — is the
  quiescence watchdog closing stdin after the linger window, the hard
  idle bound, `stop()`, or the plan-skip close.
- **Task status vs turn state**: the task stays RUNNING until the
  process exits (`done` → `_finalize_terminal_state`); a result card
  can therefore be visible while the status is still RUNNING — that is
  the linger window, and mid-window follow-ups are injected into the
  live process instead of spawning a `--resume` session.
- **Router fallback**: if the follow-up write misses the live pipe
  (raced the terminator), `send_message` returns False and the
  conversation router falls through to the resume/fresh-session spawn
  (the user message is already persisted; `persist_prompt=False`).

## Event Flow During Execution

Auto mode:
```
  ├── emit("task_update", status="running")  — agent starts with full access
  ├── emit("task_message", role/content)
  ├── emit("task_todos", todos)
  └── emit("task_update", status="completed")
```

Plan mode (plan_mode=true):
```
  ├── emit("task_update", status="designing")  — agent enters plan mode
  ├── agent plans (read-only tools)
  ├── agent calls ExitPlanMode
  ├── emit("task_update", status="planned", plan=...)  — plan captured via SSE
  │   └── wait for approve_plan/reject_plan
  ├── approve → SetMode(bypassPermissions)
  ├── emit("task_update", status="running")  — agent executes with full access
  ├── emit("task_message", role/content)
  ├── emit("task_todos", todos)
  └── emit("task_update", status="completed")
```

## Scheduled Tasks

Recurring tasks use the `Schedule` model + APScheduler with MemoryJobStore. The Schedule DB table is the sole source of truth — APScheduler jobs are rebuilt on startup via `rebuild_schedule_jobs()`.

- **Lifecycle** (review schedules, `plan_mode=true`): On `POST /api/schedules` with `plan_mode=true`, the handler spawns an `is_plan_only` Task and sets `Schedule.plan_status='planning'`. When it finishes, the plan waits for the owner (`pending_approval`, never expires); approving makes it `Schedule.plan` (`ready`), requesting changes re-plans with the feedback. Every subsequent cron fire (or manual `/trigger`) copies the APPROVED `Schedule.plan` into a new child Task (status `planned`) so the agent skips the design phase; an approved plan keeps firing while a revision is written or waits. Editing the prompt drops the approved plan and starts a new planner. The fire gate (`app.plan_states.schedule_fires`, used by `scheduler/cron.py`, `fanout.py`, `/trigger`, `/resume`) refuses a review schedule without an approved plan. Full state machine in `app/plan_states.py` and [docs/subsystems.md](subsystems.md#plan-at-creation-lifecycle).
- **Lifecycle** (auto schedules — the default, `plan_mode=false`): `plan_status` stays `none`, the fire gate passes through, and each child task runs the prompt in `auto` mode from `pending`.
- **API**: `/api/schedules` CRUD with pause/resume/trigger/replan endpoints, plus `/plan/approve`, `/plan/request-changes` and `GET /attention`. `PUT` accepts `plan_version` as an `If-Match` optimistic-lock token for edits that change the plan (412 on stale); `plan_mode` switches review on/off.
- **Frontend**: TasksView sub-tabs (One-time / Scheduled); the create/edit form's review checkbox (off by default); schedule detail panel with the plan's own status chip, Approve / Request changes, Re-plan, and a plain-language failure reason from `plan_error_code`; top-of-app bars for plans awaiting approval and planners waiting on an answer.
- **Cron builder**: `build_trigger()` converts schedule_type + time + day → an APScheduler trigger. A weekly/monthly schedule needs its day (`app/schedule_timing.py`): without one, a cron trigger of hour+minute only fires EVERY DAY, so the builder refuses it, every write requires it, and `backfill_schedule_day` (boot, `app/database.py`) gives rows written before that rule day 1 — what the UI always showed for them
- **A scheduled fire never waits on a person** (`app/ai/question_policy.py`): an `AskUserQuestion` from a task with `schedule_id` set and `is_plan_only` false is answered at once with a deny (`UNATTENDED_QUESTION_DENY`). It tells the agent to decide for itself (the recommended option, the safest when unsure, or skip the step) and to list each question it would have asked under "Open questions" in its result. It is a deny, not a synthetic answer: an invented answer would read as a user decision and would arm the prose-follow-up WAITING park. The plan-authoring run (`is_plan_only`) may still ask, because the user is reviewing it, and B's answer timeout bounds that wait. Transcript `agent_event` `question_declined`; telemetry `agent_question_declined`. **The same rule covers every other way a finished run can wait on a person** (`may_wait_on_a_person`). These are WAITING with `check_strategy: manual`: an agent-signalled `wait-condition` (`agent_wait_condition` drops it), incomplete todos, and a prose question. A scheduled fire completes with its result instead. Observed live: the question was declined, then the agent ended with a wait-condition "waiting for your choice", and the run parked anyway. Waits on outside events (`check_strategy: email`) still park.
- **Stuck-planning reaper**: `app/scheduler/plan_reaper.py` runs every 5 min, fails schedules stuck in `plan_status='planning'` whose planner task has been idle >30 min. Skips tasks in `waiting` (legitimate user-input wait — handled by `waiting.py` with its 30-day timeout).
- **SSE**: `schedule_triggered`, `fanout_triggered`, `schedule_skipped`, `schedule_waiting_cancelled`, `schedule_plan_pending_approval`, `schedule_plan_ready`, `schedule_plan_changed`, `schedule_plan_failed` — see [docs/events.md](events.md#sse-event-types)

### A chat becomes a schedule (drafts)

A user who walked an agent through some work can ask for it to repeat
("把这个创建成定时任务"). The agent never creates the schedule: it calls the
in-task tool `vibe_seller_draft_schedule` (always loaded) →
`POST /api/tasks/{id}/schedule-draft` (`app/routers/schedule_drafts.py`) with
a self-contained `prompt` for a run that has none of the chat, a README-style
`context` of what the chat learned (pages, filters, formulas, recipients), and
only the timing the user stated. The draft is stored as the task's
`schedule_draft` message and pushed as `schedule_draft`; the UI renders a card
and opens the ordinary create form prefilled from it, where the USER picks the
time and saves.

- **A draft is in one state, the one its card shows**: `open` (waiting),
  `saved` (`POST /api/schedules` with `draft: {task_id, draft_id}` claims it
  in the same commit as the insert — one draft becomes at most one schedule,
  a second save is `409 schedule_draft_saved`), `dismissed` (the user closed
  the form: `POST /api/tasks/{id}/schedule-draft/{draft_id}/dismiss`; the card
  reopens it and saving still works) or `superseded` (the agent drafted again
  in this task; only the newest is savable, `409 schedule_draft_superseded`).
  Every change is pushed as `schedule_draft_updated`.
- **The agent is never blocked on the form.** What the user did with a draft
  (saved / closed) is prefixed to the agent's next turn once, as an app note
  (`take_draft_outcomes`, read by `POST /api/tasks/{id}/messages`).
- **Scope is stated, never inferred** (`scope`: `store` / `all_stores` /
  `each_store`). A store task drafts for its own store only: any wider scope
  is `400 schedule_scope_outside_store`, whose message the agent relays. A
  store-less task names the store for `store`; in the form the user can still
  change where it runs. A sub-task or planner cannot draft.
- **The two sides link**: `Schedule.source_task_id` is the task it was saved
  from; the schedule page shows "created from task X" (or that the task is
  gone) and the task header lists the schedules created from it.
- **Files every run needs** (a list the user uploaded in the chat, a template)
  are the draft's `files`: workspace paths the server stages like a form
  upload. The form shows them as attached files the user can remove; saving
  sends the kept ids as `attachment_ids`. What the agent learned about the
  pages and tools goes where it always does (store notes, knowledge).

### Schedule attachments

A schedule can carry files, the way a task carries its uploads
(`app/schedule_attachments.py`). Every way in stages the file first — the
form (`POST /api/schedule-attachments/staged`), a chat draft (`files`), an
outside agent (`create_schedule` / `update_schedule` `attachments` /
`attachment_uploads` over `/api/mcp`) — and saving the schedule names the
staged ids, attached in the same commit (`ScheduleAttachment`, files under
`data/schedule-attachments/<schedule id>/`). `build_system_extra` gives each
run (planner and per-store runs included) its own copy in `uploads/` plus a
`TaskAttachment` row before the prompt lists the uploads — exactly what a
create-time upload gets — once per run, however many turns it takes.

### Cross-run state (watermark / cursor)

Each run of a schedule is a fresh task — sibling runs share only `schedule_id`, not prompt history. To let cursor-style workflows ("read emails since last run", "process orders newer than last id") resume cleanly, scheduled tasks get two MCP tools backed by the `schedule_state` table:

- `vibe_seller_get_schedule_state(key)` — read the value a prior run persisted under `key`; returns `null` on the first run.
- `vibe_seller_set_schedule_state(key, value)` — upsert the cursor for the next run.

The agent never sees or passes `schedule_id`. The server resolves scope from the calling task (`task.schedule_id`) and returns 400 on non-scheduled tasks. Routes: `GET`/`PUT /api/tasks/{task_id}/schedule-state/{key}`. The PUT uses SQLite `INSERT ON CONFLICT DO UPDATE` so concurrent manual triggers don't race the PK insert.

**Typed keys.** Most keys are opaque strings, but a few are typed to protect agents from their own SQL-formatting mistakes. Today the only typed key is `email_watermark`, which must be a unix epoch seconds integer as a string (regex `^[0-9]{1,15}$`) — **ISO timestamps are rejected**. This avoids a real failure mode: agents wrote ISO watermarks like `'2026-04-17T13:50:57.009101+00:00'`, then truncated them to `'2026-04-17T13:50:57'` when pasting into a `WHERE date > ...` clause; under SQLite's lex comparison the original email date still counted as "greater than" the truncated watermark and re-appeared on the next run. Agents using `email_watermark` are told to query with `WHERE CAST(strftime('%s', date) AS INTEGER) > <value>`. The typed-value map lives in `_TYPED_VALUE_PATTERNS` in `app/routers/tasks.py`.

One prompt injection glues this to the LLM: `app/prompts/scheduled_pretask.md`, added by `_build_system_extra()` when `task.schedule_id` is set (skipped for catalog-sync runs and the ads workspace's `_ads_plans` tasks, which keep no cursor). It tells the agent to load its cursor with `get_schedule_state` before working and to persist the highest cursor it fully processed with `set_schedule_state` before finishing. A store task's copy also carries `scheduled_store_mail.md` — the `vibe_seller_get_new_emails` sweep that applies the `email_watermark` cursor — since that tool reads a store's mailboxes and is offered only there.

Independent from (and complementary to) the coarse `Previous run completed at …` line in `_build_system_context` — that's an automatic default, the watermark tools are precise and agent-controlled.

## Task Queue Scheduler

Concurrent per-store execution with session-aware scheduling in `app/scheduler/task_queue.py`. Tasks run concurrently by default; only queued when they share the same platform but target different countries (Ziniao country-switch constraint).

| Situation | Decision |
|-----------|----------|
| No running tasks for store | `RUN` — start browser, dispatch |
| Session running, same platform+country | `RUN_IN_NEW_TAB` — parallel in existing session |
| Different platform/country | `QUEUE` — wait for current session to finish |

- Concurrent by default: tasks only queue when same platform + different country (Ziniao country-switch); once blocked, subsequent same-platform tasks for that store wait
- Background `_tick()` loop checks queues every time a task completes or a new task is submitted
- Thread-safe via `asyncio.Lock`
- Recovers queued tasks on restart by scanning DB for pending/queued tasks
- A task a restart cut fails as `server_restart`, or completes when its deliverable was already accepted (`mark_cut_by_restart`, `app/task_outcome.py`). A graceful stop records this before it stops the agents (`stop_agents_for_shutdown`), so no run's own finalizer reads the stop as an agent error. It closes agent-slot admission first (`ResizableLimiter.close`), so the slots the stops free start no waiting run mid-shutdown; those stay queued for boot recovery. Boot recovery decides the same way for what a crash left running.

## Task deletion + auto-cleanup

Two paths share one helper, `app/task_delete.py`:

- **Manual**: `DELETE /api/tasks/{id}` (Delete button in the task detail header). Cascade-deletes the entire subtree — children, grandchildren, dependent rows in `task_messages` / `task_attachments`, the on-disk workspace at `~/.vibe-seller/tasks/{id}/`, and Claude Code's transcripts and task list for it (`<config>/projects/<sanitized task cwd>/`, `<config>/tasks/vibe-<id8>/`, in every config dir a profile may use — `app/workspace/task_transcripts.py`). Best-effort stops any agent first. Returns 409 if any task in the subtree is `designing` / `running` (caller must Stop first). The frontend confirm warns when sub-tasks exist (`tasks.deleteConfirmCascade`). The Delete button is hidden for `is_plan_only` tasks (the frozen plan author of a Schedule — its plan lives on `Schedule.plan` and would orphan the schedule's history).
- **Automatic**: APScheduler cron job `task_cleanup` registered in `app/scheduler/cron.py`, fires daily at 03:30 server-local. Reads `AppSettings.task_retention_days` (default 30; 0 keeps tasks forever). Deletes tasks where:
  - status is `completed` or `failed`,
  - `updated_at` is older than the retention window,
  - `is_plan_only` is `false`, **and**
  - the task is a leaf (no other task points at it via `parent_task_id`).
  Parent rows of fanout / scheduled runs stay around so the user can still see the run summary; only leaves get reaped. The job is hidden — it never inserts a `Schedule` row, so it doesn't appear in the Schedules UI.
  The same run also removes **orphan task folders**: directories under `tasks/` that no `tasks` row owns, when the newest mtime inside is older than the retention window. They are removed with `remove_task_workspace`, never a bare `rmtree`.
  Every run, whatever the task retention, also deletes **run data** untouched past its window (see [workspace.md § Run Data](workspace.md#run-data-store-data)) and the **transcripts of tasks that no longer exist** — ours only (`<home>/tasks/<uuid>`, `vibe-<8 hex>`), and only once a day old so a task created during the sweep is never taken for a deleted one.
  **Boot catch-up**: the 03:30 trigger has no catch-up, so a machine that is off at 03:30 would never clean. A few minutes after boot, `boot_catchup` runs the job once when the last successful run (`AppSettings` key `task_cleanup_last_run`) is over 24 h old or missing.

The retention setting is configured in **Settings → AI Agent → Auto-delete old tasks**. UI input is clamped to `[0, 3650]`; `PUT /api/settings` enforces the same range (out-of-range values are clamped, non-integers are silently dropped).

Tests: `tests/unit/test_routers/test_tasks_delete.py` covers the endpoint + cascade behavior; `tests/unit/test_task_cleanup.py` covers the scheduler job (retention, leaf-only, `is_plan_only` skip, workspace dir removal, orphan folders, boot catch-up, run-data window, transcripts); `tests/unit/test_run_data_cleanup.py` and `tests/unit/test_task_transcripts.py` cover the two sweeps; `tests/e2e/test_run_data_reuse_e2e.py` has a real agent rely on old run data and checks the sweep keeps exactly that; `tests/workflow/test_wf_task_retention.py` covers the settings CRUD.

## Frontend Task Detail UI

The task detail panel uses a conversation-first layout rendered by `ConversationStream`:

- **PlanCard**: Renders the captured execution plan as markdown (`react-markdown` + `@tailwindcss/typography`) at the top of the stream
- **ExecutionSeparator**: Visual divider marking the boundary between the planning phase and execution messages
- **MessageBubble**: Each agent or user message rendered in sequence below the separator
- **Chat input**: Unified input at the bottom — used to send feedback during `planned` status (triggers plan revision) and to send messages to the running agent
- **Progress**: Todo items with progress bar (persisted, survives page refresh)
- **Profile selector**: Compact inline dropdown with icon
- Translations: use "AI" not "智能体" for agent references
