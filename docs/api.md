# API Routes

All routes prefixed with `/api/`. When `auth_required` is enabled (see Settings), routes require JWT auth via httpOnly cookie, except a short public list: the sign-in and status probes, health and version, reading settings, what the login page loads (system info, update check, plugins, language), one-time upload links, the OAuth callback and the like. The exact list, with the reason for each, is `PUBLIC` in `tests/workflow/test_wf_every_route_needs_auth.py`, which fails when the routes and the list differ. In particular, anonymous consumers cannot open the `/api/sse` event stream when auth is required. When `auth_required` is disabled (default), all routes return the default admin user without authentication.

A request may also carry a personal API token (`vst_…`) as `Authorization: Bearer vst_…`. Such a token is always checked against the token table — an unknown, revoked or expired one is a **401 even when `auth_required` is off**. Any other bearer value keeps the JWT/cookie behaviour described above.

External agents connect over the MCP endpoint at `/api/mcp` with a `vst_` API token — see [Connect an external agent](agents.md).

## `auth.py` — Authentication

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/auth/status` | **Public.** Returns `{ auth_required: bool }` |
| POST | `/api/auth/login` | Login with `identifier` (username or email) + `password`; sets httpOnly cookie. If `identifier` contains `@`, matches by email; otherwise by username. |
| POST | `/api/auth/logout` | Clear auth cookie |
| POST | `/api/auth/refresh` | Roll the session cookie forward by another 24h window (the frontend keepalive calls it on real activity). **Refused (403) for API-token callers** — a `vst_` credential must never be traded for a session JWT that outlives the token's revocation. |
| GET | `/api/auth/me` | Return current user (includes `username`, nullable `email`) |
| PATCH | `/api/auth/me/language` | Body `{language}` (the page's i18n tag, kept as sent, trimmed to 35 characters; empty → 400). Records the UI language the user's page is in (`users.ui_language`), reported on sign-in and on every switch; text the ads service writes for this person is asked for in it as `lang`, and the service reads the tag (`app/user_language.py`). |
| PATCH | `/api/auth/me/password` | Change own password (`current_password` + `new_password`) |
| PATCH | `/api/auth/me/profile` | Update own profile: `username`, `name`, `email` (nullable, `EmailStr`), `plan_mode_default`. Admin can change email; send `null` to clear email. |

### Personal API tokens

A personal API token lets an external agent (Claude Code, Codex, …) call
the API as the user who minted it — the token carries the owner's role,
there are no scopes. The plaintext (`vst_` + 32 random bytes) is shown
**once**, in the creation response; only its SHA-256 hash is stored.

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/auth/tokens` | List the caller's own live tokens: `[{ id, name, prefix, created_at, last_used_at, expires_at }]`. Never contains the secret; revoked tokens are omitted. |
| POST | `/api/auth/tokens` | Create a token. Body `{ name, expires_in_days? }` — `expires_in_days` defaults to `90`, `null` means "never expires" (1–3650 otherwise). Returns the token fields **plus `token`** (the plaintext, shown once). The `ai_bot` role cannot mint tokens (403), and neither can an API token (403 — a token must never beget another credential). |
| DELETE | `/api/auth/tokens/{id}` | Revoke one of the caller's own tokens. Another user's token id, an unknown id and an already-revoked id all return **404** (never 403 — that would confirm the id exists). |

**API tokens never read secrets back, on MCP or REST** — and neither
does anyone else: see [Stored secrets are write-only](#secretspy--stored-secrets-are-write-only-for-every-caller)
below. Every request passes through one guard
(`app/rest_secret_guard.py`, the same classifier as the MCP redaction
layer): any JSON response any caller receives has its
secret-classified fields masked — including the REST routes the web
UI's edit forms read (the profile list's `env` with
`ANTHROPIC_AUTH_TOKEN`, the chat-bot single GET's `webhook_url` +
`secret`). Non-JSON responses (SSE, file downloads) pass untouched.
The write side holds too: a mask a caller sends back through an
update route (`PUT /api/profiles/{id}`, `PUT /api/chat-bots/{id}`,
`PUT /api/vision/config`, `PUT /api/stores/{store_id}` for nested
`browser_config` secrets such as `adspower_api_key`, and email/Ziniao
account updates) is recognised as an echo of the read and the stored
secret is kept; a mask on a create-style route is a 400, never a stored `****`.


## `secrets.py` — Stored secrets are write-only, for every caller

No route returns a stored secret in a normal response — not to a
member session, not to an admin session, not to a `vst_` token, not
to the no-auth default admin. One middleware
(`app/rest_secret_guard.py`, the same classifier as the MCP redaction
layer) masks secret-classified fields out of every JSON response:
list/get/create/update answers carry the mask (`****` + last 4; a
webhook URL is masked whole, `****`) or a `has_secret`/`*_set` flag,
and non-secret neighbours (a profile's `ANTHROPIC_BASE_URL`) stay
readable. SSE streams and file downloads pass through untouched.

The write side of the same contract: a form that still holds the
mask — or an EMPTY secret field on an update (an untouched password
box posts `''`) — means **unchanged**; the guard restores the stored
value before the route runs. A mask on a create-style route (nothing
stored to keep) is a 400 naming the field. A member may OVERWRITE a
secret with a fresh real value; they can never read the stored one.
`POST /api/profiles/validate` takes an optional `profile_id` for the
same purpose: the Settings edit form names the profile it is about to
save, and masked keys in the probe env are restored against that
profile's stored env (a create probe sends the real key).

The two deliberate exceptions, curated and drift-guarded: minting an
API token (the fresh plaintext is shown to its creator exactly once)
and the reveal endpoint below.

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/secrets/reveal` | **Admin only**, and an interactive admin at that: members get 403 for every credential class, and ANY `vst_` API-token caller gets 403 (an admin's token included — tokens never read secrets). Body `{resource, id, field}` → `{resource, id, field, value}`. Resources: `profile` (`field` = one secret-classified env KEY, e.g. `ANTHROPIC_AUTH_TOKEN`), `chat_bot` (`webhook_url` / `secret`), `email_account` (`password`), `ziniao_account` (`password`), `vision` (`kie_api_key`; `id` unused), `dida365` (`client_secret`; `id` unused). Unknown resource/field, a missing id, or a field with nothing stored → 404. Every successful reveal writes ONE log line — `secret revealed: user=… role=… resource=… field=… via=…` — and NEVER the value. The response is `Cache-Control: no-store`. This powers the admin "Show / Copy full key" buttons next to masked fields in the UI. |


## `app_settings.py` — App Settings

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/settings` | Return app settings (public). Also carries server capabilities that are not stored settings: `max_agent_concurrency`, `default_schedule_timezone`, `install_id`, and `max_upload_size` (bytes, from `MAX_UPLOAD_SIZE` in `app/uploads.py` — the browser reads this instead of hardcoding a cap; see [Upload limits](#upload-limits)) |
| PUT | `/api/settings` | Update settings (admin only). Keys: `auth_required`, `telemetry_enabled`, `max_agent_concurrency` (int, 1-10; resizes the agent limiter in place — raising it starts already-queued tasks at once, lowering it never stops running agents and only caps new starts; see `app/ai/concurrency.py`), `default_schedule_timezone` (IANA name, validated via `ZoneInfo`; GET seeds with `get_server_timezone()` when unset), `task_retention_days` (int, 0-3650, default 30; controls the daily auto-cleanup job — 0 keeps tasks forever; run data (window capped at 180 days) and the transcripts of deleted tasks are still cleaned daily. See [docs/tasks.md § Task deletion + auto-cleanup](tasks.md#task-deletion--auto-cleanup)). A `telemetry_enabled` change also broadcasts `settings_changed` (`key`, `value`) on the SSE bus (see [events.md](events.md)) so open pages re-read what the switch gates (the web-access poll hides at once). |

## `cli_integrations.py` — Workplace CLIs (WeCom / Feishu / DingTalk / Google Workspace)

`{key}` ∈ `wecom`, `feishu`, `dingtalk`, `gws`. Design: [workspace.md § Workplace CLIs](workspace.md#workplace-clis-wecom--feishu--dingtalk--google-workspace).

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/integrations/cli` | Any signed-in user. One card per platform: `{key, title, binary, homepage, installed, version, enabled, auth: {usable, reason, identity, detail} \| null, login: {state, step, steps} \| null, setup: str \| null, needs_setup, notice: str \| null}` (`setup`: the page's form for a one-time setup — `google_client` for `gws`; `needs_setup`: the sign-in waits on it; `notice`: an i18n key the row shows until enabled, e.g. `gws_moved`) — a running login's link / code / QR are NOT in the list |
| GET | `/api/integrations/cli/attention` | Admin only; other signed-in roles get `{items: []}`. Enabled platforms whose authorization needs renewing: `{items: [{key, title}]}`. Platforms that were only downloaded or never signed in are not included. WeCom is checked with read-only CLI calls; other platforms use their stored sign-in state |
| GET | `/api/integrations/cli/{key}/expiry` | Any signed-in user. Fresh online check for the Settings card: `{expired: true \| false \| null}`. `null` means there is nothing to check (not a `checks_expiry` platform, not installed, or not signed in) or no answer told. Runs read-only CLI probes and can take a few seconds; it never logs in or renews anything |
| POST | `/api/integrations/cli/{key}/install` | Admin only. Download (or update to) the current release for this OS/arch, verify its checksum, prove it runs, flip `tools/{key}/install.json`; an enabled platform also gets the new version's skills. Errors carry `detail = {code, message}`: `code` ∈ `not_installed`, `not_signed_in`, `in_use`, `does_not_run`, `unsupported` (400), `download_failed` (502: download or integrity failure, each candidate URL named in `message`), `unexpected` (500); the page shows its own sentence for the code. The page calls it only to connect a platform: installed platforms are kept current by the daily `workplace_clis` sync job (`POST /api/sync/workplace_clis/run` runs it now) |
| POST | `/api/integrations/cli/{key}/login` | Admin only. Body `{enable_after?: bool}`. Start (or restart) the CLI's own login; returns the view `{state: starting\|waiting\|succeeded\|failed\|cancelled, finishing, url, user_code, qr, message, step, steps, hint, error, notices}` — `hint` / `error` (`timeout`, `enable_failed`) / each notice's `key` are i18n keys of the page (`integrations.cli.*`); `notices` is `[{key, detail, url}]` (e.g. `feishu_missing_scopes`, `feishu_no_refresh_token`, `dingtalk_cli_access`); `message` is the technical line the page folds under Details. With `enable_after`, the server enables the platform when the login succeeds; `finishing` is true from the sign-in until that is done, and the outcome is final only once it is false. A platform that is signed in already signs in again ("Sign in again") |
| GET | `/api/integrations/cli/{key}/login` | Admin only. The running login's view (404 when none) |
| POST | `/api/integrations/cli/{key}/login/paste` | Admin only. Body `{address}`. For a sign-in whose view has `paste_back` (gws): the address a browser on another computer ended on after approving; relayed to the CLI's local listener (`callback`) only if it is `http` on `localhost`/`127.0.0.1`, that port, and carries `code=` or `error=`. 400 `bad_address` / `no_login` |
| POST | `/api/integrations/cli/{key}/setup` | Admin only. Body `{payload}`. The one-time setup of a platform that has one (`setup` on its card): for `gws`, the text of the Desktop-app OAuth client JSON downloaded from Google Cloud, stored as its `client_secret.json`. 400 `google_client_web` / `google_client_invalid` / `not_installed` / `unsupported`. Until it is done, `POST …/login` answers 400 `needs_setup` |
| GET | `/api/integrations/cli/{key}/login/qr` | Admin only. The QR PNG once the CLI reported it saved (WeCom); `Cache-Control: no-store` |
| DELETE | `/api/integrations/cli/{key}/login` | Admin only. Cancel the login (kills the CLI process tree) |
| POST | `/api/integrations/cli/{key}/enable` | Admin only. 400 unless installed AND signed in. Installs the umbrella skill of the installed version at `.claude/skills/{key}/` — the agent then gets the skill and the CLI on its PATH |
| POST | `/api/integrations/cli/{key}/disable` | Admin only. Removes the umbrella; binary and login are kept |

## `users.py` — User Management (admin only)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/users` | List all users |
| POST | `/api/users` | Create user (`username` required, `name`, `email` optional/validated, `password`, `role`) |
| PUT | `/api/users/{id}` | Update user (supports `username`, `email`; send `email: null` to clear) |
| DELETE | `/api/users/{id}` | Delete the user: their API tokens are deleted with them, owned events are reassigned / activity detached, and the row is removed (hard delete — the UI's "delete" is not a deactivation). |

## `stores.py` — Store Management

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/stores` | List all stores |
| POST | `/api/stores` | Create a store. `platforms` / `countries` / `platform_countries` are optional and empty unless given (no default platform or country); `platform_countries` is the stored source and the two flat lists are derived from it (`app/store_platforms.py`). For a single-account vendor with stored credentials, creation revalidates the credential snapshot under the per-vendor account lock and returns `409` with `detail = {"code":"account_changed","message":"..."}` without creating a store if the account changed in flight; select the profile again. An external browser profile (`browser_oauth`) can bind only one store per identity: backend plus `ziniao_account_id` for account-scoped vendors, or backend alone for machine-login vendors. A duplicate create returns `409` with `detail = {"code":"browser_profile_already_bound","store_name":"...","message":"..."}`; a server-side name/slug collision similarly uses `code = "store_name_collision"` with `store_name`, `slug`, and `message`. The web UI translates these stable codes and safely interpolates their parameters, while `message` remains the English fallback for other API clients. Different external ids and different accounts for account-scoped vendors remain valid. Existing duplicate rows are not deleted or migrated; clean them up manually. |
| GET | `/api/stores/{store_id}` | Get store by ID |
| PUT | `/api/stores/{store_id}` | Update a store. A rename moves every slug-keyed dir to the new slug. A dir already at the new slug can only be an orphan of a deleted store (slugs are unique among live stores), so it is wiped first, never merged: the same rule a create of that name applies. |
| DELETE | `/api/stores/{store_id}?delete_files=` | Delete a store. Its files stay on disk unless `delete_files=true`, which removes every slug-keyed dir (`_store_managed_dirs`: `stores/<slug>`, `store-data/<slug>`, `bin/<slug>`, `browser_profiles/<slug>` and `<slug>-aux`). Deleting a single-account vendor's LAST bound store also deletes its registry-declared stored credentials in the same transaction; unrelated client settings and multi-account vendor accounts are preserved. |
| POST | `/api/stores/{store_id}/browser/start` | Start (or reuse) the store's browser; the store wrapper calls it lazily. A Ziniao store's client is brought up first — killed and relaunched in WebDriver mode when it is not answering, no flag (old wrappers' `?force=1` is ignored). `503` while Ziniao is still starting or the launch lock is busy (retry), `409` when another Ziniao account is in use. Every failure answers a typed body (`detail.code` / `message` / `hint`). The wrapper sends `X-Vibe-Task` (the task it serves — a failure that ends a task ends only this store's own live run), `X-Vibe-Start-Budget` (seconds its call waits; the route's waits are capped at that minus 5 s) and, after two start phases in a row without the browser, `X-Vibe-Start-Gave-Up: <code>` (starts nothing; ends the task typed). See [browser.md § Failed store-browser starts](browser.md#failed-store-browser-starts--the-typed-contract). |

## `tasks.py` — Task Management

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/tasks?store_id=&include_archived=&parent_task_id=&status=&limit=&cursor=` | List tasks, newest first (filter by store — id, name or slug — archived, parent task, or status; `limit` caps the count; `cursor` continues after the row a previous page ended on — the opaque token the hosted MCP `list_tasks` tool hands out as `next_cursor`; one that this server did not mint is **400**). `status`/`limit`/`cursor` are what `list_tasks` uses — they live in the route so both callers run the same query. |
| POST | `/api/tasks` | Create task (`store_id` is a store's id, exact name or slug — resolved by `app/store_refs.py`; an unknown or ambiguous name is one 404/400 naming the stores; the response carries `store`, the store's name). `plan_mode` resolves the same for every task: explicit wins, else the user's `plan_mode_default`. Optional `parent_task_id` creates a sub-task: it must carry a `store_id` (400 without) and its parent must be a top-level task (400 — depth is capped at 1, a sub-task cannot spawn). A sub-task created with no explicit `plan_mode` runs auto: the parent's mode already decided review. A sub-task created with no explicit `profile_id` runs on its parent's AI profile (not the caller's default). A parent that is a FANOUT-schedule fire is also refused (400); the batch's finalize task is not. An agent's `vibe_seller_create_task` never sends its own `parent_task_id`: the in-task MCP server sets it to the calling task. Task provenance (`source`) is derived server-side from the request context (`subtask` when `parent_task_id` is set, else `ui`) — it is not a request field and any body value is ignored. `title` is optional: when blank it is derived from `description` (first sentence, ≤50 chars) and, if that was lossy, replaced in the background by an AI-generated title on the task's own profile (`task_title` SSE event; skipped if the title changed meanwhile) — see `app/task_title.py`. |
| GET | `/api/tasks/attention` | `{waiting_tasks: [{task_id, title, store_id, kind, since, deadline}]}`, oldest wait first: tasks that move on only when a person acts. `kind: question` = a question waiting for an answer (live or parked); `kind: plan` = a plan waiting for this task's approval (`awaits_plan_review`: `planned`, review mode, not plan-only, not approved, so also a scheduled fire the user asked to change); `kind: reply` = any other wait only a person's message ends. Waits on an outside event, parents waiting on sub-tasks and review-schedule planners are left out. Drives the top banner. Registered before `/api/tasks/{task_id}`. (`tasks_attention.py`) |
| GET | `/api/tasks/mine/active` | `{count}` of the signed-in user's own tasks still in progress (pending/queued/designing/running). The frontend marks a survey moment (`survey_eligible`) only when it is 0 and the user is browsing, not looking at a task |
| GET | `/api/tasks/{task_id}` | Get task by ID |
| DELETE | `/api/tasks/{task_id}` | Cascade-delete a task and its full subtree (children, grandchildren, …). Removes dependent rows (`task_messages`, `task_attachments`), drops the on-disk workspace at `~/.vibe-seller/tasks/{task_id}/`, and best-effort stops any running agent. Refuses with 409 if any task in the subtree is in `designing` / `running` — caller must Stop first. Idempotent: returns `{ok: true}` even when the task does not exist. Cleanup logic lives in `app/task_delete.py` and is shared with the auto-cleanup job. |
| POST | `/api/tasks/{task_id}/retry` | Retry failed/completed task (clears plan_history, wipes workspace, and deletes the prior run's `ad_task_declarations` + `report_run_declarations` with its messages — a declaration belongs to the run, and a retried run has no files from it). A fired task follows its schedule's CURRENT mode: auto → a plain auto run; review → the approved plan is re-seeded so the retry executes it directly, and with no approved plan the retry is refused (409). A plan-only task (`is_plan_only`) is never re-seeded: retrying it re-attaches it as the schedule's current planner and re-writes the plan (409 if the schedule went auto or a newer planner exists). |
| POST | `/api/tasks/{task_id}/start` | The Run button, and the resume half of `defer_start`. `pending` or `failed` only. A `failed` task, or one holding a plan, is first set `queued` (error cleared, `task_update` emitted). A task with a plan goes to the plan executor, which runs it only if it was approved and otherwise plans again. Store tasks go through the queue, no-store tasks launch directly; the response `status` is the row's (`queued`, or `pending` for a fresh no-store launch) |
| POST | `/api/tasks/{task_id}/agent/stop` | Stop agent |
| POST | `/api/tasks/{task_id}/execute-plan` | Approve and execute a `planned` task's plan. Records `plan_approved_at`. 400 if the task is not `planned`, has no plan, or is plan-only (`This plan is approved on its schedule`). A store task goes `planned` → `queued`; a no-store task launches directly and stays `planned` until it starts |
| PATCH | `/api/tasks/{task_id}/review-plan` | Body `{plan_mode}`. Switch THIS task between auto and review-the-plan-first (the task-detail footer switch). Switching a task whose plan is parked for review (`planned`) to auto runs that plan, as `execute-plan` does. A switch while the agent runs reaches its live session too (`set_auto_approve_plan`), so the session's next plan follows the new mode, not the one it was launched in. A plan is reviewed once per task: after approval, re-plans run whatever the switch says. Never changes the user's default (`plan_mode_default`, set via `PATCH /api/auth/me/profile`). |
| GET | `/api/tasks/{task_id}/questions/pending` | The question the task waits on: live in the session, being parked, or parked on a WAITING row (`source: live\|parked`); `{pending: false}` otherwise |
| POST | `/api/tasks/{task_id}/questions/answer` | Answer agent question (batch). Live session → delivered in-process (`{ok: true}`); parked question → written as the user's turn, task re-queued and resumed (`{ok: true, resumed: true}`); an answer that races a timed-out wait waits for the park first |
| POST | `/api/tasks/{task_id}/result` | Record task result summary (agent-only via MCP `vibe_seller_set_task_result`). Does NOT transition status; `_auto_run_task` handles that. |
| POST | `/api/tasks/{task_id}/error` | Record unrecoverable task error (agent-only via MCP `vibe_seller_set_task_error`). Does NOT transition status; `_auto_run_task` sees `task.error` during cleanup and transitions to FAILED. |
| POST | `/api/tasks/{task_id}/ad-declaration` | Declare what THIS PHASE of an ad task is for, before any browser work (agent-only via MCP `vibe_seller_declare_ad_task`). Body: `{kind, scope}` where kind ∈ audit/change/create/execute/investigate — `change` is a change the USER named ("lower widget-006 to 1.00"): no coverage, no store-rule judgement on that row, still confirmed; a request to change bids you pick is a one-campaign `audit`. There is no `edit`. `scope` = `{combos[], campaigns[], products[]}`; **absent `combos` means every marketplace the store sells on**. Append-only, one row per declaration. Like every check, one round: within a turn, narrowing at the same kind or correcting `investigate` → `audit` is always accepted (`ad_declaration.supersedes`); any other re-declaration is answered 409 once, and the same call again is recorded as declared. `execute` normally follows a user reply to a declared `audit` or `change` (this task's or its parent's); without one it is 409 once, and on a second call the frozen changes are posted to the conversation marked as not confirmed by the user. On accept, mirrored to `AD_TASK.json` in the task workspace for the stop gates (the row stays authoritative). |
| POST | `/api/tasks/{task_id}/ad-tables/sync` | Merge this task's ad tables into its store's three tables (agent-only via MCP `vibe_seller_sync_ad_tables`; `tasks_ad_tables.py` → `app/ads_store_tables.sync_task`, run off the event loop). No body. The agent calls it after writing this run's `TARGETS.tsv` / `SEARCH_TERMS.tsv` and after each `EXECUTION_LOG.tsv` row. Response `{task_id, store, campaigns_replaced, rows_written, rows_skipped, change_rows_appended, problems[]}`. It never fails on bad input: a file or row it cannot use is skipped and named in `problems`, so the agent can see it. A task without a store is a no-op (`store: null`). See [subsystems.md § Store ad tables](subsystems.md#store-ad-tables). |
| GET | `/api/tasks/{task_id}/ads-workspaces` | `lang?`. The ads workspaces this task's agents opened: `{workspaces: [card]}`, each the service's own card, shown as it came. Off or never registered → `[]`; the service down → `503 ads_service_unavailable`. Also in the external MCP `get_task` as `ads_workspaces`. |
| POST | `/api/tasks/{task_id}/ads-workspaces/{workspace_id}/link` | Body `{origin_task_url?, lang?}`. `{url}` — a one-time link minted now, never stored |
| POST | `/api/tasks/{task_id}/ads-workspaces/{workspace_id}/execute` | Body `{token, lang?}` — the workspace page sent the person back: the service's go-ahead is posted once as their message. `{posted}` |
| POST | `/api/tasks/{task_id}/report-declaration` | Declare that this task IS a monthly report-download run, and for which month (agent-only via MCP `vibe_seller_declare_report_run`). Body: `{month: "YYYY-MM"}` — the only thing declared; the expected file list stays server-derived (`app/deliverables/manifest.py`, from the store's capabilities and the calendar), because a denominator the run authors is the one that once reported "9 of 9" against a set of 19. Store-scoped only (400 otherwise: an orchestrator has no store row to derive from). The month must be one that has ENDED — the derived reporting month, or an earlier one for a back-fill the user asked for; the current or a future month is 400, and the refusal names the expected month. Append-only like the ad declaration, and every declared month is owed, so re-declaring can shed nothing. Answer carries `expected_files`, the same list the check will grade against. |
| GET | `/api/tasks/{task_id}/schedule-state/{key}` | Read a cross-run cursor persisted by a prior run of the same schedule (agent-only via MCP `vibe_seller_get_schedule_state`). Scope resolved server-side from `task.schedule_id`; non-scheduled tasks → 400. Response omits `schedule_id` so the MCP tool output cannot leak it to the agent. Keys must match `[A-Za-z0-9_.-]{1,64}`. |
| PUT | `/api/tasks/{task_id}/schedule-state/{key}` | Upsert a cross-run cursor (agent-only via MCP `vibe_seller_set_schedule_state`). Body: `{value: string}` (non-empty). Uses SQLite `INSERT ON CONFLICT DO UPDATE` so concurrent manual triggers can't race the PK insert. Same scoping / key rules as GET. Typed keys: `email_watermark` must be a unix epoch seconds integer string (regex `^[0-9]{1,15}$`) — ISO timestamps are rejected because lex compare with microseconds / timezone variants is unsafe. |
| POST | `/api/tasks/{task_id}/schedule-draft` | Draft a schedule from this conversation (agent-only via MCP `vibe_seller_draft_schedule`; `app/routers/schedule_drafts.py`). Body: `title`, `prompt`, `scope` (`store` / `all_stores` / `each_store`), `store_id` (store-less task with scope `store`), optional `files` (workspace paths of input files every run needs — resolved like `set_task_result` files, confined to the task workspace; one that cannot be attached is a 400 naming it; each is staged and listed in the draft as `{id, file_name, file_type, file_size}`) and the timing the user stated (`schedule_type`, `interval_value`, `schedule_time`, `schedule_day`, `timezone`). A store task drafts for its own store only (any wider scope → 400 `schedule_scope_outside_store`); a sub-task or planner → 400. Supersedes this task's earlier unsaved drafts. Stores a `schedule_draft` task message and emits `schedule_draft`; nothing is scheduled until the user saves the prefilled form. |
| POST | `/api/tasks/{task_id}/schedule-draft/{draft_id}/dismiss` | The user closed the draft's form without saving: `open` → `dismissed` (idempotent; a saved draft → 409). The agent is told at its next turn. |
| GET | `/api/tasks/{task_id}/mailboxes` | The task's mailboxes — what MCP `vibe_seller_email_info` returns (`app/routers/task_mailboxes.py`). Scope resolved server-side: a store task gets only its store's mailboxes (naming another store with `?store_id=` is a 403); a task with no store gets every mailbox, or one store's by `?store_id=` (id or slug). Same body as `info-by-store`: per account `can_read` / `read_problem`, `can_send` / `send_problem` (`app.email.access`), `stores`, DB path and attachments dir; with no mailbox, `{accounts: [], note}`. |
| POST | `/api/tasks/{task_id}/mailboxes/send` | Send from one of the task's mailboxes (MCP `vibe_seller_send_email`). Body: `{account_email, to, subject, body, body_html?}`. **404** naming the task's mailboxes when the address is not one of them (another store's included); **403** with why when the mailbox cannot send. |
| POST | `/api/tasks/{task_id}/mailboxes/sync` | Sync one of the task's mailboxes now (MCP `vibe_seller_sync_email_now`; 30 s cooldown). Same 404 scoping as send; **502** with the error when the sync fails, which is recorded on the mailbox (`sync_error`) until a sync succeeds. |
| GET | `/api/tasks/{task_id}/messages` | Get agent chat history |
| POST | `/api/tasks/{task_id}/messages` | Send chat message to agent; if task is in `waiting` status, also wakes the task (response includes `woken: true`). On a task at `planned`, the message is a plan REJECTION: the route flips it to `designing` and the text becomes the re-plan feedback — there is no neutral "comment" channel into a planned task. A different `profile_id` switches the task to that profile and RESUMES its CLI session. When the conversation carries a picture and that profile's model is labelled text-only, the switch is refused: the message is stored, no model is called, the task turns `failed` with `error_category: model_cannot_see_images` and keeps its profile, the response says `profile_switched: false`, and the next message to a model that sees pictures also delivers this one. See [backend.md](backend.md#changing-the-model-under-a-conversation-aimodel_switchpy). |
| GET | `/api/tasks/{task_id}/files` | List agent-generated files in task workspace (non-symlink, non-dot files in task root) |
| GET | `/api/tasks/{task_id}/files/{filename}` | Download a task output file (path traversal protected) |
| GET | `/api/tasks/{task_id}/turn-files/{snapshot_id}.zip` | Every file one turn handed over, as one ZIP: the turn's copies plus its live-linked files (`turn_zip_members`), each re-checked against the attach rules. 404 for an unknown turn |
| GET | `/api/tasks/{task_id}/turn-files/{snapshot_id}/{name}` | Download a turn's own copy of a file it handed over (`set_task_result` `files`, `app/turn_files.py`). Same access as the file route; `snapshot_id` is a hex uuid and `name` one component. The copies live in `<task>/.turn-files/`, which the file list and ZIP never show |

`TaskResponse` includes `created_by_name: str | null` — the creator's display name resolved from the users table (defaults to `"admin"` if not found).

`TaskResponse.plan_approved_at` is when the plan on the task was approved (Confirm, or copied from a schedule that approved it). Null with no `started_at` means nobody approved it, so it does not run.

`TaskResponse` also carries the usage meter's totals across every run: `cost_usd`, `input_tokens` (uncached), `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `num_turns`, plus the main agent's latest `context_tokens` / `context_window` / `usage_model`, and `cost_basis` (`catalog` = priced from the provider's per-token rates, `included` = plan / free model, `unpriced` = tokens only). The same fields stream live as the `task_usage` SSE event. See [subsystems.md § Task usage meter](subsystems.md#task-usage-meter--price-catalog-model_pricing).

### `POST /api/tasks/{task_id}/result` — what `set_task_result` checks

The submission is retained first (`submitted_result`), so a refusal (400)
annotates it rather than discarding it. Then every check below runs.

Every check gets **one round**, and a submit is refused at most once
(`task_submission.apply_round`): if any check reports for the first time
on the task, the submit is a 400 listing everything every check found;
a check that already had its round never refuses again, so the next
submit is accepted with the findings as caveats (`review_gaps`).
Findings that contradict each other — or a change the user did not
approve — are also marked with a banner at the top of the result, and
of the retained submission, so a run that ends after the refusal still
ships the warning.

1. **Report deliverables** (`app/deliverables/gate.py`): a run that
   DECLARED itself a monthly report download (`vibe_seller_declare_report_run`,
   one month or more) delivered every report the calendar and the store's
   capabilities say that month owed. A task with no declaration is not
   checked at all — folder names, file counts and the shape of the result
   are not obligations.
2. **Skill-declared gates** — only those named in the `gates:` frontmatter
   of a skill the task loaded (bindings persist per task under
   `data/gate_bindings/`). The ad skills (`amazon-ads`, `noon-ads`)
   declare `ad_changes` and `ad_coverage`; `review-collect` declares
   `review_completeness_review` and `review_output_gate` (every enumerated
   product collected into well-formed `reviews/v1` JSON); `amazon-listing`
   declares `upload_verdict` (`app/ai/stop_gates/listing_upload_gate.py`)
   — a listing batch this turn started uploading to the live account
   should have a clean `BATCH_<id>_VERDICT.json`.

   It arms on the upload, never on an earlier step: `bh_upload_flatfile.py`
   writes `UPLOAD_ATTEMPT.json` when it is about to put the file on the
   live page. Downloading or inspecting a template arms nothing, so a run
   that only read a category is no longer refused for an "unverified
   upload".

**Ad gates read fixed-header TSVs, never the report prose.** An audit
writes `CAMPAIGNS.tsv`, `TARGETS.tsv`, `SEARCH_TERMS.tsv` and
`CHANGES.tsv` in the task dir; execution writes `EXECUTION_LOG.tsv`
(parsed by `app/ai/stop_gates/ad_tables.py`). The agent calls the
`vibe_seller_sync_ad_tables` MCP tool (route
`POST /api/tasks/{task_id}/ad-tables/sync`, `app/ads_store_tables.py`)
to merge this run's tables into the store's three tables under
`store-data/<slug>/ads/` — that dir is server-owned, and every
workspace write path refuses it (`app/workspace/paths.py`). The
column contract the agent follows is
`app/skills_v2/amazon-ads/references/data-contract.md` (`noon-ads`
ships a byte-identical copy) — that file is the
source of truth; do not restate it.

- `ad_changes`: `CHANGES.tsv` obeys the store rules (`ad_rules.py` —
  `acos_no_lower`, `cpc_floor_multiplier`, `scale_roas`,
  `change_cooldown_days`, …; each default is overridable by a
  `key: value` line in `stores/<slug>/notes.md`) — on what an `audit`
  recommends. A `change` phase's rows are the user's own value, so the
  thresholds are not applied to them, only what the columns say (a real
  action word, a target bid for a bid action, a row that moves the way
  its action says); an `investigate` phase
  proposes nothing; every `EXECUTION_LOG.tsv` row matches an approved
  change (bid within 0.01); the cooldown reads a target's last change
  from the store `CHANGE_LOG.tsv` the sync wrote. Execution findings and
  broken tables are contradictions (banner); store-rule findings on a
  proposal are caveats, and so is the one-round nudge to call
  `vibe_seller_sync_ad_tables` for logged changes the change log does
  not hold yet.
- **Approval freeze**: when the phase declares `execute`, its
  `CHANGES.tsv` is copied to `data/approved_changes/<task_id>.tsv`, out of
  the agent's reach. Execution is checked against that copy (this task's
  or its nearest ancestor's), so editing `CHANGES.tsv` mid-execution
  changes nothing. A re-declared `execute` re-freezes; earlier freezes
  are kept, so changes made under them stay approved.
- `ad_coverage`: only an `audit` declaration owes coverage
  (`ad_declaration.owed_combos`) — every owed marketplace has rows in
  `CAMPAIGNS.tsv`, every live campaign has rows in this run's
  `TARGETS.tsv` / `SEARCH_TERMS.tsv`, and search terms reconcile with
  targeting spend. Spend that cannot be true (search terms above
  targeting) is a contradiction.

`vibe_seller_ads_call` (Ads API) is separately scope-checked against the
declaration by `ads_call_refusal` (`app/ai/ad_scope_access.py`).

## `agent_mcp/` — Hosted MCP endpoint (external agents)

Serves the Model Context Protocol so an external agent (Claude Code,
Codex, …) can drive tasks over HTTP. See
[Connect an external agent](agents.md) for the client-side setup.

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/mcp` | One JSON-RPC 2.0 message (or a batch) per call. Methods: `initialize`, `tools/list`, `tools/call`, `ping`, `notifications/initialized`. `initialize` issues an `Mcp-Session-Id` response header (clients may echo it on later calls; there is no server-side session state — a DELETE or re-initialize just mints a new id). One `application/json` document per call; a notification (no `id`) is answered with **202** and no body. |
| GET | `/api/mcp` | **405** — the endpoint is stateless and offers no server-to-client event stream. |

Auth is the same dependency the REST API uses (`get_current_user`), so a
session cookie, a `vst_` API token as `Authorization: Bearer vst_…`, and a
server with `auth_required` off all behave exactly as they do for the web
UI. A 401 carries `WWW-Authenticate: Bearer`.

One caller is refused with **403**: the AI bot, which the agents this server
runs act as (its JWT as a cookie or a Bearer header). They have their own
in-task tools, and the error names them. On a server with `auth_required` off,
a request with no credential cannot be told apart from the owner's and is
served as before.

The MCP text is composed per caller (`app/agent_mcp/capabilities.py`). A
request authenticated with a `chat_bot`-kind token (`ApiToken.kind`, the
server's own token for a chat binding — see [`chat_channels.py`](#chat_channelspy--remote-control-chat-bots-you-talk-to))
is the chat dispatcher: `initialize`'s instructions, `tools/list` and dispatch
are restricted to `CHAT_TOOLS` (find stores and tasks, start and steer them,
read their summaries, schedules — no `wait_task`, `guide`, workspace, settings
or skill tools), and filtered tool descriptions, `next_actions` and miss
hints follow the same set. A tool error that would point at a playbook drops
its `guide` field for a caller that cannot open one. Every other caller (a
user's own `vst_` token) gets the full external toolset.

**Transport rules** (checked before the body is parsed): the request's
`Content-Type` must be `application/json` (or any `+json` type; parameters
like `charset` allowed), else **415** — this keeps the endpoint out of the
CORS "simple request" class, so a webpage cannot drive an auth-off server
with a `text/plain` POST. `Sec-Fetch-Site: cross-site` is **403**. An
`Origin` header, when present, must be same-origin or in the app's CORS
allow-list, else **403** (non-browser clients send no `Origin` and are
unaffected).

Tools (`tools/call` → `params.name`, `params.arguments`): `get_started`
(this install's live state + per-intent readiness), `guide` (the
playbook tree — one topic per job), `list_stores`,
`list_tasks`, `get_task`, `get_task_log`, `wait_task`, `create_task`,
`upload_file`, `get_pending_questions`, `answer_question`,
`review_plan`, `image_request`, `send_message`, `stop_task`,
`retry_task`, `delete_task`, `task_files`, `read_knowledge`,
`workspace_file`, `manage_skill`, `workspace_assistant`,
`list_schedules`, `create_schedule`, `update_schedule`,
`delete_schedule`, `run_schedule`, `get_attention`,
`review_schedule_plan`, plus the Settings-page tools (`manage_store`,
`browser`, `manage_ziniao_account`, `manage_profile`, `app_settings`,
`manage_email_account`, `manage_chat_bot`, `manage_ticktick`,
`integration` — the workplace CLIs — and `ads_api` — the Amazon Ads
API binding; both admin-gated like their routes and answering
`needs_user_action` for logins and consent links) — one
tool per resource with an `action` enum, so the
list stays usable in a client's context. `manage_store` advertises its
`browser_backend` choices from the live vendor registry (including registered
plugin vendors), and `browser_oauth` is the selected vendor's profile reference,
not a Ziniao-only field. `manage_store` `create`
records only the platforms and countries it is given: leave them out
and the store has none (there is no `amazon` / `US` default). Every mutating tool calls the
REST route handlers, so the task state machine, the plan lifecycle and the
launch path are the same code the web UI runs. A tool that fails answers
`isError: true` whose one text content is a JSON error contract
(`app/agent_mcp/errors.py`; the same object rides `structuredContent`):
`code` (whose fault it is — `bad_arguments`, `not_found`, `conflict`,
`not_ready`, `needs_user`, `forbidden`, `unavailable`, `loop_stopped`,
`internal`), `message` (a complete sentence), `recoverable` (derived
from the code; retry only when true), and wherever the fix is a known
call a `next_step` (`{tool, args}` or `{ask_user}`) that is never the
identical failing call, else a `guide` topic; `not_ready` also carries
`retry_after_s`. Route `HTTPException`s map onto the same contract by
status. The **loop brake** refuses the identical failing call past
five failures in ten seconds with `loop_stopped` and a retry hint,
without running the handler. Arguments pass one schema-driven
normaliser in the dispatcher (`app/agent_mcp/errors.py`) before any
tool runs: unambiguous spellings are coerced to the declared type (a
number or boolean sent as a string, an integer-valued float, an array
or object sent as JSON text), a value past a declared `maximum` is
clamped and the result carries a `notes` entry, an argument a release
once served is dropped with a `notes` entry naming its replacement
(`retired_args` — the external schema is a public interface; e.g.
`get_task_log`'s removed `messages_limit`), a renamed argument moves
to its new name (`renamed_args`, e.g. `integration`'s `key` →
`platform`) and an action a release once served still runs
(`retired_actions`, e.g. `app_settings`'s `gws_*`, answered by
`integration`) — each with a `notes` entry, for one release — and what would change
meaning (unknown or missing arguments, a type that cannot be coerced,
an enum miss, a value below a `minimum`) answers `isError` naming the
argument and the accepted values — see
[agents.md § How arguments are treated](agents.md#how-arguments-are-treated).
Only a protocol problem (unknown tool, non-object `params` or
`arguments`) answers with a JSON-RPC error. Tools carry the MCP
`readOnlyHint` / `destructiveHint` annotations.

**Paths and paging.** A path argument accepts `\` as a spelling of
`/` (normalised before the confinement checks, so `..` and absolute
paths are still refused). Every result, transcript and error text
leaves with host paths rewritten to workspace-relative / `~` forms
(`app/agent_mcp/redact.py`; a file's own content and `db_path` values
are served verbatim). Results are bounded by size as well as count
(`app/agent_mcp/paging.py`): `list_tasks` pages by an opaque
`cursor` (`next_cursor`, null on the last page — `GET /api/tasks`
takes the same `cursor`), `get_task_log` by `offset` /
`next_offset`, and a text file read (`task_files`, `read_knowledge`,
`workspace_file`) pages by characters (`offset` plus a page size,
answering `total_chars` and `next_offset`).

**Task detail, files and attachments.** `get_task_log` pages every
conversation message of the run, oldest first (offset/limit) — the
same raw messages the UI's debug mode shows, behind the summaries. `task_files` wraps the task file
browser (`list` — the default action — / `read` / `zip_url`): a text
file ≤ 2 MB is read in pages; anything else answers a **signed
download URL** plus a base64 blob for binaries ≤ 5 MB (an image is
also shown as an MCP image block). A signed URL
(`app/signed_downloads.py`) carries `uid` / `exp` / `sig` — an HMAC
over user, task, path and expiry, valid 15 minutes, re-checked
against the user at download time — so the agent's own shell fetches
it with no token (a `vst_` bearer still works); the access log masks
`sig`. Documents are not parsed server-side: the agent downloads and
reads them with its own tools. `create_task` / `send_message` take
files two ways, handed to the same upload routes the UI uses (the
deferred create → upload → start chain, and the chat staging →
promote-on-delivery flow respectively):

* `attachment_uploads: [upload_id, …]` — **preferred**. `upload_file`
  (`filename`, `mime_type`, exact `size`) returns a signed single-use
  `put_url` for `PUT /api/attachment-uploads/{upload_id}`
  (`app/attachment_uploads.py`, valid 15 minutes, no token needed);
  the agent's shell uploads the file, so its bytes never pass through
  the model. At most 10 uploads are pending per user; expired and
  consumed ones stop counting.
* `attachments: [{filename, mime_type, content_base64, sha256?}]`
  (≤ 10 MB each) — base64 inline; a `sha256` that does not match the
  decoded bytes is refused.

**Image confirm gate.** A task agent's image generation parks on a
confirm card; `image_request` (get / confirm / cancel) resolves it
through the same routes the web card uses, `wait_task` surfaces the
card as `needs_operator` with a `pending.kind=image_confirm` block
(the task stays `running`), and the guidance names `image_request`
while one is showing.

**Workspace, skills, assistant.** `workspace_file` (actions `tree`,
`read`, `write`, `delete`, `history`, `version`, `reset`,
`structured`, `store_profile`, `knowledge_sync`, `knowledge_status`,
`knowledge_meta`) wraps the workspace routes over the roots the UI
edits (`knowledge/`, `stores/`, `.claude/skills/`) — path confinement
is enforced up front (no `..`, no absolute path; `\` is read as
`/`) with the
route's own guard as the second line; writes land in the same
workspace git history a UI write does. **Workspace commits are
attributed** (`app/workspace/actor.py`): a commit made while a
signed-in caller's request is on the stack is authored by that caller
(`name <name@users.vibe-seller.local>`) with a `Via: session` /
`Via: api_token` / `Via: service` / `Via: no_auth` trailer in the
message; the task pipelines' own knowledge commits (and anything
outside a request) keep the agent identity — the orchestrator entry
points drop the caller's context (`reset_ledger`), so a task launched
by a token never files the agent's edits under the token owner's
name. `history` reports the author. `manage_skill` wraps the
skills routes (list / get / create / update / begin_upload / import /
delete / sync / sync_meta). `import` installs a whole skill from
another machine through a **presigned archive upload**: `begin_upload`
returns a signed single-use `put_url` (plus a ready-to-run `curl`),
the agent `PUT`s a `.tar.gz` / `.tar` / `.zip` of its skill directory
to `PUT /api/skill-uploads/{upload_id}` from its own shell — the file
bytes never pass through the agent's LLM — and `import(upload_id=…)`
extracts the archive strictly and installs it (slug derived from the
SKILL.md frontmatter `name`, `origin_url` records provenance).
`import` also takes a **`url`** instead of an `upload_id` — a GitHub
`tree`/`blob` URL of a skill folder or a direct archive URL — which
the SERVER fetches (http(s) to public addresses only, loopback only
under the e2e test flag, redirects re-checked, streamed caps; guards
in `app/skill_fetch.py`) and installs through the same staged path,
recording `origin_url` (default: the URL) so the skill lists as
`imported`. Passing the URL verbatim matters: the server resolves
every supported form itself.
`import` replaces the skill directory wholesale, `update` merges, and
replacing an existing user skill is refused without `overwrite: true` —
see [workspace.md § Skills System](workspace.md#skills-system) for the
write contract and
[agents.md § Workspace, skills and the assistant](agents.md#workspace-skills-and-the-assistant)
for the external-agent flow. Inline `files` / `files_bin` arguments
remain for tiny text-only skills and edits only.
`workspace_assistant` wraps the
assistant routes; `send`
also waits (bounded, default 45 s) for the reply on the same SSE
events the UI reads, and `status` reports the last reply held in
memory (assistant answers are not persisted to the DB).
**Settings-page tools.** Each `manage_*` tool validates its per-action
required fields and answers a tool error naming the missing one; unknown
keys are rejected rather than silently dropped (`app_settings(update)`
checks its body against the route's own `ALLOWED_KEYS`). Secrets are
write-only through one shared redaction layer
(`app/agent_mcp/redact.py`): passwords, API keys (profile env keys
included), bot webhook URLs, signing secrets and the kie.ai key are
accepted on write and returned masked (`****` + last 4) or as a
`has_secret`/`*_set` flag — including on the chat-bot `get`, whose REST
route used to return the raw URL to the edit form. The same guarantee
covers plain REST for EVERY caller (see "Stored secrets are
write-only" above): the edit-form routes answer masks to tokens and
sessions alike, and the admin reads the real value only through
`POST /api/secrets/reveal`. A drift test
(`tests/unit/test_agent_mcp_redact.py`) fails when a new field appears on
one of the wrapped response models unclassified. Real-world side effects
are named in the tool descriptions: `manage_email_account(send)` sends a
real email, `manage_chat_bot(test|send)` posts to the group,
`manage_profile(validate)` spends one tiny real model call, and
`manage_ticktick(authorize)` returns an OAuth URL only a human can finish.

**Schedule semantics.** A schedule is AUTO by default: each fire runs
its prompt, and `create_schedule` creates it active, like the web UI.
With `review_plan: true` a plan-only task (`plan_task_id`) writes a
plan and the schedule waits at `plan_status=pending_approval` until
`review_schedule_plan` approves it (or sends it back with feedback) —
the server never approves on its own and the wait never expires. Every
schedule result carries `review_plan`, `plan_status`,
`plan_status_meaning`, `fires` and `next_actions` (from
`app/agent_mcp/lifecycle.py`), plus the plan texts (`plan` = approved,
`proposed_plan` = awaiting approval, `plan_feedback`) — the agent has to
be able to SHOW the plan to its user before approving it. `fires` is
**false** unless the fire gate is open *and* the schedule is active: a
review schedule without an approved plan never fires, and
`run_schedule` on one is refused with the route's reason verbatim.
`update_schedule` folds the UI's separate routes into one call: the
edit applies first (incl. `review_plan` on/off), then `replan: true`
(spawns a fresh plan-only task), then `paused` (→ `/pause` or
`/resume`). `get_attention` lists everything waiting for a human:
plans awaiting approval, task questions and task plans awaiting review.

**Task lifecycle guidance.** Every tool result that carries a task —
`create_task`, `get_task`, `wait_task`, each `list_tasks` item,
`retry_task`, `review_plan`, `send_message`, `stop_task`,
`answer_question` — also carries `status`, `status_meaning` and
`next_actions` (from `app/agent_mcp/lifecycle.py`): what the status
means and which tools are valid in it *right now*. `next_actions` is
derived from the same state-machine groups the routes check
(`STOPPABLE`, `RETRIABLE`, `WAKEABLE`, the plan gate), so a named
tool is one the server accepts in that state; `wait_task` is named
only where waiting actually waits — it returns at once on `planned`,
`waiting` and the terminal states. A pending question is a **flag**,
not a status: while one is outstanding the guidance names
`get_pending_questions` and `answer_question` first, whichever status
the task is in. `delete_task` follows the delete route's **subtree**
guard (`app/task_delete.py`): the route refuses with 409 while any
task in the tree is running, so the guidance drops `delete_task` for
a parent whose child is still live — the query is the route's own.
The same table is served as `initialize.instructions` and, generated,
in the packaged skill's `references/status-reference.md`.

**Profile semantics (mirrors the web UI).** An omitted `profile_id` on
`create_task` uses the owner's default profile (the route resolves it). On
`retry_task`, `send_message` and a `review_plan` reject, an omitted
`profile_id` is sent as **the caller's default profile** — exactly what
the UI's composer does, whose profile picker starts from the signed-in
user's `default_profile_id` — so replaying what a person would click runs
the same model. Pass `profile_id` explicitly to choose another.

`list_tasks` returns at most 50 tasks by default (`limit`, max 200).
`wait_task` long-polls (default 45 s, max 50 s — under the 60 s per-call timeout of Qoder and Codex) and ends early when the
client disconnects. Its `reason` is exactly one of `question` (the agent
asked something — `answer_question`), `needs_operator` (a plan is ready
— `review_plan`; or an image confirm card is showing, distinguished by
the `pending` block with `kind=image_confirm` — `image_request`),
`waiting` (parked on child tasks or a condition —
`send_message` wakes it), `terminal` (`completed`/`failed`), or
`timeout` (nothing happened — call again).

`review_plan` with `approve: true` returns only once the task has left
`planned` (the route hands the executor to the background, so the
transition is asynchronous); its result carries the status it reached.
`send_message` CONTINUES a task (plan, transcript and progress are kept)
and `retry_task` STARTS OVER (they are wiped).

`create_task` tells the client to choose `plan_mode` by the work: `true`
for work that changes a store, `false` for read-only work. When it is
omitted the owner's `plan_mode_default` applies, as in the web UI;
`get_started` reports that setting as `user.plan_mode_default`, so a
client that omits it knows what it gets, and the result echoes the
`plan_mode` the task actually got.

`answer_question` maps the answers onto the **full question text** the
agent reads (the header or a 1-based index are also accepted) — an answer
keyed by the header alone would reach the agent as an empty answer.

This is NOT `app/mcp_server.py`: that module is the *in-task* stdio MCP
(`--task-id`, tools like `set_task_result`), and is never exposed here.

## `schedules.py` — Schedule Management

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/schedules?store_id=` | List schedules (filter by store) |
| POST | `/api/schedules` | Create a recurring schedule. `schedule_day` is **required** for `weekly` (ISO weekday, 1=Mon..7=Sun) and `monthly` (day of month, 1..31) and ignored otherwise; a missing or out-of-range day is a 400 that says what to send (`app/schedule_timing.py` — the same rule the trigger builder and `PUT` apply). Optional `phase_mode` (`fanout` \| `single`) only honored when `store_id` is null; store-bound schedules always resolve to `single`. When omitted, `single` (one task per fire) — there is no workspace default. `two_phase` is system-only and rejected with 400. Optional `fanout_serial` (bool, default false) runs the fanout's stores one at a time (see [All-Stores Scheduling](subsystems.md#all-stores-scheduling)); 400 when set on a store-bound or `single` schedule. `plan_mode` (default `false`) = "review the plan before it runs": `false` creates an AUTO schedule (`plan_status='none'`, each fire runs the prompt); `true` returns `plan_status='planning'` with a fresh `is_plan_only` Task, and the schedule is not eligible to fire until the owner approves the plan (see [Plan review lifecycle](subsystems.md#plan-at-creation-lifecycle)). `title` is optional, as for `POST /api/tasks`: when blank it is derived from `description` and AI-upgraded in the background (`schedule_title` SSE event) — see `app/task_title.py`. Fires name their task from the schedule row, so the upgraded title reaches them. Optional `attachment_ids` are staged files (`POST /api/schedule-attachments/staged`) attached in the same commit — an unknown or used id is a 400 before anything is written, at most 20 per schedule; the response lists `attachments` (`{id, file_name, file_type, file_size}`). Optional `draft: {task_id, draft_id}` claims the chat draft the form was opened from, in the same commit as the insert, and records `source_task_id` (404 unknown draft; 409 `schedule_draft_saved` / `schedule_draft_superseded`; 400 `schedule_scope_outside_store` when a store task's draft is saved for another target — nothing is created on any of these). The response carries `source_task_id` and `source_task_title` (null once that task is deleted). |
| GET | `/api/schedules/{id}` | Get schedule detail |
| PUT | `/api/schedules/{id}` | Update schedule. Mutable: `title` (omitted keeps it; blank re-derives it from the new `description`, as the one-box edit dialog sends after a prompt change), `description`, `schedule_type`, `schedule_time`, `schedule_day`, `interval_value`, `timezone`, `ai_profile_id`, `finalize_description`, `attachment_ids` (staged files to add) and `remove_attachment_ids` (this schedule's attachments to drop; an unknown id is a 404), `fanout_serial` (400 on a store-bound or `single` schedule; omitted leaves it unchanged). The day rule is checked on the schedule as it will be: switching to `weekly`/`monthly` without a day, or clearing a weekly/monthly schedule's day, is a 400. `plan_mode` switches plan review: `true` starts a planner (no fires until a plan is approved); `false` drops the plan and fires run the prompt (refused to the in-task `ai_bot` user). `phase_mode` and `store_id` are immutable (422). `plan_version` acts as an `If-Match` optimistic-lock token for edits that change the plan (prompt / review mode) — stale values return 412. On a review schedule, a `description` change (normalized whitespace) aborts any in-flight planner, drops the approved plan and starts a new planner. |
| POST | `/api/schedule-attachments/staged` | Stage a file for a schedule (multipart `file`, the task upload cap) → `{id, file_name, file_type, file_size}`; save the schedule with the id. Staged files expire after 30 days (`app/schedule_attachments.py`). |
| GET | `/api/schedule-attachments/staged/{id}` | Download a staged file (the form's chips, a draft's files). |
| GET | `/api/schedule-attachments/{attachment_id}` | Download a schedule's attachment. |
| DELETE | `/api/schedules/{id}` | Delete schedule (its attachments with it). An in-flight planning task is stopped and ended as `failed` (`error='Schedule deleted.'`) through the same abort path the prompt-edit and replan flows use — deleting mid-planning never strands a planner parked at `planned` holding an agent slot. |
| POST | `/api/schedules/{id}/pause` | Pause schedule. A system schedule (`is_system`: the knowledge-catalog sync, the ads workspace's `_ads_plans`) cannot be paused: 400. A boot turns one an older version paused back on (`init_db`), except `_ads_plans`, which follows the ads workspace switch. |
| POST | `/api/schedules/{id}/resume` | Resume schedule. Returns 409 for a review schedule without an approved plan (the cron fire-gate, `plan_states.schedule_fires`). |
| GET | `/api/schedules/{id}/tasks` | List child tasks for schedule |
| POST | `/api/schedules/{id}/trigger` | Manually trigger schedule. Returns 409 for a review schedule without an approved plan. All-stores schedules route by `phase_mode`: `fanout`/`two_phase` → one task per active store; `single` → one no-store task; `ads_plans` (system-only) → one store task per due plan, possibly none. Fires a PAUSED schedule too (the pause gates the cron, not the manual trigger — same as the web UI's Run-now button). Store-bound schedules always create one store-scoped task. Before creating a per-store child task, any prior `waiting` task for the same `(schedule, store)` is cancel-forwarded (FAILED with `error_category='superseded_by_next_fire'`) and a `schedule_waiting_cancelled` SSE event is emitted. |
| POST | `/api/schedules/{id}/replan` | **Idempotent.** Spawn a new `is_plan_only` Task to write the schedule's plan (it then waits for approval). If a non-terminal planning Task already exists, returns the current response without spawning a duplicate. Returns 400 for auto schedules. |
| GET | `/api/schedules/attention` | `{plan_approvals: [{schedule_id, title, store_id, plan_version, proposed_at}], planner_questions: [{schedule_id, title, store_id, task_id}]}` — review schedules whose plan waits for approval, and planners waiting on an answer (drives the top banner). (`schedule_review.py`) |
| POST | `/api/schedules/{id}/plan/approve` | Body `{plan_version?}`. Approve the pending plan → `plan_status='ready'`. 409 unless `pending_approval`; 412 if the plan changed since `plan_version`; 403 for the in-task `ai_bot` user. Compare-and-swap. (`schedule_review.py`) |
| POST | `/api/schedules/{id}/plan/request-changes` | Body `{feedback, plan_version?}`. Send the plan back: a new planner revises it with the feedback. Allowed on `pending_approval` or `ready` (an approved plan keeps firing meanwhile). 403 for `ai_bot`. (`schedule_review.py`) |

### `ScheduleResponse` fields

All endpoints returning a schedule serialize these fields:

| Field | Type | Notes |
|---|---|---|
| core CRUD fields | — | `id`, `store_id`, `title`, `description`, `plan` (the approved plan), `proposed_plan` (awaiting approval), `plan_feedback`, `schedule_type`, `schedule_time`, `schedule_day`, `interval_value`, `timezone`, `is_active`, `is_system`, `phase_mode`, `plan_mode`, `ai_profile_id`, `created_by`, `created_at`, `updated_at` |
| `plan_status` | `'none' \| 'planning' \| 'pending_approval' \| 'ready' \| 'failed'` | Plan review lifecycle — see [`PlanStatus`](subsystems.md#plan-at-creation-lifecycle). |
| `plan_version` | int | Monotonic counter, bumped on every proposal and every approval. Use as `If-Match` when sending PUT, and on approve / request-changes. |
| `plan_error` | string \| null | Last planner failure reason (shown in the UI banner on `failed`). Cleared on successful plan commit or on prompt-edit invalidation. |
| `plan_error_code` | string \| null | Why the plan failed, as a code the UI translates: `planner_died`, `server_restart`, `stopped`, `no_plan`, `start_failed`, `other` (`app.plan_states.PlanFailure`). Cleared with `plan_error`. |
| `current_planning_task_id` | string \| null | Task ID currently authoring the plan, if any. |
| `next_run` | string \| null | Next APScheduler fire time (ISO). |
| `last_checked_at` | string \| null | When `_ads_plans` last checked for due plans (ISO); a check may start no task. |
| `child_task_count` | int | Count of non-plan-only child tasks. |
| `last_run_status` | string \| null | Status of the most recent non-plan-only child task. |
| `pending_questions_count` | int | Count of child tasks in `waiting` (frontend badges this). |

### `ScheduleUpdate` body

PUT accepts the mutable fields listed in the table above plus
optional `plan_version` (for the If-Match check). Unknown fields
return 422 (`model_config = extra='forbid'`).

On create, if the request body omits `timezone` (or sends `null`), the router resolves it in order: `AppSettings['default_schedule_timezone']` → `get_server_timezone()` (via `tzlocal`, UTC fallback). PUT accepts `timezone` and re-registers the APScheduler job with the new zone. Invalid IANA strings → 400.

## `email_accounts.py` — Email Account Management

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/email-accounts` | List email accounts |
| POST | `/api/email-accounts` | Create email account (password encrypted; `allow_send` always starts `true` — a body naming it is a 422) |
| PUT | `/api/email-accounts/{id}` | Update email account (not `allow_send` — a body naming it is a 422 pointing at the route below) |
| PUT | `/api/email-accounts/{id}/send-permission` | `{allow_send: bool}` — **interactive-only**: any machine credential gets 403 (see below) |
| GET | `/api/email-accounts/discover` | The IMAP and SMTP servers for `?email=`: `{imap_host, imap_port, smtp_host, smtp_port, smtp_use_starttls, source}`; `source` is `known` (the provider's own domain), `mx` (a company domain whose MX record names Tencent, Alibaba, NetEase or Google) or `heuristic` (a guess, `imap.<domain>`) |
| GET | `/api/email-accounts/info-by-store/{store_id}` | A store's mailboxes, for the operator toolset (`/api/mcp`); a task reads its own through `GET /api/tasks/{task_id}/mailboxes`, and both return `app.email.info.mailbox_info`. Per account: `can_read` / `read_problem`, `can_send` / `send_problem` (from `app.email.access`), the stores it is linked to, DB path and attachments dir; plus the schema and sample queries. `store_id` may also be the store's slug. With no mailbox linked: `{store_id, accounts: [], note}`. **404** for a value that names no store |
| POST | `/api/email-accounts/test` | Test IMAP connection with raw credentials (before saving). LOGIN alone is not enough: the route also opens INBOX read-only through the one IMAP opener (`app.email.imap.open_mailbox`), so a server that accepts LOGIN but refuses folder access (e.g. NetEase without an RFC 2971 `ID`) returns `ok: false` with the server's own refusal text |
| POST | `/api/email-accounts/{id}/test-smtp` | Test SMTP connection |
| POST | `/api/email-accounts/{id}/send` | Send email via SMTP. **403** when the mailbox cannot send (`app.email.access.send_problem`: sending turned off, or no outgoing server) — refused before any SMTP connection, with what the user changes and a message telling the agent to draft instead |
| DELETE | `/api/email-accounts/{id}` | Delete email account |
| GET | `/api/stores/{id}/emails` | List linked emails for store |
| POST | `/api/stores/{id}/emails` | Link email account to store |
| DELETE | `/api/stores/{id}/emails/{link_id}` | Unlink email from store |

**Send permission (`allow_send`).** Every email account carries a
boolean `allow_send`, default `true` (also for accounts that predate
it — `_ensure_added_columns` adds the column as `NOT NULL DEFAULT 1`,
so upgrading changes nothing). The user can turn it off per mailbox;
only an explicit off refuses (`None`, never stored, means the default).
The gate is `ensure_send_allowed` in `app/email/sender.py`, called by
`send_email` and again by the socket-opening `_do_send`, so every send
path — this route, the in-task `vibe_seller_send_email` MCP tool (which
POSTs here), and the external `/api/mcp` `manage_email_account(send)`
(which calls this route in-process) — is refused the same way, and a
future caller of the sender is too.

The user flips it per mailbox with the "Email sending permission"
(「发邮件权限」) switch in Settings → Email, through
`PUT …/send-permission`. That route is in `INTERACTIVE_ONLY_ROUTES`
(`app/interactive_only.py`), whose middleware refuses — by how the
credential is presented — any `Authorization` header (a `vst_` token or
a Bearer JWT), a `vst_` cookie, and the AI-bot JWT as a cookie (what
the in-task MCP server presents). Only the web UI's session cookie and,
on a server with login off, a credential-less request pass. Limit: with
login off, an agent's credential-less request looks the same as the web
UI, so the switch is agent-proof only when login is on. A drift guard
(`tests/unit/test_interactive_only.py`) fails if any other route's body
accepts `allow_send` or any other handler assigns it.

## `profiles.py` — AI Agent Profiles

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/profiles` | List AI profiles. Secret-classified env keys (`*_TOKEN`/`*_KEY`/…) arrive masked (`****` + last 4) for every caller; non-secret keys stay readable. See [Stored secrets are write-only](#secretspy--stored-secrets-are-write-only-for-every-caller) |
| POST | `/api/profiles` | Create AI profile. A profile whose main model is not Claude must carry `CLAUDE_CODE_AUTO_COMPACT_WINDOW` (an integer ≥100000), else `400` with a `detail` that names the model and the key. See [backend.md § Context window of a non-Claude profile](backend.md#context-window-of-a-non-claude-profile-aicontext_windowpy) |
| PUT | `/api/profiles/{id}` | Update AI profile (same window rule as create) |
| DELETE | `/api/profiles/{id}` | Delete AI profile |
| PATCH | `/api/profiles/{id}/set-default` | Set a profile as the user's default. Response: `{'ok', 'default_profile_id', 'schedules_synced'}` — `schedules_synced` counts the caller's pinned schedules re-pinned to the new default (only when the caller's `sync_profile_to_schedules` pref is on; see [subsystems.md § Schedule AI profile resolution](subsystems.md#schedule-ai-profile-resolution)) |
| POST | `/api/profiles/validate` | Probe a profile's endpoint config (no persistence). Optional `profile_id` names the profile being edited: masked secret values in `env` are restored against that profile's stored env before the probe (a create probe sends the real key) |
| GET | `/api/profiles/presets` | Provider presets + per-provider model options |
| GET | `/api/profiles/readiness` | `{ready}` — one system-wide answer to "is any AI set up?" for the set-up-AI prompt: `false` until the startup job found this machine's Claude Code logged in or any profile other than `default` exists. When the request fails, the UI opens the form (never blocks). See [backend.md § AI setup check](backend.md#ai-setup-check-aiai_readinesspy) |

`POST /api/profiles/validate` takes `{"env": {...}}` and makes one minimal Anthropic `/v1/messages` request against the config's own `ANTHROPIC_BASE_URL` (mirroring Claude Code's auth). It **always returns HTTP 200** — the verdict is in the body: `{"ok": bool, "code": str, "error": str, "reported_model": str | null}`. The Settings UI hits it on save so an unreachable base URL, a wrong/expired key, a wrong protocol, or a retired model id is caught on the config page rather than on the next agent run. See [backend.md § Profile Endpoint Validation](backend.md#profile-endpoint-validation-aiprofile_validationpy).

## `workspace.py` — Workspace & Knowledge & Skills

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/workspace/knowledge/sync-status` | Compare the packaged knowledge tree with the workspace copy (content status — WHEN it synced is `GET /api/sync/status`) |
| POST | `/api/workspace/skill` | Create a new user skill (scaffold: `name`, `description`, `origin_url`) — full content goes through `PUT /api/workspace/skills/{slug}` |
| PUT | `/api/workspace/skills/{slug}` | Create or extend a user-space skill in ONE call. Body `SkillSaveRequest`: `skill_md`, `files` (text, stored as UTF-8), `files_bin` (base64, stored byte-identical), `executables` (which files keep the executable bit), `origin_url` (provenance — the skill then lists as `imported`), `replace`, `overwrite`. `replace: true` swaps in the whole tree — files the call does not carry are deleted, a failure leaves the old skill untouched; the default merges. Replacing an EXISTING user skill is refused without `overwrite: true` (`a skill named X already exists (source=…)` — nothing written). Read-only slugs rejected: a built-in skill, an installed service-delivered skill (naming its correction file), or a service slug reserved for a connected service that is not installed here (neutral reserved-name refusal, naming no service). Paths/size caps enforced in `app/workspace/skills_manager.py` |
| POST | `/api/workspace/skills/import-local` | In-task only (the MCP process's session token; query `slug?`, `overwrite`, `origin_url`): the raw body is a tar.gz of the skill directory packed by `app/skill_pack.py`. Staged + extracted + installed exactly like a presigned archive upload (`skill_install.import_staged`) — the server never reads a caller-named path |
| POST | `/api/workspace/skills/import-url` | Body `SkillImportUrlRequest` (`url`, `slug?`, `overwrite`): the SERVER fetches the URL (guards + recursive GitHub-tree walk + archive sniffing in `app/skill_fetch.py`; unreachable host → 502 refusal) and installs through the same staged path, recording `origin_url` (default: the URL) |
| GET | `/api/workspace/structured` | Workspace grouped for the knowledge page. A static read: no workspace init, git, lock or write. One entry per store joins its `stores/<slug>/` knowledge `files` with its run data **as folders**: `data_folders` (`[{folder, file_count}]`, every folder under `store-data/<slug>/` that directly holds files, path relative to `data_path`), `data_root_file_count` (loose files at the run-data root) and `data_file_count`. A folder's files load on expand from `/store-data/files`. Each section is read behind its own boundary: what cannot be read is listed in `errors` (`[{section, path}]`) and everything else still loads. The hosted MCP `workspace_file action=structured` keeps the full listing (every run-data file in `data_files`, newest first) |
| GET | `/api/workspace/store-data/files` | The files of ONE run-data folder, for the page's expand. Query `path` = the folder as `store-data/<slug>/…` (as `data_path` + `data_folders` spell it). Returns `{path, files: [{path, name, size, mtime}]}`, direct children only, newest first. A static read. 400 for a path outside `store-data/`; 404 when the folder no longer exists (the page reloads the listing once); 200 with `error: 'unreadable'` and no files when it exists but cannot be listed |
| GET | `/api/workspace/file/meta` | `{path, size, previewable, limit}` without reading the file. The page asks before opening one: `previewable` is false above `PREVIEW_LIMIT_BYTES` (50 MB), and the page offers a download instead of a preview |
| GET | `/api/workspace/file` | Read a text file (`{path, content}`), in a thread; decodes utf-8 with GB18030 fallback; 400 with a pointer to `/file/raw` for binary; 413 `{code: 'file_too_large', size, limit}` above `PREVIEW_LIMIT_BYTES` (50 MB) without reading it |
| GET | `/api/workspace/file/raw` | Raw bytes with guessed content type. `Content-Disposition: inline` only for non-scriptable types (pdf, png/jpeg/gif/webp); everything else `attachment` (stored-XSS guard) |
| PUT | `/api/workspace/file` | Write a file whole (`{content}`; query `task_id` marks an agent write — an agent never leaves a system file empty). A tier `CATALOG.md` is validated (`catalog_validation`) |
| POST | `/api/workspace/file/append` | Add `{content}` to the end of a file, creating it if needed (query `task_id?`); returns the new `line_count`. Never for `CATALOG.md` |
| POST | `/api/workspace/file/edit` | Replace one exact passage: `{old_string, new_string, replace_all}` (Claude Code's Edit parameters) — 400 when it matches 0 times, or more than once without `replace_all`. Never for `CATALOG.md` |
| POST | `/api/workspace/file/delete-lines` | Drop 1-based inclusive `ranges` from a file read with `line_count` lines (409 when it changed since). An agent never empties a system file |
| DELETE | `/api/workspace/file` | Delete a file (the editor). With `task_id` (an agent): one knowledge file under `stores/`/`knowledge/` only — never a directory, a system file or `knowledge/project/` |
| POST | `/api/workspace/skills/{slug}/edit` | Replace one exact passage `{path, old_text, new_text}` in a file of a skill that is not read-only (built-in, or a service-delivered skill installed here); query `task_id?` also updates that task's own copy. 400 for a read-only skill (names its correction file) or a service slug reserved but not installed here (names the reservation, not a correction file), 0 or several matches; 404 for a missing skill or file. Committed |
| GET | `/api/stores/{id}/bookmarks` | Read Chrome profile bookmarks |

## `sync.py` — Central sync scheduler

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/sync/status` | Every registered sync job with its `sync_state` row (`last_run_at`, `last_ok_at`, `version`, `etag`, `status`, `error`, `needs_restart`, `detail`, `cadence`, `enabled`, `running`, `next_run_at`) plus a top-level `needs_restart` |
| POST | `/api/sync/{name}/run` | Run one job now. Manual runs bypass the job's auto-sync toggle and force real work instead of an "unchanged" probe. 404 for an unregistered job |

Replaces the per-module sync routes the workspace router used to carry. See [subsystems.md § Central sync scheduler](subsystems.md#central-sync-scheduler-appsync).

## `skill_uploads.py` — Presigned skill-upload endpoint

| Method | Path | Description |
|--------|------|-------------|
| PUT | `/api/skill-uploads/{upload_id}` | Stream a skill archive (`.tar.gz` / `.tar` / `.zip`) to a presigned upload. POST with `multipart/form-data` (one `file` field) is accepted too; the raw PUT is the documented default. |

This is the raw-`PUT` half of `manage_skill`'s import flow (see
[agents.md § Workspace, skills and the assistant](agents.md#workspace-skills-and-the-assistant)):
`begin_upload` mints the URL, the agent's own shell streams the
archive to it, `import(upload_id=…)` installs it. The staging
pipeline is shared with the in-task import routes —
`POST /api/workspace/skills/import-local` (cookie-authed raw archive
from the MCP process) and `…/import-url` (server-fetched) stage the
same way and end in the same `skill_install.import_staged` install
path. The result carries
`put_path` alongside `put_url` so an agent behind a reverse proxy can
`PUT` to its own MCP origin + `put_path`. Multipart uploads must
declare `Content-Length` (411 otherwise) — Starlette spools file
parts unbounded, so a chunked multipart body is never parsed. **No session and no
API token** — the HMAC signature in the query string (binding upload
id + user + expiry, ~10 min TTL, single use, claimed atomically
before the body is read) IS the authorization, so a `vst_` token
never has to appear in a shell command. The body is streamed to
staging under the server data dir with the compressed size cap
enforced inline (413 past it); bad/expired/reused signatures answer
403, a wrong content-type or an unrecognised archive format (sniffed
by magic bytes) answers 415. `app/skill_uploads.py` owns every rule.

## `workspace_assistant.py` — Workspace AI Assistant

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/workspace/assistant/message` | Send message to workspace AI assistant |
| POST | `/api/workspace/assistant/stop` | Stop workspace assistant session |
| GET | `/api/workspace/assistant/status` | Assistant state: `running` = busy with a turn, `alive` = session process up (alive while not running between turns) |

## `dida365_oauth.py` — TickTick/Dida365 Integration

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/dida365/status` | TickTick/Dida365 connection status |
| POST | `/api/dida365/authorize` | Start OAuth2 flow |
| GET | `/api/dida365/callback` | OAuth2 redirect callback |
| GET | `/api/dida365/projects` | List TickTick projects |
| POST | `/api/dida365/configure` | Save project + MCP path |
| POST | `/api/dida365/setup-mcp` | Auto-install ticktick-mcp |
| DELETE | `/api/dida365/disconnect` | Disconnect integration |

## `custom_mcp.py` — Custom MCP servers (external tools for tasks)

The opposite direction from [`agent_mcp/`](#agent_mcp--hosted-mcp-endpoint-external-agents):
here Vibe Seller's task agents are the MCP **clients** of servers an
admin added (Settings → Integrations → Custom MCP servers). User guide:
[mcp-custom.md](mcp-custom.md).

| Method | Path | Who | Description |
|--------|------|-----|-------------|
| GET | `/api/custom-mcp-servers` | any user | List servers — credentials masked (`public_view`), plus `valid` / `problem` for a stored row that no longer normalizes (launches skip it), and `signed_in` / `expired` for one with a browser sign-in; expired rows come first |
| POST | `/api/custom-mcp-servers` | admin, **refused for `vst_` tokens** (`TOKEN_REFUSALS`) | Body `{config, name?, replace?}`. `name` is what people call it — any text (the panel requires one, e.g. 「西柚MCP」). When it can be a key as typed (`[A-Za-z0-9_-]`) it is the key; otherwise it is kept as the row's `label` and the key comes from the domain, and the task prompt names both (`` `xydc` ("西柚MCP", tools `mcp__xydc__*`) ``). `config` is what the user pasted: a vendor blurb (text around the JSON is ignored), `{"mcpServers": …}` / `{"servers": …}` / a bare name→config map, or a bare URL. With no `name` (or one that cannot be a key), a remote server is keyed after its URL's domain whatever key the JSON used (`derive_name`: `https://mcp.xydc.com/mcp` → `xydc`; same domain twice → `-2`, also when a saved server with another link has that key; the same link is the same server, to replace); a local command keeps its key (a bare one: its package). Every server is **probed before anything is written** (the Test handshake) — a server that does not connect is `400` with `detail = {code: 'connect_failed', name, error}` and nothing is stored. All-or-nothing; an existing name is `409` with `detail.names` unless `replace`. The answer carries each server's probe result as `test` |
| PATCH | `/api/custom-mcp-servers/{id}` | admin | `{enabled}` — on/off without losing the config |
| DELETE | `/api/custom-mcp-servers/{id}` | admin | Remove it |
| POST | `/api/custom-mcp-servers/{id}/test` | admin | Connect the way a task would (`initialize` → `tools/list`, over Streamable HTTP, legacy SSE or stdio — `custom_mcp_probe.py`) and answer `{ok, server_name, tool_count, tools}` or `{ok: false, error}` (always `200`). A signed-in server's token is renewed first when due; `reason: 'expired'` means a new sign-in is needed, and the panel offers Re-authorize |

Rules (`app/custom_mcp.py`): every config is normalized to the server
object Claude Code accepts — Claude Code `exit(1)`s on one invalid
`--mcp-config` entry, so a vendor's `{"url": …}` without `type` gets
`type: http` (`/sse` paths: `sse`). Refused with a reason: `oauth` /
`headersHelper` in a paste (the server signs in and supplies both
itself, see below), any `${VAR}`
(expanded from the AGENT's env, which holds the model key), a value that
is one of our masks, the platform's own names (`vibe-seller`,
`ticktick`, `playwright`, `browser-use`, …). The row stores the
normalized config Fernet-encrypted (`config_enc`); there is no partial
edit, so a mask can never round-trip into storage.

### `custom_mcp_signin.py` — servers that want a browser sign-in

The MCP authorization standard, for any vendor: a 401 names the
resource metadata (RFC 9728), which names the authorization server (RFC
8414); Vibe Seller registers itself (RFC 7591) and runs the code + PKCE
flow. `app/custom_mcp_oauth.py` is the protocol, `app/custom_mcp_signin.py`
owns the stored grant.

| Method | Path | Who | Description |
|--------|------|-----|-------------|
| POST | `/api/custom-mcp-servers/sign-in` | admin, refused for `vst_` tokens | Start signing in to a server being added. Same body as adding one. Adding a server that wants a sign-in answers `400` with `detail.code = 'sign_in_required'`; the panel then calls this. Answers the vendor page's `url` and the flow's `id`. `?lang=` is the language of the closing page |
| POST | `/api/custom-mcp-servers/{id}/sign-in` | admin, refused for `vst_` tokens | The same for a stored server (「重新授权」) |
| GET | `/api/custom-mcp-servers/sign-in/callback` | whoever holds the flow's one-time `state` | Where the vendor's page returns to; exchanges the code, connects, and saves |
| GET | `/api/custom-mcp-servers/sign-in/{flow_id}` | admin | Where that sign-in stands; the panel polls it. A flow lasts 15 minutes |
| GET | `/api/custom-mcp-servers/attention` | any user (empty unless admin) | Enabled servers whose authorization is over, for the top bar |
| GET | `/api/custom-mcp-servers/{id}/headers` | a task's own token only | The current `Authorization` header, renewed first when needed |

- **Only this computer.** Vendors accept a loopback return address only
  (RFC 8252), so starting from any other host is `400`
  `sign_in_local_only`.
- **Only Vibe Seller renews.** Refresh tokens are often single use, so
  two renewers would sign each other out. A launch carries no token: the
  server entry has a `headersHelper` (`app/custom_mcp_headers.py`) which
  Claude Code runs when it connects, and again after a 401, before it
  repeats the call. One lock per server makes any number of tasks share
  one renewal.
- **Over means the vendor said so.** `oauth_expired` is set when the
  vendor refuses the grant, never on a network error or a 5xx. The daily
  `mcp_sign_ins` sync job renews every grant, used or not, so an idle one
  does not lapse. A task launched while one is over is told its name and
  where to sign in again.

## `chat_bots.py` — Chat Bot Webhooks (WeCom / DingTalk / Feishu / Slack)

Workspace-level webhook configs for group chat bots. Not bound to any
store. Four platforms are supported: **WeCom / WeChat Work (企业微信)**,
**DingTalk (钉钉)**, **Feishu / Lark (飞书)** and **Slack**.

The platform is **derived by the server from the webhook URL host** —
it is never accepted from the client, so a stored bot can never
disagree with its own URL and a signing secret can never be posted to
a host the user did not choose. URLs must be `https` with an exact
host match (`qyapi.weixin.qq.com`, `oapi.dingtalk.com`,
`open.feishu.cn` / `open.larksuite.com`, `hooks.slack.com` /
`hooks.slack-gov.com`) plus the platform's path prefix; anything else
(cleartext, look-alike hosts like `oapi.dingtalk.com.evil.com`,
userinfo tricks like `https://oapi.dingtalk.com@evil.com/...`) → 400.
The single exception: a LOOPBACK host (strict `ipaddress` loopback or
`localhost`) is accepted — plain `http` included — only while the
server process runs with `VIBE_ALLOW_LOOPBACK_WEBHOOKS=1`, which the
offline e2e suite (CI and `docker/e2e`) uses to register a loopback
stub webhook; production leaves it unset. Send endpoints (`/test`,
`/send`, `/send-file`) re-derive the platform from the stored URL and
refuse with 400 when it no longer matches, so a row saved before this
validation cannot send to a non-platform host.

List responses mask `webhook_url` (the URL *is* the secret) and report
only `has_secret`; the single-item GET (and every create/update
response) returns the SAME masks for every caller — `webhook_url` as
`****` and `secret` as `****` + last 4 — because no route returns a
stored secret (see [Stored secrets are
write-only](#secretspy--stored-secrets-are-write-only-for-every-caller)).
The edit form posts the masks back untouched to mean "keep"; the
admin's Show/Copy buttons go through `POST /api/secrets/reveal`. The
keyword is returned in the list too: it is not a secret (the UI shows
it on the row), and it never reaches the agent — keyword handling is
entirely server-side.

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/chat-bots/platforms` | Registry metadata the UI renders from: `{name, label, hosts, path_prefix, uses_secret, uses_keyword, security_options, security_required, supports_file, max_message, limits, limit_unit, doc_url}` per platform — `security_options` is the subset of `sign`/`keyword`/`ip` the platform's OWN console offers, `security_required` whether it insists on at least one (DingTalk); the form builds its whole security section from these two |
| GET | `/api/chat-bots` | List bots — `{id, name, platform, webhook_url_masked, has_secret, keyword, can_send_file, created_at, updated_at}`; the mask shows the host + last 4 chars of the secret-bearing part (e.g. `https://hooks.slack.com/...****abcd`) |
| GET | `/api/chat-bots/{id}` | Get one bot for the edit form — `webhook_url` (`****`) and `secret` (`****` + last 4) arrive masked for EVERY caller; the real values leave the server only through `POST /api/secrets/reveal`. `security_mode` names which of the platform's security settings the row uses (`sign`/`keyword`/`ip`, comma-joined; derived from the stored fields for rows that predate it) |
| POST | `/api/chat-bots` | Create `{name, webhook_url, secret?, keyword?, security_mode?}`. `security_mode` is what a platform's rules are checked against: omit it and the settings are read off `secret`/`keyword`; send it to record `ip` (both fields blank on purpose) or to switch a setting off. A platform with `security_required` and no setting → 400 naming the choices; a named setting without its value, or a value for a setting the platform does not offer (WeCom/Slack have none) → 400. `keyword` is appended by the SERVER to any outgoing message that lacks it, so agents and the Test button work unchanged. The response carries the masks, not the values you just posted |
| PUT | `/api/chat-bots/{id}` | Update `name`, `webhook_url`, `secret`, `keyword` or `security_mode`; `null`/blank required fields → 400; changing the URL re-derives `platform` (and drops what the new platform cannot use); a MASK (or an empty `secret`) means "keep the stored value", while a sent `security_mode` is AUTHORITATIVE — settings it does not name are cleared |
| DELETE | `/api/chat-bots/{id}` | Delete bot |
| POST | `/api/chat-bots/{id}/test` | Post a test message to the webhook; optional `{content}` (blank/whitespace → default, which starts with "Vibe Seller" — matters for DingTalk keyword security) |
| POST | `/api/chat-bots/{id}/send` | Post a real message: `{content, msgtype?}`. `msgtype` is `text` (default) or `markdown`; blank `content` / unknown `msgtype` → 400. Pre-send size check per platform (WeCom 4096 B, DingTalk 20000 B, Feishu 20000 B body, Slack 40000 chars text / 12000 markdown) rejects without a network call. Used by agents via the MCP bridge (see `docs/workspace.md`). |
| POST | `/api/chat-bots/{id}/send-file` | Upload a local file and post it as a `file` message: `{path, task_id?}`. **WeCom only** — other platforms → 400 *before* path resolution. `path` is expanded (`~`) and must be absolute under an allowed root (`/tmp`, `/private/tmp`, or `~/.vibe-seller/downloads`) — anything else → 400 (blocks exfiltrating the DB/secrets/`~/.ssh`). With `task_id` (the in-task tool sends its own) a relative `path` names a file in that task's workspace, resolved like a result's `files` (`app/turn_files.resolve_task_file`: inside the workspace after symlinks, no hidden/system files). File must be 6 B–20 MB (WeCom limit). Returns `{ok, message}`. Used by agents via the MCP tool `vibe_seller_send_chat_file`. |

### Platform notes

| Platform | Text | Markdown | File | Signing | Keyword | Limits |
|---|---|---|---|---|---|
| WeCom 企业微信 | `{"msgtype":"text","text":{"content":…}}` | `{"msgtype":"markdown","markdown":{"content":…}}` (reduced subset) | Yes (`upload_media` → `media_id` → `msgtype=file`) | — | — | 4096 B / msg |
| DingTalk 钉钉 | `{"msgtype":"text","text":{"content":…}}` | `{"msgtype":"markdown","markdown":{"title":…,"text":…}}` — `title` derived from the first non-empty line | No | Optional 加签: HMAC-SHA256(key=secret, msg=`"<ts-ms>\n<secret>"`) → base64 → URL-encoded, sent as `&timestamp=&sign=` **query** params; combinable with a keyword | Optional 自定义关键词 — server appends it to any message that lacks it | 20000 B / msg, 20 msg/min |
| Feishu / Lark 飞书 | `{"msg_type":"text","content":{"text":…}}` | Interactive card (`msg_type=interactive`, card JSON 2.0, `markdown` element) | No | Optional 签名校验: HMAC-SHA256(key=`"<ts-s>\n<secret>"`, msg empty) → base64 (NOT URL-encoded), sent as **top-level JSON body** `timestamp`/`sign` | Optional 关键词 — server appends it to any message that lacks it | 20 KB body, 100 req/min, 5 req/s |
| Slack | `{"text": …}` with `&<>` escaped | Block Kit `{"text": <summary>, "blocks":[{"type":"markdown","text":…}]}` (falls back to a standard→mrkdwn converter if the block is rejected) | No | — (the URL is the secret) | — | 40000 chars text / 12000 markdown |

Backend senders live in `app/notifiers/` — `base.py` holds the
`PLATFORMS` registry, `detect_platform`, shared error handling and the
size guard; one module per platform (`wecom.py`, `dingtalk.py`,
`feishu.py`, `slack.py`). Signing helpers are pure functions taking an
explicit timestamp (unit-tested against independent reference
implementations). Errors are logged server-side; the response message
never echoes the URL back to the client.

## `chat_channels.py` — Remote Control (chat bots you talk to)

The two-way bots (Settings → Remote Control): a person messages the
bot in a private or group chat and it creates tasks, reports progress
and sends results back. Not the same rows as [`chat_bots.py`](#chat_botspy--chat-bot-webhooks-wecom--dingtalk--feishu--slack)
(send-only webhooks): a channel is one bot **connection** per platform
with its own credentials. User guide: [chat-channels.md](chat-channels.md);
design: [subsystems.md § Chat channels](subsystems.md#chat-channels).

| Method | Path | Who | Description |
|--------|------|-----|-------------|
| GET | `/api/chat-channels` | any user | Every platform with its form fields (`{key, label, secret}` per credential), whether it is configured, its connection `state` and `error`, and the linked accounts — a member sees their own links, an admin everyone's (`username`, masked `account` = last 4 of the external id) |
| PUT | `/api/chat-channels/{platform}` | admin, **refused for `vst_` tokens** | Body `{credentials: {field: value}}` — the full set of the platform's fields. Any field blank/missing → 400 `Missing: …`. Stores them Fernet-encrypted and connects (restarts the connection). Saving a **different** bot (a changed non-secret field — `bot_identity`) disconnects the old one, unlinks everyone on the platform and deletes the stored chat sessions; saving new credentials for the same bot also drops stored sessions, so no chat resumes what the old ones started. The response is `{ok: true}` — no credential ever comes back |
| POST | `/api/chat-channels/{platform}/reconnect` | admin, **refused for `vst_` tokens** | Connect again after the platform stopped the bot (`ChannelRefused`) |
| DELETE | `/api/chat-channels/{platform}` | admin, **refused for `vst_` tokens** | Disconnect, forget the credentials, unlink everyone |
| POST | `/api/chat-channels/{platform}/bind-code` | any user, **refused for `vst_` tokens** | Mint a one-time code (`{code, expires_in}`, 600 s) the user sends the bot in a private chat; the binding gives that chat account the user's identity and role |
| DELETE | `/api/chat-channels/bindings/{binding_id}` | own, or any as admin, **refused for `vst_` tokens** | Unlink a chat account: revokes its token and drops its watches. Someone else's id → 404 `Not linked` |

Rules:

- **`vst_` tokens never touch the channel routes that write.** Connecting,
  removing or reconnecting a bot, minting a bind code and unlinking a chat
  account are sign-in actions (a bot credential is the run of the install; a
  bind code turns a chat identity into a user), so they are rows in
  `TOKEN_REFUSALS` (`app/api_token_scope.py`) → 403. `GET` stays open to a
  token, as to any user.
- **Credentials are write-only, like every stored secret** (see [Stored
  secrets are write-only](#secretspy--stored-secrets-are-write-only-for-every-caller)):
  `GET` returns only field metadata, and the request-side guard's
  `RESTORE_RULES` maps `PUT /api/chat-channels/{platform}` to "nothing stored
  to restore" — a mask posted back is refused rather than stored as a
  credential. An unknown platform is 404 `Unknown platform`.
- **The chat speaks to `/api/mcp` as its user.** Each binding mints an
  `ApiToken` with `kind='chat_bot'` (`app/api_tokens.CHAT_BOT_KIND`); that
  kind is not listed in the user's tokens and not counted as MCP use, and a
  request that authenticates with it is served the chat dispatcher's
  restricted toolset (see [agent_mcp](#agent_mcp--hosted-mcp-endpoint-external-agents)).
  The chat's Claude Code session carries the `x-vibe-chat` header naming the
  conversation, which is how the server tells a chat-created task's request
  (and the user's own words behind it) from any other `/api/mcp` call. A task
  created by a chat turn records `source='chat_bot'` (telemetry `via`
  `chat_bot`).
- **Cards and reports go back through the same connection.** A watched task
  that needs the user is reported at once: a pending question, or a plan
  waiting for approval. A single-choice question or a plan is posted as an
  answer card with buttons (`ChatAdapter.send_question`; a platform that
  cannot show one, or a question buttons cannot express, gets a numbered
  text list instead), and the click arrives through `run` as a message —
  the server hands the chosen option to the task as the answer. A retry the
  chat asks for is confirmed by a yes/no card first (`actions.py`). Task
  progress and results are sent into the chat by the server
  (`app/chat_channels/watch.py`, `progress.py`, `cards.py`), not by the
  agent.

## `web_access_poll.py` — Remote Control web-access interest poll

The one-time poll below the bot configuration in Settings → Remote
Control. The feature does not exist; it only counts interest.

| Method | Path | Who | Description |
|--------|------|-----|-------------|
| GET | `/api/web-access-poll` | any user | `{eligible}` — whether this account should still be asked. False once it has answered, and while telemetry is off (the poll is hidden then) |
| POST | `/api/web-access-poll` | any user | Body `{wants: bool, pay: bool \| null}` (`pay` counts only when `wants`). Returns `{ok, recorded}`. Records the answer on the user's row only when none is recorded yet — an atomic `UPDATE … WHERE web_access_poll_answer IS NULL`, so a repeat or a tab-close beacon changes nothing — and emits one `web_access_poll_answered` event (`recorded: true`). While telemetry is off nothing is recorded or sent and `recorded` is `false`, so a card left open in another tab hides instead of thanking the user. Shared with `vst_` token callers (it is a preference, not a credential) |

## `sse.py` — Server-Sent Events

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/sse` | Authenticated SSE stream of all real-time events; anonymous requests are rejected when `auth_required` is enabled. The stream closes its database session before it starts, so open tabs never hold pooled connections |

## `browser.py` — Browser / Ziniao Utilities

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/ziniao/launcher` | Download ziniao_webdriver.bat |
| POST | `/api/browser/web/start` | Start (or reuse) the store-less orchestrator `web` browser. Lazy-called by the `bin/_web` wrapper on first use; parallels `POST /api/stores/{id}/browser/start`. |

## `browser_vendors.py` — Browser vendors (registry-driven)

One route family for every registered browser vendor (`app/browser/vendors.py`
holds the spec; vendors are registered through the plugin context, so a
plugin can add one with zero core edits):

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/browser-vendors` | Every registered vendor's UI metadata (display names, kind, platforms, credential schema, docs links). No secrets. |
| GET | `/api/browser-vendors/{key}/credentials` | Whether the vendor's machine login is configured + the non-secret fields for its account row (never the secret). The add-account form starts empty rather than prefilling these values. |
| POST | `/api/browser-vendors/{key}/credentials` | Save the machine login (secrets Fernet-encrypted), serialized with store create/delete by the per-vendor account lock. A one-account-per-machine vendor refuses with `400 {"status":"one_account"}` while any of its stores is bound. |
| GET | `/api/browser-vendors/{key}/stores` | Profiles the vendor's logged-in client can see. Structured statuses: `400 unsupported_platform`, `502 client_not_running` / `login_required`. |

No vendor gets a router of its own: every vendor is served by these
routes.

## `system.py` — Server Runtime Metadata

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/system/info` | Return `{ platform: 'mac' \| 'windows' \| 'wsl' \| 'linux', version: str, commit: str \| null }`. `platform` is the host OS; `version` is the package version from `importlib.metadata` (`'0.0.0+dev'` for editable / dev installs); `commit` is the short git SHA when the source tree is a git checkout (useful when `version` is the dev fallback). Frontend fetches this once on mount and uses it as the single source of truth for platform-conditional UI (Ziniao launcher download, install hints, etc.) and the about/footer build stamp. |
| GET | `/api/system/update-check` | Check PyPI for a release newer than the one running here. Dev/local checkouts (`app.update_check.is_dev_version` — setuptools_scm `.devN+g<sha>` builds or the `+dev` fallback) always get `{ dev: true }`, since there's no PyPI release an arbitrary in-between commit corresponds to. Otherwise returns `{ dev: false, update_available: bool, current_version, latest_version?, platform?, upgrade_command?: str \| null, download_url?: str \| null, releases_page_url?, releases?: [{ version, name, body, url, published_at }], in_app_update: bool, highlights: [{ version, zh, en }], notes: [{ version, text }] }` — `upgrade_command` (`vibe-seller upgrade`) on macOS/Linux/WSL vs. `download_url` (GitHub releases page) on native Windows, matching the two install paths in the README. `releases` lists GitHub release notes for every version newer than the installed one (capped at 10, never newer than the installable `latest`). `in_app_update` tells the UI whether this install updates itself (see `app/auto_update.py`); `highlights`/`notes` are the same bodies parsed and merged **by section** across all skipped versions, newest first — one entry per bullet, `zh`/`en` paired 1:1 from a release's `## Highlights` halves, `text` a markdown bullet from `## Notes`; a body that doesn't match the release format becomes one highlight item carrying the whole body (never dropped). Rendered by `useUpdateFlow` / `UpdateAvailableModal` / `ReleaseNotesSections`. |
| GET | `/api/system/update-status` | Any logged-in user. The in-app auto-update state machine (`app/auto_update.py`): `{ supported, state: 'idle' \| 'downloading' \| 'ready' \| 'error' \| 'restarting', version, current_version, downloaded_bytes, total_bytes, error, running_tasks, platform, path, auto_apply, popup_due, ready_since, last_update, refusal, download_failure, manual_due, manual_update }`. Pure memory read — no network I/O, safe to poll every few seconds. `running_tasks` is the live-agent count a restart would interrupt. `download_failure` (`{ version, path, stage, error, attempts, at }` or null) is a release this server found and could not download, reported only while it is still newer than the running version (`app/update_manual.py`); `manual_due` says the manual guide should pop now (a failure stands and the state is `idle`/`error`); `manual_update` is the route by hand, `{ upgrade_command, download_url }` — the same values `/update-check` gives. |
| GET | `/api/system/release-notes` | Any logged-in user. Merged release notes for the range just crossed: query `since` (required, 1–64 chars) and `until` (optional, max 64 chars, defaults to the running version); returns `{ since, until, releases: [version…], highlights: [{ version, zh, en }], notes: [{ version, text }] }` — GitHub releases newer than `since` and not newer than `until`, parsed and merged by section exactly like `/update-check`, newest first. Best-effort: an unreachable GitHub yields empty lists, never an error. Called by `useUpdateFlow` after an update lands (`last_update` `from` → `to`) for the "已更新到" panel, since `/update-check` only describes releases newer than the server answering. |
| POST | `/api/system/update/restart` | Admin only (`403` otherwise). `409` unless the state is `ready`, and also `409` while another apply holds `<VIBE_HOME>/updates/apply.lock` (`pip_update.ApplyInProgress`; a `RuntimeError` is `500`). Applies the ready update by its `path` (`app/auto_update.py` `apply_restart`): the `installer` path (Windows only) re-verifies the staged `VibeSeller-Setup.exe` and launches it detached with `/SILENT /SUPPRESSMSGBOXES /NORESTART` (the installer stops server/tray/browsers and relaunches the tray; the server does not stop itself). The `pip` path (Windows and macOS/Linux) launches the detached helper `app/pip_apply_helper.py` (`app/apply_launch.py`), which installs the target from what the update check prepared — no network (`uv pip install --offline` on Windows, `vibe-seller upgrade --prepared --version <v>` on macOS/Linux), waits for `/api/version` to answer with the target, and puts the old version back if it never does. Running tasks may be interrupted — the modal warns first. Returns `{ state: 'restarting', version, path }`. |

## `attachments.py` — File Attachments

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/attachments/{task_id}` | Upload attachment. `400` on a disallowed type, `413` past the shared cap — see [Upload limits](#upload-limits) |
| GET | `/api/attachments/{task_id}` | List attachments |
| GET | `/api/attachments/file/{attachment_id}` | Download attachment |

### Upload limits

Every multipart upload route shares one contract, defined in
`app/uploads.py`: **any file type** is accepted (the agent reads it
from the task workspace) and one ceiling, `MAX_UPLOAD_SIZE` (100MB),
applies. What is restricted is how an upload is served back:
`serve_file()` renders only `INLINE_SERVE_TYPES` (PNG / JPEG / GIF /
WebP / PDF) inline; every other file is `application/octet-stream` +
`Content-Disposition: attachment` + `nosniff`, so an uploaded `.html` /
`.svg` cannot run script on the app origin (stored XSS). The UI shows
a thumbnail only for raster images, a labelled chip for the rest. It previously lived in
four places — create-task attachments at 10MB, chat staging at 15MB, the
vision reference image at 15MB, and a hardcoded copy in the browser — so
the same file was accepted by one box and refused by the next.

Routes covered: `POST /api/attachments/{task_id}`,
`POST /api/tasks/{task_id}/staged`, and
`POST /api/tasks/{task_id}/image/upload-reference`.

Size is enforced **while streaming**, in two layers:

| Layer | What it bounds | Response |
|---|---|---|
| `UploadBodyLimitMiddleware` (ASGI, `app/uploads.py`) | The request body itself, counted on the receive channel — so a chunked upload with no `Content-Length` cannot spool an unbounded temp file before the route runs | `413` |
| `save_upload()` | Memory while writing; aborts mid-write and deletes the partial file | `413` |

The middleware applies **only to `multipart/form-data`** — it is not a
global request-body cap, so a large JSON `PUT` is unaffected. It is
registered before `CORSMiddleware` so CORS stays outermost and a 413
reaches a cross-origin caller as a readable status rather than an opaque
network error.

The frontend never states the limit itself: `max_upload_size` from
`GET /api/settings` drives both the hint text and the "too large"
message (`frontend/src/uploadLimits.ts`).

## `ziniao_accounts.py` — Ziniao Accounts

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/ziniao-accounts` | List accounts |
| POST | `/api/ziniao-accounts` | Create account |
| PUT | `/api/ziniao-accounts/{id}` | Update account |
| DELETE | `/api/ziniao-accounts/{id}` | Delete account |
| GET | `/api/ziniao-accounts/{id}/browsers` | List browser profiles. Brings Ziniao up first (kills a normal-mode / leftover client and relaunches it in WebDriver mode). Errors are structured status JSON: `503 {"status":"starting","elapsed_s":N}` while Ziniao is still starting (ask again), `409 account_conflict`, `502 start_failed` / `not_running` (WSL) / `not_installed` (Mac) with `message`. |

## `ads.py` — Amazon Ads API service

A store can be bound to the hosted ads service; vibe-seller holds no Amazon
credential. Production needs no environment configuration.
`VIBE_DEMO_MODE=1` instead defaults to the local stand-in at
`http://127.0.0.1:7791`; `VIBE_ADS_SERVICE_URL` can select another test
service, but demo mode rejects the production service at startup. The
installation registers itself (`POST /installations`)
the first time the stores are synced. Registration carries `environment`
(`test` in demo mode, otherwise `production`) and, in demo mode, an optional
`VIBE_TEST_RUN_ID` (1–64 ASCII letters/digits/dots/underscores/hyphens,
starting alphanumeric; an opaque run label, never a machine or user name).
The returned key is stored encrypted and never returned. If the service
answers a call with `401 Unknown or revoked API key.`, the client drops the
key and every store's authorization (they were the old key's), registers
again once and retries the call once with the new key; `Missing X-Api-Key.`
never triggers this. Amazon stores only.

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/ads/stores/sync` | Register if needed, upload the stores and record which are authorized; write an authorized store's marketplaces back onto its `platforms` / `countries` / `platform_countries` (add only). Also how a deployment learns a consent finished; pulls the skill once a store is authorized |
| POST | `/api/ads/stores/{id}/unbind` | Revoke one store's authorization (admin only). Body `{"purge": bool}`: also delete its ad history, unless another installation still manages the same Amazon ads account (`kept_shared`). Removes the skill when no store is left authorized. A lapsed store (expired or revoked) can be unbound too. The answer also carries `auth` — each store's authorization state, the same summary `POST /api/ads/stores/sync` answers with — so the Settings row updates at once, and the route emits `ads_auth` so other open pages re-read |
| GET | `/api/ads/stores/{id}/auth-url` | A consent link for the store (admin only). The store list is refreshed first (`ads_stores.refresh`: uploaded when it changed, otherwise read), so the service knows the store before the link is asked for — a fresh install, a store added since the last upload, or a replaced key no longer gets the service's 404 "No store". The service call includes the store's actual `browser_backend` and the app's `client_version`; a service-supplied non-secret `attempt_id` is returned unchanged, and older responses without it remain valid |
| POST | `/api/ads/call` | The Ads API tool's door (MCP `vibe_seller_ads_call`); the key is added here, never seen by the agent |
| POST | `/api/ads/workspace-call` | The ads workspace tool's door (MCP `vibe_seller_ads_workspace_call`); the key is added the same way. `409 ads_workspace_unavailable` while the workspace is off |
| POST | `/api/ads/upload` | MCP `vibe_seller_ads_upload`: a store's exported ad report files, from its own task (`app/ads_uploads.py`). Body `{files[], fields{}, task_id}`; `fields` is forwarded as is. Each file must be in the store's download folder or the task's folder. Refusals are the service's, naming the file |
| GET | `/api/ads/workspace` | Any signed-in user: `{"enabled": bool}` — whether the ads workspace is turned on |
| PUT | `/api/ads/workspace` | Admin only. Body `{"enabled": bool}`. `503 ads_service_unavailable` when it could not be turned on, which leaves it off |
| POST | `/api/ads/workspace-link` | Any signed-in user: `{"url"}` — a one-time link to the hosted ads workspace. `409` `ads_workspace_unavailable` while it is off; the service unreachable or failing → `503` `ads_service_unavailable` |

`/api/ads/call`:

- **Task scoping.** `task_id` is required. A task bound to a store reaches
  that store only; only a store-less task may name any authorized store.
- **Reserved paths.** `/me`, `/auth-url`, `/assignments`, `/ads-binding`,
  `/installations`, `/console` belong to a person, not an agent, and are
  refused.
- **No API for this store.** A store whose authorization lapsed, or that
  is not authorized (unbound in Settings, even mid-task), is answered
  `409` with `detail = {"code": "ads_api_unavailable", "state":
  "revoked" | "expired" | "not_authorized", "message": "..."}` and no
  call to the ads service: its ads go through the browser. The ads
  workspace is a separate rule: while the service shows it (and takes the
  acting store), review-workspace and execution-plan calls are relayed for
  such a store too, and a never-authorized store may also read the reports
  it uploaded. The first
  typed dead-grant refusal from the service (`X-Error-Code:
  authorization_lapsed`) is answered the same way, after the store is
  recorded as lapsed and the task is noted. See
  [subsystems.md § Ads authorization life](subsystems.md#ads-authorization-life).
- **The calling task.** Every relayed call carries `X-Origin-Task:
  <task id>` (set here, never by the agent): the service records it on
  a workspace the call opens, which is how the task page finds its
  cards and the 执行 returns there.
- **The acting store.** A call from a store's task carries
  `X-Acting-Store: <the store's local id>` (a task with no store: the
  store it names in `store`, else none); `marketplace` / `platform` go
  as query parameters. The service resolves the store's data, scopes
  workspaces and plans to it, and refuses another store's (`other_store`)
  — the client sends no `store_key` and keeps no cross-store rule. Only a
  service whose `/me/stores` answer says `acting_store: true` is called
  (one store sync is tried first); any other gets a 400 asking to update
  the ads service. Uploads go through their own
  tool and are refused here.
- **File answers.** A list the service answers as CSV is saved to
  `tasks/<id>/ads-data/`; the agent gets the path, the row count and the
  metadata from the `X-Meta` header.

## `vision.py` — Vision (AI image generation)

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/vision/config` | kie.ai key status (masked), available models |
| PUT | `/api/vision/config` | Set the kie.ai key (admin only) |
| POST | `/api/tasks/{id}/image/generate` | MCP-tool entry; confirm-gated generation |
| POST | `/api/tasks/{id}/image/confirm` | Resolve a pending image request (confirm/edit/cancel) |
| GET | `/api/tasks/{id}/image/pending` | Recover a still-pending confirm card (for clients that connect after `image_request` fired) |

See [vision.md](vision.md) for the confirm-gate flow and SSE events
(`image_request`, `image_generated`).

## `main.py` — App-level Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/health` | Liveness probe (`{"status": "ok"}`) |
| GET | `/api/version` | `{ version, pending_version }`. `version` is the code this process loaded (fixed per process — never the metadata installed since). `pending_version` is the newer install the server is draining to restart onto, else `null`; see [subsystems.md § Upgrade restart](subsystems.md#upgrade-restart). |
| GET | `/api/plugins` | List active plugins' frontend bundles for the dashboard loader: `[{js_extension_path, requires_early_init}]`. Returns `[]` in an OSS-only install (no frontend plugins). See [backend.md § Plugin Framework](backend.md#plugin-framework). |
