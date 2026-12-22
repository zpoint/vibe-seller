# Subsystem Details

> Deep-dive architecture for cross-cutting subsystems. See also [DESIGN.md](https://github.com/zpoint/vibe-seller/blob/main/DESIGN.md#subsystem-details).
>
> User guide: [Schedules](schedules.md), [Email](email.md), [Stores & Browsers](stores.md)

## All-Stores Scheduling

Cross-store scheduling. Three recurring task patterns:

| Pattern | Store binding | `phase_mode` | Tab | Example |
|---------|--------------|--------------|-----|---------|
| **Store-specific** | One store (`store_id` set) | forced `single` | Scheduled | "Check Store A listings daily" |
| **All-stores (fan-out)** | All stores (`store_id=NULL`) | `fanout` | Scheduled | "Check inactive listings for every store" |
| **All-stores (single)** | All stores (`store_id=NULL`) | `single` | Scheduled | "Poll shared IMAP mailbox every 5 min" |

- **Fan-out** / **single** / **two-phase runners**: `app/scheduler/fanout.py` — the `Schedule.phase_mode` column controls orchestration for all-stores schedules. The choice is made at APScheduler registration time in `cron.add_schedule_job()`:
  - `phase_mode='fanout'`: `_run_fanout_job` creates one per-store task fired in parallel, no prerequisite.
  - `phase_mode='single'` (the default when a client sends none): `_run_single_job` creates exactly one `store_id=None` task per tick. Intended for shared work (IMAP sweeps, account health checks, housekeeping) where per-store fanout is wasteful or semantically wrong.
  - `phase_mode='two_phase'` (system-only, currently only the catalog-sync schedule; never client-selectable): Phase 1 creates a single no-store prerequisite task (e.g. global L2 catalog) and awaits completion, then Phase 2 fans out one per-store task (e.g. L3 catalogs).
- **Finalize / parent-reduce step** (the *join*, mirror of two_phase's prerequisite): an all-stores fanout schedule may set `Schedule.finalize_description`. When set, `app/scheduler/finalize_reaper.py` (a periodic single-writer reaper, mirrors `plan_reaper`/`stall_reaper`) fires **one** no-store task (`Task.is_finalize=True`) after **every** per-store child of a batch is terminal — handing it a `batch_results.json` (per child: status, result, error, store_slug, task_dir). The framework decides nothing past fire-once-after-all-terminal; the prompt (`finalize_description`) drives retry/summarize/publish. It's agent-authored at plan time via the `vibe_seller_register_finalize` MCP tool and shown in the plan-review panel. `finalize_description` is only valid for all-stores fanout schedules (create/update + the MCP endpoint reject it otherwise). `is_finalize` (not "store_id IS NULL") disambiguates the finalize task from a two_phase L2 prereq task, which is also no-store.
- **One store at a time** (`Schedule.fanout_serial`, opt-in, all-stores fanout only): a batch's per-store children run one after another, in creation (store) order, instead of all at once. A cron time cannot stagger a fanout, and every store shares one anti-detect client, so two stores driving the same portal in the same instant starve each other at the launch lock. `TaskQueueScheduler._serial_sibling_ahead` holds a child while **any** sibling is RUNNING/DESIGNING (or dispatched and not yet RUNNING) — earlier or later, so a child that comes back after a wake or a retry waits for the one running — or while an **earlier** sibling is still PENDING/QUEUED/PLANNED. FAILED and WAITING release the line (a child asking the user a question may wait a month and holds no agent). The gate is derived from the batch's rows on every tick, so a restart needs no recovery. Create/update reject it with 400 on store-bound and single-phase schedules, where it would silently do nothing; the create and edit modals offer it ("Run in order", under Advanced) only once "One task for each store" is ticked.
- **Mode resolution on create**: store-bound → forced `single`; else client-supplied value (rejects `two_phase`); else `single`. The create form sends `single` unless "One task for each store" is ticked under Advanced. `phase_mode` and `store_id` are immutable after creation — `ScheduleUpdate` uses `extra='forbid'` so mutation attempts return 422.
- **No-store tasks**: `store_id=None`. They go through `TaskQueueScheduler` but bypass the *per-store* browser config, session tracking, and store CDP proxy. L2 catalog tasks are pure file operations; general orchestrator tasks additionally get the store-less `web` browser wrapper (`bin/_web`, lazy-started) for neutral public web work — see [docs/browser.md](browser.md#store-less-web-browser).
- **Task grouping**: `Task.batch_id` UUID groups tasks from same fan-out trigger
- **Auto vs review**: a schedule is **auto** by default (each fire runs its prompt). With plan review on (`plan_mode=True`), a dedicated `is_plan_only` Task writes a plan, the owner approves it, and every fire copies the APPROVED plan into its child task and skips the design phase. See [Plan review lifecycle](#plan-at-creation-lifecycle) below.
- **Unattended runs never wait on a person** (`app/ai/question_policy.py`). Every child a schedule fires (auto or review; store-bound, `single`, `fanout`, `two_phase`, a finalize step) has `schedule_id` set and nobody at the screen:
  - **Questions:** its `AskUserQuestion` is denied at once with `UNATTENDED_QUESTION_DENY`. The agent decides itself (the recommended option, the safest one when unsure, or skips the step) and lists each open question in its result. Transcript `agent_event` `question_declined`; telemetry `agent_question_declined`.
  - **Other waits on a person:** it never enters WAITING with `check_strategy: manual` (an agent-signalled wait-condition, incomplete todos, a prose question); it completes with its result. Waits on outside events, such as `check_strategy: email`, still park.
  - **Exempt:** a review schedule's planner (`is_plan_only`), whose owner reviews the plan. Its questions are asked and shown in the top attention banner, bounded by `VIBE_QUESTION_ANSWER_TIMEOUT_S` ([tasks.md § WAITING with a pending question](tasks.md#waiting-with-a-pending-question)).
- **No new task status**: fan-out tasks use standard lifecycle (pending → queued → designing → planned → running → completed/failed)
- **Session reuse**: existing per-store task queue serializes fan-out tasks; browser session persists between queued tasks
- **Frontend**: the schedule list is scoped exactly like the onetime task list — a store scope shows only that store's schedules, the all-stores scope only its own (no-store) ones; child tasks grouped by store (collapsed by default)
- **Task archiving**: terminal tasks (completed/failed) >7 days hidden by default, toggle to show
- **Timezone resolution**: every schedule stores an IANA `timezone` column. When a client omits `timezone` on create, the router resolves it in order: (1) explicit `body.timezone`, (2) `AppSettings['default_schedule_timezone']`, (3) `get_server_timezone()` in `app/scheduler/cron.py` (wraps `tzlocal.get_localzone_name()`, UTC on failure). `build_trigger()` feeds the stored string into `ZoneInfo` so APScheduler fires in that zone. PUT `/api/schedules/:id` re-registers the APScheduler job so timezone edits take effect immediately.

## Schedule AI profile resolution

Every schedule carries `Schedule.ai_profile_id` with two meanings: `'default'`/NULL = **inherit** (follow the owner's current `User.default_profile_id`), any concrete value = **explicit pin** (always that profile). `resolve_schedule_profile()` (`app/ai/profiles.py`) runs **live at every fire** — cron (`scheduler/cron.py`), all-stores fan-out (`scheduler/fanout.py`), and finalize (`scheduler/finalize_reaper.py`) — and the resolved id is stamped onto the fired `Task.ai_profile_id` as the run's receipt. Switching the default profile therefore moves every unpinned schedule on its next fire with no schedule edits; pinned schedules are immune by design.

**Opt-in sync on default change**: the per-user pref `User.sync_profile_to_schedules` (default off, toggle in Settings → AI profiles) makes `PATCH /api/profiles/{id}/set-default` additionally re-pin the caller's own schedules that hold a *concrete* `ai_profile_id` to the new default (`UPDATE ... WHERE created_by = me AND ai_profile_id NOT IN (NULL, 'default')`). Inherit rows and other users' schedules are untouched; the endpoint response reports how many rows moved in `schedules_synced`.

## Plan-at-creation lifecycle

(Anchor kept for old links — this is the **plan review** lifecycle.)

A schedule runs in one of two modes, chosen by its owner (the form's
Auto / Review switch — the same `ModeSwitch` as a task's footer —
`plan_mode` in the API, `review_plan` over MCP):

- **Auto** (`plan_mode=False`, the default for every new schedule):
  each fire runs the schedule's prompt directly. No plan, no review;
  `plan_status` stays `none`.
- **Review** (`plan_mode=True`): a plan-only Task writes a plan, the
  schedule **waits for a human to approve it** (the web UI, or an
  external agent acting for the owner over `/api/mcp`), and every fire
  runs the approved plan. The server never approves a plan itself, and
  the wait never expires. Waiting holds no agent slot: the planner has
  ended once it proposed. (A task's own plan waiting for Confirm is the
  bounded one — `VIBE_PLAN_REVIEW_TIMEOUT_S`, see "What holds an agent
  slot" below.)

`PlanStatus` (`app/plan_states.py`) tracks a review schedule:

```
 create(review) / prompt edit / review on / replan / request changes
                     │
                     ▼
   planning ──(planner calls ExitPlanMode)──▶ pending_approval
     │  ▲                                        │        │
     │  └──── request changes (feedback) ────────┘        │ approve
     │ planner failed / died                              ▼
     ▼                                                  ready  ──▶ fires
   failed ──(replan)──▶ planning
```

| Status | Meaning | Fires? |
|---|---|---|
| `none` | Auto schedule (no plan) — or a review schedule with no approved plan (re-plan) | auto: yes; review: no |
| `planning` | An `is_plan_only` Task is writing a plan | only an earlier approved plan |
| `pending_approval` | `proposed_plan` waits for the owner; costs nothing, never expires | only an earlier approved plan |
| `ready` | `plan` is the approved plan | yes |
| `failed` | Planner failed or its agent died — `plan_error_code` says why (`planner_died`, `server_restart`, `stopped`, `no_plan`, `start_failed`, `other`; the UI translates it), `plan_error` keeps the detail | only an earlier approved plan |

A planner turn that ends without calling ExitPlanMode has written a plan
draft, not a plan. It is asked once, in the same session, to submit the
plan through ExitPlanMode (`app/ai/claude_backend_turns.py`,
`PLAN_NUDGE`); only a second turn without one ends the session, and the
run fails as `plan_not_delivered` (`failed` / `no_plan` here). An error
result is never nudged. The same holds for any plan-mode task.

An ExitPlanMode that carries no plan text (Claude Code reads the plan
from the session's plan file into `input['plan']`; with no file written
the call can arrive with only `allowedPrompts`) is the same missing plan,
and it is never saved or proposed (`app/ai/empty_plan.py`;
`task_status_cas.save_agent_plan` also refuses a blank plan). It shares
the one round above: the first such call is denied naming what is
missing; after that the planner is told to stop and the run fails the
same way. An executing task's empty re-plan keeps its approved plan.

Columns: `plan` = the approved plan (the only text a fire copies);
`proposed_plan` = the plan awaiting approval; `plan_feedback` = the
owner's requested changes, handed to the next planner;
`plan_version` = the optimistic-lock token (bumped on every proposal and
every approval).

### Fire-gate

One rule, `app/plan_states.py:schedule_fires`, used by
`app/scheduler/cron.py:_run_task_job`,
`app/scheduler/fanout.py:run_fanout_job` / `run_single_job`, manual
`POST /api/schedules/{id}/trigger` / `/resume` (409 with the reason) and
the MCP lifecycle block:

```
fires iff  is_system OR plan_mode == False
           OR (plan is set AND plan_status != none)
```

So an approved plan **keeps firing while a revision is planned, waits
for approval, or fails** — asking for changes never silently stops a
working schedule. A prompt edit clears the approved plan (it answered
the old prompt), so nothing fires until the new plan is approved. The
fire reads the mode and plan from the row at fire time
(`plan_states.fire_plan`), never from the APScheduler job's frozen
kwargs. Skipped fires emit a `schedule_skipped` SSE event.

### Cancel-forward on next fire

If a prior run for `(schedule, store)` is still in `waiting` when the
next fire lands, the scheduler **cancels** the waiter (FAILED with
`error_category='superseded_by_next_fire'`) and emits
`schedule_waiting_cancelled` before creating the new run. Silently
skipping would stall a daily schedule for up to 30 days on one
forgotten user question.

### Plan-only Task flow

A plan-only Task (`Task.is_plan_only=True`) writes the plan and ends
without executing: `designing` → `completed`. Its ExitPlanMode is
accepted at the agent level
(`plan_states.plan_auto_accepted` — the one rule for every launch path),
so saving the plan keeps the task's status (`planned` means a person has
a plan to review in the task). That acceptance is only the
**hand-off**: `record_plan_proposal`
(`app/schedule_plan_review.py`, called by the hook and by the test
FakeAgent) runs one transaction:

1. Compare-and-swap on `current_planning_task_id == task.id`: only the
   schedule's CURRENT planner proposes (an edit that started a newer
   one wins; the superseded task ends FAILED/`superseded_by_edit`).
2. `proposed_plan = <plan>`, `plan_status='pending_approval'`,
   `plan_version += 1`. The approved `plan` is untouched.
3. Task → COMPLETED; the hook answers `deny` and stops the session —
   the agent slot is free while the owner takes their time. An
   ExitPlanMode the agent sends after that deny (it may read the deny as
   "revise the plan") is denied too and changes nothing: an agent's plan
   save is a compare-and-set that applies only from
   `AGENT_PLAN_SOURCES` (`task_status_cas.save_agent_plan`: a
   `transition_if` to `planned` for a plan that waits for approval, a
   conditional UPDATE that keeps the status for one accepted at once),
   so the planner stays COMPLETED and the proposal it made stays the one
   awaiting approval.
4. Emits `schedule_plan_pending_approval` after commit.

A task of a review schedule that ends up planning for itself (a retry
or follow-up with no approved plan to copy) is NOT auto-accepted — it
waits for a human like any plan-mode task. Retrying a fire of a review
schedule with no approved plan is refused (409); retrying a planner
re-attaches it as the current planner.

### Approve / request changes

`app/routers/schedule_review.py` (registered before the schedules
router so `GET /attention` is not shadowed):

- `POST /api/schedules/{id}/plan/approve {plan_version?}` — 409 unless
  `pending_approval`, 412 if the version moved; compare-and-swap
  `proposed_plan → plan`, `ready`. Emits `schedule_plan_ready`.
- `POST /api/schedules/{id}/plan/request-changes {feedback, plan_version?}`
  — on `pending_approval` or `ready`; stores the feedback and spawns a
  planner whose prompt carries the previous plan + the feedback.
- `GET /api/schedules/attention` — plans awaiting approval, and planners
  waiting on an answer to a question (two of the kinds the web UI's ONE
  top bar shows — after tasks waiting for a reply, see
  [tasks.md](tasks.md); answers come before approvals).

The decision routes refuse the `ai_bot` user (every in-task credential
resolves to it), so a task can never approve the plan it runs under;
an external agent with the owner's `vst_` token decides through the MCP
tool `review_schedule_plan`. Switching review OFF is refused to
`ai_bot` too.

### Edits

`PUT /api/schedules/{id}`:

- `plan_mode` switches review: **on** → a planner starts, nothing fires
  until a plan is approved; **off** → planner aborted, plan / proposal /
  feedback dropped, `plan_status='none'`, fires run the prompt.
- Prompt change on a review schedule → abort the in-flight planner
  (FAIL with `superseded_by_edit`), drop the approved plan and any
  proposal, spawn a new planner — in the same commit as the edit.
- `plan_version` (If-Match) applies only to edits that change the plan
  (prompt / review mode); a title or time edit never 412s.
- `description` changes are normalized (strip + collapse whitespace).

### `/replan` (idempotent)

`POST /api/schedules/{id}/replan` spawns a new plan-only Task (after a
failure, or to start over). If a non-terminal planning Task already
exists, it returns the current response without spawning a duplicate.
Auto schedules return 400.

### Plan reaper

`app/scheduler/plan_reaper.py:reap_stuck_planning_tasks` decides about
each `planning` schedule's planner by whether anything can still
advance it — never by elapsed time:

- PENDING / QUEUED (waiting for a slot — orphans are re-queued by
  `queue_reconciler`) and WAITING (a question) are never touched;
  `pending_approval` is not even in scope.
- Alive = held by its launcher (`task_owners.is_held`), between `run()`
  and process spawn (`agent_manager.is_launching`), or a live process
  within `stall_reaper`'s stream-silence bound
  (`stall_reaper.agent_cannot_progress`, the same verdict as for
  running tasks).
- Dead (no live agent and the row older than the 3-min hand-over grace)
  → Task FAILED `planner_died`, `plan_status='failed'` with a
  plain-language `plan_error`; emits `schedule_plan_failed`.
- A DESIGNING or PLANNED planner with a saved plan and no live agent
  (it died between saving the plan and the hand-off) → its plan becomes
  the proposal, not a failure. A server stop or restart in that window
  marks the planner COMPLETED, not `server_restart`
  (`task_outcome.mark_cut_by_restart`), so the next bullet proposes it.
  Boot recovery (`task_queue._recover_from_db`) never re-queues a
  plan-only PLANNED task — it would EXECUTE it.
- COMPLETED with a plan → proposal; COMPLETED without / FAILED →
  `failed` with the reason.

### Migration

`app/schedule_review_migration.py` runs once from `init_db` (marker
`AppSettings['schedules_plan_review_optin']`): every non-system
schedule that predates the choice (all were forced into plan mode)
becomes auto — plan artefacts dropped, in-flight planners failed in the
same transaction. `is_active` is untouched.

### Key file map

| Component | File |
|---|---|
| Plan states, fire gate, auto-accept rule | `app/plan_states.py` |
| Proposal / approval writes (CAS) | `app/schedule_plan_review.py` |
| Approve / request-changes / attention routes | `app/routers/schedule_review.py` |
| Schedule model (plan columns) | `app/models/schedule.py` |
| Router endpoints (create/update/replan/trigger/resume) | `app/routers/schedules.py`, `app/routers/schedule_planning.py` |
| Fire-gate + cancel-forward | `app/scheduler/cron.py`, `app/scheduler/fanout.py` |
| ExitPlanMode hand-off | `app/ai/claude_backend_hooks.py:_commit_plan_proposal` |
| Reaper | `app/scheduler/plan_reaper.py` |
| One-time migration | `app/schedule_review_migration.py` |
| MCP tools | `app/agent_mcp/tools_schedules.py`, `app/agent_mcp/tools_schedule_review.py` |
| Prompt block for plan-only tasks | `app/task_runner.py:build_system_extra` |

## Skill Prerequisite Hints

Skills can declare `requires: [<prereq-skill-name>]` in their YAML frontmatter. It is a hint, not a gate: when `Skill(<dependent>)` is called before `<prereq>` was loaded in the session, the PreToolUse hook allows the call and attaches `additionalContext` telling the agent to load the prerequisite with the Skill tool too.

### Why

Several skills are layered: e.g. `noon-ads` needs `noon-shared`'s login flow and URL map before any ad work makes sense. The frontmatter names the layering once; the hint reminds an agent that skipped the prerequisite, without blocking the skill it asked for.

Each e-commerce platform ships as one such family: `amazon-shared` + `amazon-{ads,listing}`, `noon-shared` + `noon-{ads,…}`, and — for Taobao/Tmall — `qianniu-shared` + `qianniu-{listing,ads}`. Qianniu differs from the Amazon/Noon (Ziniao) families in its browser layer: it runs on the **chrome** backend with a **human-in-the-loop login** (QR scan or slider-captcha + SMS — no auto-captcha), a wrong-account hard gate, and a promo/公告 popup-close loop; its exports are GB18030-encoded CSV. All writes (Excel `批量导入`, ad-plan changes) are surfaced for human review, never auto-executed.

### Frontmatter format

```yaml
---
name: noon-ads
description: "Noon Ad Manager — campaigns, tuning audits, ..."
requires: [noon-shared]
---
```

Only the inline-list form is parsed (`parse_skill_requires` in `app/ai/claude_backend_utils.py`). Multiple prereqs are allowed: `requires: [a, b]`. Skills with no `requires:` (and unknown skills not shipped by us) pass through unchanged.

### Hook flow

```
Skill(noon-ads) tool_use
        ↓
Claude Code → control_request hook_callback (PreToolUse, tool_name="Skill")
        ↓
_handle_hook_callback (claude_backend_hooks.py)
        ↓
check_skill_prereqs("noon-ads")  (claude_backend_utils.py):
   • find_skill_md(workspace, "noon-ads") → task_dir/.claude/skills/noon-ads/SKILL.md
   • parse_skill_requires() → ["noon-shared"]
   • missing = [r for r in requires if r not in loaded_skills]
        ↓
allow, with additionalContext "Skill 'noon-ads' builds on noon-shared; load it
with the Skill tool too." when anything is missing; then
self._loaded_skills.add("noon-ads")
```

### One load path: the Skill tool

A skill is loaded — added to `_loaded_skills`, durably bound via `record_skill_load`, and its `gates:` armed — **only** by a `Skill(<name>)` call, the same single path Claude Code itself uses (`addInvokedSkill` / `registerSkillHooks`). Reading a SKILL.md as a file (`Read`, `cat`, `sed -n`, …) loads nothing; the hook allows it and, if the skill isn't loaded, attaches `additionalContext` saying that a lookup can carry on but following the procedure needs `Skill(<name>)` (`skill_gate_utils.unloaded_skill_read_hint`). Reads used to bind too, and that guess bound the wrong gates: an ad audit `sed`-ed 22 lines of review-collect for a metadata shape, review-collect's gate refused the ad report, and the run went collecting product reviews.

### Per-session state

`self._loaded_skills: set[str]` lives on `AgentSession`. It resets when the session resets (e.g. a fresh restart of a failed task) — which is correct, because the restarted agent's context window doesn't have the prior skill body. The hint then fires again against the fresh session.

### Key files

| Concern | File |
|---|---|
| Frontmatter `requires:` parser | `app/ai/claude_backend_utils.py:parse_skill_requires` |
| SKILL.md path resolver (task workspace → global fallback) | `app/ai/claude_backend_utils.py:find_skill_md` |
| Hint builder | `app/ai/claude_backend_utils.py:check_skill_prereqs` (called from `claude_backend_hooks.py:_check_skill_prereqs`) |
| Per-session loaded set | `app/ai/claude_backend.py:AgentSession._loaded_skills` |
| E2E: the hint leads the agent to load the prerequisite | `tests/e2e/test_skill_prereq_hook.py` |

## Email System

Persistent per-account email storage with background sync and SMTP send capability.

- **EmailAccount model**: Stores IMAP + SMTP credentials with Fernet-encrypted passwords (key from `JWT_SECRET` via SHA-256). SMTP columns: `smtp_host`, `smtp_port`, `smtp_use_tls`
- **StoreEmailLink**: Many-to-many junction linking email accounts to stores
- **Per-account SQLite DBs**: Each email account gets its own SQLite database at `~/.vibe-seller/data/email_dbs/email_{account_id}.db` (managed by `app/email/db.py`). Stores messages with full headers, body, and metadata
- **Background sync**: `app/scheduler/email_sync.py` syncs all accounts every 5 minutes (concurrent with semaphore to limit load). Every sync, scheduled or "sync now", goes through `sync_and_record`, which stores the outcome on the account: `sync_error` while it fails, cleared by the next success, which also stamps `synced_at`. Saving the account's settings clears the error too
- **IMAP opener**: `app/email/imap.py` — every IMAP session (the poller's and the binding test's) goes through `open_mailbox`: connect, LOGIN, then RFC 2971 `ID` once when the server advertises it (NetEase refuses every EXAMINE with "Unsafe Login" until the client identifies itself). A refused INBOX is a sync error recorded in `sync_error`, never a silent "0 new mails" — `IMAPRefusedError` carries the server's own text, which reaches the task sync route's 502 detail and `read_problem`. A refused non-INBOX folder (e.g. Sent) is logged at WARNING with the server's text and skipped.
- **Auto-discovery**: `app/channels/email_discovery.py` provides both IMAP and SMTP auto-discovery (`discover_servers`): a table for providers' own domains (163, Gmail, QQ, Outlook, Yahoo…), then the domain's MX record for company mailboxes on Tencent Exmail, Alibaba Mail, NetEase or Google Workspace, then the guess `imap.<domain>`. The MX lookup blocks (3 s at most), so callers run it in a thread; pytest stubs it (`tests/conftest.py`)
- **SMTP send**: `app/email/sender.py` — send emails via SMTP. It opens a connection only when `app.email.access.send_problem` is `None` (sending not turned off, an outgoing server set up). Exposed via `POST /api/email-accounts/{id}/send` and, for a task, `POST /api/tasks/{id}/mailboxes/send`
- **What a task may do with each mailbox**: `app/email/access.py` decides it in one place. A store task uses only its store's mailboxes; a task with no store uses every mailbox. Each mailbox can or cannot read (`read_problem`: its sync is failing) and send (`send_problem`: sending turned off, or no outgoing server), and every answer says what the user changes in Settings → Email. The in-task tools (`app/routers/task_mailboxes.py`), the send gate and the prompt's one email line all report that answer.
- **Agent access**: Agents query emails via `sqlite3` CLI against the local DB files. MCP tools: `vibe_seller_email_info` (the task's mailboxes, what each can do, DB paths and schema); `vibe_seller_send_email` and `vibe_seller_sync_email_now` (only the task's mailboxes; a refusal says why); `vibe_seller_get_new_emails` (the scheduled sweep, which also reports a mailbox whose sync is failing). The prompt carries one line per store (see docs/tasks.md § Agent Context Injection)
- **Waiting task checker**: Queries the local SQLite DB for keyword matches instead of live IMAP polling

## Chrome Persistent Profiles & Bookmarks

- **Persistent profiles**: Managed by the browser-use (0.13 `browser_harness`) daemon per session. Chrome stores use the `BU_NAME={slug}` env var (0.13; was `--session {slug}`) for profile isolation. Cookies, localStorage, and login sessions survive across tasks.
- **Ziniao aux sessions**: Ziniao stores also get an auxiliary Chrome session (`{slug}-aux`) for non-seller-center URLs (Google, logistics sites, etc.). The aux session starts lazily on first use — zero overhead if unused.
- **Proxy config**: Only relevant for Chrome stores in UI.
- **Bookmarks**: `read_bookmarks(slug)` reads `Default/Bookmarks` JSON from the profile dir. Auto-injected into agent context when knowledge files are sparse.

## Browser & Task Concurrency

**Concurrent per-store execution**: Multiple tasks for the same store can run concurrently (up to the proxy's `max_clients` connection limit, default 16 per CDPMuxProxy instance) when they share the same platform/country.

The `CDPMuxProxy` provides per-task isolation within a single browser session via request ID rewriting and session-based event routing. Tasks that share the same platform but target different countries are queued since Ziniao needs to switch country; all other combinations run concurrently.

**What holds an agent slot**: an agent that can make progress. A slot (`MAX_AGENT_CONCURRENCY`, Settings → max agent concurrency) is taken when the agent launches and given back when its process exits. A wait on a person is bounded: an `AskUserQuestion` left unanswered for `VIBE_QUESTION_ANSWER_TIMEOUT_S` stops the agent and parks the task in WAITING, and that frees the slot; a plan left unreviewed for `VIBE_PLAN_REVIEW_TIMEOUT_S` stops the agent the same way, the task staying PLANNED until Confirm resumes it. A follow-up on a finished task waits **QUEUED** until it has a slot (carrying its message as a wake, so a restart that finds it queued still delivers it), and only then shows RUNNING. Launches of one task never overlap: a second launch waits until the first has spawned or given up, and a launch stopped before its agent started removes only a workspace it created. See [tasks.md § WAITING with a pending question](tasks.md#waiting-with-a-pending-question).

**Dispatch**: All store-task launch paths (create, retry, continue, execute-plan) route through `_schedule_or_run()` which submits to `TaskQueueScheduler` when it's running.  No-store tasks launch directly.  The scheduler uses `can_schedule()` to gate by platform/country compatibility (`RUN`, `RUN_IN_NEW_TAB`, or `QUEUE`).

**Per-task daemon sessions**: Each task gets its own browser-use daemon session, named via the `BU_NAME` env var (0.13): `{slug}-{VIBE_TASK_ID[:8]}`. CDPMuxProxy is the primary isolation mechanism — each task connects with a unique client ID (`/client-{task_id}`, injected as `BU_CDP_WS`) and receives isolated CDP sessions via request ID rewriting and session-based event routing. The wrapper validates the session name via regex (`^{slug}(-aux|(-{8hex})?(-w{N})?)$`).

**Parallel workers within one task**: a task's *subagents* share its process and therefore its `VIBE_TASK_ID`, so two of them driving the browser at once would land on one daemon and one tab. `browser-use --worker N` gives each concurrent driver its own daemon (`{slug}-{task[:8]}-wN`) and its own mux client (`client-{task}-wN`) on the same logged-in browser. The bound is `VIBE_BROWSER_WORKER_SLOTS` (default 3, `0` disables); the parent agent assigns the numbers. See [browser.md § Parallel workers](browser.md#parallel-workers--browser-use---worker-n).

> **These bounds multiply.** One store's proxy serves
> `MAX_AGENT_CONCURRENCY × (1 + VIBE_BROWSER_WORKER_SLOTS) + 1 aux` clients
> — 9 at the defaults, against a cap of 16. `max_agent_concurrency` is
> user-settable up to 10 from Settings, and nothing recomputes the cap, so
> a high setting combined with worker slots can exhaust it on a single
> store and get clients refused with close code 4029.

**Ziniao guard (account conflict)**: Only one Ziniao account can be active per machine (one Ziniao process). Multiple *profiles* (different `browserOauth`) on the same account work fine — each gets a unique `debuggingPort` and CDP proxy. But if store A uses Ziniao account #1 and store B uses account #2, store B's task will fail with a clear error: "Store(s) [Store A] are using a different Ziniao account. Stop the browser session first." Chrome stores have no such account restriction (but still use CDPMuxProxy for shared browser and cookie persistence).

**Ziniao dual-browser**: Ziniao stores get dual-session support in their wrapper — a main session (`{slug}`, routed via CDP proxy to Ziniao) and an aux session (`{slug}-aux`, Chrome for non-seller-center URLs). The agent uses AI judgment to route: seller center → Ziniao session, everything else → Chrome aux session. Routing rules defined in `app/prompts/dual_browser.md`. Users can override via `stores/{slug}/browser-routing.md`.

## Central sync scheduler (app/sync)

Every periodic "ask the network / re-read the world" job runs through
one object: skills, knowledge, the ads skill bundle, the provider-preset
catalog, the image-model catalog (`vision_catalog` — runs only when a
kie.ai key is configured; see [vision.md](vision.md#kept-current-by-the-vision_catalog-sync-job)),
the per-token price catalog (`model_pricing` — see below), the
connected workplace CLIs (`workplace_clis` — see
[workspace.md § Workplace CLIs](workspace.md#workplace-clis-wecom--feishu--dingtalk--google-workspace)) (email and the browser daemon reaper are on their way in). It
exists because the same question used to be answered four different
ways — a cooldown file per module, a `while True: sleep()` loop, an extra
APScheduler job, fire-and-forget tasks at boot and at every task launch —
and two of those forgot to record a probe that found nothing, so after
24 h every task launch re-polled GitHub.

- **One registration list** — `app/sync/jobs.py`. Plugins add jobs
  through `plugin_ctx.register_sync_job`.
- **One state table** — `sync_state` (`last_run_at`, `last_ok_at`,
  `version`, `etag`, `status`, `error`, `needs_restart`, `detail`).
  `updated` AND `unchanged` move `last_ok_at`; `skipped`/`failed` do not.
  A boot-time import (`app/sync/migrate.py`) brings an older install's
  per-module bookkeeping across, and refuses to read a legacy FAILED run
  as success — its commit never landed.
- **Timing comes from the database**, not from process start:
  `next = last_ok_at + cadence + a deterministic per-install offset`
  (SHA-256 of the install id + job name, a 1 h window for DAILY and 2 h
  for BIDAILY; `VIBE_SYNC_JITTER=0` for tests). A job that has never run
  fires at once.
- **One in-flight run per job**, shared by the scheduled tick, the
  manual `trigger()` and `ready()`. A tick joins what is running; a
  manual/forced call waits it out and gets one fresh run, which
  concurrent callers share.
- **One greppable line per run**:
  `sync:<name> reason=<tick|manual|event|boot|stale> status=<updated|unchanged|skipped|failed> ...`
  — the e2e tests assert on these. `stale` is a run the *other side*
  caused without being asked: an integration noticed, from an answer it
  was already getting, that what it ships has changed since we
  installed it (the ads skill's `X-Skill-Version` header,
  `app/ads_skill.py`). `event` remains a thing that happened — a person
  authorizing a store.
- Remote writes are download-then-apply in ONE synchronous block, each
  skill dir built in `.claude/.sync-staging` and renamed into place, so a
  task workspace copy can never catch a half-written skill.

API: `GET /api/sync/status`, `POST /api/sync/{name}/run`. The skills
toggle (`skills_auto_sync_enabled`, Settings → General) gates the
scheduled `skills` job only; knowledge and provider presets have no
toggle.

## Image-model catalog sync (`vision_catalog`)

A DAILY job gated by `when` (a kie.ai key is configured and
`VISION_FAKE` is off) — not a user toggle: without a key no image can be
generated, so nothing is fetched. Saving a key in Settings triggers a
run at once (only while sync timers are armed, so tests stay offline).
Three fail-soft steps against the served state in
`app/vision_catalog.py`: `app/vision_models.py` from `main` (literal
parse, schema-validated, cached RAW and re-validated on every load),
per-tier live prices from kie.ai's public pricing table, and kie.ai's
model list as a deny-list of delisted slugs. The run line carries one
status per step (`catalog=… prices=… available=…`, plus
`prices_priced` / `available_hidden`). Full design:
[vision.md § Kept current](vision.md#kept-current-by-the-vision_catalog-sync-job).

## Task usage meter + price catalog (`model_pricing`)

The task footer shows, live, how full the agent's context window is and
what the task has cost so far (`app/ai/usage_meter.py`,
`app/task_usage.py`, `frontend/src/components/TaskUsageMeter.tsx`).

- **Metered per API call, never per `result`.** The CLI's `result`
  event carries `total_cost_usd` / `modelUsage` that are cumulative for
  the PROCESS (a follow-up in the same process re-reports earlier
  turns) and price every model as Claude. The meter reads the partial
  messages instead (`stream_event` `message_start` for the prompt side,
  `message_delta` for the final output count) plus each `assistant`
  event, deduplicated by message id, every field taking `max` (MiniMax
  reports zeros in `message_start` and the real counts only in the
  delta). Each call update is one DB write onto the task row and one
  `task_usage` SSE event.
- **Context bar** = the main agent's latest call: input + cache read +
  cache write + output. Subagent calls cost money but do not move it.
  The window comes from the catalog; on api.anthropic.com the CLI's own
  `modelUsage[…].contextWindow` overrides it (it knows 200K vs 1M).
- **Price** = each bucket × its own rate, the way opencode / pi / Roo
  price third-party models. Rates are a slice of
  [models.dev](https://models.dev/api.json): `app/ai/model_pricing.py`
  maps each provider preset to ONE models.dev provider
  (`PRESET_PROVIDERS`) — plans (Kimi Code, Coding/Token Plans) are
  their own providers with zero rates, shown as **included**; a model
  the catalog lacks (custom profiles) shows tokens only (**unpriced**).
  Long-context tiers apply to the whole call. Claude Code caches with
  a one-hour TTL, billed at 2× input — models.dev's `cache_write` is
  the five-minute rate, so one-hour writes are priced separately
  (verified to match the CLI's own figure on api.anthropic.com).
- **Display**: the footer chip shows two decimals (no `≈`); the click-open
  panel shows four. The Chinese UI shows RMB at a fixed
  `USD_TO_CNY = 6.7` (`frontend/src/lib/usageFormat.ts`), English
  shows USD. The panel's note is one line: estimated from models.dev.
- **Kept current** by the DAILY `model_pricing` sync job
  (`app/ai/model_pricing_sync.py`; env `MODEL_PRICING_URL`), cache
  `~/.vibe-seller/cache/model_pricing.json`, served cache-or-bundled:
  `app/ai/model_pricing_snapshot.py` is regenerated with
  `scripts/gen_model_pricing_snapshot.py`. A body that does not look
  like models.dev (fewer than half the tracked providers) is rejected
  and the served catalog kept. A new preset needs a `PRESET_PROVIDERS`
  entry — `tests/unit/test_model_pricing.py` fails until it has one.

## Provider-preset catalog sync

The AI provider presets (Settings → AI) auto-sync from `main` every 48 h: fetch `app/ai/provider_presets.py` → literal-only `ast` parse (never executed) → per-preset validation (env-key allowlist, https-only base URL, `load_global_mcp` forced off; a rejected preset falls back to the bundled copy, which is also the floor for omitted ids) → sha256-keyed atomic cache → served cache-first, bundled on a miss. Presets only seed newly created profiles. Full design, env vars and trust model: [backend.md § Auto-synced preset catalog](backend.md#auto-synced-preset-catalog-aiprovider_presets_syncpy).

## System Scheduler Jobs

`start_scheduler()` in `app/scheduler/cron.py` registers a fixed set of system-only APScheduler jobs (none of these correspond to a row in the `schedules` table, so they don't appear in the UI):

| Job id | Trigger | Source | Purpose |
|--------|---------|--------|---------|
| `waiting_checker` | every 15 min | `app/scheduler/waiting.py` | Check `WAITING` tasks for email/condition triggers; time out stale waits |
| `email_sync` | every 5 min | `app/scheduler/email_sync.py` | Sync configured email accounts into per-account SQLite DBs |
| `plan_reaper` | every 5 min | `app/scheduler/plan_reaper.py` | Fail schedules stuck in `plan_status='planning'` |
| `stall_reaper` | every 1 min | `app/scheduler/stall_reaper.py` | Terminalize RUNNING tasks whose agent can no longer progress |
| `queue_reconciler` | every 1 min | `app/scheduler/queue_reconciler.py` | Re-queue orphaned rows — `queued`, scheduled `pending`, or `planned` with an approved plan — that nothing in the process will start (no lane, launcher or slot wait; `app/task_owners.py`). Does at runtime what `_recover_from_db` does at boot, via `TaskQueueScheduler.adopt_orphan` (re-checked under the queue lock, so never a double launch). Skips held tasks, live agent sessions, rows changed in the last 60 s, plan-only tasks and unscheduled `pending` rows parked for `/start` (`defer_start`) |
| `task_cleanup` | daily 03:30 server-tz | `app/scheduler/task_cleanup.py` | Auto-delete terminal leaf tasks, and task folders with no task row, past `AppSettings.task_retention_days`; caught up once at boot when the last run is over 24 h old (see [docs/tasks.md § Task deletion + auto-cleanup](tasks.md#task-deletion--auto-cleanup)) |
| `ai_setup_check` | once, at scheduler start (`DateTrigger` "now", `misfire_grace_time=None`) | `app/ai/ai_readiness.py` | Run `claude auth status --json` once in the background; its answer decides whether new users are asked to set up AI (see [backend.md § AI setup check](backend.md#ai-setup-check-aiai_readinesspy)) |

**stall_reaper's authority split** — who may declare "this request is dead": while the agent **process is alive and input-capable**, the CLI owns the in-flight request, and every spawn env arms the CLI's own dead-stream machinery (`ProfileManager.get_env_for_profile` → `ensure_stream_liveness_env`): `CLAUDE_ENABLE_STREAM_WATCHDOG=1` + `CLAUDE_STREAM_IDLE_TIMEOUT_MS=420000` (7 min) make the CLI abort a stream with no chunk for 7 min (TTFB counts, every chunk resets it) and fall into its non-streaming fallback, with each failed attempt announced on stdout as `system/api_retry`; `CLAUDE_CODE_INCLUDE_PARTIAL_MESSAGES=1` forwards every raw SSE part (message_start / deltas / pings) as a stdout line, so a healthy compose bumps `updated_at` per part instead of going silent. The reaper only fires after **true stdout silence** has outlasted that watchdog bound + recovery headroom (~200 s retry backoff + 60 s poll + 60 s heartbeat throttle) — **13 min with presets** — instead of the earlier `API_TIMEOUT_MS + 2 min` (~52 min), which only bounded the headers phase. A slow first token is structurally inside the bound: a healthy agent composing a long report after a large `tool_result` can be silent for minutes (observed 3–4 min live), and `updated_at` staleness alone can't distinguish it from a dropped stream. When there is **no session, the process has exited, or the process is past its turn terminator** (stdin closed — the post-close kill escalation in `app/ai/claude_backend_turns.py` disposes of it), nothing can bump `updated_at` any more and the flat 3-min silence rule applies. Pending `AskUserQuestion`s are always skipped (the operator may take hours).

**A task whose launch is still preparing is alive** (`pipeline_owns_outcome` in `stall_reaper`, the rule the plan reaper already applied): between the row flipping to RUNNING and the CLI subprocess existing, the launch may wait on environment preparation — and a wait with no process and no heartbeat must not be diagnosed as a dead stream. Such a task is never reaped by the flat 3-min rule; a launch parked past a generous bound (1200 s, covering every bounded launch-phase wait plus headroom) fails instead with `error_category: agent_launch_stalled` and copy that names environment preparation, never the SSE-stream text — "no process yet" and "process died mid-stream" are different failures and never share a message. A venv that cannot be created at all fails faster: the typed `LaunchError` (`app/errors.py`) maps to `error_category: env_prepare_failed` with its own sentence. See [workspace.md § Environment preparation](workspace.md#environment-preparation-env_preparepy).

## Ziniao on WSL

WSL **cannot** auto-launch Ziniao because Electron's Node.js V8 rejects unknown `--` flags before the app code runs. The workflow is:

1. User downloads `ziniao_webdriver.bat` from `GET /api/ziniao/launcher` (or uses the copy in the repo root)
2. User double-clicks the `.bat` on Windows — it auto-finds the exe, kills any existing Ziniao, launches in WebDriver mode, and verifies the HTTP API
3. Once Ziniao is running, WSL connects via the gateway IP (auto-detected by `_get_ziniao_host()` from `ip route`)

If Ziniao is already running with the correct port, everything works automatically. The backend only raises errors when Ziniao is unreachable, guiding the user to the launcher script.

## Yuehulian (悦互联) on Windows

Yuehulian is a second supported anti-detect client, joining Ziniao — but **Windows-only** (incl. WSL-on-Windows, driving the Windows side over `127.0.0.1`); it is refused on macOS / pure Linux at runtime (`UnsupportedPlatform`) and hidden in the Store form off-Windows (via `serverPlatform`). Unlike Ziniao it ships **no local HTTP API**, so the `InjectCdpBackend` family drives its Electron client through a Node inspector + renderer DOM and injects `--remote-debugging-port` into the launched kernel (spawn hook → `DevToolsActivePort`), then reuses the same CDPMuxProxy path.

**One login per machine, auto-signed-in.** There is no per-store account. The machine's single team-login is configured in the create-store form (the 悦互联团队登录 section, like ziniao's add-account; stored in `app_settings` with the password encrypted by the generic machine-scope storage — `app/browser/vendor_creds.py`), and the backend signs the GUI client in by driving its 团队登录 form (`ensure_logged_in` → `fill_team_login_js`) whenever it is logged out, so an expired session never strands a task. With no stored credentials a logged-out client surfaces `LOGIN_REQUIRED` instead of flailing. `ensure_logged_in` is called by `InjectCdpBackend.start()` (before a task opens a store) and by the enumerate endpoint; `InjectClient` gives it a default no-op, so Ziniao (whose login is injected per store) is unaffected.

**Enumerate / open.** The Store-form dropdown and a task's store-open list/select via `GET /api/browser-vendors/yuehulian/stores`. The store list is a tags-view **tab**, not identified by the URL hash, so the backend shows it by **clicking its menu item** (not setting the hash) before scraping, and it is **paginated** — every page is collected for the dropdown, and a store on page 2/3 is still found and opened. A store the client still lists as **Opened** with nothing of ours running it (the client was closed or crashed with it open, or a person opened it) is closed through the client's own batch **close browser** and opened again — a task whose client went away mid-run recovers on its next browser use. Every drive of the client GUI is serialised (one lock), and rows are matched by exact store name. The **aux** browser is a login-less Chromium (its own `/browser/aux/start`), like Ziniao's — independent of the team login. Agent-facing prompts name the actual product (悦互联), never "Ziniao" (`antidetect_display_name`). A live smoke (`tests/e2e/yuehulian_live_smoke.py`, not in CI) exercises all of this against the real client. Full mechanism: [browser.md § Yuehulian Backend](browser.md).

## CDP Proxy Architecture

**Download-pin enforcement** (`cdp_mux_routing._route_client_message`): when the store's download dir is pinned, a client's `Browser.setDownloadBehavior` OR `Page.setDownloadBehavior` is answered locally with Chrome's success shape and NEVER forwarded — Chrome ties the browser-wide download behaviour to the DevTools session that last set it, and the daemon relay scopes client calls to mortal page sessions, so forwarding (even path-rewritten) would let a tab's death reset the pin (harness lane F2). The pin itself is sent sessionless from the mux's root session on the first upstream connect and every reconnect; `Browser.download*` events stay fanned out to all clients. Without a pin, calls are forwarded unchanged. See [docs/browser.md § Download path override](browser.md).

Each Ziniao store gets a stable CDP multiplexing proxy (`app/browser/cdp_mux_proxy.py`) that listens on `127.0.0.1:{proxy_port}` and connects upstream (WebSocket) to the actual Ziniao `debuggingPort` (which changes on each `startBrowser` call). On WSL, the proxy connects to the Windows gateway IP instead of localhost. The browser-use wrapper's `BU_CDP_WS` env var (0.13; was `--cdp-url`) always points to the stable proxy port with a per-task client ID.

**Multi-client support**: Multiple browser-use CLI processes connect simultaneously, each via `ws://127.0.0.1:{proxy_port}/client-{task_id}`. The proxy multiplexes all clients onto a single upstream WebSocket to the browser, using:
- **Request ID rewriting**: Client request IDs are remapped to globally unique IDs; responses are routed back to the originating client
- **Session-based event routing**: CDP `sessionId` → owning client mapping ensures page events only reach the tab owner
- **Target filtering**: `Target.getTargets()` responses filtered per-client; cross-client `attachToTarget`/`closeTarget` blocked
- **Pending event cache**: Handles the race where `Target.attachedToTarget` arrives before `Target.createTarget` response (common with browser-use's `setAutoAttach`)

**Lifecycle**: The proxy stays alive while any task uses it. Client disconnect (clean or crash) triggers cleanup: close the client's tabs, remove routing entries. Startup cleanup closes orphan tabs from prior server crashes.

## Ad task declarations

An ad-task phase declares what it is for **before** working
(`vibe_seller_declare_ad_task` → `POST /api/tasks/{id}/ad-declaration`):

- **kind** ∈ `audit` / `change` / `create` / `execute` / `investigate` —
  there is no `edit`. `change` is a change the **user** named, row and
  value ("lower widget-006 to 1.00"): nobody is judging anything, so the
  phase owes its rows and nothing else. "Change these three bids" —
  where the value is yours to pick — is a one-campaign `audit`.
- **scope** = `combos` (platform × country), `campaigns`, `products`.
  Absent/empty `combos` means the **whole store** — declaring nothing
  declares everything, so an unqualified "audit the ads" owes every
  marketplace the store sells on. `products` is a human-facing anchor
  ("the widget-006 family") that gates nothing on its own. A scope entry
  NAMES what is in scope; exclusion text ("except X", "not Y") is refused
  at the tool boundary, because exclusions are implied by omission.

Rows are **append-only** (`ad_task_declarations`, one per phase), and the
accepted declaration is mirrored to `AD_TASK.json` in the task workspace
so the stop gates can read it without a DB session — the row stays the
authority, never the file. What a phase owes is read from the
declaration, never from the shape of its output: only `audit` owes
marketplace coverage (`ad_declaration.owed_combos`), a `change` the user
named owes no coverage and no store-rule judgement on its rows (their
number beats a default — see `ad_changes.rule_violations`'
`store_rules=False`), `investigate`
proposes nothing, and no declaration means no inferred obligation. What
`change` does NOT shed is the confirmation: the turn ends showing the
rows, only a user reply opens `execute`, and the frozen approval still
judges the execution.

Like every check, one round: a same-turn re-declaration that widens reach
or sheds an obligation, and `execute` without a user reply to a declared
`audit` or `change`, are answered once (409, naming what that normally
needs); the same call again is recorded as the agent declared it. Narrowing at the same
kind and the `investigate` → `audit` correction are always accepted
(`ad_declaration.supersedes` — a re-declaration may never reduce what the
phase owes nor widen its reach).

## Store ad tables

Each store keeps its ad data in exactly three files under
`store-data/<slug>/ads/`, and only the server writes them
(`app/ads_store_tables.py`):

| File | Holds |
|---|---|
| `TARGETS.tsv` | The current targeting rows, one per `(platform, country, campaign_id, ad_group, target, match_type)`, plus the per-campaign read window and `read_at` |
| `SEARCH_TERMS.tsv` | The current search-term rows (no per-run bookkeeping columns) |
| `CHANGE_LOG.tsv` | Append-only: one row per applied change |

**How they are written.** The agent writes this run's `TARGETS.tsv` /
`SEARCH_TERMS.tsv` (and `EXECUTION_LOG.tsv` when it executes) in its
TASK dir with its normal tools. Then it calls `vibe_seller_sync_ad_tables`
(`POST /api/tasks/{id}/ad-tables/sync`). The sync works as follows:

- Per `(platform, country, campaign_id)`, the rows of the run that synced
  that campaign last replace what was there. The tables grow with the
  store's entities, not with the number of runs.
- Duplicate targeting rows collapse to the last one in file order;
  search terms drop exact duplicates only.
- New `EXECUTION_LOG.tsv` rows are appended to `CHANGE_LOG.tsv`, and the
  applied bid or state is written onto the matching `TARGETS` row.
- It runs under a per-store `threading.Lock`, off the event loop, and
  writes atomically (a temp file, then `os.replace`). A missing or corrupt
  store table counts as empty and is rebuilt from the run.

There is no sync on task end and no background re-merge. If a run never
syncs, the next one will.

**Who reads them.** The ad gates read the store tables through
`app/ai/stop_gates/ad_tables.py`. The cooldown reads a target's last
change from `CHANGE_LOG.tsv`, which is why the agent syncs right after
each change it logs. A logged change that the change log does not hold
yet gets one nudge, like every other check (one round). The knowledge
page shows the three tables read-only (`frontend/src/lib/storeAds.ts`).

**The one contract in code:** every workspace write path refuses
`store-data/<slug>/ads/`. That covers write, append, edit, delete-lines,
delete and reset (`WorkspacePaths.reject_ads_write`, checked on the
resolved path). The refusal names the sync tool.

**Upgrade.** `app/workspace/ads_tables_migrate.py` runs once at boot, in
the background, and records `.ads-tables-version` when it is done:

1. Fold the older per-campaign contract-header files (from `store-data`
   and the legacy `stores/<slug>/ads/`) into the three tables, dropping
   what it cannot parse.
2. Verify the read-back.
3. Delete the old layout, including `ads-audit/` and `stores/<slug>/ads/`.

A store that never had ad files is left alone.

## Report-run declarations

The monthly report check takes its trigger from the same place. A store
task declares the run it is doing —
`vibe_seller_declare_report_run` → `POST /api/tasks/{id}/report-declaration`
— with **one argument, the month** (`YYYY-MM`), and only when the task is
the month-end download rather than a lookup. That declaration is the whole
trigger: `app/deliverables/gate.py` returns immediately for a task with no
declaration, whatever its workspace holds.

It used to engage on a folder scan — any `reports_*` directory in the task
workspace made the run a report run — and that inferred an obligation from
how the agent had named its own files. An ad-hoc "show me current Amazon
sales" filed its CSVs under `reports_sales_2026-11/` and was refused for a
missing monthly transaction report. Whether a task is a monthly run is
exactly the fact no server-side heuristic can recover from output shape,
and exactly the fact the agent alone can state.

What is NOT declared is the file list: `derive_manifest` builds it from the
store row (platform countries, capability flags) and the calendar, and the
declare route answers with that list (`expected_files`) so the agent works
against the same set the gate grades. The month may be the derived
reporting month (the calendar month before the task was created) or any
earlier complete month, which is how an explicit back-fill gets checked at
all — the folder scan could only ever test last month. The current month
and any future one are refused, naming the expected month: a month that has
not ended cannot be delivered complete, and letting the agent pick the
month would let it pick the set of files it happened to have collected.
Rows are append-only (`report_run_declarations`) and every declared month
is owed, so re-declaring can only ADD an obligation — which is why there is
no same-turn ratchet here, unlike the ad kinds. The check is one round like
every other: gaps refuse the first submit and ride the next as caveats.

A declaration describes the **run** that made it, so `POST
/api/tasks/{id}/retry` deletes these rows exactly where it deletes the
run's messages and ad declarations: retry wipes the task workspace, and a
surviving row would hold the fresh run to a month whose files can no longer
exist. Nothing is mirrored to the workspace (unlike `AD_TASK.json`) —
`check_deliverables` has a DB session, so the row is the only authority and
there is no second surface to keep honest.

Declaring `execute` freezes the `CHANGES.tsv` the phase starts from (its
own, or its nearest ancestor's) into `data/approved_changes/` — the
approval its execution is checked against — and posts that frozen list to
the conversation, headed "approved" or "NOT confirmed" according to
whether the user replied to the `audit` or `change` it came from. Earlier
freezes are kept, so changes made under a previous approval stay
approved.

Store-rule thresholds (`acos_no_lower`, `cpc_floor_multiplier`,
`scale_roas`, `change_cooldown_days`, `reconcile_tolerance`,
`noon_reconcile_floor`) are defaults, not laws: one `key: value` line in
`stores/<slug>/notes.md` overrides one (`ad_rules.resolve_rules`).

## Chat channels

The two-way chat bots (Settings → Remote Control; user guide
[chat-channels.md](chat-channels.md)). A person writes to a bot in a
private or group chat; the server runs a Claude Code dispatcher session
for that chat over `/api/mcp`, which creates and steers tasks as the
bound user, and reports the tasks' progress and results back into the
chat. Routes: [api.md § chat_channels.py](api.md#chat_channelspy--remote-control-chat-bots-you-talk-to).

### Adapter contract (`chat_channels/base.py`)

Each platform implements `ChatAdapter` (`wecom.py` here;
`registry.ADAPTERS` maps the platform key to the class; `fields` lists
the `CredentialField`s the admin pastes). The server calls only:
`run(on_ready, on_message)` — hold one connection until it drops
(return to reconnect with backoff; raise `ChannelRefused` when retrying
cannot help); `reply(message, text, final=…)` — answer a message in
place (a non-final call shows progress); `send(chat_id, is_group,
text)`; `download(attachment)` / `download_named`; `send_file(...)`;
and the optional `send_question(chat_id, is_group, card)` (native
buttons; `False` → the server sends a numbered text list instead) and
`settle_question(message, card, note)` (mark the clicked card before
any agent turn). Inbound messages arrive as `Inbound` (text, files, or
a button `picked`); files stay `Attachment` refs until downloaded.

A send the platform refuses for a missing permission raises
`SendRefused` (`SEND_PERMISSION_DENIED = 'send_permission_denied'`, the
adapters' classification of Feishu 99991672/99991679/230027, Slack
`missing_scope`, DingTalk `Forbidden.AccessDenied` /
`AccessTokenPermissionDenied` and WeCom 48001/48002/60011/301002);
unlike `ChannelRefused` the connection stays up. Every outbound send
goes through `delivery.tracked` (`post`, `post_card`, `try_reply`,
`send_file`; `actions.settle_question` likewise), which calls the
adapter's `on_send` callback with the refusal code or `None` on
success. The manager (`_note_send`) shows `send_permission_denied` as a
connected row's `error` and clears it after the next successful send.

### Connections, watches and reports (`manager.py`, `watch.py`, `cards.py`, `ledger.py`)

`ChatManager` owns one connection per configured platform: connect at
boot and on `PUT`, reconnect with backoff on a dropped connection
(`MAX_BACKOFF = 60` s), stop on `DELETE` or a changed bot, and expose
`state` / `error` for the settings page. Every inbound message is
deduplicated by `message_id`, checked against a bind code
(`bindings.py`: one-time codes, `CODE_TTL_SECONDS = 600`), and dropped
silently when the binding's user is deactivated.

A message from a bound account runs one agent turn (`agent.py`,
`ChatAgentSession`): a Claude Code session with the chat's system
prompt, no shell or file tools, and an MCP config pointing at the
server's `/api/mcp` with the binding's `chat_bot`-kind token and the
`x-vibe-chat` header naming the conversation. A turn that creates a
task, or steers one (`send_message`, `answer_question`,
`review_plan`), subscribes the chat to it (`watch.watch_task` → a
`ChatWatch` row).

`watch.family` reads a watched task and its sub-tasks: a member that
needs the user (a pending question, a `planned` task) is reported at
once — as a button `Card` when it is a single-choice question or a
plan (`cards.card_for`), else as text; otherwise the end is reported
when no member is active any more. `cards.py` renders the report;
`delivery.Undelivered` decides which result files this chat has not
been sent yet (`delivery.send_results`); every post goes through
`delivery.py`. A report that fails to send is retried
(`REPORT_ATTEMPTS = 6`, the wait doubling from
`REPORT_RETRY_SECONDS = 30` s); the files already dealt with are noted
on the watch (`files_sent`, `inflight.draft_of` / `note_files`), so a
report cut off half way goes on from there. A report's words are
composed by one short agent turn (`wording.py`, at most
`_NOTICE_MAX_TURNS = 6` turns); when that fails the server sends
`watch.plain_result` — the task's own result text. The server's
messages to the user follow the language the person writes in
(`language.py`, `chat_languages`).

The chat's task list is the server's (`ledger.py`): every user turn
gets the chat's watched tasks rendered fresh — open ones first (up to
`OPEN_LIMIT = 20`), then ended ones (up to `ENDED_LIMIT = 5`); a
private chat sees the person's tasks with the bot, a group the tasks
asked in that group. Entries whose state the session was already told
are marked as already known to the user (nothing changed since the
last reply → a "known, unchanged" list), so a restarted or compacted
session knows what the old one did. A notice turn gets the same list
as reference only. `prune` drops a watch that ended and was reported
more than 7 days ago.

### Progress timers (`progress.py`)

One timer per chat covers every task it watches, sub-tasks included.
Updates come every `PROGRESS_SECONDS = 120` s for the first
`EARLY_UPDATES = 3`, then every `LATER_SECONDS = 300` s; a new watched
task brings the close ones back. While the user is talking to the bot
no update is pushed; one current update follows once the chat has been
quiet for the interval. A wording turn words one update for all
running tasks; when nothing moved since the last update (`snapshot`), a
fixed line goes out and no model is called. `VIBE_CHAT_PROGRESS_S` /
`VIBE_CHAT_PROGRESS_LATER_S` override the intervals on a
`VIBE_DEMO_MODE` server (tests).

### Session resume and compaction (`resume.py`, `conversation.py`)

A chat's agent process is stopped when idle; its CLI `session_id` is
stored per `(binding_id, chat_id)` in `chat_sessions` with `launch_key`
— the profile and model it was started under — so the next message
resumes the conversation (`claude --resume`), also after a server
restart, but only under the same profile/model (another one starts
fresh). `Conversation` holds the pending files (up to
`PENDING_FILES = 10`) and the history handed to a new session
(`_HISTORY_MESSAGES = 12`, 2000 chars each). Lines the server sent into
the chat that no agent turn was told yet are kept in
`ChatSession.unsent` (the last `_NOTES = 10`) and handed to the next
user turn (`_hand_over`); a notice wording turn only reads them.

A chat left alone for `COMPACT_AFTER = 1` h whose latest main-agent
call's context is above `COMPACT_MIN_CONTEXT = 400 000` tokens is
compacted once (`/compact` on the stored session, never during a turn;
`Compactor` checks every `CHECK_SECONDS = 60` s). Smaller context
windows rely on the CLI's own auto-compact.

### Restart cut-off (`inflight.py`)

What a restart must not lose or repeat: a message being answered is
noted in `ChatSession.pending` and struck off once the answer is in the
chat. A row still naming an earlier run when the server comes up again
was cut off mid-turn, so the chat is told to send it again
(`texts.CUT_OFF`) — never replayed, because a half-done turn may
already have created a task. Message ids are deduplicated per run
(`Messages`, the last 1000 per chat). A report cut off half way resumes
from the watch's delivered-files record.

### Chat slots vs task concurrency (`slots.py`)

Chat agents have their own concurrency, separate from task
concurrency: a chat turn takes no task slot, and a running task takes
none of these. `MAX_CHATS = 10` turns run at once (a fixed cap, not a
setting); a chat already busy queues behind itself. When a new chat
needs an agent session and `MAX_CHATS` sessions are already open, the
longest-idle unused ones are stopped to make room (`make_room`), and a
session idle for `IDLE_SECONDS = 900` s is stopped (`evict_idle`).
Server pushes (reports, progress) are not counted.

### Restart gate (`app/update_idle.py`)

An idle auto-update restart waits for chat work too: `update_idle.evaluate`
is not idle while `chat_manager.busy()` > 0 — a chat message being
answered or a report being delivered — beside the live-agent,
queued-task and schedule checks (see [Idle](#in-app-auto-update-two-paths-pip-applies-when-idle-installer-on-a-click)).

## Result Gates (`set_task_result`)

When the agent calls `vibe_seller_set_task_result`, the server retains the
submission and then runs a short chain of checks before accepting it
(`app/routers/tasks.py::set_task_result`, code under `app/ai/stop_gates/`).
Each check returns `None` or a `GateDeny` (`reason` for the agent, plus
structured `gaps` / `contradictions`). A refusal is a 400 the agent reads
and acts on. The full order is in
[api.md § what `set_task_result` checks](api.md#post-apitaskstask_idresult--what-set_task_result-checks).

Only checks that protect money or data remain; nothing grades the report's
prose, format or language.

Every check gets one round and a submit is refused at most once, listing
everything found; the next submit ships with the findings as caveats
(`review_gaps`); contradictions also get a banner at the top of the
result and of the retained submission. The per-task round counters reset
when a result is accepted and when the task ends, so the next turn gets
its own round.

| Check | Concern |
|---|---|
| `listing_upload_gate.py` (`amazon-listing` skill) | A batch this turn's upload attempt produced has a clean verdict. Armed by the upload helper's own `UPLOAD_ATTEMPT.json` — a template download is reading, not uploading — and it runs only for sessions that loaded that skill. |
| Deliverables (`app/deliverables/gate.py`) | A run that declared itself a monthly report download (`vibe_seller_declare_report_run`) delivered every file that month's derived manifest names. No declaration → not checked: the trigger is the agent's word, never the workspace's folder names. |
| `ad_changes.py` | `CHANGES.tsv` obeys store rules (`ad_rules.py`, overridable per store via `key: value` lines in `stores/<slug>/notes.md`) — judged on an `audit`'s recommendations, not on a value the user named (`change`); `investigate` proposes nothing; `EXECUTION_LOG.tsv` matches the frozen approvals in `data/approved_changes/` (contradiction). |
| `ad_coverage.py` | An `audit` covered every owed marketplace (`ad_declaration.owed_combos`), drilled live campaigns, reconciled search terms with targeting; impossible spend is a contradiction. |
| `review_completeness_review` / `review_output_gate` (`review-collect` skill) | Every enumerated product was collected into well-formed `reviews/v1` JSON — the downstream sync upserts these files, so a half-finished dump would silently drop ratings. |

The ad checks read fixed-header TSVs (`app/ai/stop_gates/ad_tables.py`),
not the report; the agent-facing contract is
`app/skills_v2/amazon-ads/references/data-contract.md` (`noon-ads` ships
a byte-identical copy). When a phase
declares `execute` (normally after the user replied to an audit), the `CHANGES.tsv` it
starts from (its own, or its parent audit's) is frozen to
`data/approved_changes/<task_id>.tsv`, and the execution is checked
against that copy: the agent first brings `CHANGES.tsv` in line with
what the user approved, amended values included; the frozen list is
posted to the conversation, and editing `CHANGES.tsv` afterwards does
not move it.

**What refuses outright.** Submission checks never do — they are one
round each. Hard stops are only two, and neither grades a report:
a Bash command whose kill scope is broader than the calling task's own
subprocess tree (`app/ai/bash_safety.py`, a PreToolUse deny); a catalog
write whose table is unparseable or that carries rows outside its own
tier (`app/workspace/catalog_validation.py` at the `PUT
/api/workspace/file` boundary — the remaining catalog content rules are
told once, like every check).

### Why at the MCP tool call, not the Stop hook

Some backends (notably DeepSeek under certain compaction conditions) never emit a `Stop` event, so a Stop-hook-only gate would be silently skipped. `set_task_result` is the one tool every successful task path calls, so the gate fires there. The Stop hook (every session) only refuses to end a turn while async subagents or background shell commands are still running — once per wait episode, after which the turn parks under the quiescence watchdog (see [backend.md § Turn Lifecycle](backend.md#turn-lifecycle-process-per-turn-model)).

### Adding a gate

Domain gates run only when a loaded skill names them in its `gates:` frontmatter. Either ship the module in the skill's own `gates/` directory (discovered by `app/ai/skill_gate_loader.py` at startup), or register it from a plugin with `ctx.register_gate(name, module)`. The module exposes `check(final_result, task_id=None, rules=None) -> GateDeny | None`. Add a unit test alongside. Which skills a task bound is recorded per task (never per session) under `data/gate_bindings/`, so a retry-resume session that edits the report without reloading the skill still faces the gates the original session bound.

## Plugin Architecture

The codebase is split into a **public OSS core** (`vibe-seller`, knows no
customer) and **private per-customer plugins** (external wheels, on top of
core). `app/plugins.py` is the inversion-of-control seam that makes this
possible: core reads its gates, PreToolUse guards, browser backends,
skill sources, prompt fragments, and background services from a registry
that plugins populate at startup, rather than importing customer code
directly. Removing a customer = not installing its wheel — zero core
edits, nothing to re-leak. (Design-of-record: `plugin_design_v2.md`;
module reference: [backend.md § Plugin Framework](backend.md#plugin-framework).)

### The contract

A plugin subclasses `Plugin` and implements `install(ctx)`, calling the
`ExtensionContext.register_*` methods. Registration is **declarative** —
`install` records contributions into `ctx` and never touches the live
FastAPI app, so the registry can be built lazily in app-less unit tests.
App-level effects are applied separately by reading the populated
context: `main._wire_plugins` mounts plugin routers / frontend-bundle
routes; the lifespan starts/stops background services.

| Contribution | Registry method | Read by |
|---|---|---|
| Result gate (`set_task_result`) | `register_gate` | `stop_gates.get_registered_gates` → `resolve_skill_gates` (see [Result Gates](#result-gates-set_task_result)) |
| PreToolUse Bash guard | `register_pretool_gate` | `bash_safety.first_bash_deny` |
| Browser backend | `register_browser_backend` | `BrowserManager._get_backend` |
| Skill directory | `register_skill_source` | `skills_sync` (core `app/skills` is always first; first-source-wins on a name collision so a plugin can't shadow a core skill) |
| System-prompt fragment | `register_prompt_fragment` | prompt assembly (forward-looking) |
| Background service | `register_service` | lifespan (started as a task, cancelled on shutdown) |
| (retained no-op) | `register_review_marker` | nothing — kept so plugins built against it still load |
| Backend router / frontend JS bundle | `register_router` / `register_frontend_bundle` | `main._wire_plugins` + `GET /api/plugins` |

### OSS builtin vs plugins

The OSS core registers itself as **the builtin plugin**
(`app/builtin_plugin.py:BuiltinPlugin`) through the exact same API a plugin uses — dogfood, and the registry is never empty. It is loaded by
direct import (always present, no entry point needed) and **fail-closed**:
if it can't load, startup aborts rather than running with no safety
gates. External plugins are discovered via the `vibe_seller.plugins`
entry-point group their wheels declare, loaded after the builtin in
deterministic (name-sorted) order, and **fail-open** (a bad wheel is
logged and skipped). Per-customer isolation is at **pack/install** time:
a customer's box installs only that customer's plugin wheels, so other
customers' code is absent at the wheel boundary.

### Frontend extension

A plugin can add dashboard UI without forking the OSS frontend: it
registers a compiled JS bundle (`register_frontend_bundle`), `GET /api/plugins`
lists the active bundles, and the OSS React shell dynamically loads each
one (`requires_early_init` bundles resolve before the app makes API
calls). Ships inert in PR-1 (empty list in an OSS-only install); the
React loader lands when the first plugin UI does.

## Amazon Ads API service

A store can do its advertising over a hosted ads service instead of the
browser. vibe-seller holds no Amazon credential and speaks no Amazon API:
the service holds the Amazon authorization and does the calls.

- **Binding** (`app/ads_client.py`): nothing to configure. The service
  address is the constant `SERVICE_URL`, and the installation registers
  itself (`POST /installations`) the first time Settings → Integrations
  syncs the stores — never at boot, so an installation that does not use
  ads never contacts the service. The key is stored encrypted in
  `AppSettings` and never returned by any route. A key the service no
  longer recognizes (401 `Unknown or revoked API key.`) is replaced
  once, under the same lock as the first registration, and the call is
  retried once; the stores' authorizations go with the old key, so they
  are cleared and must be given again. The key alone reaches no
  store: each store is reached only after its owner consents on Amazon,
  and is revoked per store (`POST /api/ads/stores/{id}/unbind`, admin
  only).
- **Store-list check reads unless the list changed**
  (`ads_client.sync_stores`): opening Settings → Integrations, or "I've
  authorized it", asks the service which stores are authorized. It
  uploads the store list (`POST /me/stores`) only when the fingerprint
  of (key, sorted store ids and names) differs from the one recorded at
  the last upload (`AppSettings` row `ads_stores_uploaded`); otherwise it
  reads (`GET /me/stores`). Any failed read — a service older than the
  read, a 5xx, a dropped connection — falls back to the upload, so the
  panel is never worse off than before the read existed; a key the
  service no longer knows is replaced as above and the list goes up to
  the new registration. In the browser, panels mounted while a check is
  under way join it (`AmazonAdsPanel.tsx`, one in-flight request)
  instead of sending their own; a check that finished is never reused.
- **One advertiser, several installations**: Amazon's profile id says two
  stores are the same advertiser (names and local ids are each machine's
  own). Each installation that the owner consented from reads the same
  history; revoking on one leaves the others working.
- **Write-back**: an authorized store's marketplaces are added to its
  `platforms` / `countries` / `platform_countries` — Amazon's word beats a
  guessed list. Nothing is removed, on sync or on revoke.
- **Key secrecy**: the agent's one tool, `vibe_seller_ads_call`, goes
  through `POST /api/ads/call`, which adds the key server-side. The key
  never enters the agent's context, and paths that belong to a person
  (`/me`, `/auth-url`, `/assignments`, `/ads-binding`, `/installations`)
  are refused.
- **Authorization**: the OAuth round trip happens on the service's domain,
  so a deployment needs no public address. `POST /api/ads/stores/sync`
  records which stores are authorized: `Store.ads_store_keys`
  (`{marketplace: store_key}`) and `Store.ads_authorized`.
- **store_key resolution**: the agent never supplies a store key. The call
  names a marketplace; `resolve_store_key()` maps it to the key, and
  refuses rather than guesses when a store has several marketplaces and
  none was named. A task bound to a store reaches only that store.
- **File answers**: the service answers a large list as CSV; it is saved
  to `tasks/<id>/ads-data/` and the agent gets the path and row count.
- **Skill routing**: an authorized store's task sees `amazon-ads-api`
  only, any other store's task the browser `amazon-ads`. A task with no
  store sees both while any store is bound (it writes for both kinds)
  and the browser one while none is; its ads calls are refused at the
  hook in every mode. See
  [workspace.md § Ads skill routing](workspace.md#ads-skill-routing),
  which also covers how the service-shipped skill is synced.

### Ads authorization life

Amazon ends an advertiser's consent **365 days after it was given**
(refresh tokens issued on or after 2026-07-30; the date is fixed, and
refreshing does not extend it) and refuses it earlier when it is
revoked. The service records both and reports them on every store row
(`authorized_at`, `expires_at`, `lapsed: {reason, at}`; a lapsed row is
not `authorized`).

- **One state, derived in one place** (`app/ads_auth_state.py`):
  `record()` writes a store's `ads_authorized_at` / `ads_expires_at` /
  `ads_lapse_reason` / `ads_lapsed_at` on every store sync (the earliest
  end among its marketplaces speaks for the store); `of()` derives
  `ok` / `expiring` (within `EXPIRING_DAYS` = 30) / `expired` /
  `revoked` / none, counting the days on every read; `attention()`
  orders the stores to renew (lapsed first, then the soonest end).
  Every reader shows this state: `POST /api/ads/stores/sync` (`auth`),
  `GET /api/ads/attention` (the top bar — admins renew, so `admin` says
  whether this user can; the task note reads it too), and the task note.
- **Every store sync goes through `ads_stores.refresh`**, which records
  the state, reports a newly bound store, brings the ads skill along and
  emits `ads_auth` when anything changed. The settings panel's sync
  keeps its rule of refreshing the skill whenever a store is authorized;
  the watcher and the daily `ads_auth` sync job ask only when one newly
  is. The daily job is how a lapse nobody's call ran into is known
  within a day. The consent-link route (`GET /api/ads/stores/{id}/auth-url`) refreshes
  too, before the link is asked for: the service mints a link only for
  a store it was sent, so a fresh install, a store added since the last
  upload, or a replaced key uploads the list first instead of failing
  the link with the service's 404.
- **The first dead-grant answer moves the store off the API at once**
  (`app/routers/ads.py`, `ads_stores.record_lapse`): an agent's call
  answered with `X-Error-Code: authorization_lapsed` marks the store not
  authorized and `revoked` before any re-read, notes the task
  (`ads_auth`), emits `ads_auth`, and answers the agent 409
  `ads_api_unavailable` (carry on in the store's browser; the user
  re-authorizes in Settings). A later call for a store that reads
  lapsed is answered the same way, with no call to the service (a
  re-authorization is a consent made from Settings, which records it);
  the next task on the store is not offered `vibe_seller_ads_call` at
  all. A store the service already found lapsed (its daily grant check)
  answers its first call the same typed way, so it flips here too.
- **A store unbound in Settings while a task runs** is answered the same
  409 `ads_api_unavailable` (state `not_authorized`) with no call to the
  service, and the task is noted once (`ads_auth`, `removed: true`):
  「该店铺的亚马逊 Ads API 授权已取消，广告将改用浏览器操作。…」. A lapsed
  store can be unbound from its Settings row too; it then leaves the
  top bar.
- **The consent is watched** (`app/ads_consent.py`): minting a link
  (`GET /api/ads/stores/{id}/auth-url`) stores it (`AppSettings`
  `ads_pending_consents`) and hands it to the one install-wide watcher.
  It reads the store list once every `POLL_SECONDS`, however many stores
  wait, and settles every store that answer covers. A store is waited for
  until a `last_consent` stamped after its link appears or its latest
  link expires; the watcher then emits `ads_auth` with the outcome. Only the
  service decides; a failed look proves nothing and is retried; a
  restart resumes every link not yet expired (`resume_all` at startup).
  The panel still has "I've authorized it"; it rarely needs it.
- **The consent tab** (`app/ads_consent_tab.py`,
  `POST /api/ads/stores/{id}/open-consent`, admin only): the store's
  browser is started or reused (`browser_manager.start_session`, as a
  task would) and the waiting link is opened over the store's CDP proxy
  by a client of its own (`ads-consent-<store id>`): `createTarget`, then
  `activateTarget`. The proxy keeps clients' tabs apart, so a running
  task is undisturbed; and the tab holds the front (`VibeMux.holdFront`,
  [docs/browser.md](browser.md#cdp_mux_proxypy--multi-client-cdp-proxy-primary)),
  so a task working in the same window cannot bury it. The connection is held for the link's lifetime —
  the proxy would close a departed client's tabs, and a task's tab
  recovery closes unowned ones — and reads the tab's address every
  `WATCH_SECONDS` (`ads_consent` events). Opening again brings the same
  tab forward. A store Chrome running headless is not opened (409
  `headless`); any start failure is 409 `browser`, and the copied link
  stays the way in.
- **The ad task note** (`app/ads_auth_notice.py`): the first time a task
  does ad work for a store that needs renewing — it declares an ad task,
  or calls `vibe_seller_ads_call` — a `notice` of kind `ads_auth` naming
  the store is written to its transcript, once per task. The page shows
  it under the task's title, worded from the store's state now.

### Run workspaces on a task

An ad task's agent may open a run workspace with the ads service — a
reviewable list of proposed changes (`POST /v1/workspaces` through
`vibe_seller_ads_call`). The service decides and words everything;
vibe-seller only names the task and shows what it is served:

- **The card** (`app/ads_run_workspaces.py`): every relayed call carries
  `X-Origin-Task`, so the service records the opening task itself. The
  task page (and the external MCP `get_task`) reads
  `GET /v1/workspaces?origin_task=<task>&lang=` and shows each served
  `card` block as it came, plus the expiry and "Open list". The link is
  minted on that click and never stored; the task page it was opened
  from becomes the workspace's `origin_task_url`.
- **The 执行 return**: the workspace page sends the person back to that
  URL with `?ads_workspace=<id>&ads_action=execute&ads_return=<token>`.
  The page hands the token over; `POST /v1/workspaces/{id}/return`
  answers the go-ahead once, and it is posted into the task as the
  person's own message. The agent then executes under the ad-task
  contract (execution only after a user reply). A task that did not
  open that workspace says to apply the changes from the store's own
  task.
- **Plan tasks** (`app/ads_plan_tasks.py`): the system schedule
  `_ads_plans` (「广告工作台定时任务」 / "Ads workspace schedule",
  `app/ads_plan_schedule.py`) is created on the first store answer that
  shows the ads workspace, is listed under 定时 like the nightly tidy and
  fires every 10 minutes (`phase_mode=ads_plans`, routed by
  `cron.all_stores_runner`). When the service stops showing the
  workspace it is **disabled**, not deleted (listed as 已禁用, never
  firing, 立即执行 off; the boot step that keeps system schedules on
  skips it), and every live task it started is stopped through the
  normal stop path (`task_finalize.stop_as_failed`) — nothing of it keeps
  running out of sight; the next answer showing the workspace enables it
  again. Each fire is a cheap check, no agent turn:
  `GET /v1/plans?needs_task=true` lists the plans the service says need
  a store task now (every rule — claimed, grace, grown, unclaimed,
  followed, one per plan — is its). With nothing due no task starts and
  only the schedule's `last_checked_at` moves.
  A plan is skipped while an agent is at work (running or queued; not
  idle, waiting for the person or ended) on a task in its
  `launch.skip_if_task_open`. Otherwise the launch is recorded first
  (`POST /v1/plans/{id}/launched {launch_ref, task_id}`, sent without
  the task/store headers); on 200 the store's task starts with the
  served `task_title` / `task_prompt` as the schedule's run (in its
  history; the task page says 「由广告工作台开启」, and its prompt is the
  served request with no scheduled-task cursor block) and is remembered
  (`ads_plan_launches`), on 409 nothing starts. That task has no
  proposal turn of its own: the person's approval on the workspace page
  is its confirmation, so its `execute` declaration is accepted on that
  record, and the approval it shows is each plan's
  `plan.approval.lines` from `GET /v1/plans/{id}` in the task owner's
  language, written as they came. A service that does not answer them
  gets the declaration refused once (503, naming the missing lines);
  declared again, it is recorded with a caveat that the wording could
  not be read, and no client-written lines.

### Store identity in ads calls, uploads and the served texts

- **Pass-through**: every call from a store's task names the store by
  `X-Acting-Store: <local id>`; the service picks the store's data from
  `marketplace` / `platform` and refuses another store's plan, workspace
  or data. Sent only to a service whose `/me/stores` answer says
  `acting_store: true` (`app/ads_served.py`); any other is refused
  before the call, asking to update the service.
- **Uploads** (`app/ads_uploads.py`, MCP `vibe_seller_ads_upload`,
  `POST /api/ads/upload`): the courier. Files in the store's download
  folder or the task's folder are stat'ed and hashed here; the service
  checks every rule on `POST /v1/uploads/url` before a byte moves and
  answers single-use grants; each file goes to its grant through
  `release_client` (the decided network path), then `POST /v1/uploads`
  with `file_refs`. A grant's URL never reaches the agent or the log;
  the pass-through refuses the upload paths.
- **Served texts** (`app/ads_served.py`): each `/me/stores` row's
  `ads_skills` (the served skill(s) the store's task loads — routing
  reads this list), `ads_label` (the store's mode in the all-stores
  list) and `ads_mode_note` (the store's ads context, verbatim); the
  answer's `ads_overview_note` is what a task for every store is told.
  No field → nothing injected; the client writes none of these.
- **Language** (`app/user_language.py`): the page reports its UI
  language tag (`PATCH /api/auth/me/language`, `users.ui_language`, kept
  as sent), and the client sends it as `lang` on the store reads (the
  admin's), the plan reads (the plan task's owner's) and the workspace
  link (the page's); the service normalises it.

## Cross-platform support (native Windows)

Vibe Seller runs on macOS, Linux, **and natively on Windows** (no WSL
required). Every platform difference is centralised in `app/platform.py`
(see [backend.md](backend.md#modules)) so the rest of the code stays
platform-agnostic:

- **Process management** — `kill_process`, `is_process_alive`,
  `find_processes_by_pattern` use `psutil` instead of `pgrep`/`ps`/
  `os.kill` (Unix-only). The agent's `_force_kill` signals the POSIX
  process group via `os.killpg` where available and falls back to
  `terminate()`/`kill()` on Windows (where `send_signal(SIGINT)` raises).
- **Paths** — `venv_python`/`venv_executable`/`venv_bin_dir` resolve
  `Scripts/` on Windows vs `bin/` on POSIX; `prepend_to_path` joins with
  `os.pathsep` (`;` on Windows). `safe_chmod` is a no-op on Windows.
- **Agent shell** — the agent invokes `browser-use` through Claude
  Code's Bash tool, which uses **Git Bash** on Windows. So the existing
  **bash** per-store wrapper (`app/browser/wrapper.py`) works unchanged
  on every platform — there is no PowerShell wrapper.

### Upgrade restart

Invariant: **a server never keeps serving code the disk no longer has.**
An upgrade replaces files on disk; without a restart the old process
keeps the old code in memory, and its lazy imports start mixing in new
modules. The server owns the restart (`app/upgrade_restart.py`), so it
holds however the upgrade was run and however the server is supervised
(`vibe-seller start`, `--foreground`, launchd/systemd, `start.sh`):

1. **Detect** — every 10 s, `watch()` compares the version this process
   loaded (`app.version.get_version`, fixed per process) with the one
   installed on disk now.
2. **Drain** — when they differ, `task_queue_scheduler.pause_dispatch()`
   stops starting queued tasks, so live agents can only go down. Queued
   tasks stay `queued` and are re-queued on the next boot.
   `GET /api/version` reports `pending_version` meanwhile.
3. **Restart in place** — once `agent_manager.live_agent_count()` is 0
   (the exact set a shutdown's `stop_all` would kill, so "safe to
   restart?" and "what would it kill?" cannot disagree), it sends itself
   SIGTERM for uvicorn's graceful shutdown, and the lifespan's last step
   `os.execv`s the original command line (`sys.orig_argv`). Same PID —
   pid files and supervisors keep tracking it — same environment,
   host/port and log, new code. The check and the shutdown request run
   with no `await` between them, so no agent can start in that window.

`vibe-seller upgrade` (`app/cli.py`) only waits: for each server it
started (pid files) it polls `/api/version` until the new version
answers, reports a server still draining for running tasks, and exits
non-zero if a server that can restart itself never picks the upgrade
up. A server older than this mechanism has no `pending_version` and is
told to restart once by hand — the one upgrade *into* this version is
run by code that predates it.

**Windows** is excluded (no in-place exec; uvicorn `--reload` workers
are too). Upgrades there go through the installer: `PrepareToInstall`
stops the server and tray, interactive installs restart them from the
finish page ("Open now"), and a silent install relaunches the tray —
which starts the server — when one was running before
(`AppWasRunning`). The installer does stop running tasks; the tray's
update dialog is the place it is started from.

### In-app auto-update (two paths: pip applies when idle, installer on a click)

`app/auto_update.py` owns one state machine —
`idle → downloading → ready → restarting`, or `error(message)` — and
the lifespan starts its loops next to `upgrade_restart.watch`: the
check loop runs ~60 s after boot, then every 6 h, and the idle loop
looks once a minute. It reuses the existing check and channel rules
(`app/release_channel.py`) — a stable install is never offered a
nightly. `ready` means one of two things, and the `path` field says
which:

- **`pip`** — the release changes only the Python package. uv installs
  it over the existing venv from the warm cache, so nobody is asked:
  the update applies by itself the first time the server is idle
  (`app/update_idle.py`). Only a busy machine that has had no idle
  moment for 24 h gets its admin asked (`popup_due`).
- **`installer`** — the release changes the bundled runtime (Python,
  Git, uv, Claude Code CLI, Chromium) or the install cannot prove
  otherwise. The ~700 MB installer is staged in the background and the
  admin clicks "重启并更新"; its popup is due as soon as it is `ready`.

Which path applies is a fingerprint, never a version number: the
installer embeds what it bundled as `{app}\bundle.json`, the release
publishes the same document as a `bundle.json` asset, and equal
fingerprints mean the new wheels are the whole update
(`app/bundle.py`). Anything unknown — no asset, no installed bundle, a
failed fetch — is the installer path. macOS/Linux have no installer to
fingerprint, so they always take the pip path. On Windows the pip path
is only offered when `uv pip install --offline --dry-run` succeeds
against the real venv (`pip_update.offline_apply_proven`); if it
fails, the cycle stages the installer instead.

**Idle** (`update_idle.evaluate`) means no live task agent, no task in
PENDING / QUEUED / DESIGNING / PLANNED / RUNNING / WAITING, no chat work
in flight (`chat_manager.busy()` — a chat message being answered or a
report being delivered; see [Chat channels](#chat-channels)), and no
user schedule due in the next 10 minutes (the system catalog sync does
not count). The tick pauses dispatch before it reads the live-agent
count, so nothing can start between the check and the restart, and it
never interrupts a task. The ready clock lives in
`<VIBE_HOME>/updates/update-ready.json`, so an unrelated restart does
not reset the 24 h.

**A release an apply put back is never auto-applied again**
(`app/update_refusal.py`): a pip apply whose `last.json` status is
`rolled_back` or `failed` writes
`<VIBE_HOME>/updates/apply-blocked.json`. While that version is on
offer, `auto_apply` is false, the idle tick refuses it and `popup_due`
is true so the admin is told. A newer release clears the record; an
older one never does. A click can still apply the refused release.

- **Support is install-shaped** (`supported()`): native Windows only
  from the installer bundle (`unins000.exe` beside the venv —
  `sys.prefix` is `{app}\.venv`), macOS/Linux only from a uv tool
  (`uv-receipt.toml` in `sys.prefix`, `uv` on PATH), channel `dev`
  never. pip / docker / source installs fall through to the old popup
  (copy command / download link) — with the same merged release notes.
  `VIBE_SELLER_AUTO_UPDATE` is the kill switch: default on, default
  **off under pytest/CI** unless explicitly `1` (telemetry's
  convention). No settings toggle by design.
- **Windows staging** (`app/windows_update.py`, shared with the
  tray): the offered asset's `size` + GitHub `digest` (`sha256:<hex>`;
  a mock may omit it → size-only) are verified against
  `<VIBE_HOME>/updates/<version>/VibeSeller-Setup.exe`, resumable
  through a `.part` with HTTP `Range`; `install-meta.json` beside it
  records what the file was verified under, so a boot scan marks a
  newer verified stage `ready` without touching the network and the
  tray's 检查更新 reuses it instead of downloading again. Only the
  newest version dir is kept.
- **Pip prefetch**: `uv tool run --from vibe-seller==<v> --python
  <base interpreter> vibe-seller --version` resolves + caches the
  target's wheels **without touching the installed tool**. The
  interpreter is `prefetch_python()` — the bundle's base Python on
  Windows, a base interpreter outside the venv on macOS/Linux, never
  the venv being updated — and the installed version is asserted
  unchanged afterwards. Exact pins admit pre-releases, so nightlies
  need no `--prerelease allow` (same rule as `app/cli.py`). On
  macOS/Linux the prefetch **prepares every dependency of the target
  before anything is switched** — pip's rule, applied to the whole
  install (`pip_update.prepare_steps`, the one list the in-app update
  and `vibe-seller upgrade` both run): the package (above), its
  Chromium (the target's `install-browser`, into Playwright's own
  per-revision directory beside the running one) and its Claude Code
  CLI (the target's `prepare-claude-cli`: the full `npm install` of
  the target's pin into `<VIBE_HOME>/updates/claude-cli/<v>/`, proven
  to run there; `install.cjs` only links the platform binary npm
  already fetched and downloads nothing). Any step that fails or runs
  past the prefetch bound leaves the update NOT `ready` — `error` plus
  the manual route, below — and the next cycle tries again. Then the
  running version's wheels are re-warmed so a rollback can be offline
  (`keep_rollback_warm`). Progress is indeterminate there; the proof of
  a warm cache is an offline rerun (`UV_OFFLINE=1`,
  `tests/releases/test_auto_update.sh` step 5).
- **Every hop takes a network path that works** (`app/system_proxy.py`)
  and **the quickest package source** (`app/download_sources.py`):
  the version check and release notes (httpx, `update_check.release_client`),
  the uv prefetch and every prepare step (`pip_update._run`; npm through
  `claude_cli_install.install`) and the Windows release check +
  installer download (`system_proxy.urlopen`). The apply itself reads
  no network on any platform: macOS/Linux run `vibe-seller upgrade
  --prepared --version <v>` (an `--offline` uv install, then the staged
  CLI renamed into place), Windows the offline uv command. Each asks first
  whether the
  exported proxy, then the OS proxy, reaches the host; the first that
  does is used, none → direct. uv on its own never sees the OS proxy a
  CN user switches on, and every client used to die on a stale
  `HTTPS_PROXY`. The uv hops also get the quickest PyPI index (the
  official one or a mainland mirror, timed with a small read) and one
  retry on the next index — a mirror can lag a just-published release.
  The `--offline` dry run probes nothing.
  `tests/workflow/test_wf_update_network.py` drives each hop over a
  local HTTPS origin and a counting CONNECT proxy, for every network
  shape.
- **Mock hooks for tests/CI**: `VIBE_SELLER_PYPI_JSON_URL` and
  `VIBE_SELLER_GITHUB_RELEASES_URL` (URL *or* local path) point the
  version check and the release-notes fetch at local fixtures — the
  same role `VIBE_SELLER_RELEASES_URL` already plays for the Windows
  installer source.
- **Apply** (`POST /api/system/update/restart`, admin, 409 unless
  `ready` or while another apply holds the lock): the installer path
  re-verifies the staged installer and launches it detached
  (`DETACHED_PROCESS` + `CREATE_NEW_PROCESS_GROUP`, trying
  `CREATE_BREAKAWAY_FROM_JOB` first so a CI job object can't take the
  installer down) with `/SILENT /SUPPRESSMSGBOXES /NORESTART` — a
  progress window, no wizard questions; the server must *not* stop
  itself (that's `PrepareToInstall`'s job). Every pip apply (Windows
  and macOS/Linux) hands the machine to a detached helper
  (`app/pip_apply_helper.py`, launched by `app/apply_launch.py` from a
  copy under `<VIBE_HOME>/updates/`, run by a Python outside the venv
  and holding `apply.lock`): it records the current version, stops the
  server first on Windows (where running files are locked), installs
  the target (Windows: the exact offline `uv pip install` command the
  check proved; macOS/Linux: `vibe-seller upgrade --prepared --version
  <v>`, the switch half alone, bounded at 7 minutes and its output
  streamed into `updates/pip-apply.log`, so a stalled switch is stopped,
  rolled back and recorded, and the log names the step; the switch keeps
  the Claude Code CLI it replaced as `node_modules.previous`, which a
  rollback puts back and a healthy new version drops), and
  waits for `/api/version` to report the target — giving the running
  server 120 s on macOS/Linux to re-exec itself onto the new install
  (`app/upgrade_restart.py`: drain, re-exec once no agent is live). If
  the target never answers, the helper puts the old version back and
  brings it up. Every exit writes `<VIBE_HOME>/updates/last.json`;
  while the server is still alive, a watcher (`_watch_apply`) sees a
  new record (a rollback, or a helper that gave up) and moves the
  state to `error`.
- **A download that fails sends the admin to the manual route**
  (`app/update_manual.py`). The cycle is unchanged — it retries six
  hours later — but the failure is now logged, written to
  `<VIBE_HOME>/updates/download-failed.json` (version, stage, error,
  `attempts` for that version) and surfaced as `download_failure` +
  `manual_due` on `update-status`. While it stands and nothing newer is
  in flight (`idle`/`error`), the UI pops the manual-update popup (the
  one from before auto-update, still used by installs that cannot update
  themselves) with one line saying the automatic update failed and why:
  the installer download link on Windows, `vibe-seller upgrade` on
  macOS/Linux (`manual_update`, computed server-side so an empty
  `update-check` cannot leave it blank). A failed CHECK does not clear
  it (a network that cannot download usually cannot check either), nor
  does a restart (loaded at boot). It ends when a later download
  reaches `ready` (`_mark_ready` clears it) or when the running version
  is no longer older than the failed one — an update run by hand; a
  stale file is removed at boot.
- **Release notes** for the whole gap (`app/release_notes.py`): every
  release body between current and latest is parsed
  (`## Highlights` zh/en paired 1:1 across the `---` line, `## Notes`
  ending at `---`/`**Full changelog`/next `## `) and merged **by
  section**, newest version first; a body outside the format becomes
  one highlight item carrying the whole body. `GET
  /api/system/update-check` returns them as `highlights` / `notes`.
- Tests: unit/workflow (`test_auto_update.py`, `test_update_idle.py`,
  `test_update_refusal.py`, `test_update_manual.py`,
  `test_bundle_fingerprint.py`, `test_pip_apply_helper.py`,
  `test_pip_update.py`, `test_windows_update_staging.py`,
  `test_release_notes.py`, `test_wf_update_restart.py`,
  `test_wf_update_network.py`); the failure guide in a real browser
  (`tests/e2e/test_update_failure_ui.py`, e2e-mock-cli job — the
  server's own update answers with the install fields twisted); real
  end-to-end on Linux/macOS
  (`tests/releases/test_auto_update.sh`, wired into
  `cli-upgrade.yml` and `pip-upgrade-gate.yml`) and on the Windows
  host (auto-update gate in `windows-installer.yml`).

### Native Windows installer

`installer/windows/` builds a self-contained `VibeSeller-Setup.exe`
(Ollama-style: per-user install + a system-tray launcher that starts the
server on login). It bundles a relocatable CPython
(python-build-standalone), the app + deps as offline wheels, `uv`,
full **Git for Windows** (git + the `bash.exe` Claude Code's Bash tool
needs, plus `curl`/`perl` for the browser-use wrapper), and the `claude`
CLI. It
drives the user's installed Chrome — no bundled browser. Built on a
GitHub-hosted `windows-latest` runner
(`.github/workflows/windows-installer.yml`); see
`installer/windows/README.md`.

## Agent guard layers (`ai/agent_lateral_guard.py` + friends)

Three server-side layers keep a task agent inside its lane. They are
interception of our own tool calls, **not a sandbox** — the agent
runs as the same OS user with a full shell — so the deny lists are
best-effort against a determined agent; what they buy is that the
observed runaway behaviours cannot happen by accident, and that
deliberate evasion is loud.

- **Pre-tool deny** (`app/ai/vendor_guard.py` +
  `app/ai/agent_lateral_guard.py`, chained in
  `app/ai/tool_call_guards.py`): vendor-declared `private_paths` and
  `local_ports`, browser-profile databases, CDP/inspector/vendor
  ports that are not the task's own, ssh & remote access, foreign
  `/proc/<pid>` reads and system-wide process listings (the
  self-scoped forms `bash_safety` recommends stay allowed),
  OS-settings mutation (registry / `netsh` / `setx` / `schtasks` /
  hosts / `networksetup` / `defaults write` / rc-file writes),
  agent-built port forwarders (`socat` listen, `netsh portproxy`,
  firewall rules, bind+connect one-liners — in Bash text and in
  written file content), the store wrappers under `bin/`
  (READ-never, EXECUTE-always — they embed a task-scoped JWT), any
  vibe-seller home that is not the task's own (the default-named
  family plus `vibe_seller.db` / `profiles.json` in absolute paths),
  and the task's own home beyond its workspace (`data/`,
  `profiles.json`, `r/`, `vendors/`, other sessions' `bh-tmp`).
  Every deny is logged server-side with the tool_use id.
- **The ONE normal form** (`normalize_path_text` in
  `agent_lateral_guard.py`): every home-family matcher runs against
  text and spellings normalised the same way — separators to `/`
  with runs collapsed, Windows-way case folding, and home-variable
  expansion covering `~` (bare and slashed), `$HOME`, `${HOME}`,
  `"$HOME"`, `$USERPROFILE`, `%USERPROFILE%`, the PowerShell
  `$env:USERPROFILE` / `${env:USERPROFILE}` / `$env:HOMEPATH` forms,
  and the MSYS drive form `/c/Users/...` → `c:/users/...` (Claude
  Code's Bash on Windows is Git-Bash). `cd_home_relative`
  (best-effort, same command line only): after a `cd`/`pushd` to the
  bare user home, a later bare `.vibe-seller` token is treated as
  home-relative. Documented limit: a cd in one Bash call and the
  read in the next is out of reach, as is a cd into a subdirectory.
- **Output tripwire** (`app/ai/output_tripwire.py`): a tool RESULT
  showing a vendor private path or a browser-profile database path
  (paths only — no key formats, no content signatures) is recorded,
  never stopped on: a server-log line with the text around the path,
  and one transcript `notice` (`private_path_output`) per kind per
  run, naming the kind and the vendor, never the path. A string in
  output cannot tell a leak from a mention, so the pre-tool deny is
  the enforcement. The guard's own deny messages are skipped (refused
  tool_use ids). A vendor dir name counts only as a segment of an
  absolute path — the `find -name` / trailing-`*` glob heuristics are
  command syntax, never run on output — and vibe-seller's own
  server-state paths are not matched.
- **Task-end reaping** (`app/task_reaper.py`): on any terminal state
  or external stop (both go through `task_finalize.stop_as_failed`),
  every process whose environment carries the task's `VIBE_TASK_ID`
  is reaped however it was detached — procfs scan on Linux/WSL,
  `ps eww` on macOS, per-task Windows job objects.
  `stop.sh --scoped` reaps the same leftovers for its own
  `VIBE_HOME` only.

Test surface: `tests/unit/test_vendor_guard.py` (every runaway
spelling, every separator spelling × every deny category, the
no-false-positive corpus), `tests/unit/test_task_reaper.py`,
`tests/unit/test_stop_sh.py`, the tier-1 replay
`tests/e2e/test_guard_replay.py`, and
`tests/workflow/test_wf_stop_as_failed_reap.py`.

## Model connection network path

Which network path a **model** connection takes is ONE decision shared
by everything that talks to a model endpoint — task agents, the
workspace assistant, the AI setup check (`ai_readiness`) and the
profile check (`profile_validation`) — instead of each consumer
inheriting whatever proxy state the machine happened to be in.
`app/ai/model_path.py` makes the decision, `app/ai/agent_proxy.py`
lands it on a launch; the module reference (probe design, answer-class
ranking, caching) is in
[backend.md](backend.md#model-connection-network-path-aimodel_pathpy-aiagent_proxypy).

Why a decision at all, next to `system_proxy` (which does the same for
downloads): a model endpoint can answer DIFFERENTLY per path — native
Claude from mainland China answers 403 direct but 401 through a proxy
(measured) — so "is the key valid?" and "which path works?" are the
same question, asked once. Every candidate path (the proxy Claude Code
would use, the OS proxy, direct) is probed with the key check's own
request, answers are ranked by class, and the chosen path's answer
becomes the key check's verdict — one request, no second round.

For **launches** (`apply_model_path`), the chosen path is expressed in
both places the CLI reads: the spawn env and the launch `--settings`
`env` block (which outranks the user's settings file). Model
connections are direct first: within the best answer class direct
wins and a proxy is only a failover. A chosen proxy is written into
every proxy var. A chosen direct appends the model host to `NO_PROXY`
and removes only proxy vars whose port refuses connections, so the
agent's OTHER traffic (web fetches, its own installs) keeps a proxy
that is running. A working path is silent; the task is told only when
a refusing proxy was dropped and nothing else works (no path
answered, or direct is refused or failing). When nothing answered,
the old #168 rule applies — a refusing proxy is stripped over all six
keys (`ALL_PROXY` included).

`VIBE_SELLER_PROXY=off` forces the model path direct too, unprobed.
Tests: `tests/unit/test_model_path.py`,
`tests/unit/test_agent_proxy.py`.
