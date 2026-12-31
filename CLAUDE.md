# Vibe Seller - Claude Code Context

> **For full documentation**: See [docs/dev-guide.md](docs/dev-guide.md)
> (the READMEs are generated from the homepage sources
> [docs/index.md](docs/index.md) / [docs/index.en.md](docs/index.en.md)
> by `scripts/gen_readme.py` — edit those, never the READMEs)

## What & Why

Team collaboration platform for e-commerce store automation. Users create browser-automation tasks organized by store, executed through the per-store `browser-use` wrapper over the browser-harness engine (Chrome/Ziniao) with real-time SSE streaming.

## Tech Stack

- **Backend**: Python 3.11+ / FastAPI / SQLAlchemy 2.0 async / SQLite (`~/.vibe-seller/data/vibe_seller.db`) / SSE
- **Frontend**: React 19 / TypeScript / Vite / Tailwind CSS 4 / react-i18next
- **Browser**: browser-harness (CDP daemon) behind the per-store `browser-use` wrapper, with pluggable backends (Chromium engine)

## Key Conventions

- Component-based frontend: `App.tsx` (state + layout shell) delegates to `views/` (TasksView, WorkspaceView, SettingsView), `components/` (Sidebar, modals, UI primitives), `hooks/` (useSSE), with shared `types.ts` and `api.ts`
- Optional integration bundles (WeCom / Feishu / DingTalk / Google Workspace) are connected by an admin in Settings → Integrations; see `app/cli_integrations/`.
- **Workplace CLIs (WeCom `wecom-cli`, Feishu `lark-cli`, DingTalk `dws`, Google Workspace `gws`) are managed by Vibe Seller itself** (`app/cli_integrations/`): it downloads the official build per OS through `system_proxy.urlopen` (official host → mirror, checksum-verified), drives the CLI's own login from Settings (no terminal), and on enable installs the platform's official skills — of the installed version — as ONE umbrella skill. There is no update button: the DAILY `workplace_clis` sync job moves every INSTALLED platform (never one nobody connected) to the vendor's latest release and brings an enabled one's skills to that same version. State is on disk only (`paths.py`: `tools/<key>/install.json` → `versions/<v>/`, login in `tools/<key>/state/`, umbrella in `.claude/skills/<key>/`); only ENABLED platforms reach an agent's PATH/env (`apply_agent_venv_path`). One signed-in identity per platform per install, shared by the team; an agent must never log in, update or install skills (the umbrella's rules override the official skills, which say otherwise). See [docs/workspace.md § Workplace CLIs](docs/workspace.md#workplace-clis-wecom--feishu--dingtalk--google-workspace).
- Pluggable browser backends in `app/browser/` (base.py defines interface); multi-client CDP proxy in `cdp_mux_proxy.py` for concurrent per-store tasks
- AI agent abstraction in `app/ai/` (`AIAgentBackend` ABC, `ClaudeCodeBackend` impl)
- System prompts in `app/prompts/*.md` — loaded once at import via `app/prompts/__init__.py`
- Tasks auto-execute on creation in **auto mode** (default, `plan_mode=false`): `bypassPermissions`, PENDING → RUNNING → COMPLETED. Opt-in **plan mode** (`plan_mode=true`): agent plans in read-only mode, user reviews, then executes (PENDING → DESIGNING → PLANNED → RUNNING → COMPLETED). Toggle via Auto/Plan switch in task detail footer (it works for every task, store or not; a switch reaches a running agent too). **A plan is reviewed once per task**: after approval (`plan_approved_at`, or `started_at`), the agent's re-plans run without another Confirm (`plan_auto_accepted`). **Sub-task contract, enforced in `create_task` on the action**: a sub-task must carry a `store_id`, and only a top-level task may spawn (depth ≤ 1 — a sub-task cannot create sub-tasks; each refusal is one 400, no rounds); a sub-task with no explicit `plan_mode` runs auto, because the parent's mode already decided review. **Schedules are auto by default** (each fire runs the prompt). Only when the owner turns on plan review (`plan_mode=True`; MCP `review_plan`) does an `is_plan_only=True` Task write a plan, which then waits for a human approval that never expires (`pending_approval` → `ready`; the server never approves on its own, and a task can never approve the plan it runs under); each fire copies the APPROVED plan and skips planning. The plan reaper fails a planner only when nothing can advance it, never for waiting. See `app/plan_states.py` + [docs/subsystems.md](docs/subsystems.md#plan-at-creation-lifecycle).
- **Agents never load the machine user's own Claude Code config** (`app/ai/claude_isolation.py`): every launch excludes the user's `CLAUDE.md` / rules (and every `CLAUDE.md` above the workspace) via `claudeMdExcludes`; a non-default profile also runs with `--setting-sources project,local`, so a cc-switch `ANTHROPIC_*` env in `~/.claude/settings.json` cannot reroute it. Only the `default` profile (= this machine's Claude Code setup) keeps the user settings source. "Load global MCP" re-adds the user-scope servers from `~/.claude.json` by `--mcp-config`. See [docs/backend.md](docs/backend.md#agent-config-isolation-aiclaude_isolationpy).
- **Custom MCP servers** (Settings → Integrations → Custom MCP; `app/custom_mcp.py`) are the opposite direction from `/api/mcp`: an admin adds an outside MCP server and every TASK agent gets it (the workspace assistant does not). Claude Code `exit(1)`s on ONE invalid `--mcp-config` entry, so `normalize_server` is the only way a config reaches a launch — at save and again at every launch (a bad row is skipped, never fatal). Saved only once it connects (the add route probes first), stored Fernet-encrypted, masked in every response, admin-only, refused for `vst_` tokens (a stdio server is a command on this machine). Each launch gets its own owner-only `.custom-mcp.json` beside the system prompt (never the shared workspace `.mcp.json`), deleted at the agent's `system/init`. A server that wants a browser sign-in uses the MCP authorization standard, generic for every vendor (`custom_mcp_oauth.py` protocol, `custom_mcp_signin.py` the grant): **only Vibe Seller renews** (one lock per server; refresh tokens can be single use), so a launch carries a `headersHelper` and never a token; expired is set only when the vendor refuses the grant. Design: [docs/api.md § custom_mcp.py](docs/api.md#custom_mcppy--custom-mcp-servers-external-tools-for-tasks); user guide: [docs/mcp-custom.md](docs/mcp-custom.md).
- JWT cookie auth (httpOnly, 24h rolling expiry; service tokens are 7-day)
- **External agents connect over `/api/mcp` with `vst_` API tokens** (minted in Settings → Integrations → API keys; the token acts as its owner, with that owner's role). **Never expose `app/mcp_server.py`** — that is the *in-task* stdio MCP (`--task-id`, tools like `set_task_result` / `declare_ad_task`); publishing it would let an outside agent forge task results and walk around the review gates. The external toolset is a separate, operator-level one: create and follow tasks, answer questions, review plans. The server teaches agents itself: `get_started` (live install state), `guide(topic)` (playbooks — canonical tree `agent/skills/vibe-seller/`, wheel mirror `app/agent_mcp/playbooks/`, byte-pinned by `test_agent_mcp_guide.py`; edit the canonical tree then run `python -m app.agent_mcp.playbooks`), `integration` / `ads_api` (setup, admin-gated like their routes). See [docs/agents.md](docs/agents.md).
- UUIDs for all primary keys
- API routes prefixed with `/api/`
- i18n translations in `frontend/src/i18n/locales/{en,zh}/`
- **An error the user docs explain links its section** ("How to fix this ↗", `DocsHelpLink`; topics and error→topic maps in `frontend/src/lib/docsHelp.ts`, zh + en URLs written out in full). `tests/unit/test_docs_links.py` fails on any `docs.vibe-sellers.com` link in `app/` or `frontend/src/` whose page or anchor is missing from `docs/`; an FAQ `<details>` entry is linked by an `id` on its tag. See [docs/frontend.md § Errors link their docs section](docs/frontend.md#errors-link-their-docs-section).
- **Ad tasks declare their kind + scope before working, and are checked from TSVs, never from prose.** The ad skills have the agent call `vibe_seller_declare_ad_task` (`kind` ∈ audit/change/create/execute/investigate, `scope` = combos/campaigns/products). The declaration decides what a phase owes: only `audit` owes marketplace coverage, `investigate` proposes nothing, and `change` — a change the **user** named, row and value ("lower widget-006 to 1.00") — owes its `CHANGES.tsv` rows only: no coverage, no drilling, and no store-rule check on their value, because the user's instruction beats a default. What `change` never sheds is the confirmation: the turn ends showing the change, only a user reply opens `execute`, and execution is still held to the frozen approval. Never infer "this one is direct" from the text — the kind is declared. Declarations are append-only. The agent's numbers and decisions live in fixed-header TSVs (`app/skills_v2/amazon-ads/references/data-contract.md`): `CAMPAIGNS.tsv`, this run's `TARGETS.tsv` / `SEARCH_TERMS.tsv`, `CHANGES.tsv` (the approval, frozen when the phase declares `execute`) and `EXECUTION_LOG.tsv`. Only the server writes a store's `store-data/<slug>/ads/` (via `vibe_seller_sync_ad_tables`; see [docs/subsystems.md § Store ad tables](docs/subsystems.md#store-ad-tables)). `ad_changes` (store rules, investigate, execution vs the frozen approval) and `ad_coverage` (coverage, reconciliation) compare fields. **Every check is one round**: refused once naming what is unmet, then the result ships with caveats (contradictions and unapproved changes get a banner) — the same for declarations (a widening re-declaration, or `execute` without a user reply, is answered once). Never add a check that refuses twice; the decision after one round is the agent's. Thresholds are defaults; a `key: value` line in the store's `notes.md` overrides them. **Never parse the report's prose or infer "is this an audit?" from output shape** — no declaration means no inferred obligation.
- **The monthly report check engages only on a declaration, never on folder names.** A store task doing the month-end download calls `vibe_seller_declare_report_run` (`month` = `YYYY-MM`, an ended month); with no declaration `app/deliverables/gate.py` checks nothing, and a retry deletes the run's declarations. See [docs/subsystems.md § Report-run declarations](docs/subsystems.md#report-run-declarations).
- **Every outbound request takes a decided network path — never a bare client.** Our users sit behind the GFW with Clash/V2Ray as the OS proxy, or with a dead `HTTPS_PROXY` left over; a bare `httpx`/`urllib`/`requests` call ignores the first and dies on the second. Any web fetch, remote sync, catalog/model-list pull, update check or download the server or CLI makes goes through `app/system_proxy.py` (`urlopen`, or `decide_download_env(targets)` → `Decision.client_proxies` for httpx, the env for a subprocess); a MODEL endpoint goes through `app/ai/model_path.py` instead. Probes block, so call them off the event loop (`asyncio.to_thread`). Package sources (PyPI/npm mirrors) are `app/download_sources.py`. See [docs/backend.md](docs/backend.md) (`system_proxy.py`, § Model connection network path). Traffic to a local browser or service goes direct, never by the env or OS proxy: a `websockets.connect` always passes `proxy=` (`None` for a CDP endpoint), since websockets otherwise sends even `127.0.0.1` to the user's proxy. Enforced by `scripts/check_bare_http_clients.py` (a unit gate, wired like `scripts/check_blocking_async.py`); `# bare-client-ok: <reason>` on the construction line is the reasoned hatch.
- **Release channels: stable never sees nightly.** `.github/workflows/nightly.yml` publishes `<next patch>.dev<UTC timestamp>` to PyPI plus a rolling `nightly` GitHub prerelease on manual dispatch only, only when `main` moved. The channel is read from the version string (`app/release_channel.py`). The stable update paths (PyPI `info.version`, `releases/latest`, plain `uv tool upgrade`) are untouched and must stay unable to name a pre-release. A nightly install is offered the highest newer nightly or stable build, and upgrades by **pinning the exact version**, never with `--prerelease allow`/`--pre`, which would admit alpha dependencies too. Keep the rolling tag digit-free, or setuptools-scm will read it as a version.
- Agents change `stores/` and `knowledge/` through the MCP workspace file tools (not the built-in Write tool — it can't write through workspace symlinks; see [docs/workspace.md](docs/workspace.md#symlink-write-caveat)): append adds, edit replaces one passage, delete-lines drops lines, write writes a whole file — and a system file is never deleted or emptied by an agent (`app/workspace/agent_files.py`)

## Commands

All Python commands must use the project venv at `.venv/`:
```bash
source .venv/bin/activate  # Activate venv first
```

```bash
./start.sh [PORT]      # Start server (default 7777)
./stop.sh [PORT]       # Stop server
./restart.sh [PORT]    # Restart on same port
```

Test/demo/e2e servers on a side port: stop with
`./stop.sh <port> --scoped` (default `stop.sh` kills everything
connected to the port except proxy/VPN programs and your own browser,
and reaps every instance's agents machine-wide).

Start every test/demo/e2e server with its own `VIBE_HOME` and the
outside-call switches CI's e2e server uses (`.github/workflows/ci.yml`),
so the run reaches no real downstream service:

```bash
VIBE_HOME=~/.vibe-seller-e2e VIBE_DEMO_MODE=1 VIBE_SELLER_TELEMETRY=0 \
VIBE_EXTERNAL_SYNC=off VIBE_GITHUB_MAIN_SYNC=off ./start.sh 7799
```

Always set `VIBE_DEMO_MODE=1` for a test server: ads defaults to the local
stand-in and the production service is refused. Start the stand-in with
`python -m tests.e2e.fake_ads_service`. Production needs no ads override.
Backstop: a process running under pytest/CI (or a spawned server carrying
its inherited test markers) is refused by the ads client itself even
without demo mode — it fails loudly naming `VIBE_DEMO_MODE` /
`VIBE_ADS_SERVICE_URL` instead of registering.

## Code Style

Google Python style enforced via pre-commit + ruff:

- **Line length**: 80 characters
- **Quotes**: Single quotes for strings, double for docstrings/triple-quoted
- **Imports**: Google-style ordering (stdlib → third-party → local `app`)
- **Naming**: PEP 8 / Google (snake_case functions/vars, PascalCase classes)
- **Frontend**: ESLint + TypeScript strict mode

```bash
pre-commit install     # Set up hooks (one-time)
pre-commit run --all-files  # Lint everything
ruff check --fix .     # Python lint + auto-fix
ruff format .          # Python format
```

Config lives in `pyproject.toml` ([tool.ruff]) and `.pre-commit-config.yaml`.

## No real customer data in the repo (or anything that leaves the machine)

**Never** commit real live-account data into source, comments, tests,
docs, commit messages, or PR titles/bodies. This is a hard rule — the
repo is shared/public. Prohibited: real **brand / store names**, **SKUs
and product names**, **ASINs**, **entity IDs** (`ENTITY…`), **campaign
IDs**, advertiser account names/emails, and **live metrics** captured
from a real account (spend, ACOS, order counts, real search terms).

Use obvious placeholders: `widget-006` / `WIDGET-006`, `B0EXAMPLE1`
(ASIN), `A1234567` / `100000000001` (campaign id), `acme` (brand), round
illustrative numbers. Generic marketplace codes (`SA`, `AE`, `US`, `EG`)
are fine — they identify a marketplace, not the customer. Write
regexes/gates to match *shapes* (`A\d{7,}`), never a hardcoded real
SKU/brand. Before opening or updating a PR, grep the **whole diff**, the
commit message, and the PR title/body for these tokens and replace any
hit; if real data already landed, scrub it and force-push. Live per-run
captures belong in `/tmp/<task>/`, never in the repo or under
`~/.vibe-seller/knowledge/`. See memory `feedback_no_real_brands`.

## Driving the app from curl? Send what the FRONTEND would send

Any time you stand in for a user — `retry`, `messages`, task create —
**reproduce the request the UI would have made.** Read the real value out
of the DB; never substitute a plausible-looking one.

For the AI profile that means the signed-in user's `default_profile_id`
(what the UI picker initialises from — `frontend/src/App.tsx`), or, for a
scheduled task, the owning schedule's `ai_profile_id`. Two traps:

- **`"default"` is a real profile id, not a "use the configured one"
  token.** It resolves to plain Claude on `api.anthropic.com`, so passing
  it silently swaps the model.
- **Omitting `profile_id` on retry does not fall back to the user's
  default.** `retry_task` only assigns when the field is present, so the
  task keeps *its previous run's* profile.

A debug run on the wrong model answers a question nobody asked: a
two-hour ad-audit rerun was driven with `profile_id: "default"` while both
the user's default and the schedule were `minimax`. The infra fixes it
validated were real, but it proved nothing about the model the weekly
schedule fires under. Choosing a different profile on purpose is fine —
**announce it before starting**, because the person watching assumes the
UI's behaviour. See [.claude/skills/debug-store/SKILL.md § Reproduce what
the FRONTEND sends](.claude/skills/debug-store/SKILL.md) for the queries
and the post-hoc verification (task row + `ps eww` on the agent).

## Same-server frontend/backend contracts

The built frontend and backend ship together and are served by the same
backend version. For these internal API contracts, migrate both sides and
their tests in one change, deleting superseded response branches and tests.
Do not add compatibility shims for hypothetical old clients, failed upgrades,
or unsupported or rare deployment scenarios; choose the smallest direct
implementation. A structured error's human `message` is its current API
fallback, not a legacy-response path.

This rule is scoped to same-server application contracts. Explicitly versioned
external runtime assets and plugin/public interfaces keep their own documented
compatibility rules.

## Fix from design, not from symptom

When given a bug or failing test, **review the design that produced it
before writing any fix.** The failure is one observation of a design
that allowed the bug to be possible. Patching the observation doesn't
change what's possible — only changing the design does.

Ask in this order, every time:

1. **What invariant was violated?** Which contract did the failure
   prove was unenforced — and where in the codebase is that contract
   currently expressed only in prose, prompts, or comments?
2. **Where does the design make the bug possible?** Find the surface
   that lets a wrong value, wrong state, or race window through.
   Common offenders in this codebase: agent-supplied values trusted
   without server-side validation; lifecycle ownership split between
   the manager and the orchestrator; status transitions written from
   multiple coroutines; prose-only contracts for typed cursors
   (`email_watermark`, `last_order_id`, etc.).
3. **Move the contract into code.** The fix should make the bug class
   impossible to recreate from this surface. Server-side validation,
   typed APIs, single-owner coroutines, ownership invariants — these
   are design fixes. Retries, sleeps, "let's just hope the model gets
   it right next time," loosened assertions, and bumped timeouts are
   workarounds that hide the symptom.
4. **Only after the design fix:** are tests pinning this invariant?
   If not, add them. Tests are the second line of defence, not the
   fix itself.

**Establish the design intent before calling it a bug.** A behaviour
that is right in production can look broken in a dev checkout, a
feature branch or CI — the environments where local code is AHEAD of
what production assumes (public `main`, a released package). Example:
the remote skill sync adds `main`'s files to the local tree; that IS the
update mechanism for an installed release, and only "wrong" on a branch
that deleted a file `main` still has. The fix there is an explicit
environment switch for that environment (point the content source at
the branch, or turn remote content pulls off), never a change to the
product semantics. Ask "what is this for in production?" first.

If the natural fix touches a file the current task didn't, fix it
anyway. The goal is "this bug class can't recur," not "this PR is
green." See [.claude/skills/debug-ci/SKILL.md § Fix from design,
not from symptom](.claude/skills/debug-ci/SKILL.md) for the full
checklist and worked examples.

### Fixing a failing test — the standard (applies to reviews too)

**A test's intention never changes, and a failure is never bypassed.**
The test is the specification; the product or harness is what gets
fixed. This is also the bar for reviewing anyone's fix (a subagent's,
a teammate's, your own): a fix that breaks a rule below is rejected,
however green it makes CI.

Never, to make a failing test pass:
- edit what the test asserts, the task prompt it sends, or the
  behaviour an existing test pins — and never "repair" an existing
  test by injecting a new precondition so it passes against changed
  behaviour (that is changing its intention);
- raise a timeout (per-test budget or CI step `timeout-minutes`), add
  retries, sleeps, `skip`/`xfail`, or swap/pin the model;
- call a failure "flaky", "model variance" or "unrelated" — those
  describe a symptom; the conclusion is a root cause in code, config,
  prompts or harness design.

Every fix must carry:
- **Log evidence** that it addresses the observed failure (the server
  log lines, the task timeline), not a plausible story.
- **A negative control**: the new or pinned test fails on the pre-fix
  code and passes on the fix (`git checkout <parent> -- <files>`, not
  `git stash` on a clean tree).
- **No new blocking I/O on the event loop** and no `# blocking-ok` to
  get green (`scripts/check_blocking_async.py`); copy the existing
  one-`to_thread`-per-operation patterns.

Before asking for an e2e approval: run the affected e2e tests locally
on your own server (free port, never someone else's), each test alone
as well as together, and do not request the gate while a test you
touched still fails locally — a run with a known failure only spends
provider credits. Tests must establish their own preconditions; one
that only passes after another test (or on a particular xdist worker)
is a harness bug to fix, not an ordering to rely on.

## Claude Workflows

### Adding Translations

1. Add EN text to `frontend/src/i18n/locales/en/translation.json`
2. Add ZH text to `frontend/src/i18n/locales/zh/translation.json`
3. Use: `const { t } = useTranslation(); t('key')` or `t('key', { count: 5 })`

### Adding a Browser Backend

1. Create `app/browser/mybackend.py` implementing `BrowserBackend` from `base.py`
2. Register in `BrowserManager._get_backend()` in `manager.py`
3. `BrowserManager` generates per-store wrapper scripts at `~/.vibe-seller/bin/{store-slug}/browser-use` that inject the correct session + CDP endpoint + downloads dir as **env vars** — `BU_NAME`, `BU_CDP_WS` and `VIBE_STORE_DOWNLOADS` (the engine has no `--session`/`--cdp-url` flags: it takes a heredoc on stdin and env vars; `VIBE_TASK_ID` still keys multi-client CDP proxy isolation). Agent-facing docs NEVER spell the downloads path — the store context and `VIBE_STORE_DOWNLOADS` (also set in the agent launch env) carry the resolved dir, and the CDP mux rewrites any `setDownloadBehavior` that points elsewhere. Daemon state lives under `BH_RUNTIME_DIR` as `bu-<BU_NAME>.pid`, which the reaper keys off. See [docs/browser-use-0.13-migration.md](docs/browser-use-0.13-migration.md).
   - **The wrapper is the ONLY safe entrypoint** — bare `browser-use` must never reach the real binary (it would attach to the user's local Chrome). It's written *before* `backend.start()`, boot only wipes *older* wrappers (monotonic `WRAPPER_FORMAT_VERSION` — bump on any breaking wrapper change), and a guard `browser-use` (`bin/_guard`) errors if the wrapper is ever missing. See [docs/browser.md § Wrapper safety](docs/browser.md).
   - **Concurrent subagents need `browser-use --worker N`.** Agent-tool subagents run in the parent's *process* and inherit one `VIBE_TASK_ID`, from which the wrapper derives both the daemon name and the mux client id — so two agents driving the browser at the same time share one tab and interleave (browser_harness has no lock). The flag takes a validated slot NUMBER, and the wrapper derives a separate daemon + mux client on the same logged-in browser; the parent assigns the numbers. The agent never sets `VIBE_TASK_ID` or invents a session name — the wrapper owns the browser environment. See `app/browser/worker_slots.py` and [docs/browser.md § Parallel workers](docs/browser.md#parallel-workers--browser-use---worker-n).

Existing backends: `chrome` (Playwright Chromium, macOS/Linux/WSLg), `ziniao` (anti-detect, talks to the Ziniao client over HTTP), `winchrome` (native Windows Chrome via Task Scheduler — for WSL2-on-Windows where a headed window can't render under systemd; see [docs/windows-setup.md](docs/windows-setup.md#7-browser-automation--native-windows-chrome-winchrome-backend)).

> **Store-less `web` browser**: no-store (orchestrator) tasks get a generic Chrome browser (not tied to any store) for neutral public web work — wrapper at `bin/_web/browser-use`, sessions `web`/`web-{task[:8]}`, lazy-started via `POST /api/browser/web/start`. Seller-center work still delegates to a per-store sub-task. Distinct from the per-store `{slug}-aux` session. See [docs/browser.md](docs/browser.md#store-less-web-browser).

### Adding an AI Agent Backend

1. Create `app/ai/mybackend.py` implementing `AIAgentBackend` from `base.py`
2. Implement `run()`, `stop()`, `submit_answer()`, `is_running()`
3. Instantiate and wire up in place of `agent_manager` singleton

### Adding a Built-in Skill

Current skills live in **`app/skills_v2/`** (see "Skill hosting across release lines" below). To add one:

1. Create `app/skills_v2/my-skill/SKILL.md` with YAML frontmatter (`name`, `description`)
2. Add implementation files (scripts, `requirements.txt`)
3. Update `app/skills_v2/MANIFEST.txt` with relative paths to all files
4. Sync copies files to `~/.vibe-seller/.claude/skills/my-skill/`

> **Built-in browser-harness skill**: `app/skills_v2/browser-harness/SKILL.md` documents the heredoc/helper reference of the `browser-use` wrapper (helpers, env-injection contract, workflows). Agents load it automatically for browser automation tasks.

### Skill hosting across release lines

`app/skills/` is **frozen** as the legacy tree for clients on browser-use
0.12.x. It is the path every released binary up to v0.0.7 hardcodes for
sync (`config.py` `SKILLS_REPO_URL`, `skills_sync.py` commit-poll
`path=app/skills`) — **never repurpose it**, and never add files there that
assume a newer runtime (clients before v0.0.3 lack the local-precedence
guard in `skills_sync._do_remote_sync` and would pull anything added
there). Current skills live in **`app/skills_v2/`**; new releases point
`SKILLS_SUBDIR` (`app/config.py`) at it, so `_get_local_source`,
`SKILLS_REPO_URL`, and the commit-poll path all resolve to `app/skills_v2`.
For any future breaking runtime change, **freeze the current tree and add
`app/skills_vN+1/`** rather than editing in place. `app/knowledge/` (synced
the same way) is instead kept **version-neutral** — it describes actions in
prose and points at the skill for exact CLI, so one tree serves every
client. See [docs/browser-use-0.13-migration.md](docs/browser-use-0.13-migration.md).

> **Optional integration bundles** (e.g., Google Workspace) install at runtime via Settings → Integrations rather than `app/skills/`. See [docs/workspace.md § Optional Integration Bundles](docs/workspace.md#optional-integration-bundles).

## System Prompts

All LLM system prompts live in `app/prompts/*.md`, loaded once at import via `app/prompts/__init__.py`.

| File | Purpose |
|------|---------|
| `design_system.md` | Base agent instructions (knowledge recall, keeping knowledge correct, `{workspace_guidance}` slot for the nightly tidy, subagent rules) |
| `scheduled_pretask.md` | Injected by `build_system_extra()` when `task.schedule_id` is set (not for catalog-sync or `_ads_plans` tasks) — the cross-run cursor contract (`vibe_seller_get_schedule_state` / `set_schedule_state`); its `{store_mail}` slot takes `scheduled_store_mail.md` (the new-mail sweep) only for a store task, where that tool is offered |
| `waiting_instruction.md` | Wait-condition signaling docs |
| `browser_failure_rules.md` | Typed browser-start failures + the login-page credential rule (ask the user, never search the disk) |
| `dual_browser.md` | Ziniao vs Chrome routing (injected by `build_store_context`) |
| `ticktick_tools.md` | TickTick/Dida365 tool reference — appended when TickTick is connected (`ticktick_context()`) |
| `vision_setup_breadcrumb.md` | One-line breadcrumb to Settings → AI → Vision when no image key is configured — the same gate that hides the image tool |
| `workspace_assistant.md` | The Workspace page assistant's own system prompt (`{stores_list}` filled at runtime) — not a task prompt |

### Design Principle

**All task prompts go through one function: `build_system_extra()` in `app/task_runner.py`.**

- One template (`design_system.md`) with `{workspace_guidance}` slot (the nightly tidy prompt for catalog-sync runs, plus the reorganisation instruction once after an upgrade; empty for regular tasks)
- One builder assembles all context in fixed order for every task type
- Callers pass `TaskHeader` enum + optional `extra_context`, get back `PromptBundle(prompt, system_extra, mode)`
- No inline prompt assembly outside the builder
- `AGENT_DEBUG=1` logs a truncated preview of the assembled prompt to server output
- Snapshot tests in `tests/unit/test_prompt_assembly.py` verify every `TaskHeader` variant

### Prompt Assembly Order

`build_system_extra()` always assembles in this order:
1. Base prompt (`design_system.md` with `{workspace_guidance}` filled)
2. Waiting instruction
3. Browser failure rules (typed start-error + login-page credential rule)
4. Store context OR all-stores context
5. Corrections to shipped knowledge (`task_runner_context.knowledge_context`: the naming rule + the correction files that exist)
6. TickTick integration (if configured)
7. System context (task type, integrations)
8. Vision-setup breadcrumb (only when no image key is configured), scheduled-task / plan-only blocks
9. Header-derived extra (plan text for execute/woken)
10. Caller extra context (conversation history, wake trigger)
11. The custom MCP servers note (if any are enabled — `app/custom_mcp.prompt_note`), after the plan and caller context
12. Store ads note (the last word — a fanout plan is shared), then plugin `system_extra` fragments

There is no language hint; a catalog-sync run gets a lean subset ([docs/workspace.md § Nightly tidy](docs/workspace.md#nightly-tidy)).

There is no post-task reflection turn: the agent keeps `knowledge/` and `stores/` correct in-task, after its result is recorded (`design_system.md` § Keeping knowledge correct). Claude Code's own auto-memory is off for every agent (`profiles.disable_auto_memory` env + `autoMemoryEnabled: false` in the launch `--settings`, `app/ai/claude_isolation.py`); `knowledge/` + `stores/` is the only memory.

**Plan-skipping**: Some agents (e.g. MiniMax) may execute simple tasks directly without calling `ExitPlanMode`, leaving the task in DESIGNING with a result but no plan. The state machine allows DESIGNING → COMPLETED for this case. `_auto_run_task` detects this (result set, plan null, no error) and transitions directly to COMPLETED.

**ExitPlanMode control protocol**: hook_callback → `permissionDecision: 'ask'` → can_use_tool → save plan → allow (with `SetMode: bypassPermissions`) or deny (with `message: '...'`). Handler runs sequentially (blocks read loop). Stdin stays open during planning for multi-turn feedback; closed only after execution completes (`_executing` flag).

## Testing

pytest tiers never reach a real downstream service: tests/conftest.py pins or switches off every outbound service URL; a test that needs a service uses its fake.

| Tier | Marker | Time | Scope |
|------|--------|------|-------|
| **Unit** | `@pytest.mark.unit` | <10s | Pure logic: models, utils, browser manager, git ops, profile CRUD |
| **Workflow** | `@pytest.mark.workflow` | <60s | Real user journeys: API → DB → state transitions → response shapes |
| **E2E** | `@pytest.mark.e2e` | Slow | Full browser + UI via the browser-harness wrapper / Playwright |

An e2e test that needs a real model/agent also carries `pytest.mark.real_model` and runs only in the approval-gated `e2e-test` job; every other e2e file is listed in an `e2e-mock-cli-shards` list in `ci.yml` and runs free on every PR (`tests/unit/test_e2e_tiers.py` enforces it; see [docs/testing.md](docs/testing.md#3-tier-architecture)).

```bash
pytest -m unit                # Unit only
pytest -m workflow            # Workflow only
pytest -m "unit or workflow"  # Fast CI
E2E_BASE_URL=http://127.0.0.1:<port> pytest --e2e tests/e2e  # E2E only (your own running server; no default)
```

- **Philosophy**: If a test doesn't catch a real feature break, delete it.
- **FakeAgent**: Don't mock away `_auto_run_task` — use `FakeAgentScenario` in `tests/workflow/fake_agent.py`.
- **Contract tests**: Update `test_contracts.py` key sets when changing API response schemas.

## Deep-Dive Documentation

- [docs/tasks.md](docs/tasks.md) — task lifecycle, data persistence, agent context, scheduling
- [docs/workspace.md](docs/workspace.md) — workspace assistant, knowledge system, skills
- [docs/subsystems.md](docs/subsystems.md) — all-stores scheduling, email, browser profiles, concurrency, CDP
- [docs/frontend.md](docs/frontend.md) — React components, views, i18n, SSE
- [docs/backend.md](docs/backend.md) — FastAPI modules, models, schemas, config
- [docs/api.md](docs/api.md) — all API routes by router
- [docs/testing.md](docs/testing.md) — test tiers, fixtures, FakeAgent
- [docs/browser.md](docs/browser.md) — browser backends, Ziniao, WSL, CDP proxy
- [docs/ziniao-concurrency.md](docs/ziniao-concurrency.md) — Ziniao WebDriver mechanism, multi-store concurrency, the "browsers kill each other" root cause + per-store-recovery fix
- [docs/events.md](docs/events.md) — SSE event bus, event types
- [docs/vision.md](docs/vision.md) — AI product-image generation (kie.ai/Nano Banana): Settings→AI→Vision key, `vibe_seller_generate_image` MCP tool, the user confirm-gate flow, inline image display
- [docs/windows-setup.md](docs/windows-setup.md) — Windows+WSL2 deployment: SSH bootstrap, WSL2 mirrored networking (MUST be Win 11 25H2/build 26200+ for external port access), `winchrome` native-Chrome backend, systemd service, Tailscale, auto-start, full troubleshooting cheatsheet
- [docs/macos-setup.md](docs/macos-setup.md) — macOS deployment: `launchd` LaunchAgent for auto-start on login + crash-restart, the `EX_CONFIG`/TCC/PATH gotchas, deploy flow, troubleshooting cheatsheet
- [docker/E2E_TESTING.md](docker/E2E_TESTING.md) — local E2E testing with Docker, iterative debugging

## References

| Topic | Location |
|-------|----------|
| Full setup & quick start | [docs/install.md](docs/install.md) · [docs/quickstart.md](docs/quickstart.md) |
| Project structure | [docs/dev-guide.md](docs/dev-guide.md#project-structure) |
| Architecture design | [DESIGN.md](DESIGN.md) |
