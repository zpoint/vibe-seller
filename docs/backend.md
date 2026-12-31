# Backend

Python FastAPI backend serving the REST API, managing browser sessions, and executing tasks.

## Entry Point

- **`main.py`** — FastAPI app setup, CORS middleware, router registration, lifespan (DB init on startup)
- **`config.py`** — Paths (`BASE_DIR`, `DATA_DIR`, `SCREENSHOTS_DIR`, `DB_PATH`), `DATABASE_URL`, default user constants, env vars
- **`database.py`** — SQLAlchemy async engine, session factory, `init_db()` (creates tables + seeds default user), `get_db()` dependency. The engine has no cap on open connections (`max_overflow=-1`): a request holds its connection until its response is sent, so a cap lets slow requests block every other one. `init_db()` puts the database in WAL mode, so a committing write never makes a read fail with `database is locked`; the `-wal` / `-shm` files beside it are part of the database (a copy of a running install needs all three)
- **`schema_cleanup.py`** — the boot step that removes what older versions stored and this one does not: it drops retired tables and columns (rebuilding a table from the model where SQLite refuses `DROP COLUMN`), first seeding each mailbox's `sync_state` from the old per-link email watermark (a mailbox whose own DB is broken is logged and skipped), and removes the retired `data/screenshots/` folder, so a database from any earlier release ends up with exactly the current schema. Idempotent; run by `upgrade_schema` on every boot

## Modules

| Directory | Purpose |
|-----------|---------|
| `models/` | SQLAlchemy ORM models (DB schema) |
| `models/base.py` | SQLAlchemy declarative `Base` (decoupled from `database.py` to break circular imports) |
| `task_runner.py` | Task prompt assembly + execution pipelines (extracted from `routers/tasks.py`) |
| `task_children.py` / `subtask_results.py` | The parent/sub-task wait and wake contract: a parent that delegated waits (`{"strategy": "children"}`), and once every sub-task has ended it is woken so its OWN agent writes the answer (`wake_if_children_done`; a busy parent's summary turn is queued at the end of its run unless its agent was already handed those outcomes, compared against `tasks.children_snapshot`). `complete_run` is the one writer of a successful run's `completed`, and re-reads the sub-task rows inside that write transaction. `subtask_results.py` builds that wake turn's context from each sub-task's outcome; it never writes `parent.result`. See [tasks.md § Parent and sub-tasks](tasks.md#parent--sub-task-hierarchy) |
| `schemas/` | Pydantic request/response schemas |
| `routers/` | FastAPI route handlers (API endpoints) |
| `browser/` | Pluggable browser backends + session management |
| `ai/` | AI agent abstraction (Claude Code CLI backend); provider-preset catalog (`provider_presets.py`), its validation (`presets_validation.py`) and its auto-sync from `main` (`provider_presets_sync.py`, cache `~/.vibe-seller/cache/provider_presets.json`, env `PROVIDER_PRESETS_URL`; see [Auto-synced preset catalog](#auto-synced-preset-catalog-aiprovider_presets_syncpy)); live model lists for presets that serve a whole vendor catalog (`model_sources.py`; see [Live model sources](#live-model-sources-aimodel_sourcespy)); per-model token prices + context windows for the usage meter (`model_pricing.py`, generated `model_pricing_snapshot.py`, `model_pricing_sync.py`) and the per-call meter itself (`usage_meter.py`; see [Model pricing & usage meter](#model-pricing--usage-meter-aimodel_pricingpy)); the "is any AI set up?" check behind the set-up-AI prompt (`ai_readiness.py`; see [AI setup check](#ai-setup-check-aiai_readinesspy)); the auto-compact window every non-Claude profile must carry, and its boot upgrade (`context_window.py`, `model_windows.py`; see [Context window of a non-Claude profile](#context-window-of-a-non-claude-profile-aicontext_windowpy)); the wait cadence for background work (`background_wait.py`; see [Turn Lifecycle](#turn-lifecycle-process-per-turn-model)) |
| `vision.py` / `vision_catalog.py` / `vision_catalog_sync.py` / `vision_models.py` | Image generation via kie.ai: config + client + confirm registry (`vision.py`); the curated model catalog as literal data (`vision_models.py`); the served catalog — validation + served state (`vision_catalog.py`) and the network steps of its `vision_catalog` sync job (`vision_catalog_sync.py`) — catalog from `main` (literal parse + schema validation), live per-tier prices from kie.ai's public pricing table, availability via `GET /api/v1/models` (deny-list), cache `~/.vibe-seller/cache/vision_catalog.json`, env `VISION_CATALOG_URL`; runs only with a kie.ai key. See [vision.md § Kept current](vision.md#kept-current-by-the-vision_catalog-sync-job) |
| `executor/` | Legacy browser task runner (deprecated — browser automation now goes through the per-store `browser-use` wrapper over browser-harness) |
| `events/` | SSE event bus for real-time streaming |
| `channels/` | Email polling/discovery helpers used by the email sync job and the email-accounts router |
| `email/` | Mailboxes. `db.py`: the per-account SQLite mail stores. `access.py`: the ONE place that decides what a task may do with each mailbox: `send_problem` (sending turned off, no outgoing server), `read_problem` (its sync is failing) and `mailboxes_for` (a store task gets its store's mailboxes only). The in-task email tools, the send gate, the prompt's one email line and the tool-call guard (`readable_mailbox_files`: the task's own mailbox databases are the only files in the data dir its agent may read) all report its answer. `info.py`: the mailbox-info payload both info routes return. `imap.py`: the ONE place an IMAP session is opened (the twin of `sender.py` for SMTP) — connect, LOGIN, then RFC 2971 `ID` when the server advertises it (NetEase refuses folders without it); `select_readonly` / `IMAPRefusedError` carry the server's own text when it refuses a folder. `sender.py`: SMTP send, which opens a connection only when `send_problem` is `None`. See [subsystems.md § Email System](subsystems.md#email-system) |
| `agent_mcp/` | The hosted MCP endpoint (`POST /api/mcp`): JSON-RPC dispatch (`router.py`), the error contract, loop brake, session identity and the schema-driven argument normaliser (`errors.py`), tool registry, lifecycle/status guidance, the outbound secret mask and host-path rewrite (`redact.py`), the size budget for list pages (`paging.py`), the caller refusal for the server's own agents (`in_task.py`: 403 with JSON-RPC `FORBIDDEN`), and one thin adapter module per tool family — every adapter calls the REST route handlers via `call_route`, never the DB directly. The self-guiding surface: `get_started` (live install state, `tools_start.py`), `guide` (the playbook tree, `tools_guide.py`), `integration` / `ads_api` (setup, `tools_integrations.py` / `tools_ads.py`); the playbooks live in `agent/skills/vibe-seller/` (what the Claude Code plugin ships) and the wheel carries a byte-pinned mirror at `app/agent_mcp/playbooks/` (the wheel packages `app*` only; regenerate with `python -m app.agent_mcp.playbooks`, drift fails `test_agent_mcp_guide.py`). Signed download URLs live in `app/signed_downloads.py`, signed attachment uploads in `app/attachment_uploads.py`. See [api.md § Hosted MCP endpoint](api.md#agent_mcp--hosted-mcp-endpoint-external-agents) and [agents.md](agents.md). |
| `mcp_server.py` / `mcp_tool_schemas.py` (+ the `mcp_*_tool_schemas.py` splits, e.g. `mcp_skill_tool_schemas.py` for the skill tools) | The IN-TASK stdio MCP (never exposed as a server-side endpoint — CLAUDE.md): tools proxy loopback REST calls with the session token. `initialize` negotiates the protocol revision (`mcp_versions.py`, shared with `/api/mcp`), reports the running version and a short `instructions` overview. Every input schema is closed (`additionalProperties: false`, `mcp_tool_contract.py`): an argument it does not name is refused by name before the tool runs. A tool that ran and failed — a 4xx/5xx from its route, or an exception — answers with `isError: true` and the route's body as text. Launch-context gating (`mcp_tool_gates.py`): the launcher reads the task, its schedule and its store and passes `--task-context`; schedule-state tools need a scheduled task, `get_new_emails` a store's scheduled run, `register_finalize` an all-stores fanout schedule, the ad declaration/sync tools a store, and `ads_call` an ads-authorized store — each the condition its route accepts — and a call to a hidden tool is refused with the reason. `--tools name,name` restricts a session to the allowlist — enforced twice (`tools/list` intersection AND dispatch refusal) and needing no task id in that mode; the workspace assistant is launched with exactly the four skill tools (list / save / edit / import). The knowledge file tools (append / edit / delete-lines / write / `vibe_seller_delete_workspace_file`) and `vibe_seller_edit_skill` are listed in [workspace.md § Agent file operations](workspace.md#agent-file-operations-appworkspaceagent_filespy). See [workspace.md § Workspace AI Assistant](workspace.md#workspace-ai-assistant) |
| `skill_uploads.py` / `skill_install.py` / `skill_pack.py` / `skill_fetch.py` | The ONE archive→skill pipeline. `skill_uploads`: presigned uploads + staging + strict extraction (regular files only, case/Unicode-normalization collision refusal, caps). `skill_install`: `import_staged` + `install_stream` + `describe_refusal` — the composition and the shared mint→stage→install sequence every archive DOOR calls (hosted `manage_skill`, the in-task import routes, URL imports), and the single (status, message) refusal mapping the doors only convert the type of. Split out of `skill_uploads` to keep each module under the size gate; import direction one-way: skill_install → skill_uploads. `skill_pack`: the packer half run in the in-task MCP process (local directory → tar.gz; `SKILL.md` at root required, symlink escape refused, caps pre-checked — the server never reads a caller-named path). `skill_fetch`: the URL source, server-side (http(s) only, public addresses — loopback only under `VIBE_ALLOW_LOOPBACK_WEBHOOKS`; per-hop redirect re-guard; streamed caps + timeouts; recursive GitHub tree walk with a loud refusal on unexpanded directories; archive sniffing by magic bytes). See [workspace.md § Skills System](workspace.md#skills-system) |
| `notifiers/` | Chat bot webhook senders (WeCom / DingTalk / Feishu / Slack) — `base.py` holds the `PLATFORMS` registry + `detect_platform` (platform is derived from the URL host, never client-supplied); one module per platform; never echoes the webhook URL in errors |
| `chat_channels/` | The two-way chat bots (Settings → Remote Control): one Claude Code dispatcher agent per linked account and chat over `/api/mcp` (`agent.py`, `mcp_text.py`), the platform adapters (`base.py` is the contract — `ChatAdapter`, `Inbound`, `Card` / `Pick`, `ChannelRefused`, `SendRefused`; `registry.py` lists them in `ADAPTERS`; `wecom.py`), one-time bind codes and bindings (`bindings.py`), answer cards, delivery, errors, texts and language (`cards.py`, `delivery.py`, `errors.py`, `texts.py`, `language.py`, `wording.py`), the watch / report loop, the chat's task list and progress timers (`watch.py`, `ledger.py`, `progress.py`), the stored session, its history and compaction (`resume.py`, `conversation.py`), restart recovery (`inflight.py`), chat slots (`slots.py`), confirmation of task-steering calls (`confirm.py`, `actions.py`, `context.py`) and the connection runner (`connection.py`: `Channel`, `hold`; `manager.py`). `app/update_idle.py` asks it whether a chat turn or report is in flight before an idle restart. Routes: `routers/chat_channels.py`. See [subsystems.md § Chat channels](subsystems.md#chat-channels) |
| `scheduler/` | Task scheduling (cron, fan-out, concurrent per-store queue; `queue_reconciler.py` re-queues orphaned `queued` rows every minute) |
| `task_owners.py` | In-process registry of launch holders: `@holds_task` on the three launchers and `holding(task_id)` around the agent-slot wait in `agent_manager.run`. `is_held()` lets `scheduler/queue_reconciler.py` and `TaskQueueScheduler.adopt_orphan` tell an orphaned `queued` row from a task that is merely waiting its turn. |
| `store_platforms.py` | A store's platforms and countries. `platform_countries` (`{platform: [country, …]}`) is the one source; `platforms` / `countries` are flat views derived from it by `write`, never written on their own. `merge_declared` folds what a create/update declares into it (nothing declared → nothing recorded, no default). `migrate_defaulted_platforms` (run by `init_db`) clears the old `['amazon']` default on rows that never recorded a platform, and moves any other declared list into `platform_countries`. |
| `ads_auth_state.py` | Where each store's Amazon Ads authorization stands — `ok` / `expiring` (within 30 days) / `expired` / `revoked` — derived in one place from the service's `authorized_at` / `expires_at` / `lapsed` (`record` on every store sync, `of` on every read, `attention` for the stores to renew). See [subsystems.md § Ads authorization life](subsystems.md#ads-authorization-life) |
| `ads_stores.py` | The one store sync (`refresh`): reads/uploads the stores through `ads_client.sync_stores`, records each store's authorization, reports a newly bound store, brings the ads skill along and emits `ads_auth` when anything changed. `record_lapse` marks a store lapsed at once from a typed dead-grant refusal; `settle` re-reads the stores for a caller that must answer with the current state |
| `ads_consent.py` | Waits for a minted consent link's outcome: the link is stored (`AppSettings` `ads_pending_consents`), one install-wide watcher asks the service once every `POLL_SECONDS` for every waiting store, each until its consent ends, its latest link expires or the store is deleted, and it resumes at startup |
| `ads_consent_tab.py` | Opens a store's consent link in the store's own browser over its CDP proxy (`POST /api/ads/stores/{id}/open-consent`), holds the tab for the link's lifetime and reports where it is (`ads_consent` events) |
| `ads_auth_notice.py` | Notes an ad task, once, when its store's authorization needs renewing (a `notice` of kind `ads_auth`, shown under the task title); with `removed: true` when the store was unbound while the task ran |
| `ads_store_tables.py` | The server-owned store ad tables (`store-data/<slug>/ads/`: `TARGETS.tsv`, `SEARCH_TERMS.tsv`, `CHANGE_LOG.tsv`). `sync_task` merges a task's run into them per campaign under a per-store lock and writes atomically. Route: `routers/tasks_ad_tables.py`. See [subsystems.md § Store ad tables](subsystems.md#store-ad-tables) |
| `ads_store_marketplaces.py` | Adds a store's authorized Amazon marketplaces to where it sells (add only) |
| `ads_served.py` | Keeps what the ads service says about the stores and this installation (skills to load, the store's ads note, its label) and hands it out as it came |
| `ads_workspace_state.py` | The ads workspace switch (`AppSettings` `ads_workspace_enabled`, off by default): an admin's own setting, separate from the Ads API |
| `ads_run_workspaces.py` | The ads workspace on a task: its cards, the one-time link, and the go-ahead posted into the task when the person returns. Route: `routers/tasks_ads_workspaces.py` |
| `ads_plan_schedule.py` | The `_ads_plans` system schedule: on and off with the ads workspace; turning it off stops the live tasks it started |
| `ads_plan_tasks.py` | One `_ads_plans` fire: starts a store task for each approved plan that is due, and ties the approval to that task's `execute` |
| `ads_uploads.py` | Sends the ad report files an agent names (`vibe_seller_ads_upload`) without their rows passing through the model |
| `ads_call_stats.py` | Agents' ads calls in the last 24 hours, in memory, for the heartbeat |
| `user_language.py` | A person's UI language as their page reports it (`PATCH /api/auth/me/language`), for text asked of another service |
| `workspace/` | Workspace management (~/.vibe-seller/). `env_prepare.py` is the ONE owner of agent-environment preparation (venv → pip/uv bootstrap → skill deps, lightest first, kicked at boot and retried by the `env_prepare` sync job; see [workspace.md § Environment preparation](workspace.md#environment-preparation-env_preparepy)); `proc_guard.py` is its no-progress stall kill for install children (I/O counters, macOS dir-growth fallback, whole-tree kill); `ads_tables_migrate.py` is the one-time boot migration that folds the old per-campaign ad files into the store ad tables; `manager.py` owns the launch's venv-directory wait and raises the typed `LaunchError` when a venv cannot be created. `ai/claude_backend_manager.py`'s pre-spawn waits (slot, venv) are abortable: a Stop unwinds the launch and releases its agent slot |
| `cli_integrations/` | The official WeCom / Feishu / DingTalk / Google Workspace CLIs, managed end to end: `base.py` (the `CliIntegration` contract a platform module fills in, `LoginView` / `Notice`; what a platform may add: `setup` / `needs_setup` / `apply_setup` + `SetupError` for a one-time setup done on the page, `env_unset`, `network_targets`, `SkillLayout.keep`, `LoginStep.paste_back` + `LoginView.callback` for a localhost-redirect sign-in), `wecom.py` / `feishu.py` / `dingtalk.py` / `gws.py` (one per platform: version, binary source + checksum, skills source, login-state parser, login steps), `gws_legacy.py` (retires the earlier personal-gws switch at boot), `download.py` (registries from the shared source layer's timing, official host → mirror fallbacks, through `system_proxy.urlopen`, checksum verify, safe archive reading), `manager.py` (install / update / enable / disable / login, typed `IntegrationError` codes), `login.py` (the login runner that owns the CLI process), `skills.py` (the umbrella skill), `paths.py` (on-disk state — the only source of truth) and `registry.py` (which platforms reach an agent's PATH/env, and the guard for disabled ones). Routes: `routers/cli_integrations.py`; daily update: the `workplace_clis` sync job. See [workspace.md § Workplace CLIs](workspace.md#workplace-clis-wecom--feishu--dingtalk--google-workspace) |
| `knowledge/` | Project knowledge files (synced to workspace) |
| `skills/` | Built-in skills (synced to workspace) |
| `prompts/` | LLM system prompts (loaded at import time) |
| `plugins.py` | Plugin framework (IoC registry) — core reads gates/guards/backends/skills/services from here instead of hardcoding them. See [Plugin Framework](#plugin-framework). |
| `builtin_plugin.py` | The OSS "builtin plugin" — registers every core contribution through the plugin API. |
| `utils/` | Shared utilities (crypto, etc.) |
| `api_tokens.py` | Personal API tokens (`vst_…`): generation, SHA-256 hashing, expiry/revocation rules. Rows live in `api_tokens`; the plaintext is returned exactly once, at mint. |
| `api_token_secrets.py` | The REST side of the write-only-secret contract for API-token callers: one ASGI middleware that masks secret-classified fields in JSON responses and restores masked echoes on write routes (`RESTORE_RULES`). See [api.md § API tokens](api.md#personal-api-tokens). |
| `interactive_only.py` | Routes only a person at the web UI may call (today: `PUT /api/email-accounts/{id}/send-permission`). `INTERACTIVE_ONLY_ROUTES` + `InteractiveOnlyMiddleware`, registered in `main.py` next to the API-token scope middleware, refuse every machine credential (any `Authorization` header, a `vst_` cookie, the `ai_bot` cookie JWT). Agent-proof only while login is on. See [api.md § Email accounts](api.md). |
| `uploads.py` | One definition of how uploads are taken and served: any type accepted, `serve_file()` (inline only for `INLINE_SERVE_TYPES`, else a nosniff download), `safe_suffix()`, `MAX_UPLOAD_SIZE` (100MB), the streaming `save_upload()` writer, and `UploadBodyLimitMiddleware`. Every multipart route imports from here — the limit used to live in four places and had already drifted. See [Upload limits](api.md#upload-limits). |
| `attachment_markdown.py` | The ONE encoding for a user's attachments inside a transcript user message: `![name](url)` per file after the text, which the UI's `MessageBubble` / `TaskStartCard` render as thumbnails (an image) or an extension chip (any other file, `lib/attachmentKind`). Shared by chat sends (`POST /api/tasks/{id}/messages`, promoted staged files) and a task's opening message: `opening_attachments()` supplies the task's create-time `task_attachments` when the agent backend persists the opening prompt at launch (`_PersistMixin._persist_opening_prompt`, best-effort — a lookup error saves the bare prompt). Only the first user message carries them; when the run's model cannot see images a `notice` follows it (`ai/unseen_images.py`). The agent gets the files' absolute paths separately (`uploaded_files_note` / `Attached file:` lines). |
| `text_utils.py` | Surrogate-safe text: `SafeStr` (request fields), `SafeText` (DB columns), `sanitize_text` (file writes). Agent text can carry a lone surrogate that no UTF-8 encode accepts — see [Lone surrogates](#lone-surrogates-in-agent-text). |
| `platform.py` | Cross-platform abstractions (Windows/macOS/Linux) — psutil-based process management (`kill_process`, `find_processes_by_pattern`, `reap_task_agents`, `collect_agent_descendants`), venv path helpers (`Scripts/` vs `bin/`, `venv_python`, `venv_executable`), `prepend_to_path` (uses `os.pathsep`), `safe_chmod` (no-op on Windows). Centralises every platform difference so the rest of the code stays platform-agnostic. See [Cross-platform support](subsystems.md#cross-platform-support-native-windows). |
| `claude_cli_install.py` | Makes sure the project-local Claude Code CLI (`<VIBE_HOME>/node_modules/.bin/claude`) actually runs after npm installs it: newer npm skips the package's `postinstall` (`install.cjs`, which puts the native binary in place) yet exits 0, so `finish()` runs that step when `claude --version` fails and reports a CLI that still does not run instead of passing it. Where the package comes from (`registries()` / `install()`) is the shared source layer's choice (`download_sources.npm_registries()`): a registry the user configured (`npm_config_registry`) is the only one; otherwise npmjs and npmmirror are timed and the install runs on the quicker one, retried once on the other if it fails. One registry runs the command unchanged; `VIBE_SELLER_MIRROR=off` keeps npm's own choice. An upgrade never installs over the live CLI: `prepare()` (run by the TARGET release, `vibe-seller prepare-claude-cli --into`) installs its pin into `<VIBE_HOME>/updates/claude-cli/<v>/` and proves it runs there, and the switch's `put_in_place()` only renames that `node_modules` into place — no npm, no network. Used by `vibe-seller upgrade` and the in-app update; `install.sh` applies the same rules (`_claude_registries`). |
| `system_proxy.py` | The network path a download takes, decided before it starts. git, uv, pip, npm and Playwright read only the `*_proxy` env vars, never the OS proxy a CN user switches on, and nothing asks whether an exported proxy still works. `decide_download_env(targets)` probes the exported proxy, then the OS one, against the download's hosts (HEAD on the origin; a 407, an untrusted certificate or any server answer counts as reached; a proxy's own 502/503/504 or a cut handshake does not) and returns a `Decision`: the env for a subprocess (the proxy that works, or every proxy var removed → direct), the same answer as `client_proxies` for urllib/httpx, and `describe()` for honest errors. A direct answer also sets `NO_PROXY='*'` when the OS has a proxy: uv and pip read the OS proxy themselves and would otherwise quietly take the proxy the decision rejected. Yes is cached 60 s, no 10 s; socks proxies are trusted unprobed; `file://` targets are not probed. `VIBE_SELLER_PROXY=off` skips the probing and forces the direct env outright. `download_env()` is the unchecked translation; `urlopen()` is `urllib.request.urlopen` over the decided path; `pypi_target()`/`npm_target()` follow a configured mirror; `redact_proxy_url()` for logs. Used by the TickTick install, venv bootstrap, skill deps, the Claude CLI upgrade, Chromium's download and every auto-update hop ([subsystems § auto-update](subsystems.md#in-app-auto-update-two-paths-pip-applies-when-idle-installer-on-a-click)). |
| `ai/model_path.py` | The network path a MODEL connection takes — the same decision `system_proxy` makes for downloads, for the endpoint a task agent, the workspace assistant, the set-up-AI check (`ai_readiness`) and the profile check (`profile_validation`) talk to. A model endpoint can answer DIFFERENTLY per path (native Claude from mainland China: 403 direct, 401 through a proxy — measured), and a leftover dead proxy kills every model call. `decide_model_path(base_url, env)` probes every candidate path — the proxy Claude Code would use (exported vars or the user settings file's `env`, `ALL_PROXY` included), the OS proxy, direct — with the SAME request the key check makes (a model-free `GET <base>/v1/models` carrying the profile's own auth; the key is never logged, only a fingerprint is cached, 180 s per endpoint+credential). Answers are ranked by CLASS only: 2xx > any other HTTP answer except 403 (reached and serving) > 403 > 5xx > no answer; within the best class DIRECT wins and a proxy is only a failover (`direct_first`, passed by every model consumer). Disagreeing paths ⇒ the 403 was the network, the better path is chosen; identical classes ⇒ direct, and it is about the key, and every consumer reports exactly what it reported before — no new codes or copy. `VIBE_SELLER_PROXY=off` forces direct unprobed; socks is trusted unprobed. The chosen path's answer ships with the decision, so the key checks take their verdict from it with no second request. `ai/agent_proxy.py`'s `apply_model_path` lands it on a launch: chosen proxy ⇒ every proxy var in the spawn env AND the launch `--settings` `env` names it; direct ⇒ the model host is APPENDED to `NO_PROXY` in both (a per-host entry outranks a user-settings proxy; no empty-string blanks) and only proxy vars whose port refuses are removed; no path answered ⇒ the #168 rule, over all six keys now. See [Agent Config Isolation](#agent-config-isolation-aiclaude_isolationpy). |
| `download_sources.py` | Which SOURCE a package download comes from, decided next to `system_proxy` (which decides the network path). Three kinds — PyPI (pypi.org + the aliyun/tencent/tuna mirrors), npm (npmjs + npmmirror), Python builds (GitHub python-build-standalone + npmmirror's copy). `order(kind)` races the candidates with one small real read each (on daemon threads, each read bounded in total, so a losing probe never holds a short-lived command open at exit) (for PyPI: the `pip` project page plus the first 256 KB of a wheel from the index's file host — the slow part from China), quickest first, rest as fallback order; cached 30 min and refreshed in the background, `forget(kind)` after a failed install. What the user configured (`UV_DEFAULT_INDEX`/`UV_INDEX_URL`/`PIP_INDEX_URL`, `npm_config_registry`, `UV_PYTHON_INSTALL_MIRROR`) is used alone; `VIBE_SELLER_MIRROR=off` leaves the official source and adds nothing; `VIBE_PYPI_INDEXES`/`VIBE_NPM_REGISTRIES`/`VIBE_PYTHON_BUILD_MIRRORS` replace the candidate lists. `pypi_install_env(index)` is the `env=` for a uv/pip child (proxy decided for that index + the index vars); `run_pypi_install`/`run_pypi_install_async` run an install on the quickest index with ONE retry on the next (a mirror lagging a just-published release); `python_download_env()` for `uv venv`; `apply_agent_sources(env)` gives task agents the quickest sources in their launch env (no proxy added — it would carry model calls). Used by every install path: `env_prepare`, `venv_bootstrap`, `uv_tool.run_from_index`, `pip_update._run`, `cli_upgrade.py` (`vibe-seller upgrade`, loaded by `cli.py` only when that subcommand runs), `ticktick_mcp_install`, `claude_cli_install`, `cli_integrations/download`, the task-agent launch (`claude_backend_utils`) and the workspace assistant. `install.sh`'s `setup_package_sources` applies the same rules before the package exists. |
| `custom_mcp_oauth.py` / `custom_mcp_signin.py` / `custom_mcp_headers.py` | Browser sign-in for custom MCP servers (the MCP authorization standard, any vendor): the protocol; the one owner of the stored grant (a lock per server, `renew_all` for the daily job); the `headersHelper` script a task's CLI runs for the current token. Routes `routers/custom_mcp_signin.py`. See [api.md](api.md#custom_mcp_signinpy--servers-that-want-a-browser-sign-in) |
| `custom_mcp.py` / `custom_mcp_view.py` / `custom_mcp_probe.py` | Custom MCP servers an admin adds for every task (Settings → Integrations; routes `routers/custom_mcp.py`, guide [mcp-custom.md](mcp-custom.md)). `custom_mcp`: the ONE gate `normalize_server` (Claude Code exits on a single invalid `--mcp-config` entry — run at save AND on every launch), `parse_pasted` for vendor shapes (`derive_name` names a paste that carries none), `seal`/`unseal` (Fernet), `load_launch_servers` (enabled + still-valid rows, without those whose sign-in is over; a signed-in one gets a `headersHelper`, and the agent env the helper's URL and token; a failed read costs the servers, never the launch) and the system-prompt line. Each task launch writes them to its own owner-only `<task>/.system-prompt.custom-mcp.json`, passed as an extra `--mcp-config` in strict and global mode alike (`claude_backend_utils.task_mcp_flags`) — never into the shared workspace `.mcp.json` — and deletes it on the agent's `system/init` (the CLI reads `--mcp-config` once, before init). The workspace assistant does not get them. `custom_mcp_view`: masked display (header/env values, URL query/userinfo/key-like path segments, secret-looking args). `custom_mcp_probe`: the minimal client behind Save (a server is stored only once it connects) and the Test button (Streamable HTTP, legacy SSE, stdio). |
| `url_redact.py` | URLs with their credentials masked: `mask_url` for display, and `RedactUrlFilter` on the `httpx` logger (installed in `main.py`) so a request URL's query values / userinfo never reach the log — webhook `?key=`, an MCP server's `?mcp_token=`. Paths are kept in logs (ids live there). |
| `upstream.py` | Every read of the project's own published content (sync trees, catalogs, commit probe, release metadata, installer, PyPI version) races its sources — the `dl.vibe-sellers.com` Cloudflare mirror, the GitHub/PyPI origin, a mainland PyPI mirror — and takes the first complete answer. `get`/`stream` (httpx), `fetch`/`urlopen` (urllib), `fastest` (the installer), `at_commit` (sync at the probed commit). See [§ Upstream sources](#upstream-sources-upstreampy). |
| `ticktick_mcp_install.py` | Settings → Dida365 → install the TickTick MCP (`POST /api/dida365/setup-mcp`): a shallow `git clone` + `uv venv` + `uv pip install`. Installed means `INSTALL_MARKER` exists (written last), so a half-done directory is redone, not reported. One 240 s budget for the whole click (under the frontend's 5-minute wait), per-step caps, git's own low-speed abort, the process tree killed on timeout (`taskkill /T` on Windows), downloads on the `system_proxy` decision, one install at a time, and a failure wipes the directory and says which network path was tried (`TickTickInstallError`, credentials redacted). |

### Shutdown cleanup — reaping task agents

A running task is a `claude -p` subprocess tree (claude → MCP server →
`browser_harness.daemon`). Stopping the server must take that
whole tree down; a survivor keeps calling `POST /stores/<id>/browser/start`
on the next server and, because the anti-detect browser client is a
single shared process, competing survivors thrash it. Two layers ensure
no orphans:

- **`ClaudeCodeBackend.stop_all()`** (`ai/claude_backend_manager.py`) —
  stops every running `AgentSession` (each `stop()` killpg's its subtree;
  Windows uses `taskkill /F /T` via `process_utils.taskkill_tree`).
  Wired into `main.py`'s `lifespan` shutdown so a graceful SIGTERM never
  orphans an agent.
- **`platform.reap_task_agents(pids=None)`** — a process-level backstop
  for the paths that bypass graceful shutdown (a SIGKILL of the server;
  Windows `TerminateProcess` from `vibe-seller stop` / the tray
  quit-restart). Matches the headless-agent, `skill_cli.daemon`, and
  running-wrapper signatures and kills each with its child tree.
  `vibe-seller stop` scopes it with `collect_agent_descendants(server_pid)`
  (snapshotted before the kill) so a second server instance's agents are
  left alone.

## Request Flow

```
Client Request
    → FastAPI Router (app/routers/)
    → Pydantic Schema validation (app/schemas/)
    → SQLAlchemy Model CRUD (app/models/)
    → BrowserManager (app/browser/) if browser needed
    → AI Agent (app/ai/) for task execution
    → EventBus (app/events/) for real-time updates
    → SSE stream back to client
```

## Database Models

SQLAlchemy 2.0 ORM models. All extend `Base` from `app/database.py`.

| Model | Table | Description |
|-------|-------|-------------|
| `AppSettings` | `app_settings` | Key-value app settings (`auth_required`, `admin_credentials_set`, `max_agent_concurrency`, `default_schedule_timezone`, `task_retention_days`, `google_workspace_enabled`) |
| `User` | `users` | Team members with JWT auth. `username` (unique, required), `email` (unique, nullable, validated). Login by username or email. Admin seeds from env (`ADMIN_USERNAME`, `ADMIN_EMAIL`). Per-user prefs: `plan_mode_default`, `debug_mode`, `default_profile_id`, `sync_profile_to_schedules` (re-pin owned schedules on default-profile change — see [subsystems.md § Schedule AI profile resolution](subsystems.md#schedule-ai-profile-resolution)), `web_access_poll_answer` (the one-time Remote Control poll answer: `no` / `yes_willing` / `yes_not_willing` / `yes_unknown`; see `routers/web_access_poll.py`), `ui_language` (the UI language their page last reported). |
| `ApiToken` | `api_tokens` | Personal API tokens (`vst_…`) for external agents: SHA-256 `token_hash` only (plaintext returned once at mint), owner FK to `users`, display `prefix`, `expires_at` (null = never), soft `revoked_at`, throttled `last_used_at`. Deleting a user deletes their tokens. `kind` is NULL on a token a user made; `chat_bot` on the server's own token for a chat binding (`app/api_tokens.CHAT_BOT_KIND` — not listed, not counted as MCP use, and requests that carry it act as the chat dispatcher; see [subsystems.md § Chat channels](subsystems.md#chat-channels)). |
| `Store` | `stores` | E-commerce stores with browser config |
| `BrowserSession` | `browser_sessions` | Active browser sessions per store |
| `Task` | `tasks` | Units of work created by users |
| `AdTaskDeclaration` | `ad_task_declarations` | What an ad-task phase committed to before working: append-only rows (`seq`, `kind`, `scope`, `user_turn`) from the `vibe_seller_declare_ad_task` tool — see [api.md § tasks](api.md#taskspy--task-management) |
| `ReportRunDeclaration` | `report_run_declarations` | What a task committed to delivering before downloading: append-only rows (`seq`, `month`) from the `vibe_seller_declare_report_run` tool. The only trigger the monthly deliverable check has — see [subsystems.md § Report-run declarations](subsystems.md#report-run-declarations) |
| `TaskAttachment` | `task_attachments` | File attachments for tasks |
| `TaskMessage` | `task_messages` | Agent chat history per task |
| `ZiniaoAccount` | `ziniao_accounts` | Ziniao anti-detect browser accounts |
| `Schedule` | `schedules` | Recurring task schedules (daily/weekly/monthly, store-specific or all-stores) |
| `ScheduleState` | `schedule_state` | Agent-managed cross-run cursor per schedule (`schedule_id`, `key`) → `value`. Lets one scheduled run persist a watermark (e.g. last processed email date) for the next run to resume from. |
| `EmailAccount` | `email_accounts` | Email accounts with Fernet-encrypted IMAP passwords. `allow_send` defaults to true; the user can turn it off per mailbox. `sync_error` / `synced_at` hold the last sync's outcome: the error while syncing fails, and the time of the last success. Whether a mailbox can send or read is decided from these and `smtp_host` in `app/email/access.py` (`send_problem` / `read_problem`), and the send gate is enforced in `app/email/sender.py` |
| `StoreEmailLink` | `store_email_links` | Many-to-many store↔email (a mailbox's sync state lives in its own SQLite DB, `app/email/db.py`) |
| `AIProfile` | `ai_profiles` | AI agent configuration profiles |
| `CustomMcpServer` | `custom_mcp_servers` | Admin-added external MCP servers for tasks: unique `name` (the `mcpServers` key → tools `mcp__<name>__*`), `label` (what people call it, e.g. 「西柚MCP」; NULL = the key), `config_enc` (Fernet-encrypted normalized server object), `enabled`, `oauth_enc` (the encrypted sign-in, NULL = none), `oauth_expired` (the vendor refused the grant; sign in again). See [api.md § custom_mcp.py](api.md#custom_mcppy--custom-mcp-servers-external-tools-for-tasks) |
| `AdsPlanLaunch` | `ads_plan_launches` | The task started to apply one approved ads plan: `plan_id` (primary key), `task_id` (not a foreign key: the task may be deleted), `created_at` |
| `ChatChannel` | `chat_channels` | One row per configured chat platform: `platform` (primary key) and `credentials_enc` (Fernet-encrypted JSON of the bot's credential fields). Never returned — the API shows only each field's key / label / `secret` flag |
| `ChatBinding` | `chat_bindings` | A chat account bound to a user by a one-time code: `platform`, `external_id`, `user_id`, the server-minted token (`token_enc`, `token_id` — the `ApiToken` row of kind `chat_bot` the binding acts through) |
| `ChatWatch` | `chat_watches` | A task a chat started or steered: `binding_id`, `chat_id`, `is_group`, `task_id`, `last_status`, `created_at`, `reported_at` (when its end was reported), `files_sent` (the result files already delivered — a report cut off half way goes on from here) |
| `ChatSession` | `chat_sessions` | The chat agent's CLI session per `(binding_id, chat_id)`: `session_id`, `launch_key` (profile + model it last ran under), `is_group`, `turns`, `used_at`, `compacted_at`, `unsent` (lines the server sent into the chat that no agent turn was told yet), `history`, `context_tokens`, `pending` (a message being answered, struck off once the answer is in — what a restart finds here was cut off) |
| `ChatLanguage` | `chat_languages` | The language a person writes in per `(platform, chat_id, sender_id)`: `language` (`zh` / `en`) and `seen_at`; replies and bot texts follow it |

### Key Fields

**Task**: `store_id`, `status`, `plan`, `result`, `todos` (JSON), `plan_mode`, `wait_condition` (JSON), `ai_profile_id` (FK), `batch_id`, `platform`, `country`

**Store**: `browser_backend` (`"chrome"` | `"ziniao"`), `browser_config` (JSON), `platforms` (JSON), `countries` (JSON), `platform_countries` (JSON — platform→country mapping)

**BrowserSession**: `store_id` (UNIQUE), `cdp_port`, `proxy_port`, `chrome_pid`, `status`

## Pydantic Schemas

Request/response schemas in `app/schemas/`. Key conventions:
- Schemas mirror model fields but handle JSON parsing (models store JSON as TEXT, schemas use native Python types)
- Response schemas use `Config.from_attributes = True` for ORM → schema conversion
- Request schemas only include user-provided fields (IDs and timestamps are auto-generated)
- **Any field carrying agent- or user-authored prose is `SafeStr`, not `str`** — see below

### Lone surrogates in agent text

Claude's `stream-json` occasionally emits an unpaired surrogate
(U+D800–U+DFFF). JSON escapes them losslessly, so the request body is
valid on the wire and `json.loads` hands back a `str` that Python
**cannot encode to UTF-8**. Everything downstream then dies with
`surrogates not allowed`, and the agent sees an opaque tool error it
cannot fix (the character is invisible in its own output), so it retries
the same text.

Two layers, because there are two ways in:

| Layer | Covers |
|---|---|
| `sanitize_json` in `mcp_server.call_api` | The agent's actual ingress. `httpx` serializes `json=` with `ensure_ascii=False` and then encodes UTF-8, so a surrogate raises **inside the MCP process** and no request is ever made — the server-side guards below would never see it |
| `SafeStr` on request fields | Everything a request touches — including consumers that are *not* writes (anything that encodes the text to UTF-8 before persistence would otherwise crash the submission). Also covers clients that are not our MCP server (the UI, curl) |
| `SafeText` on DB columns | Text that never passed through a request body — the stream reader persisting `task_messages`, plan text, internally assembled prose |

File writes are sanitized inside the managers that own them
(`workspace/manager.py`, `workspace/skills_manager.py`).

Composing `SafeStr` with `StringConstraints` has one trap:
`Annotated[SafeStr, StringConstraints(...)]` silently **drops** the
constraint. Wrap the constrained type instead —
`Annotated[Annotated[str, StringConstraints(...)], SANITIZE_SURROGATES]`
(see `routers/tasks_schedule_state.py`).

## Things the backend tells the user itself

Three failures the backend can see before the model answers, so it says so
instead of leaving a "running" task with nothing on screen:

- **A rejected API key** (`_StreamMixin._on_credential_rejected`,
  `ai/claude_backend_stream.py`). The CLI retries a 401 like any transient
  error — ten backed-off `system/api_retry` attempts, 3+ minutes — and then
  fails anyway. The second `authentication_failed` retry ends the run (the
  first is let through: that is when Claude Code refreshes an expired OAuth
  login on the `default` profile). The session records `_fatal_error` (a
  reason naming the profile) + `error_category='auth_failed'`;
  `finalize_terminal_state` writes it before resolving the outcome, so the
  task fails with that reason (the UI banner is `tasks.error_auth_failed`),
  and `_is_resume_failure` never relaunches such a run fresh into the same
  401.
- **An unreachable endpoint** (`_StreamMixin._on_endpoint_unreachable`, the
  parallel of the credential stop in the same file). An `api_retry` with no
  `error_status` is a request that never got an HTTP answer (refused / DNS /
  unreachable — the CLI reports `error: "unknown"` with a null status);
  `CONNECTION_FAILURES_BEFORE_STOP` (5) consecutive ones end the run as
  `connection_failed` instead of riding out the CLI's ~10-minute backoff. A
  retry carrying a status (429/5xx: the endpoint answered) or any assistant
  event (a completed request) resets the streak, so a short blip still
  recovers. Same recording path as auth: `_fatal_error` +
  `error_category='connection_failed'` (banner
  `tasks.error_connection_failed`).
- **Images the model cannot see** (`ai/unseen_images.py`). When the run's
  model is labelled text-only in the catalog (`profiles.model_sees_images`
  is `False`), attached images are announced with a `notice` transcript row
  (`{"kind": "images_unseen", "model", "files"}`, rendered by the UI's
  `NoticeBanner` in the user's language) right after the user's message —
  at launch for create-time attachments (`_persist_opening_prompt`), at send
  time for chat attachments (`POST /api/tasks/{id}/messages`). The agent is
  told the same and not to Read those images (`uploaded_files_note`, the
  chat `Attached image (...)` line), instead of being sent into a Read that
  `image_guards` refuses. An unknown model restricts nothing.

## Agent Config Isolation (`ai/claude_isolation.py`)

Task agents and the workspace assistant run the `claude` CLI, which by default loads the machine user's own Claude Code setup: `~/.claude/CLAUDE.md` and `~/.claude/rules`, `~/.claude/settings.json` (`env`, hooks, plugins, permissions), `~/.claude/skills` and user-scope MCP servers. None of it is written for a store agent, and all of it is sent to the profile's provider. The settings `env` also **outranks the env the agent is spawned with**, so a provider switcher such as cc-switch (which writes `ANTHROPIC_*` there) used to silently reroute a non-default profile.

| Profile | User setting source | What the agent gets |
|---|---|---|
| `default` ("this machine's Claude Code") | on | The user's settings and sign-in — a cc-switch `env` keeps working. |
| any other | off: `--setting-sources project,local` | Only the profile's env; no user settings `env`, hooks, plugins, skills or user MCP servers. The task workspace's own `CLAUDE.md` / `.claude/skills` / `.mcp.json` are project sources and still load. |

Every launch, whatever the profile, carries in its one `--settings` payload (which outranks user and project settings):

- `claudeMdExcludes` — the user's memory file + rules in the config home, and every `CLAUDE.md` / `CLAUDE.local.md` / `.claude/CLAUDE.md` / `.claude/rules/**` in a directory **above** the workspace root. `--setting-sources` alone is not enough: the CLI also walks up from the cwd reading those files as *project* memory, and the workspace lives under HOME, so the walk reaches `~/.claude/CLAUDE.md` again.
- `autoMemoryEnabled: false` + env `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` (on top of `profiles.disable_auto_memory`).
- `skipWebFetchPreflight: true` — always, for every profile, whatever its provider or env. Claude Code's WebFetch first asks api.anthropic.com whether each hostname is safe to fetch (`/api/web/domain_info`); where that host is unreachable — a non-Anthropic provider behind a restricted network, or a launch with no proxy path to it — every WebFetch call fails. The key rides in `agent_proxy.launch_settings()` (next to the auto-mode classifier off), the backend-owned payload every launch merges: task agents, the workspace assistant and title generation. It is a Claude Code setting, not an environment variable: no profile `env` table carries it, there is no per-profile toggle, and deleting anything in a profile cannot restore the preflight.

**Load global MCP** (`load_global_mcp`) with the user source off: Vibe Seller reads the user-scope servers itself (`mcpServers` in the CLI's global config — `$CLAUDE_CONFIG_DIR/.claude.json`, else `~/.claude.json`, or a legacy `<config home>/.config.json`) inside the launch-artifact thread hop, writes them to a per-launch file and passes it with `--mcp-config` (never with `--strict-mcp-config`). A missing or malformed file means no user servers, never a failed launch. On `default` the CLI loads them itself.

The model connection's path is decided before spawn — see [Model connection network path](#model-connection-network-path-aimodel_pathpy-aiagent_proxypy) below. The user settings file's proxy counts as a candidate only when the user source is on, exactly like this isolation rule.

### Test surface

- `tests/unit/test_claude_config_isolation.py` — flag/settings composition per profile kind for the task and assistant launches, `CLAUDE_CONFIG_DIR`, the global-config path rule, malformed/missing `.claude.json`, the global-MCP toggle.
- `tests/workflow/test_wf_profile_config_isolation.py` — a non-default profile is created, made default and runs while a cc-switch `settings.json` exists.
- `tests/integration/test_claude_cli_config_isolation.py` — the real CLI against a fake Anthropic endpoint: which endpoint/model each profile kind reaches, that no user `CLAUDE.md` / rule / `~/CLAUDE.md` reaches the provider while the workspace `CLAUDE.md` does, and the global-MCP toggle.

## Changing the model under a conversation (`ai/model_switch.py`)

Tasks, chat bots and the workspace assistant continue one conversation
on another AI profile by the same rule, decided only in this module:

1. **`claude --resume` under the new profile.** A CLI session is not
   tied to a model: the transcript is replayed to whatever endpoint the
   launch names. The session id does not change.
2. **If the first request of the resumed session fails because of the
   conversation** (`first_request_failed`: an error before the model
   answered anything, e.g. a 400 on another vendor's thinking
   signature; or the transcript is gone), one new session is started
   with the conversation as text. The refused attempt is only logged.
3. **If that fails too, its error is reported.** There is no third
   attempt.

A failure of the account or the service (`ACCOUNT_FAILURES`: rejected
key, no credit, rate limit, overloaded, unreachable) skips step 2: the
same request without the old transcript would meet the same answer.

**A picture and a text-only model.** Such a provider answers 400, or
drops the picture silently and the model makes up what it showed, so no
model is called: the turn fails the way one without credit does
(`app/task_switch_refused.py`). The user's message stays in the
conversation; the task is `failed` with
`error_category: model_cannot_see_images` and keeps the model it had.
The next message to a model that sees pictures resumes the session and
hands over the message no agent has read. The mark is
`tasks.image_session_id`: the CLI session in which the main agent was
handed an image block (`shows_image`, any Read of an upload or a
screenshot), compared with `session_id`, so a new session starts without
one. Only a model the catalog labels text-only counts
(`text_only_model`); an unlisted one goes through steps 1 to 3. Chat
bots open no images.

`connection_key` (profile, model, key, service address) says whether a
LIVE chat or assistant process still runs what the settings say; when
it does not, the process is closed and its session resumed. A task
switches when a message carries another `profile_id`.

Callers: `task_session_lifecycle.py` (tasks), `chat_channels/conversation.py`
(chat bots), `workspace_assistant.py`. Tests that run the real CLI
against local fake endpoints: `tests/integration/test_model_switch_cli.py`.

## Model connection network path (`ai/model_path.py`, `ai/agent_proxy.py`)

`app/system_proxy.py` decides the network path for **downloads**; `ai/model_path.py` makes the same decision for the **model endpoint** — the base URL a task agent, the workspace assistant, the AI setup check (`ai_readiness`) and the profile check (`profile_validation`) talk to. The two differ in one decisive way: a model endpoint can answer **differently per path** (native Claude from mainland China answers 403 direct but 401 through a proxy — measured), and a leftover dead proxy kills every model call (#168; a dead `ALL_PROXY` that survived the older four-key strip was the S3 follow-up).

`decide_model_path(base_url, env)` probes **every candidate path** — the proxy Claude Code itself would use (the exported `*_proxy` vars, else the user settings file's `env` block; `PROXY_KEYS` is Claude Code's own lookup order and includes `ALL_PROXY`/`all_proxy`, first non-empty wins), the OS proxy if it differs, and direct — in parallel, each with the SAME request the key check makes (a model-free `GET <base>/v1/models` carrying the profile's own auth headers; the key is never logged, only a SHA-256 fingerprint enters the cache key). Answers are ranked by **class** only (`class_rank`): 2xx > any other HTTP answer except 403 (401/404/405 — reached and serving) > 403 > 5xx > no answer; within the best class the fastest wins, except that with `direct_first` (every model consumer) direct wins over a faster proxy. No provider-, status-body- or message-specific branch anywhere:

- paths **disagree** (direct 403, proxy 200) ⇒ the difference was the network, and the better path is chosen;
- every path answers the **same class** ⇒ it is about the key or the endpoint; **direct** is used (`direct_first` — a proxy is a failover, never chosen for speed) and every consumer reports exactly what it reported before — no new codes or copy;
- a **socks** proxy cannot be probed: direct is probed alone, and the socks proxy is taken only if direct was not reached.

The chosen path's own answer ships with the decision (`status`/`body`), so the key checks take their verdict from it with no second request. The decision is cached **180 s**, keyed per (endpoint, credential fingerprint, network fingerprint, candidate-path URLs, `direct_first`), so a key check run on a form env with no exported proxy never answers for a launch that has one — a proxy switched on or off while the server runs re-decides on the next use instead of serving the stale answer. `VIBE_SELLER_PROXY=off` (the download switch) forces direct without probing; a socks proxy cannot be probed with urllib, so it is used as set unless direct works (above). Probes make real requests and run in the caller's thread (`decide_model_path_async` wraps `asyncio.to_thread`) — never on the event loop.

`ai/agent_proxy.py` **lands** the decision on one launch: `apply_model_path(env, task_id, settings, notify)`. It replaced the old `drop_dead_proxy` (which only stripped a refusing proxy) with the full decision:

- **proxy chosen** ⇒ every proxy var (all six keys) in the spawn env AND in the launch `--settings` `env` block — which outranks every settings file the CLI loads, so a user-settings proxy can never step in — names that proxy, and any `NO_PROXY` entry that would bypass it (`*` or the model host) is dropped while the user's other entries are kept;
- **direct chosen** ⇒ the model host is appended to `NO_PROXY` in the spawn env and the launch `--settings`; only a proxy whose port refuses (or every proxy, under the off switch) leaves the env, so the agent's other traffic keeps a working proxy;
- **no path answered** ⇒ the pre-decision #168 rule, now over all six keys: a proxy whose port actively refuses a TCP connection is stripped from the env and blanked in the launch settings, and the task is told; a timeout or DNS failure is not proof of death, so the env is kept as it is.

A working path is applied silently — `model_path` logs it, with every path's answer, in the server log. The task gets a `system` message only when a proxy refusing connections was dropped and nothing else works — either no path answered, or direct is refused (403) or failing (5xx) (never carrying credentials; proxy URLs are redacted). Neither the user's own files nor their env is ever edited. The two consumers — `claude_backend.py` (task agents) and `workspace_assistant.py` — merge the landing into their ONE `--settings` payload (`launch_settings()`, a fresh dict every call) and pass a single `--settings` flag.

Test surface: `tests/unit/test_model_path.py` (the design's coverage table — every answer-class combination, caching per endpoint+credential, socks and the off switch, every landing rule incl. the user-settings outrank and credential-free notices) and `tests/unit/test_agent_proxy.py` (the six-key strip, the launch-settings blanks, Claude Code's lookup order incl. `ALL_PROXY` and lowercase-first).

## Vendor private-data guard (`ai/vendor_guard.py`, `ai/agent_lateral_guard.py`, `ai/output_tripwire.py`, `task_reaper.py`)

Task agents run as the machine user, and observed runaways improvised: reading a browser vendor's on-disk cache for its API key, copying profile `Cookies` / `Login Data` databases, calling the vendor's local API port, ssh'ing to other machines, and rewriting the OS proxy to make a page load. The guard is interception of our own tool calls, judged by **where** an access goes:

- **Pre-tool deny** (`ai/vendor_guard.py` + `ai/agent_lateral_guard.py`, chained in `ai/tool_call_guards.py`): vendor specs declare `private_paths` (dir names / path templates, every `~` / `$HOME` / `%APPDATA%` / `/mnt/c/Users/*` spelling) and `local_ports`; the guard also denies browser-profile databases by file name, CDP-proxy / inspector / vendor ports that are not the task's own (a runtime ziniao account's `socket_port` included), ssh/scp/sftp + `~/.ssh`, foreign `/proc/<pid>` reads and system-wide process listings (the self-scoped forms `bash_safety` recommends stay allowed), OS-settings mutation (registry / `netsh` / `setx` / `schtasks` / hosts / `networksetup` / `defaults write` / rc-file writes), and the vibe-seller home beyond the task workspace (`data/`, `profiles.json`, other sessions' `bh-tmp`). Denies are logged server-side with the tool_use id.
- **Output tripwire** (`ai/output_tripwire.py`, wired via `ai/claude_backend_tripwire.py`): a tool RESULT showing a vendor private path or a browser-profile database path (paths only — no key shapes, no content signatures) is RECORDED, never stopped on: a server-log line with the text around the path, and one transcript `notice` per kind per run (`private_path_output` — the kind and the vendor's display names, never the path; the UI renders it as a banner). A string in output cannot tell a leak from a mention (a knowledge note quoting a refusal, a doc, a task result read back through `vibe_seller_list_tasks`), and stopping on mentions killed legitimate tasks — the pre-tool deny is the enforcement. A vendor dir name counts only as a segment of an absolute path (the `find -name` / trailing-`*` glob heuristics are command syntax, never run on output); vibe-seller's own server-state paths (`data/`, `profiles.json`, `vendors/`) are not matched.
- **Task-end reaping** (`task_reaper.py`): on any terminal state or user stop, every process whose environment carries the task's `VIBE_TASK_ID` is reaped however it was detached (`nohup` / `ssh -f` / setsid; procfs scan on Linux/WSL, `ps eww` on macOS, per-task Windows job objects with a suspended-then-assigned spawn). `stop.sh --scoped` reaps the same way, scoped to its own `VIBE_HOME`.

Test surface: `tests/unit/test_vendor_guard.py` (every runaway spelling + the no-false-positive corpus), `tests/unit/test_task_reaper.py`, `tests/unit/test_stop_sh.py`, and the tier-1 replay `tests/e2e/test_guard_replay.py` (a fake vendor registered through the real plugin entry point, canaries, the mock CLI driving the real hook path).

## AI setup check (`ai/ai_readiness.py`)

Decides whether the UI asks a user to set up AI before creating a task
(`GET /api/profiles/readiness` → `{ready}`). One system-wide answer,
**not set up by default**. It becomes set up when:

- **the startup job** (`ai_setup_check`, a one-shot job registered by
  `start_scheduler`, see [subsystems.md § System Scheduler Jobs](subsystems.md#system-scheduler-jobs))
  ran `claude auth status --json` once, with the `default` profile's
  spawn env, and got `loggedIn: true`. Any way the CLI accepts counts
  (claude.ai login, an API key/token, a provider `env` in
  `settings.json` as cc-switch writes it, Bedrock/Vertex). The JSON is
  the verdict, not the exit code (it exits 1 when logged out); a
  missing CLI, a timeout (10 s, the process is killed) or unparseable
  output count as not logged in. When the credential comes from the
  env (`authMethod` `api_key` / `oauth_token`), `loggedIn` is not
  trusted on its own — the CLI reports it for any env key, however
  bogus — so the key is checked with a model-free `GET /v1/models`
  against the env's effective base URL: only an auth rejection
  (401/403) overturns `loggedIn`; an endpoint that cannot answer keeps
  the CLI's answer. A claude.ai login is trusted as before; or
- **another AI is configured** (read on each request, so adding a
  model counts at once, without a restart): a profile with its own
  `ANTHROPIC_BASE_URL`, or a native-Claude profile (no base URL) whose
  key has Anthropic's `sk-ant-` shape. A provider key pasted without
  picking the provider (so with no base URL) does not count — that is
  native Claude with a key that cannot work there, and the save probe
  (below) refuses it too.

Under `MOCK_CLI` it is always set up. A Claude Code login made after
the server started counts only after a restart (or once a model is
added). Beyond the two checks above it does not prove a setup works.
Task creation is not checked.

## Profile Endpoint Validation (`ai/profile_validation.py`)

Every non-`default` profile routes the agent through an Anthropic-compatible endpoint declared entirely in the profile's `env` (`ANTHROPIC_BASE_URL` + a token + `ANTHROPIC_MODEL`). Nothing used to check that those three actually work together, so a typo'd base URL, a wrong/expired key, or a model id the provider has since retired all saved cleanly and only surfaced later as an opaque agent error. This module lets the config page probe the config on save.

`validate_profile_env(env, *, client=None)` (async) makes one minimal `/v1/messages` request against the profile's own endpoint and returns a `ProfileValidationResult`:

| Field | Meaning |
|---|---|
| `ok` | The gate the router/UI enforces. |
| `code` | Stable machine-readable outcome: `ok`, `no_endpoint` (native Claude with no key — no-op pass), `not_claude_key` (a key with no base URL that is not Claude-shaped), `claude_key_rejected` / `claude_unreachable` (plain Claude rejected the key / could not be reached — distinct from a relay's `auth` / `unreachable`), `unverified` (a server-env relay that could not confirm the key — a pass), `placeholder`, `missing_key`, `missing_model`, `unreachable`, `auth`, `not_found`, `http_error`, `protocol`. |
| `error` | Human-facing message, often the provider's own text (e.g. a retired model id) — the stale-model signal. |
| `reported_model` | The `model` string the endpoint echoed back on success. Reveals silent fallbacks: lenient providers (e.g. MiniMax) 200 on an unknown model and report the real served model instead of rejecting. |

Design notes:

- Auth mirrors Claude Code so a pass here means a pass at runtime: `ANTHROPIC_AUTH_TOKEN` → `Authorization: Bearer`, `ANTHROPIC_API_KEY` → `x-api-key` (both if both set). The token is **never logged**.
- No `ANTHROPIC_BASE_URL` and no key → no-op pass (`no_endpoint`): the OAuth native-Claude/`default` shape has no third-party endpoint to probe.
- No `ANTHROPIC_BASE_URL` but a key → the key is used against plain Claude. A key without Anthropic's `sk-ant-` shape is refused before any network call (`not_claude_key` — the provider was not picked); a Claude-shaped key is checked with a model-free `GET /v1/models`, and a rejection (`claude_key_rejected`) or an unreachable endpoint (`claude_unreachable`) refuses the save. The add-model dialog shows its plain "your Claude key …" sentences for exactly these codes; an empty base URL field alone does not mean Claude. When the server env points the CLI at a relay instead, only the relay's explicit 401/403 refuses; anything unclear is `unverified`, a pass (relays often do not implement `/v1/models`).
- `client` is injectable so unit tests drive it with an `httpx.MockTransport`.

### Wired into

- `routers/profiles.py` — `POST /api/profiles/validate` calls it and returns `result.to_dict()` (always HTTP 200; verdict in the body). Persistence-free — the endpoint never writes a profile. See [api.md](api.md#profilespy--ai-agent-profiles).
- `frontend/src/components/ProfileModal.tsx` — the save handler awaits `/api/profiles/validate` first and blocks the save (showing `error`) when `ok` is false.

### Provider presets & model options (`ai/profiles.py`)

`PROVIDER_PRESETS` holds the per-provider env template (base URL, timeouts, per-tier model aliases). `PROVIDER_MODELS` holds the config UI's model dropdown per provider — each option is `{id, label, window, context?, vision?}`; the first entry is the default and must equal the preset's `ANTHROPIC_MODEL` (pinned by a test). `get_provider_presets()` merges the two for the UI — reading the CURRENT catalog (auto-synced cache or bundled, see below), never the module dicts directly. Both are convenience shortlists (the UI also offers free-text "Custom"), and every choice is endpoint-validated on save, so a stale entry is caught rather than silently breaking a run.

A preset may also carry `group` + `variant`: presets sharing a `group` collapse into one top-level button in the picker that reveals a variant sub-row, instead of cluttering the flat list. The rule: **every official region / payment-path combination that needs a different host or model is its own variant**, so a user never hand-edits `ANTHROPIC_BASE_URL` or a model name. Current groups:

| Group | Variants (preset id) |
|---|---|
| `Kimi` | Kimi Code (membership) (`kimi`), Pay-as-you-go (China) (`kimi_paygo`), Pay-as-you-go (International) (`kimi_paygo_intl`) |
| `MiniMax` | China (`minimax`), International (`minimax_intl`) — one host per region serves both pay-as-you-go and M Plan keys |
| `GLM` | China (`glm`), International (`glm_intl`) — likewise one host for both key types |
| `Alibaba Cloud` | Pay-as-you-go (China) (`qwen`), Pay-as-you-go (International) (`qwen_intl`), Token Plan (China) (`qwen_token`), Token Plan (International) (`qwen_token_intl`), Coding Plan (China) (`qwen_coding`), Coding Plan (International) (`qwen_coding_intl`) — last because Alibaba no longer sells Coding Plan to new subscribers |
| `MiMo` | Pay-as-you-go (`mimo`), Token Plan China / Singapore / Europe cluster (`mimo_token`, `mimo_token_sgp`, `mimo_token_ams`) |

Each preset also carries `purchase_url` (the provider's own console page to buy, top up or create a key) and `guide_url` (`{zh, en}` → that provider's section of our [Configure AI Models](llm-keys.md) docs page). The modal shows both as links under the API key field. Every display string (`name`, `group`, `variant`, model `label`) is English in the catalog, and its translations ride along on the same entry: `i18n: {zh: {...}}` on each preset and each model. The UI picks the current language (`frontend/src/components/presetI18n.ts`), so order, values and translations all update through the catalog sync without a frontend release. The sync validator keeps only known languages (`zh`) and each entry's own display fields. `tests/unit/test_preset_i18n.py` fails when a preset or model ships without its `zh` text.

A preset may also carry `lead_languages`: base UI-language codes (e.g. `['en']`) whose preset-row button moves to the front of the picker for those languages — catalog order otherwise, so one catalog can lead with OpenRouter in English while Chinese keeps DeepSeek first. Purely presentational: the sync validator drops an unusable value with the field (never the preset), and a release that doesn't know the field drops it like any unknown one, so a newer `main` never breaks an older client's catalog.

A `model_source` preset may also carry `default_models_by_language`: base UI-language code → the default model the profile modal resolves for that language (falling back to the preset's `ANTHROPIC_MODEL`). The modal shows the live-catalog entry the id resolves to — display name, badges, context window — so a language can lead with a model its users recognise and can reach (English: `~anthropic/claude-sonnet-latest`; Chinese: `deepseek/deepseek-v4.1-flash`, which works direct from mainland China). Same contract as `lead_languages`: the sync validator drops an unusable value with the field (never the preset), and an older release drops the field like any unknown one.

`deepseek` stays standalone (one host). Preset ids are never renamed or reused — existing profiles, telemetry's `profile_kind` and the presets sync key off them — and every preset's base URL is unique (`profile_kind` maps a profile back to its preset by base URL), both pinned by `tests/workflow/test_wf_profiles.py`. `app/ai/provider_presets.py` is excluded from the 800-line pre-commit limit: the sync on every released client fetches that one file and needs both literals in it, so it cannot be split.

`vision` is **verified, not casually web-sourced**. Where a live probe is possible it is **live-probed**: each id was sent a 64×64 solid-red **and** solid-blue image and had to name both correctly, three times. Latest results (2026-10-29): `glm-5.3-flash` (Z.AI), `deepseek-flash`, `MiniMax-M3.1-Flash`, and `MiniMax-M3` (api.minimax.cn) read images → vision; `glm-5.3` and `glm-5.2` misname the colors and `qwen3.7-max` 400s on images → text-only, matching DeepSeek's pricing table (`deepseek-flash` 图像理解 supported, `deepseek-v4-pro` not). The earlier live-verified Qwen results (`qwen3.7-plus` / `qwen3.6-flash` / the Qwen-VL series → vision) still stand; `qwen3.8-max` / `qwen3.8-flash` (pay-as-you-go and China Token Plan) and the China Token Plan's `auto` router read images 6/6 (2026-11-10) → vision. 2026-12-21 round: `MiniMax-M4` read both colors 6/6 on api.minimax.cn → vision; `qwen4-max` read both colors 6/6 on the China Token Plan endpoint → vision (the same flag on every plan that lists it); `glm-5.4` misnamed the colors on Z.AI → text-only. The international Token Plan is the same router on another host, so it carries the same label. A model shows one capability across a provider's regions and plans, and `tests/unit/test_preset_model_order.py` enforces that. Where no live probe exists, the label is set only from **first-party evidence**: **Kimi** `k3.1-pro` / `k3.1-pro-highspeed` / `kimi-for-coding` / `kimi-for-coding-highspeed` → vision (Moonshot's official vision guide lists the K-series coding models as multimodal — doc-verified, not live-probed), and **MiMo** `mimo-v2.6-pro` / `mimo-v2.6-flash` / `mimo-v2.6-pro-ultraspeed` → vision (MiMo's image-understanding guide lists all three v2.6 chat models as supporting image input, and its Anthropic endpoint takes base64/url image blocks — doc-verified, not live-probed). `context` is doc-sourced (a 1M window isn't practical to probe) and is the model's OWN window. The chip badge instead shows the window Claude Code will actually use under the profile (`frontend/src/components/contextWindow.ts`): `CLAUDE_CODE_MAX_CONTEXT_TOKENS` if set, else 1M for an id ending in `[1m]`, else the 200K default, capped at `context`. A bare id whose `[1m]` twin is also listed, such as `MiniMax-M3.1-Flash` or `deepseek-flash`, therefore reads 200K, and its label says so. Add a live key for a doc-verified provider and re-run the probe to upgrade it to live-verified.

A provider only gets a preset if its **own** docs ship an Anthropic-Messages-compatible endpoint for Claude Code — no third-party gateways. That bar is why **xAI/Grok is absent**: `POST https://api.x.ai/v1/messages` does answer Anthropic-shaped requests, but xAI's own REST reference marks it "Deprecated: The Anthropic SDK compatibility is fully deprecated. Please migrate to the Responses API or the gRPC API." and xAI publishes no Claude Code guide (its official Claude Code integration is the Grok Build CLI + `grok-build-plugin-cc`, which shells out to a local binary rather than re-formatting the API). Google Gemini and OpenAI are absent for a plainer reason: they ship no Anthropic-Messages endpoint for their own models at all — `POST https://api.openai.com/v1/messages` and `POST https://generativelanguage.googleapis.com/v1/messages` both 404. (Google's Anthropic-format endpoints on Google Cloud serve **Claude**, not Gemini.)

### Context window of a non-Claude profile (`ai/context_window.py`)

Claude Code sizes auto-compact only for models it knows. For any other
name it assumes a window: a bare name (`qwen3.8-max`) is held to 200K,
and a `[1m]` name (`MiniMax-M3.1-Flash[1m]`) is **never compacted**
unless `CLAUDE_CODE_AUTO_COMPACT_WINDOW` is set — the session grows
until the provider refuses it and the task fails. The compact line is
`min(context, window) - 20K`; a window under 100K counts as 100K.

- Every catalog model carries `window`: the tokens that dropdown option
  runs with (measured where a key exists — an over-limit request is
  refused with the real limit — else the provider's docs). Each preset's
  `CLAUDE_CODE_AUTO_COMPACT_WINDOW` equals its default model's window,
  and picking another model in the modal moves the value with it.
- **Save**: a profile whose main model is not Claude must carry the
  window (≥100K) or the save is refused (`ContextWindowError` → HTTP 400
  naming the model); the
  modal asks for it under Advanced. `CLAUDE_CODE_MAX_CONTEXT_TOKENS` is
  filled to the same value only when every model the profile names is
  known to hold it — it sizes every tier at once, so a 200K haiku tier
  keeps Claude Code's own 200K.
- **Upgrade** (`upgrade_profiles_file`, once per boot, idempotent;
  before its first write `profiles.json` is copied byte for byte to
  `profiles.json.bak-context-window-<timestamp>`): a profile with no window gets its main
  model's — the catalog's, a retired catalog id's (`_RETIRED_WINDOWS`:
  Kimi Code's `k3[1m]` / `k3-256k`), or 1M for an unknown `[1m]` name;
  a window an earlier preset shipped and the catalog has since replaced
  (MiniMax `524288`, Kimi `1000000` / `256000`) moves to the current
  one. A window the user set is never touched, and a model in neither
  the catalog nor the retired table is left alone: the profile list
  flags it (`context_window_missing`) and links to the modal.
- A synced catalog entry without `window` takes the release's
  (`resolve_catalog`), so the upgrade never fills from a guess.
- This upgrade touches only the context-window env vars. Claude Code
  settings such as `skipWebFetchPreflight` are not profile `env` rows at
  all — every launch passes it in `--settings` (see
  [Agent Config Isolation](#agent-config-isolation-aiclaude_isolationpy)).

### Auto-synced preset catalog (`ai/provider_presets_sync.py`)

The catalog above is not frozen at release time. A background loop
pulls `app/ai/provider_presets.py` from the project's `main` so a
running install picks up new providers without an upgrade — and the
fetched unit is the **`.py` file itself** (parsed with `ast` +
`ast.literal_eval`, never executed or imported), so the provenance
comments stay the single source of truth instead of being lost to a
JSON mirror. The catalog's validators (env allowlist, per-preset and
per-model schema, the bundled floor) live in
`presets_validation.py`; this module keeps the fetch / cache / serve
layers and re-exports the validation names, so callers and tests see
one module.

**Serve path** (no network on a request): `current_presets()` /
`current_models()` serve the in-memory catalog, seeded at first use
from `~/.vibe-seller/cache/provider_presets.json` and falling back to
the bundled dicts when that cache is missing, corrupt or fails
re-validation. `GET /api/profiles/presets`, the telemetry
`profile_kind()` lookup and `model_sees_images()` all read it, so the
Settings → AI picker shows the synced catalog the moment it lands.

**Fetch path**: the `presets` job of the central sync scheduler
(`app/sync/jobs.py`) — first run at boot, then every 48 h (the job's
`sync_state` row computes the next run). The fetch is a **conditional
GET**: the cached `ETag` goes back as `If-None-Match` (only while the
cache is valid, is what the accessors serve, and was fetched from the
current URL), and a `304` is an `unchanged` no-op — nothing read, cache
mtime untouched. Servers without a usable `ETag` (mirrors,
`http.server`) fall back to the body hash: a body whose sha256 matches
the cache is not rewritten. Anything else is validated, written
atomically (tmp + rename) and swapped in. The bookkeeping — body sha256,
`ETag`, source URL — lives in the `presets` job's `sync_state` row; the
cache file is catalog data and nothing else. A changed validator or
source URL on an otherwise identical body refreshes just that metadata
so the cheap path can resume. A `304` to a
request that carried no `If-None-Match` proves nothing and is treated as
a failure — the install keeps what it serves.

| Variable | Default | Description |
|----------|---------|-------------|
| `PROVIDER_PRESETS_URL` | raw.githubusercontent copy of `app/ai/provider_presets.py` on `main` | Where the catalog is fetched from (a mirror or a local test server) |
| `VIBE_OPENROUTER_MODELS_URL` | `https://openrouter.ai/api/v1/models?limit=1000` | Where the OpenRouter preset's live model list comes from (a local test stand-in) |
| `VIBE_MAIL_DNS_SERVER` | the machine's DNS | `ip:port` of the DNS server asked for a mailbox domain's MX record (a local test stand-in) |
| `VIBE_GITHUB_MAIN_SYNC` | `on` | `off` stops the scheduled pulls from the project's GitHub `main` (skills, knowledge, presets, vision catalog) — for a dev checkout, a branch or CI, whose tree is ahead of `main` |
| `VIBE_EXTERNAL_SYNC` | `on` | `off` stops scheduled calls to other outside hosts (model pricing, the ads service, kie.ai) — for CI tests. A plugin's sync job counts as one unless it declares otherwise. Mail polling and the daemon reaper have no switch |
| `VIBE_SYNC_DISABLED` | — | Retired; ignored. Setting it logs one boot warning naming the two switches above |
| `VIBE_SYNC_CADENCE_OVERRIDE` | (unset) | `name=seconds,...` — compress named sync jobs (tests) |
| `VIBE_SYNC_JITTER` | `1` | Scales the per-install stagger; `0` zeroes it |

**Remote content configures API endpoints, so it is treated as
hostile.** Per preset: env keys are allowlisted (no `ANTHROPIC_AUTH_TOKEN`
/ `ANTHROPIC_API_KEY`, no `HTTPS_PROXY` / `NODE_OPTIONS`, no
Bedrock/Vertex switch), `ANTHROPIC_BASE_URL` must be `https` with a host
and no userinfo (`{WorkspaceId}` placeholders stay legal),
`purchase_url` / `guide_url` links must be `https` with no userinfo and
no placeholder (only `zh` / `en` guide languages are kept),
`load_global_mcp` can never turn on, unknown fields are dropped, and the
model dropdown must agree with the preset's `ANTHROPIC_MODEL` (first
entry). The two language-scoped optional fields pass through when
well-formed — `lead_languages` (base UI-language codes whose preset
button leads the row) and `default_models_by_language` (base code →
the default model the profile modal resolves for that language,
falling back to the preset's `ANTHROPIC_MODEL`) — while a malformed
value is dropped together with the field, never the preset, and a
release that doesn't know a field ignores it like any unknown one, so
a newer `main` never breaks an older client. Each model entry is `{id, label, window, context?, vision?}`;
`window` must be an int in 100K–10M (`model_windows.valid_window`), and
an entry that omits it takes the bundled entry's (`with_bundled_windows`).
A preset that fails falls back to the BUNDLED copy of the same
id; the bundled catalog is also the FLOOR for ids the body omits, so a
stale or partial `main` can never unpick a provider the release shipped
(ids only `main` ever had do live and die with `main`). A body that
parses but yields nothing valid, is oversized (512 KB cap) or is not
literal data is rejected whole — the install keeps what it was serving.
The cache is re-validated on load for the same reason. Residual trust
assumption (documented in the module docstring): the source is the
project's own `main`, i.e. the same trust as a release — and presets
only ever seed **newly created** profiles, never retargeting saved ones
(the one exception is the boot upgrade filling a missing window, see
[Context window of a non-Claude profile](#context-window-of-a-non-claude-profile-aicontext_windowpy)).
Preset env tables carry environment variables only (names matching
`^[A-Z][A-Z0-9_]*$`); Claude Code settings such as
`skipWebFetchPreflight` are not preset env rows either — every launch
passes it in `--settings` (see
[Agent Config Isolation](#agent-config-isolation-aiclaude_isolationpy)).

### Live model sources (`ai/model_sources.py`)

A curated `PROVIDER_MODELS` dropdown is right for a provider with a
handful of ids and wrong for a catalog of hundreds that rev weekly. A
preset may instead declare a **`model_source`**: the name of a
registered source whose model list is fetched **live** and offered as
a searchable picker in the profile modal (the static shortlist stays
as the no-network fallback, and the free-text model field keeps
accepting any id — the save-time probe remains the gate, so nothing
about the save contract changes). The **OpenRouter** preset is the
first to carry one: its list is the public
`GET /api/v1/models` (no credentials), filtered to the models whose
`endpoints` include the Anthropic Messages endpoint — only those can
back an Anthropic-protocol profile — and mapped to
`{id, name, context_length, vision}` for the picker's badges.

The list is disk-cached at
`~/.vibe-seller/cache/model_sources/<source>.json` with a **24 h**
TTL; past it the next request refreshes, and a **failed refresh
serves the stale list** rather than an error (models rarely disappear
within a day, and save-time validation catches the ones that do) —
only a refresh failure with no cache at all surfaces as one. The
fetch carries **no credential** and rides the decided network path
(`update_check.release_client` → `system_proxy`), like every other
outbound request, so an OS-proxy user reaches the catalog too.
Requests go through
`GET /api/profiles/model-sources/{source}/models`; the presets sync
validator keeps a `model_source` it knows and drops an unknown one
(the preset keeps working, minus the live picker), so an older
release is never broken by a newer `main`.

### Test surface

- `tests/unit/test_profile_validation.py` — the full verdict matrix via `httpx.MockTransport` (success/auth/not-found/stale-model/unreachable/wrong-protocol/non-JSON/missing-key/missing-model, trailing-slash join, header mapping).
- `tests/workflow/test_wf_profiles.py` — the `/validate` endpoint contract (200, no persistence) and the model-options contract.
- `tests/ai/test_profile_validation_live.py` — `ai`-marked, against real vendor endpoints: good key/model → ok, bad model → rejected or reports-a-different-model, bad key → rejected. The provider matrix comes only from the `AI_TEST_PROVIDERS` env var (the AI-integration workflow feeds it from the same-named repo variable; unset/invalid → one loud failing case), and a named provider without a key self-skips.
- `tests/unit/test_provider_presets_sync.py` — the bundled file round-trips through the literal parser, every bundled env key is allowlisted, each hostile-body case (non-https/userinfo URL, credential or proxy env key, `load_global_mcp=True`, control chars, non-literal code, oversize body, first-model mismatch, unknown fields) is dropped or rejected, the bundled-fallback/floor rules, cache re-validation, and the loop (mocked `httpx.MockTransport`, ~0.05 s interval: repeated ticks, changed-body update, unchanged-body no-op, 500/timeout/garbage keep the previous data, clean cancellation).
- `tests/workflow/test_wf_presets_sync.py` — `GET /api/profiles/presets` serves the synced catalog, follows a changed body, and falls back to bundled on a corrupt cache or a rejected body.

## Model pricing & usage meter (`ai/model_pricing.py`)

Prices the live usage meter shown in the task footer. Same
cache-or-bundled pattern as the [preset catalog](#auto-synced-preset-catalog-aiprovider_presets_syncpy).

| Piece | Role |
|---|---|
| `ai/model_pricing.py` | Validation (`slice_catalog` / `normalize_catalog`), served state, lookup (`price_for`) and the cost math (`cost_usd`). `PRESET_PROVIDERS` maps every provider preset id (plus `default` → `anthropic`) to ONE models.dev provider; a test fails for a preset without an entry. |
| `ai/model_pricing_snapshot.py` | Generated data: the models.dev slice this release ships (offline floor). Regenerate with `scripts/gen_model_pricing_snapshot.py`; excluded from the line-limit hook. |
| `ai/model_pricing_sync.py` | The DAILY `model_pricing` job on the central sync scheduler: fetch `https://models.dev/api.json` (env `MODEL_PRICING_URL`), keep only tracked providers' `limit.context` + `cost`, cache to `~/.vibe-seller/cache/model_pricing.json`. A body with fewer than half the tracked providers is rejected; the served catalog is kept. |
| `ai/usage_meter.py` | Per-process meter fed every stream-json event; returns the token / cost delta of each API call (deduplicated by message id). |
| `task_usage.py` | Adds a delta to the task row and emits the `task_usage` SSE event. |

**`cost_basis`** (on `TaskResponse` and `task_usage`):

- `catalog` — priced from the run's provider rates. Each bucket is
  charged at its own rate; a long-context tier applies to the whole
  call; one-hour cache writes are charged at 2x input.
- `included` — the provider's rates are all zero (a subscription plan:
  Kimi Code, Coding / Token Plans). Tokens are counted, cost is 0.
- `unpriced` — the model is not in the catalog (a custom profile).
  Tokens only.

Why per call and not the CLI's `total_cost_usd`: that figure is
cumulative for the process and prices every model as Claude. Details:
[subsystems.md § Task usage meter](subsystems.md#task-usage-meter--price-catalog-model_pricing).

## Plugin Framework

`app/plugins.py` is the inversion-of-control seam: **core knows no
customer.** Instead of importing customer gates/guards/backends, core
reads them from an `ExtensionContext` that plugins populate at startup.
Removing a customer = not installing its wheel — zero core edits,
nothing to re-leak. This is PR-1 of the public-OSS / private-plugin split
(design-of-record: `plugin_design_v2.md`).

### Contract

| Symbol | Purpose |
|---|---|
| `Plugin` (ABC) | A plugin subclasses this and implements `install(ctx)`. Optional `load_contexts`, `name`, `version`. |
| `ExtensionContext` | What `install` writes to. `register_gate`, `register_pretool_gate`, `register_browser_backend`, `register_skill_source`, `register_prompt_fragment`, `register_service`, `register_router`, `register_frontend_bundle`. |
| `load_plugins(ctx)` | Loads the builtin (direct import, **fail-closed** — a missing builtin aborts startup) then external plugins (logged-and-skipped on failure — **fail-open** so one bad wheel can't take the server down). |
| `get_extension_context()` | Process-wide singleton; loads plugins once, lazily (so app-less unit tests that hit the gate path still see a populated registry). |
| `registered_gates()` / `registered_pretool_gates()` / `registered_browser_backends()` / `registered_skill_sources()` | Convenience accessors core call sites read. |

Registration is **declarative** — `install` only records into `ctx`; it
never touches the live FastAPI app. App-level effects are applied
separately: `main._wire_plugins` mounts plugin routers / frontend-bundle
routes at module load; the lifespan starts/stops background services.

### Discovery & isolation

Per-customer isolation is at **pack/install** time: each customer's
deployment installs only that customer's plugin wheels, so other
customers' code is absent on the box. The on-box loader then just loads
whatever is installed:

- the OSS **builtin** (`app/builtin_plugin.py:BuiltinPlugin`) by direct
  import — always present, no entry point / reinstall needed;
- external plugins via the `vibe_seller.plugins` entry-point group
  their wheels declare (sorted by name; deterministic order).

### What it replaced

`stop_gates.get_registered_gates`, `bash_safety.first_bash_deny`, and
`BrowserManager._get_backend` previously hardcoded their lists (and
imported customer gates / a money-transfer guard / browser-backend
classes directly). They now read from the registry. The `BuiltinPlugin`
registers only core's own, customer-agnostic contributions; customer
gates/guards/skills arrive via externally-installed plugin wheels.

Test surface: `tests/unit/test_plugins.py`.

## Turn Lifecycle (process-per-turn model)

A **turn is one CLI process**, and the turn ends when the process
exits. The `claude` CLI never exits on its own while stdin is open
(spike-verified), so **closing stdin is the turn terminator** — owned
by the quiescence watchdog in `ai/claude_backend_turns.py`
(`_TurnLifecycleMixin`, ticked from the stream's readline-timeout
branch).

**When stdin may close (soft linger)** — ALL of:
- an accepted result exists for the current turn (`_turn_result_seen`),
- no tracked async work is pending. What is running is what the CLI's
  own live list says (`system/background_tasks_changed`, minus
  `ambient` / `off_host` entries): shells, `Monitor` watches, subagents,
  workflows. Launch acks are read too, for **async subagents (Agent
  tool) and background shell commands** (Bash/PowerShell
  auto-backgrounded past the blocking budget or `run_in_background`).
  All register in `_async_agents`
  (`ai/claude_backend_subagents.py::_track_async_agents`): subagents on
  their "Async agent launched" ack, shells on their `backgroundTaskId` /
  "…background… with ID: <id>" / "…(ID: <id>)" ack. An entry is released
  by **any** terminal record the CLI reports: `system/task_notification`
  with a terminal status; `system/task_updated` whose `patch.status` is
  terminal (the only record some CLI versions emit when a background task
  finishes while a foreground call is in flight); the CLI's own
  TaskOutput/TaskStop answers (including "No task found with ID" and the
  TaskStop success JSON); or the live-task snapshot
  (`system/background_tasks_changed`) no longer listing it. So a turn does
  not end while a `find`/export it launched is still running, and that
  command finishes + is incorporated instead of being orphaned,
- no AskUserQuestion is parked and not in the planning phase,
- the stream has been idle for the tier window.

**Never** while a question is pending or plan approval is parked.

**Stop with open work: refused once, then parked.** A Stop while
tracked background work is pending is refused **once per wait
episode** — the refusal says what happens next: the agent may end its
turn and park, the session stays open, and each task's completion
notice (or its own timeout, which stops it and notifies) wakes it. A
wait episode ends when the pending set empties; launching new work
starts a fresh episode with its own one refusal
(`_stop_refused_episode`). A premature `result` with work still open
is intercepted — it never becomes a result card, and stdin stays open
so the pending work's approvals keep flowing — but nothing is
injected and no hold budget is spent (`open_work_parked`): the
quiescence watchdog is the single owner of "parked with background
work". The work's completion notice, or its own timeout, wakes the
agent; the deliverable is the post-work result (last-wins).

**System heartbeat while parked.** A parked session with tracked
background work can be silent for the work's whole run (a background
shell job emits nothing to the stream), so the watchdog sends a short
system note about every wait cadence (`heartbeat_ms()`, default 120s):
"Your background work is still running (shell b1a2c3); no completion
notice for it has arrived yet. Check on it briefly and keep waiting, or
step in if it is not moving." The note names the tracked work (the same
labels the stop gate uses) and states that its completion notice has not
arrived — both facts the session tracks — so the agent never has to
guess which watcher woke it or mistake the wake for the work finishing.
It goes over the same stdin
channel every harness message uses — a system message, never the
user's. Any other wake (completion notice, user message) resets the
timer; the heartbeat stops when no work is pending and never fires
while a question or a plan approval is pending.

**The parked state is bounded and verifies liveness.** `_parked_since`
is set once when the result is held and is NEVER refreshed by the
heartbeat (`_last_activity_at` is), so heartbeats cannot extend a park
in perpetuity. Every parked tick verifies tracked work from the CLI's
own records — the latest live-task snapshot releases any entry it
postdates and no longer lists (`open_work_released`, reason
`not_running`). Once nothing is pending, one quiet wait cadence lets a
notification-driven continuation turn land; if none arrives, the held
result is promoted through the same acceptance path a live result uses
(COMPLETED, never FAILED, on a valid result) and the turn closes. Past `VIBE_PARKED_WORK_MAX_S` (default
1800s) whatever remains unverified is released (reason `park_bound`)
and the held result settles the turn — a completion record the tracker
missed for any reason can no longer keep a task RUNNING forever.
Work the live list still names at that point is alive, and ending the
run stops it explicitly: the server sends a `stop_task` control request
for each listed task (`_send_stop_task`) BEFORE closing stdin, then
closes stdin at once. The CLI honors `stop_task` by killing the task
and reporting `system/task_updated` `killed` (verified against CLI
2.1.358); closing stdin alone does not stop a `run_in_background`
shell within the ceiling — it waited out the post-close kill instead.
The run says it did not finish: a caveat on the task
(`review_gaps`, rendered under the result), an open-work banner on the
result card, and that work never holds the run again. The agent env
also sets `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=5000`, so the CLI stops
what the request could not reach 5s after stdin closes instead of
waiting 10 minutes. The CLI's `keep_alive` lines are not turn
activity.

**A process hosts many turns** (parked-work wakes, `<task-notification>`
continuations, injected follow-ups): every accepted execute-phase
result event is a turn boundary that emits its own `role='result'`
card, and the LAST non-empty one is the deliverable (`task.result`;
an explicit `set_task_result` still wins). `_last_result_is_error` is
per-result and folded into `_is_error_result` at process exit, so a
turn that recovered from an intermediate error ships COMPLETED while
forced errors (circuit breaker, rc≠0) stay FAILED.

**Backstops**:
- hard idle — total stream silence for `VIBE_TURN_HARD_IDLE_S` closes
  regardless of the turn hold (a live *subagent* streams events
  through the parent, so silence that long means the work is dead) —
  but never while tracked background work is pending: a background
  shell job is silent for its whole run, and closing would finalize
  the task around a live job. A parked session stays parked while its
  work is verified alive and is bounded by `VIBE_PARKED_WORK_MAX_S`
  (default 1800s) — the held result then settles the turn instead of
  waiting forever; detached work the CLI cannot see is not tracked —
  the agent's own watcher is the wake, and silence past the bound ends
  the turn as before;
- post-close kill escalation — a process still alive ~120s after any
  close is `_force_kill()`ed and its stall-reaper heartbeat stops
  (bounds the GLM stall-after-result wedge).

**Runaway background command backstop.** The hard-idle "silence =
dead" premise holds for subagents (they stream) but NOT for background
shell commands (a `sleep`/`find` emits nothing to the stream), which
is why tracked work exempts a parked session from hard idle — bounded
instead by the CLI's own task records, the live snapshot, and the
parked bound (`VIBE_PARKED_WORK_MAX_S`). What still slips through — a
background task left with no completion record — is contained at the
next follow-up: resuming that session
would make the CLI inject a reconciliation `<task-notification>` that
collides with the follow-up and aborts the turn's tool calls
(`CANCEL_MESSAGE`) — a confirm-gated `generate_image` then dies before
its gate. So a follow-up starts a **fresh session** (compacted
history, not `--resume`) when the prior session has an orphaned
background task (`workspace/manager.py::session_has_orphaned_bg_task`,
wired in `routers/tasks_conversation.py::send_task_message`). Two
layers: the park keeps the session with its work; this contains the
orphan a genuine runaway still leaves.

**Follow-up delivery**: `send_user_message` returns a delivery bool
and opens a new turn; on a missed write (the message raced the turn
terminator) the conversation router falls through to the
resume/fresh-session spawn, so the message is re-routed, never
silently dropped.

### Waiting on background work (the wait cadence)

`ai/background_wait.py` owns the one number every wait behaviour
derives from: `HEARTBEAT_TIMEOUT_MS` (env `VIBE_BG_WAIT_HEARTBEAT_MS`,
default `120000`), read only through its accessor `heartbeat_ms()` —
no other literal for the cadence lives in `app/`. It drives the parked
system heartbeat, the foreground-bound refusal threshold and the
long-sleep deny threshold, and is rendered into the wait-rule text.

- **The wait rule** (`WAIT_FOR_BACKGROUND`) — the text the Bash sleep
  deny and the Stop refusal both hand the agent: background work
  reports back on its own, so when nothing else is left the agent ends
  its turn — that is the wait, and it needs nothing from the user: the
  completion notice, or the system check-in about every cadence,
  brings it back. It does not wait
  inside its turn (a sleep, a polling loop, a watcher of its own); on
  each return it judges real progress from the evidence that fits the
  work and steps in when it isn't real. No tool is named.
- **One teaching per wait episode** — a wait episode starts when work
  is launched while nothing was pending and ends when the pending set
  empties; work launched mid-wait joins the running episode. The rule
  is taught once per episode, by whichever comes first: the Stop
  refusal, or the refusal of a wait inside the turn (any foreground
  `sleep` step while tracked work is pending, at or under the cadence
  too — a sleep bounded at the cadence is auto-backgrounded by the CLI
  at its own timeout and becomes one more task to wake on). After it,
  the agent decides.
- **Foreground declared bound** — a foreground Bash call that DECLARES
  a `timeout` above the cadence is refused **once per call shape**,
  with or without work pending (a mid-wait user message waits for a
  foreground call to return, so its bound must respect the cadence).
  The refusal tells the agent where a step belongs: a step that ends
  within the cadence (a command with its own deadline, or work
  expected well under it) runs in the foreground with no declared
  timeout or one no larger than the cadence; only work that may
  outlive the cadence goes to the background.
  Judged only on the declared value — an absent timeout always passes;
  the pinned CLI's own default (120000) sits exactly at the production
  cadence, pinned by unit test so a future CLI default above it is
  caught. Resubmitting the same command passes; a different
  over-cadence command later gets its own one refusal.
- **Long-sleep deny** — a `sleep` longer than the cadence, in command
  position, in a foreground call, while tracked work is pending, is
  refused every time: it holds the user's messages past the cadence.
- **Loop breaker with work pending** — identical calls with identical
  answers while tracked background work runs: the first firing teaches
  (a deny with the wait rule); the second denies, ends the turn with
  the SDK interrupt (background tasks survive it) and parks the session
  through the same open-work branch a self-ended turn takes, so the
  heartbeat, the completion notice, the park bound and stop/cancel all
  apply unchanged. A loop that resumes after a wake is parked again,
  never killed, while the work is pending: each burst costs one loop
  window of calls, and the whole wait still ends at
  `VIBE_PARKED_WORK_MAX_S` or the user's stop. If the work already
  ended before the interrupted result arrives, the turn does not park:
  one system note (`LOOP_PARK_WORK_DONE`) continues the task instead.
  With nothing pending, the first firing kills, as ever.
- **Invariant** — the cadence must stay under every silence bound that
  could reap a parked session: the CLI stream-idle watchdog
  (`CLAUDE_STREAM_IDLE_TIMEOUT_MS`, 420s), `VIBE_TURN_HARD_IDLE_S`
  (600s) and the stall reaper's silence bound (780s). Pinned by unit
  test with a 2x margin. A test server shrinks the cadence via
  `VIBE_BG_WAIT_HEARTBEAT_MS` together with those bounds, keeping the
  ratios — a timing value only, never behaviour.

| Variable | Default | Description |
|----------|---------|-------------|
| `VIBE_TURN_LINGER_S` | `60` | Soft-linger window (s) when async work (subagents or background shell commands) was launched this process. `0` = close at the result event (legacy behavior) |
| `VIBE_TURN_LINGER_QUIET_S` | `5` | Soft-linger window (s) for processes with no async work |
| `VIBE_TURN_HARD_IDLE_S` | `600` | Close after this much total stream silence regardless of holds — but never while tracked background work is pending (a parked session is bounded by `VIBE_PARKED_WORK_MAX_S`). `0` = disabled |
| `VIBE_PARKED_WORK_MAX_S` | `1800` | Hard ceiling (s) on one parked-wait episode: past it, tracked work still unverified is released and the held result settles the turn (`ai/claude_backend_turns.py`). Test servers shrink it together with the wait cadence. `0` = no ceiling |
| `VIBE_BG_WAIT_HEARTBEAT_MS` | `120000` | The wait cadence (ms) for background work — the parked system-heartbeat interval, the foreground declared-bound refusal threshold and the long-sleep deny threshold (`ai/background_wait.py`). Must stay under every silence bound that could reap a parked session (pinned by unit test, 2x margin); test servers shrink it together with those bounds |
| `VIBE_PLAN_REVIEW_TIMEOUT_S` | `600` | The same bound for a plan waiting for Confirm. Past it the agent stops and frees its slot; the task stays PLANNED with its plan, and Confirm (or feedback) resumes the session (`app/ai/plan_park.py`). `0` = wait forever |
| `VIBE_QUESTION_ANSWER_TIMEOUT_S` | `600` | How long an `AskUserQuestion` waits for an answer while its agent holds a slot. Past it the agent is stopped and the task parks in WAITING with the question; answering resumes it ([tasks.md](tasks.md#waiting-with-a-pending-question)). `0` = wait forever |

Browser lifecycle (see docs/browser.md § Browser Lifecycle):

| Variable | Default | Description |
|----------|---------|-------------|
| `VIBE_BROWSER_IDLE_S` | `300` | Idle window before a browser with no live task is terminated. `0` = never |
| `VIBE_TAB_CAP` | `12` | Max tabs one task may keep open; oldest closed beyond it. `0` = unbounded |
| `VIBE_BROWSER_RELAUNCH_MAX` | `3` | Dead-mux full-env relaunches allowed per store per window before `start_session` refuses. `0` = unbounded |
| `VIBE_BROWSER_RELAUNCH_WINDOW_S` | `600` | Sliding window for the relaunch budget above. `0` = unbounded |
| `VIBE_BROWSER_START_TIMEOUT_S` | `180` | Ceiling on one store's `backend.start()`. It runs under a global lock, so an unbounded per-store retry loop starves every other store. `0` = unbounded |

Logging (`app/logging_setup.py`) — the backend log rolls on size **or**
age, whichever comes first, keeping `LOG_BACKUP_COUNT` numbered backups
(`backend_<port>.log.1`, …). On-disk ceiling is
`LOG_MAX_BYTES × (LOG_BACKUP_COUNT + 1)`; defaults give 10 GiB / 2 weeks.
`--dev` (`LOG_LEVEL=DEBUG`) is what makes this matter — DEBUG chatter from
`aiosqlite`/`httpcore`/`websockets` once grew an unrotated log to 5 GB.
`start.sh` applies the same policy to `backend_stdout_<port>.log`
(uvicorn's stdout/stderr, captured by a shell redirect the handler
can't reach). Both names are per-port — the app's own
`backend_<port>.log` and the shell capture — so two servers started
from one checkout never write or truncate the same file; a default-port
server's logs are `logs/backend_7777.log` and
`logs/backend_stdout_7777.log`.

| Variable | Default | Description |
|----------|---------|-------------|
| `LOG_LEVEL` | `INFO` | `--dev` sets `DEBUG` |
| `LOG_MAX_BYTES` | `5368709120` (5 GiB) | Roll when the log would exceed this. `0` = no size trigger |
| `LOG_ROTATE_DAYS` | `7` | Roll when the log is this old. `0` = no age trigger |
| `LOG_BACKUP_COUNT` | `1` | Old logs kept; the oldest is deleted as backups shift down. `0` = keep none |

Setting both `LOG_MAX_BYTES=0` and `LOG_ROTATE_DAYS=0` disables rotation
(plain unbounded `FileHandler`).

## Configuration

All config in `config.py`. Key settings:

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `sqlite+aiosqlite:///$HOME/.vibe-seller/data/vibe_seller.db` | Database connection (computed at runtime via `Path.home()`, not settable via env) |
| `SECRET_KEY` | Auto-generated | JWT signing key (env: `SECRET_KEY`) |
| `LOG_LEVEL` | `INFO` | Python logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`). Use `./start.sh --dev` to set `DEBUG` + `AGENT_DEBUG=1` |
| `CORS_ORIGINS` | frontend dev/prod + localhost URLs | The single source of the browser origins this server answers as CORS-allowed — used by `CORSMiddleware` in `main.py` AND by the hosted MCP endpoint's cross-site guard (`app/agent_mcp/router.py`), so the two can never disagree. |

## Upstream sources (`upstream.py`)

Everything the project publishes for a running install — the skills and
knowledge trees, the provider-preset and vision catalogs, the commit probe,
the release metadata and Windows installer, the PyPI version — is read
through `app/upstream.py`. Each of those URLs has several sources, and a
request **races** them:

| Source | Serves |
|---|---|
| `dl.vibe-sellers.com` (`infra/cloudflare/dl`) | A Cloudflare Worker in front of this repo's raw files, GitHub API (asked with a token: no per-IP 60/h limit), release assets (from R2, else a 302 to GitHub) and the PyPI JSON. A cache only — nothing is pushed to it by hand. |
| the origin | GitHub / PyPI, as before the mirror existed |
| `mirrors.cloud.tencent.com` | PyPI's JSON only (a mainland mirror that keeps up) |

The race: the source that won last time (per kind of URL) is asked first;
if it has not delivered within `HEDGE_DELAY_S` (2 s) or fails, the next is
asked too, and the first **complete** good body wins — a source that answers
at once and then trickles loses (measured from mainland China, both
Cloudflare and GitHub swing between fast and crawling within minutes). The
GitHub API asks the mirror first, always. The Windows installer is instead
downloaded from whichever source is fastest on a 1 MB probe, and resumed
from the next if it drops; the sha256 check decides. When no extra source
wins, the origin's own answer (or error) is the caller's.

Skills and knowledge are downloaded **at the commit the probe returned**
(`upstream.at_commit`), not `main`: the manifest and its files are one
snapshot whatever any cache in between holds, and the recorded version is
what is on disk.

A URL no route covers (a test fake, any `*_URL` override, a third-party
host) has one source, itself. `VIBE_SELLER_MIRROR=off` turns every extra
source off; `tests/conftest.py` sets it. Release workflows copy the Windows
assets to R2 with `scripts/r2_publish.sh` — one copy per channel, never
shared: `release/<newest vX.Y.Z>/` for stable (older ones pruned; the
Worker answers any release it does not hold with a 302 to GitHub's own
download, so no installer bytes are relayed) and `release/nightly/`,
overwritten by each nightly. A missing secret skips the copy, never the
release.

**Tested in CI**: `tests/integration/test_upstream_paths.py` runs every path
above — knowledge and skills sync, AI presets, vision catalog, PyPI version
check, release notes, the CLI's upgrade list, the Windows update check plus
the installer download, and `install.ps1` on a real PowerShell — against two
local servers laid out like the origin and like the mirror, in four states:
both up, mirror unreachable, origin refusing with 403, both down, and the
mirror answering an installer it does not hold with a redirect to GitHub. Each path
must succeed from whichever source is up, and fail (never hang, never claim
success) when both are down.

## Database

SQLite with async access via `aiosqlite`. Tables auto-created on startup via `Base.metadata.create_all`. No Alembic migrations — schema managed directly by SQLAlchemy model definitions. `create_all` never alters an existing table, so `app/database.py` `_ensure_added_columns` runs on every boot: it ADDs columns introduced later (PRAGMA-guarded) and DROPs every `RETIRED_COLUMNS` entry still present. **Removing a column from a model means adding it to `RETIRED_COLUMNS`** — an install whose table has it `NOT NULL` without a default (any fresh install of the release that added it) would otherwise refuse every INSERT after upgrading.

Auth: JWT httpOnly cookie (24h rolling expiry — rolled forward on activity; the 7-day TTL is the service tokens, not browser sessions). Login is **optional** (default off). When `auth_required` is `false` (DB setting), all endpoints return the default admin user without authentication. When enabled, JWT validation applies as usual. The `auth_required` setting is seeded from `VIBE_AUTH_REQUIRED` env var on first boot only — once toggled in the UI, the env var is ignored. Admin credentials (`ADMIN_EMAIL`/`ADMIN_PASSWORD`) are also first-boot-only; once changed in the UI, env vars are ignored unless `FORCE_ADMIN_RESET=true` is set.

### Locked out: `vibe-seller reset-auth`

The seeded admin is `admin` / `admin@vibe-seller.local` / `admin` (`app/env_options.py`), valid only until someone changes the password in the UI — after that the env defaults are ignored and bcrypt keeps no copy of the old password. `FORCE_ADMIN_RESET=true` resets it, but the flag is applied by the **boot seed**, so it needs a server restart, and the agent tasks run as children of that server — the restart kills whatever was running.

`vibe-seller reset-auth` (implemented in `app/auth_reset.py`) is the third way in. It edits the app database directly, so the server stays up and running tasks are not interrupted:

| Command | Effect |
|---|---|
| `vibe-seller reset-auth status` | Whether a password is required, whether the seeded default still works, which accounts can log in |
| `vibe-seller reset-auth password` | Reset the default admin account's password (prompts for it) |
| `vibe-seller reset-auth password --user admin --rename` | Rename the default admin account back to `admin` and reset its password |
| `vibe-seller reset-auth disable` | Turn the login screen off — every request acts as the default admin |
| `vibe-seller reset-auth enable` | Turn the login screen back on |

`--db PATH` points at a database other than the app's runtime one. The action reads `app_settings` per request, so `disable` / `enable` take effect immediately (the frontend caches the flag — the browser needs a reload).

`--user` follows the login screen's own rule: an identifier containing `@` is an email, anything else is a username. A username is validated with the app's own rules (`app/schemas/user.py:validate_username`) before it is written, because the login screen routes an `@` to the email lookup — a username that broke either rule could never log in, and the recovery tool must not write one. An email identifies an account but cannot be renamed to.

A reset of the seeded admin also pins the `admin_credentials_set` setting: while that flag is unset, the boot seed re-applies `ADMIN_USERNAME` / `ADMIN_PASSWORD` on every start, which would undo the reset at the next restart. That guarantee has one exception the tool cannot fix from the outside: with `FORCE_ADMIN_RESET=true` in the server's environment, the boot seed overwrites the credentials **and deletes the pin** on every start, so the reset does not survive a restart. The command detects that and says so instead of promising otherwise; `status` reports it too. It reads the environment of the shell it runs in, which is not necessarily the server's — a launchd/systemd service can have its own, and there is no portable way to read it from outside.

A reset does **not** end existing sessions: the session is a stateless JWT in an httpOnly cookie with a 24h rolling expiry (the frontend keepalive rolls it forward on activity; 7 days is the service-token TTL, not the browser session), and nothing in it is tied to the password. To force every session to log in again, stop the server, delete `~/.vibe-seller/data/jwt_secret` (the next start regenerates it) and start it again — that also invalidates the tokens the agent's MCP client holds, which the tasks re-issue as they run. Deleting the file only helps when the secret comes from the file: an install that pins `JWT_SECRET` in the environment never reads it (`app/config.py:_resolve_jwt_secret`), so change or drop that variable instead.

Database file: `~/.vibe-seller/data/vibe_seller.db`. Delete to reset.

### Conventions

- All PKs are UUIDs generated via `uuid.uuid4()`, stored as TEXT
- Timestamps are ISO 8601 strings stored as TEXT
- JSON data stored as TEXT columns — serialized with `json.dumps()`, deserialized with `json.loads()`
- All models registered via `app/models/__init__.py` to ensure table creation on startup
