# Testing

## 3-Tier Architecture

| Tier | Marker | Time | Scope |
|------|--------|------|-------|
| **Unit** | `@pytest.mark.unit` | <10s | Pure logic: models, utils, browser manager, git ops, profile CRUD |
| **Workflow** | `@pytest.mark.workflow` | <60s | Real user journeys: API → DB → state transitions → response shapes. Mocks: agent, browser, filesystem |
| **E2E** | `@pytest.mark.e2e` | Slow | Full browser + UI via Playwright |

E2E splits in two by what a test needs, not by where it was written:

- **Needs a real model or agent** (asserts on what an agent did, or drives a
  real Claude Code client): mark it `pytest.mark.real_model` — module-level
  `pytestmark = [pytest.mark.e2e, pytest.mark.real_model]`, or per test in a
  mixed file. It runs only in the approval-gated `e2e-test` job
  (`-m real_model`), on provider credits. The chat bot e2e file
  (`tests/e2e/test_chat_wecom.py`, built on `chat_harness`, as
  `scripts/chat_e2e_files.sh` lists it) is the exception: it runs only in
  `.github/workflows/chatbot-e2e.yml`, one workflow triggered on a PR
  directly behind one `e2e` approval. Real-model chat e2e tests chat
  BEHAVIOUR on ONE platform (WeCom's whole scenario set); every platform's
  connection and mechanics run free with the scripted fake agent (below).
- **Everything else** (UI, API, owned servers, fakes, the mock CLI): leave it
  unmarked and add the file to an `e2e-mock-cli-shards` list in
  `.github/workflows/ci.yml`. It runs free on every PR (`-m "not real_model"`);
  a mixed file goes in a shard too, and only its unmarked tests run there.

`tests/unit/test_e2e_tiers.py` fails when an e2e file runs nowhere (unmarked
and in no shard) or sits in a shard that would deselect all of it, and when a
real-model file would run in both `ci.yml` and `chatbot-e2e.yml` or in
neither. Release and nightly run both workflows, so they run everything.

### Chat bot e2e

Real-model chat e2e runs on **WeCom only** (`tests/e2e/test_chat_wecom.py`,
the full scenario set): chat behaviour — what an agent says and does when
driven from a chat. Every platform's side of the integration — connect and
reconnect after a server restart, bind code, a store question answered end
to end, the question card and its buttons, the re-run confirmation, a
result file sent and a file received, the group chat — runs free with the
scripted fake agent (`tests/e2e/test_chatbot_platforms_mock.py`), below.

Each case starts its own server, pointed at a local stand-in that speaks the
platform's wire protocol (`tests/e2e/chat_standin_<platform>.py`): the bot
adapter, the chat agent and the task agents are real, the IM service is not.
The server has no browser at all, and the stores' data comes from a loopback
server, so no case can reach a real site. Cases assert on the database and on
what the stand-in received, not on the model's wording.
Run it locally with
`E2E_BASE_URL=http://127.0.0.1:<unused port> VIBE_HOME=<scratch dir> pytest --e2e tests/e2e/test_chat_wecom.py`
— set both, or the suite's shared fixtures talk to the server on 7777.
`chatbot-e2e.yml` is one workflow, run directly on PRs (one `e2e` approval)
and called by release and nightly. It runs the file with one xdist worker
per `E2E_PROVIDER_MAP` entry — `-n $E2E_N --dist load --maxschedchunk 1`,
the same scheme as `ci.yml`'s `e2e-test` (worker `gw<i>` runs on
`providers[i]`; see [Parallel Execution](#parallel-execution-pytest-xdist)).
Each worker's chat stack owns its server, `VIBE_HOME`, port and WeCom
stand-in, so the cases run concurrently. Reproduce that locally with e.g.
`E2E_PROVIDER_MAP=<providerA>,<providerB> pytest --e2e tests/e2e/test_chat_wecom.py -n 2 --dist load --maxschedchunk 1`
(plus `E2E_BASE_URL` and `VIBE_HOME` as above).
Accepting against the real platform is manual: the steps are in the test
file's docstring.

**The scripted-fake-agent tier** (`tests/e2e/test_chatbot_platforms_mock.py`)
runs the same server, stand-ins and product code with the scripted fake
agent (`tests/e2e/mock_cli.py`) instead of a model: it plays the chat agent
(calling the product's own MCP tools over HTTP — `create_task`,
`get_pending_questions`, `answer_question`, `retry_task`, `get_task`) and
the task agents. For **every** platform it pins connect + bind code + the
stranger hint + reconnect after a restart, a store question answered end to
end, the question card and its buttons (click answers; re-run waits for the
confirm button), a sent result file, a received file, and the group chat.
It carries no `real_model` mark, runs free in `ci.yml`'s `e2e-mock-cli`
shards (its own shard, 9: four workers, one platform server each), and
needs no approval. `tests/unit/test_e2e_tiers.py` pins the split: WeCom is
the one real-model chat file, and the mock tier is in a shard and not a
`chatbot-e2e` file.
Run it locally with
`MOCK_CLI=$PWD/tests/e2e/mock_cli.py E2E_BASE_URL=http://127.0.0.1:<unused port> VIBE_HOME=<scratch dir> pytest --e2e tests/e2e/test_chatbot_platforms_mock.py`
(the module skips itself without `MOCK_CLI`).

## Running Tests

The test tools live in the `dev` extra: install them with `uv sync --extra dev`.

Activate the project venv first: `source .venv/bin/activate`

```bash
pytest -m unit                # Unit only
pytest -m workflow            # Workflow only
pytest -m "unit or workflow"  # Fast CI
pytest --e2e tests/e2e        # E2E only (running server, E2E_BASE_URL, secrets)
pytest --e2e                  # Everything including e2e
```

E2E tests are **deselected by default** — `pytest tests/` only runs unit+workflow. Pass `--e2e` to include them. When `--e2e` is passed, missing LLM secrets cause hard failures (no silent skip).

## Static gates

Two analyzers run as ordinary unit tests (so a violation fails CI like
any test) and standalone:

- `scripts/check_blocking_async.py` — gate
  `tests/unit/test_no_blocking_in_async.py`: no blocking I/O inside an
  `async def` in `app/`, transitively through helpers;
  `# blocking-ok: <reason>` on the call line is the reasoned hatch.
- `scripts/check_bare_http_clients.py` — gate
  `tests/unit/test_no_bare_http_clients.py`: no bare
  `httpx`/`urllib`/`requests` clients in `app/` — every outbound
  request rides the decided network path (see CLAUDE.md); loopback-only
  modules are an explicit allowlist, and `# bare-client-ok: <reason>`
  on the construction line is the reasoned hatch. Every
  `websockets.connect` in `app/`, allowlisted modules included, passes
  an explicit `proxy=` (`None` for a local browser or service).

## Test-home isolation

The test process never uses the developer's real `~/.vibe-seller` as
its runtime home unless it is an e2e run pointed at a server that
lives there (`tests/conftest.py` enforces this before the first
`app.*` import, and a session-start guard fails loudly if it ever
regresses):

- **Non-e2e runs** get a fresh throwaway `VIBE_HOME` (a session temp
  dir, removed on exit), forced — a stale `VIBE_HOME` in the
  environment cannot quietly keep the suite on a real home. Without
  this, module-level paths derived from the runtime home (chat
  staging, task history, the import-time `backend_<port>.log`) read
  and wrote production state.
- **E2E runs (`--e2e`)** must resolve paths the way the
  **separately-running server** does, so the test home is the
  server's home: set **`E2E_VIBE_HOME`** to the server's home
  (e.g. `E2E_VIBE_HOME=~/.vibe-seller-e2e`), or export `VIBE_HOME`
  the same way. With neither set, the default `~/.vibe-seller` is
  used — which is correct on CI, where the server itself lives there.
  `BACKEND_PORT` is derived from `E2E_BASE_URL`'s port (a URL without
  an explicit port means the scheme's default, 80/443) so the test
  process cannot create a decoy server log under the wrong name.
  `--e2e` is detected from the command line AND `PYTEST_ADDOPTS`
  (options injected there never appear in `sys.argv`). Under
  pytest-xdist (`-n N`, as CI's e2e job runs) the controller publishes
  the decision as `VIBE_TEST_E2E=1` and the workers inherit it — a
  worker's own `sys.argv` never carries `--e2e`.

  **`E2E_VIBE_HOME` requires the server to be on the same
  filesystem**: the e2e helpers seed and read workspace files by local
  path. A remote `E2E_BASE_URL` cannot work with it — run those
  suites from a checkout on the server's host (or in the same
  container; see [docker/E2E_TESTING.md](https://github.com/zpoint/vibe-seller/blob/main/docker/E2E_TESTING.md)).

There is no default server: name it with `E2E_BASE_URL` (or
`E2E_PORT`). Without one, the shared-server tests fail before sending
anything, so a run never logs in to the instance you use day to day.

```bash
# e2e against a server on an isolated home + port
E2E_VIBE_HOME=~/.vibe-seller-e2e E2E_BASE_URL=http://127.0.0.1:7799 \
  pytest --e2e tests/e2e
```

## Server-global state: own a server, don't lock one

The e2e tier runs against ONE shared server, and one xdist worker per
`E2E_PROVIDER_MAP` entry. Most tests only touch their own task or their
own store, so they share it happily. Some state is **server-global**: one
row, one file, or one in-memory singleton that every worker's tests read
and write through the same server:

| Surface | Why it collides |
|---|---|
| the catalog sync fanout (`SYSTEM_CATALOG_SYNC_ID`) | one system schedule, and its fanout rebuilds the catalog of EVERY store on the server |
| the shared `knowledge/` tree | any new file makes every store's catalog stale; a rebuild rotates the catalogs it regenerates |
| `PUT /api/settings` | `auth_required` (a test asserting a 401 only holds it while auth stays on), `max_agent_concurrency` (the server-wide agent semaphore) |
| `PUT /api/vision/config`, `/api/sync/<job>/run` | the one kie.ai key and the one priced catalog; a manual sync run rewrites server-wide state |
| `POST /api/ads/stores/sync` | rewrites the ads binding of every store row |
| the schedule list (`GET /api/schedules`) asserted as a whole | every worker's tests create schedules on the same server; a "no new schedule appeared" check sees theirs (`test_schedule_draft_live.py` owns its server for this) |
| a direct write into `app_settings` | bypasses the API but lands in the same one DB |

```
            one pytest process: collect -> sort longest-first (durations.json)
                                  |
                --dist load: the next test goes to whichever worker is free
                                  |
          gw0 (minimax)   gw1 (qwen)   gw2 (glm)   ...   one worker per
                                                         E2E_PROVIDER_MAP entry
     Workers are not typed: each takes the next test, whatever it is.

     a test touching only its OWN task / store      a module touching SERVER-GLOBAL
                     |                              state (table below)
                     v                                         |
     +----------------------------------+                     v  module fixture
     | shared server (CI starts it      |       +-------------------------------+
     | before pytest; every worker      |       | owned server: free port, temp |
     | uses it at once)                 |       | VIBE_HOME, same worker        |
     +----------------------------------+       | profile, own SSE auto-answer; |
                                                | started by the worker running |
                                                | the module, stopped after it  |
                                                +-------------------------------+
     Fake services (ad console, GitHub, ads API) run per test on ephemeral ports.
```

For those a test **owns its server**: `tests/e2e/own_server.py` gives it
a dedicated free port, a dedicated `VIBE_HOME` and its own pid file, and
`owned_agent_stack` adds what a server running real agents needs (the
shared CI server's agent capacity, syncs and telemetry off), points the
helpers at it (`e2e_helpers.point_at_server` — target, worker profile
and SSE auto-answer) and hands the shared server's values back on
teardown.

Owned servers take their port from 20000-29999 (`own_server.pick_free_port`),
below the range the OS hands out, and a pick stays claimed until the picking
process exits (a lock file per port in `~/.vibe-seller-e2e-ports/`, no socket
on the port itself): keep other long-lived services on a test machine out of it.

Ownership replaced a cross-worker `flock` around the catalog sync. A lock
serialises two drivers of ONE tree; it never separates the trees, and a
locked test still sees another worker's knowledge file land between its
two syncs. `trigger_catalog_sync` now takes the base URL and refuses the
shared server outright — same rule as the lock ("never drive a sync
another worker can see"), enforced by naming the server instead of
waiting for it.

`tests/unit/test_e2e_harness_guard.py` holds the inventory: it lists
those surfaces and fails any `tests/e2e` module that touches one without
owning its server. The one exemption is a module that skips itself
without `MOCK_CLI` — those run only in the `e2e-mock-cli` job, which is
one pytest process with no second worker (the guard pins that too, so
parallelising that job re-opens the question).

**Headed store browser e2e** (`tests/e2e/test_ads_consent_tab_mock.py`)
launches store Chromes with a window, because which tab a browser shows
needs one. It needs a display: on a desktop it just runs; on a headless
machine wrap it in `xvfb-run -a` (CI runs it that way, as its own step
of the `e2e-mock-cli` job).

A module-scoped fixture is **per worker**: if xdist splits a module's
tests across two workers, each worker starts its own server and its own
home. That is the point of owning one — the two runs cannot see each
other's catalogs — at the cost of one more boot.

What an owned server deliberately takes from the shared install, and why:

- **The built frontend.** Every server on the checkout serves the same
  `frontend/dist`, and an owned server never rebuilds it
  (`VIBE_SKIP_FRONTEND_BUILD=1`): `pnpm build` empties `frontend/dist`
  before writing it, so a rebuild makes the shared server answer 404 to
  other workers' UI tests.
- **The agent CLI.** A server spawns `claude` from its own home's
  `node_modules`, else from `PATH`. An owned home is a fresh temp dir with
  no install, so the owned server gets the shared server's CLI directory
  first on its `PATH`, named by the product's own
  `resolve_claude_binary()`; `start.sh` keeps the incoming `PATH`. In CI
  the CLI exists only in the shared home, so without this no agent on an
  owned server can start.
- **Agent debug logging.** `owned_agent_stack` starts its server with
  `AGENT_DEBUG=1`, as CI starts the shared one, so the agent's events
  (reasoning, tool calls, results) are in the uploaded server log and a
  failure on an owned server can be traced the same way.
- **Demo mode.** Every owned launch runs with `VIBE_DEMO_MODE=1` — set
  in `OwnServer.start`, the one choke point both `owned_agent_stack`
  and a plain `OwnServer` go through. Without it the ads client
  defaults to the production service, and the first Settings →
  Integrations visit registers a real installation there; with it, ads
  point at a local stand-in (and the CDP proxy port base moves to
  the test range, 9322). Each `owned_agent_stack` starts a stand-in of
  its own on a free port, names it in `VIBE_ADS_SERVICE_URL` and shuts
  it down after its server. A plain `OwnServer` keeps demo mode's
  default, the shared stand-in on port 7791, which the mock-CLI CI job
  starts before launching its shared server or any owned one. An
  explicit `env` still wins in both cases — the ads modules point their
  own servers at a fake they own.
- **The app refuses production under test.** Demo mode and the
  conftest pin are call-site protections; the floor under them is in
  `app/ads_client.py` itself: a process running under pytest, or one
  carrying the test markers a spawned server inherits
  (`PYTEST_CURRENT_TEST`, `VIBE_TEST_E2E`, `VIBE_TEST_FORCED_HOME`) or
  a CI signal (`CI`, `GITHUB_ACTIONS`, …), refuses to *send* anything
  to the production ads URL — the first sync fails loudly naming
  `VIBE_DEMO_MODE` and `VIBE_ADS_SERVICE_URL` instead of registering
  (pinned by `tests/e2e/test_ads_prod_refusal_e2e.py` and the unit
  tests in `tests/unit/test_ads_client_isolation.py`). A real install
  — no pytest, no CI, no markers — is unaffected.

## Parallel test servers: separate CDP port ranges

Two test servers on one machine are safe on any ports (every proxy
port is bind-before-use with an ownership handshake — see
docs/browser.md § `manager.py`), but they still walk the same
preferred range, so a store opened on one can bump the other off its
preferred port. Give each its own range instead of queueing:

```bash
VIBE_CDP_PROXY_BASE=9500 ./start.sh 7851   # stores start at 9500
```

`VIBE_CDP_PROXY_BASE` (1024–65000) applies to store, web and aux proxy
ports alike; a server never hands out a port below its base. Garbage or
out-of-range values warn and fall back to the default; unset behaves
exactly as before. Dev-machine lane conventions: bitbrowser 9400–9419,
wenmai 9420–9439, yhl 9440–9459, adspower 9460–9479, c2 9480–9499,
c1 9500+.

## Stopping a test server

Stop a test/demo/e2e server on a side port with
**`./stop.sh <port> --scoped`** (also `./restart.sh <port> --scoped`).
Scoped stops only the server that listens on that port and its own
child processes. The default `./stop.sh <port>` is deliberately
broader, so nothing leaks: everything with a socket on the port, the
server's process tree, browsers running its profiles, and every
instance's leftover task agents machine-wide. That is right for
cleaning up a crashed production server and wrong for a throwaway one
next to other people's work. What it spares, unless it is the server's
own process: proxy/VPN programs and web browsers, recognised by their
executable (add names with `VIBE_STOP_KEEP=name,name`).
`tests/unit/test_stop_sh.py` pins both modes.

Outside `--e2e`, a test run may signal only processes it created:
`tests/signal_guard.py` audits `os.kill` / `os.killpg`, and
`tests/signal_guard.sh` (loaded through `BASH_ENV`) wraps `kill`,
`pgrep` and `pkill` in every bash script a test starts. A refused signal
fails the test. It is a net, not a sandbox: `sh` / `zsh` scripts, other
child processes, `command kill` / `xargs kill`, a replaced environment,
`--e2e` runs and Windows are not covered.

## No real apps on the machine

Outside `--e2e`, a test never launches or drives an app on the machine
it runs on. `tests/host_guard.py` is a Python audit hook, so it sees
the real call however it was imported and never fires for a faked one.
It refuses `open` / `osascript` / `xdg-open` / `launchctl` /
`killall`, anything installed in `/Applications`, a browser window,
SIGUSR1 to a process the run did not create, and a connection to a real
client's local port or to port 7777 that the test process does not
serve itself. A refusal fails the test even if the code under test
catches it. It does not see inside child processes.

A test that fakes one platform's layer pins the platform too
(`get_platform`); otherwise another host runs the real layer.

## No real outside services

The pytest tiers never reach a real downstream service. Before any
`app.*` import, `tests/conftest.py` points every service URL that a
code path reaches unasked at a dead local address
(`http://127.0.0.1:9`):

| Variable | What it would otherwise reach |
|----------|-------------------------------|
| `VIBE_ADS_SERVICE_URL` | the production ads service — its first call registers the install |
| `VIBE_SELLER_RELEASES_URL`, `VIBE_SELLER_NIGHTLY_RELEASES_URL` | GitHub releases — a Windows update cycle downloads the installer |
| `VIBE_SELLER_PYPI_JSON_URL`, `VIBE_SELLER_GITHUB_RELEASES_URL` | PyPI and the GitHub release list — the update check |

A missed fake then fails fast with a connection error naming the URL,
instead of landing in production. A test that exercises one of these
services fakes the HTTP client or points the variable at its own
stand-in (`monkeypatch.setenv`); one that wants the real default
source deletes the variable first and fakes the transport. The
scheduled jobs are switched off the same way (below). e2e runs
configure their own server: `VIBE_DEMO_MODE=1` routes ads to the
local stand-in. A new outside service gets its own line in that
block of `tests/conftest.py`.

Adding a mailbox on a company domain asks DNS for its MX record. The
autouse `_no_mx_lookups` fixture answers "no MX", so no test queries a
real DNS server; a test sets its own answer by patching
`email_discovery.mx_hosts`. The e2e (`test_email_server_detection_ui.py`)
runs the real lookup against a DNS server it serves itself, which its
server is pointed at with `VIBE_MAIL_DNS_SERVER`.

## Sync scheduler knobs

Nothing under `tests/` polls an outside host on its own.
`tests/conftest.py` sets `VIBE_GITHUB_MAIN_SYNC=off` and
`VIBE_EXTERNAL_SYNC=off` for every non-e2e run, and CI sets both on its
e2e servers: the jobs that pull from GitHub `main` (skills, knowledge,
provider presets, vision catalog) or call another host (model pricing,
the ads service, kie.ai) stay **registered with no timer** — a manual
`POST /api/sync/{name}/run`, `trigger()` or an event trigger runs the
real code path. Mail polling and the daemon reaper have no switch and
tick everywhere. The e2e that test the sync jobs start their own server
with both switches on (`own_server.SYNC_SWITCHES_ON`), against a fake
GitHub. Two more knobs exist for tests that want a schedule:

| Variable | Meaning |
|----------|---------|
| `VIBE_SYNC_CADENCE_OVERRIDE` | `name=seconds,...` — compress named jobs (`skills=20,presets=30`) |
| `VIBE_SYNC_JITTER` | `0` zeroes the deterministic per-install stagger, so a compressed cadence fires on the nose |

e2e runs (`--e2e`) leave the knob alone, because their server is
pointed at a fake GitHub (`tests/fixtures/fake_github.py`, started
standalone and read back over `/__counts`). See
`tests/e2e/test_sync_scheduler_e2e.py` and
`tests/releases/test_upgrade_sync_state.sh`.

## Upgrade tests (release gates)

Three reusable workflows gate `publish-testpypi` in `release.yml`; each
also runs on its own (`workflow_dispatch`), and the first two on PRs that
touch their surface.

| Workflow | Script / steps | Proves |
|----------|----------------|--------|
| `cli-upgrade.yml` (ubuntu + macOS) | `tests/releases/test_cli_upgrade_restart.sh` | `vibe-seller upgrade` restarts the running server: builds the checkout as 99.0.1/99.0.2, `uv tool install`s the first, starts it, runs the real upgrade, and requires the command to report the server on 99.0.2, a **second boot** in the daemon log, and `vibe-seller stop` still working. Around the upgrade, `tests/releases/mcp_upgrade_state.py` mints a `vst_` token and creates a schedule and a task through `/api/mcp` on the OLD release, then verifies on the NEW one that the same token works, `tools/list` carries the current tool set, `get_started` reflects the schedule, an old-client call with a removed argument still succeeds (the one-release grace path), and the old task is readable |
| `cli-upgrade.yml` (ubuntu + macOS) | `tests/releases/test_auto_update.sh` | In-app auto-update scenarios S1, S2, S5, S5b, S5c, S7 (one leg per job — see the table below) |
| `sync-upgrade.yml` | `tests/releases/test_upgrade_sync_state.sh` | an older release's sync bookkeeping migrates into `sync_state` |
| `windows-upgrade.yml` | inline pwsh | the native installer upgrades in place, including a silent upgrade over a running server that must come back on its own under a new PID. In a release it installs the installer that release publishes, which must report the planned version; `verify-installer.yml` and the release page hold the file to the recorded sha256; a manual run builds its own |
| `pip-upgrade-gate.yml` | `test_auto_update.sh` (`LEG=s9`) + `tests/releases/win_gate_leg.ps1` | S9: the previous PUBLISHED release moves onto the candidate over the pip path, or the gate skips green and prints why that pair cannot take it |

### In-app update scenarios and twists

The in-app update is tested as one scenario per leg, so a red job names
the behaviour that broke. The full matrix, how to run a leg locally and
the Windows harness are in
[`tests/releases/README.md`](https://github.com/zpoint/vibe-seller/blob/main/tests/releases/README.md);
which workflow owns which scenario:

| Scenario | What must happen | Workflow |
|----------|------------------|----------|
| S1 / S2 | applies itself when idle, never while a task runs | `cli-upgrade.yml` (ubuntu + macOS) |
| S3 / S4 | same bundle → pip path, applied by itself; a changed bundle → installer path, waits for the click | `windows-installer.yml` |
| S5 / S5b / S5c | a release that dies at boot is rolled back (on every hop) and never applied by itself again | both of the above |
| S6 | a tampered staged installer is refused | `windows-installer.yml` |
| S7 | a dev build is never offered an update | `cli-upgrade.yml` |
| S8 | one commit fingerprints identically on Windows and Ubuntu | `bundle-fingerprint.yml` |
| S9 | previous release → candidate (release gate) | `pip-upgrade-gate.yml`; rehearsed by the `gate-rehearsal` dispatch jobs of `cli-upgrade.yml` and `windows-installer.yml` |

**Twists** prove each guard can fail. `cli-upgrade.yml`,
`windows-installer.yml` and `bundle-fingerprint.yml` take a
`workflow_dispatch` input `twist`; `tests/releases/twist.py <name>`
injects that named bug into the checkout before anything is built, and
the run must go red at the scenario the twist names:

| Twist | Breaks | Dispatch on |
|-------|--------|-------------|
| `ignore-idle` | S2 | `cli-upgrade.yml` |
| `no-rollback` | S5, S5b | `cli-upgrade.yml`, `windows-installer.yml` |
| `retry-bad` | S5c | `cli-upgrade.yml`, `windows-installer.yml` |
| `dev-updates` | S7 | `cli-upgrade.yml` |
| `wrong-path` | S4 | `windows-installer.yml` |
| `no-digest-check` | S6 | `windows-installer.yml` |
| `raw-fingerprint` | S8 | `bundle-fingerprint.yml` |

```bash
python tests/releases/twist.py --list    # every anchor still matches; changes nothing
gh workflow run cli-upgrade.yml --ref <branch> -f twist=ignore-idle
```

Dispatch one run per workflow at a time: runs of one workflow on one
ref share a concurrency group and cancel each other.

### Testing on the pair a release will bundle

By default every gate resolves the Claude Code CLI and Playwright the
way a light release does: the previous stable release's pair
(`scripts/resolve_bundle_pins.py`). Before a release that ticks
`full_upgrade`, run the gates on the newest pair instead: `ci.yml` (the
whole suite, real-LLM e2e included), `windows-installer.yml`,
`windows-upgrade.yml`, `cli-upgrade.yml` and `pip-upgrade-gate.yml` each
take a `full_upgrade` dispatch input, which overrides the repository
variable `BUNDLE_FULL_UPGRADE` for that run only (`ci.yml` also takes
exact `claude_version` / `playwright_version`):

```bash
gh workflow run ci.yml --ref main -f full_upgrade=true
gh workflow run windows-installer.yml --ref main -f full_upgrade=true
gh workflow run windows-upgrade.yml --ref main -f full_upgrade=true
gh workflow run cli-upgrade.yml --ref main -f full_upgrade=true
gh workflow run pip-upgrade-gate.yml --ref main -f full_upgrade=true
```

Unticked, a dispatch behaves as before; a PR run and a release's own
gate calls (which pass the pair the release resolved) are unchanged. Read the failing
leg's `FAIL:` line — a twist that went red for another reason proves
nothing.

Assert on a **restart**, not only on `/api/version`: that endpoint
once re-read the package metadata from disk, so an un-restarted server
reported the new version (see [subsystems.md](subsystems.md#upgrade-restart)).
The CLI test counts uvicorn's per-boot `Application startup complete`
line in the daemon log (the in-place restart keeps the PID, so a PID
check cannot tell); the Windows test, where the installer relaunches
a new process, checks the PID.
To see either restart test fail, build the parent commit's code — both
versions are built from the same checkout, so the checkout's own
`vibe-seller upgrade` is the one under test.

## Test Structure

```
tests/
├── conftest.py              # Shared pytest fixtures
├── unit/                    # Unit tests
│   ├── test_ai/             # AI backend tests
│   ├── test_browser/        # Browser backend tests
│   ├── test_models/         # Database model tests
│   └── test_routers/        # API route tests
├── workflow/                # Workflow tests
│   └── fake_agent.py        # FakeAgent for test scenarios
├── integration/             # Integration tests
├── e2e/                     # End-to-end tests (Playwright + API)
│   ├── e2e_helpers.py       # Shared helpers (login, polling, task CRUD)
│   ├── conftest.py          # Fixtures (authenticated_page, api_client with SSE)
└── ai/                      # AI integration tests (manual)
```

## Test Markers

- `unit` — Fast unit tests (isolated, no external deps)
- `workflow` — Real user journey tests with mocked externals
- `integration` — Integration tests (database, API)
- `e2e` — End-to-end tests (browser + LLM, gated by `--e2e` flag)
- `real_model` — e2e that needs a real model/agent; runs only in the gated `e2e-test` job (see [3-Tier Architecture](#3-tier-architecture))
- `ai` — AI integration tests (requires API keys)
- `windows` — Windows-specific tests (process management, venv wrappers). **Deselected by default**; run with `pytest --windows` or automatically on Windows (`os.name == 'nt'`). Cross-platform logic also has plain `unit` tests (`tests/unit/test_platform.py`) that run everywhere. The native Windows installer is built + smoke-tested on a `windows-latest` runner (`.github/workflows/windows-installer.yml`).

## Guidelines

- **Philosophy**: If a test doesn't catch a real feature break, delete it.
- **New feature**: Add a workflow test that exercises the API round-trip.
- **Bug fix**: Add a test that reproduces the bug first (fails), then fix (passes).
- **Contract tests**: When changing API response schemas, update `test_contracts.py` key sets to match TypeScript interfaces.
- **Workflow tests run in parallel in CI** (`pytest-xdist`, `-n 4 --dist loadfile`), so each one must be xdist-safe.
  - **What each worker has to itself:** its own SQLite database file per test and its own throwaway `VIBE_HOME`.
  - **What a test must not do:** bind a fixed port, or write a fixed path outside `tmp_path`.
  - **Tests that depend on each other's order:** `loadfile` keeps a file's tests on one worker, so put such tests in the same file. The long files in `SPLIT` (`scripts/ci_shard.py`) are handed out test by test, so theirs must not.
  - **A file that takes over about a minute** holds up its whole shard. Put it in `SPLIT` if its tests are independent. `tests/unit/test_ci_shards.py` checks that the shards in `ci.yml` still run every file.
- **Waiting is an assertion.** `wait_for_task` raises when the status is not reached, so wait only for a state your scenario actually reaches.
  - A no-store task resolves `plan_mode` like any other; the workflow admin's default is auto, so it completes unless the test asks for `plan_mode: True`.
  - To wait for "finished, either way", pass `target=TERMINAL_STATUSES`.

## FakeAgent

Configurable via `FakeAgentScenario` (fields: `plan`, `result`, `todos`, `should_fail`, `fail_at_phase`, `complete_delay`, `tool_calls`, `thinking_text`). Located in `tests/workflow/fake_agent.py`.

- `tool_calls` — list of `{'tool': 'Read', 'input': {...}}` dicts; persisted as `tool_use` role messages before plan
- `thinking_text` — string persisted as `thinking` role message before plan
- `ask_question` — a REAL `AskUserQuestion` (`{'request_id', 'questions'}`), raised right before the result and waited on with the product's own bounded wait (`app.ai.question_wait`): answered → result (`result_from_answer` makes it `Chose: <answer>`); unanswered past `VIBE_QUESTION_ANSWER_TIMEOUT_S` → a `QuestionPark` and a stopped-CLI exit, leaving the WAITING write to the orchestrator; a scheduled fire → declined (`app.ai.question_policy`), result suffixed ` (question declined)`. `ask_again_after_answer`, `park_exit_delay` cover the second-question and answer-vs-park races. Note `wait_for_task(...)` also returns on FAILED — assert the status you waited for.

**Critical rule**: Don't mock away critical pipelines (like `_auto_run_task`) — use FakeAgent instead.

## The fake start vendor fixture

`tests/e2e/fixtures/fake_start_vendor/` is a tiny installable package
(test-only, never shipped) that registers ONE browser backend,
`fakestart`, whose `start()` raises the inject-taxonomy error the
server environment names. It is how the C2 tier-1 e2e
(`tests/e2e/test_browser_start_failure_mock.py`) and the banner repros
drive a full server into any terminal browser-start failure state
without a real vendor client.

- **Install**: `uv pip install -e tests/e2e/fixtures/fake_start_vendor`
  — the e2e-mock-cli CI job does this in its dependency step. The
  package registers through the real `vibe_seller.plugins` entry-point
  group, so no shared code names it.
- **`FAKE_START_VENDOR=1`** on the SERVER env opts the backend in
  (without it the package sits installed and invisible — verified by
  the registry staying unchanged). The CI mock server sets it.
- **`FAKE_START_VENDOR_CODE`** picks the raised code (default
  `UNSUPPORTED_KERNEL`; any taxonomy code, or `OK` for a clean start);
  `FAKE_START_VENDOR_MESSAGE` overrides the message, and
  `FAKE_START_VENDOR_NAME` (`"<en>|<zh>"`) registers a vendor spec
  with that display name, so the task page names the client as it
  does for a real vendor (screenshots of the failure card).
- **`MOCK_SERVER_LOG`** points a test at the server's stdout log, so
  it can assert server-log lines (the tier-1 test asserts the
  `terminal browser-start failure` marker). CI sets it to
  `logs/mock_server_stdout.log`.
- The mock-CLI marker **`[[MOCK_STORE_BROWSER]]`** in a task's title
  or description makes `tests/e2e/mock_cli.py` EXECUTE the store's
  browser-use wrapper for real (a mock launch skips
  `build_launch_artifacts`, which is what puts the wrapper on a real
  CLI's PATH — the marker's resolver falls back to the newest wrapper
  under the server's vibe home's `bin/`, resolving that home exactly
  like the server does: `$VIBE_HOME`, else the default
  `~/.vibe-seller`, because the server never writes the variable back
  into the child's environment) and then carry on with follow-up
  work, proving whether the agent was stopped mid-call.

Remember `BACKEND_PORT`: a server not started by `start.sh` must
export it (see the rule in the lane docs), or the wrapper's start
callbacks target 7777.

## Fake Anthropic server

`tests/fixtures/fake_anthropic_server.py` is a stdlib, deterministic fake of the Anthropic Messages API (`POST /v1/messages`, streaming and non-streaming) for driving the **real** Claude Code CLI without a model or network. Point a profile's `ANTHROPIC_BASE_URL` at it; the requested model name selects the behaviour:

- `fake-instant` — reply immediately
- `fake-delay-<SECONDS>` — hold the request, then stream a short reply (a slow but healthy model)
- `fake-hang` — accept and never answer (a dead provider)
- `fake-tool-then-delay-<SECONDS>` — one tool call, then the slow reply (slow compose after a `tool_result`)
- `fake-silent-after-delta` — `message_start` + one delta, then silence (a stream that dies mid-body)

Run it with `python tests/fixtures/fake_anthropic_server.py PORT`. It is how the stall reaper's live scenarios were verified (slow first token survives; a dead stream ends within the bound).

## E2E Test Infrastructure

### CI approval gate

LLM-dependent e2e spends provider credits, so on PRs it does not start on
its own: `ci.yml`'s `e2e-test`, `chatbot-e2e.yml` and
`windows-installer.yml`'s `build` each wait on an `e2e-approval` job bound
to the `e2e` environment. GitHub approves an environment per workflow run,
so each run's gate is approved (or re-run) by itself. If a PR's e2e sits
in "Waiting", a reviewer must open the run page and click **Review
deployments → e2e → Approve and deploy** (this approves the test run, not
the PR). Each new push waits again. Nightly and `workflow_dispatch` runs
skip the gate — including a dispatched `ci.yml`, which runs the
credit-spending real-LLM e2e straight away: the dispatch is the deliberate
trigger. Mock CLI e2e (`e2e-mock-cli`) never needs approval.

The model-running gates share one set of provider keys, so keep about 8
model workers running at once (one gate at a time; the chat bot run is 8
workers): on a PR approve them one at a time — CI e2e first, then the chat
bot run, then the Windows installer. In `release.yml` and `nightly.yml` the
gates are chained with `needs`: the chat bot gate waits for the CI gate
(`needs: ci-test` / `needs: test`), and in `release.yml` the Windows
installer and Windows upgrade gates wait behind the chat bot gate. A failed
or cancelled gate skips the ones after it and still stops the publish;
`skip_gates` behaves as before. `chatbot-e2e.yml` takes a concurrency lane
(`release`, `nightly`, and `dispatch` for a PR run or a manual dispatch), so
independent runs never cancel each other on one ref.

Which models CI runs on is repository configuration, not code. The
repo variable `E2E_PROVIDER_MAP` names one preset per worker, and CI runs
one worker per entry; `E2E_SMOKE_PROVIDER` names the one preset the
single-provider smoke tests use (Windows installer, release);
`AI_TEST_PROVIDERS` names the presets the live profile-validation
probes run against (`tests/ai/`, the AI-integration workflow). Each
preset's key and model are the secrets `{NAME}_API_KEY` /
`{NAME}_MODEL` (optionally `{NAME}_BASE_URL`), e.g. `QWEN_TOKEN_MODEL`.
Change them under Settings → Secrets and variables → Actions.

No workflow names a provider. GitHub Actions expressions cannot split
a comma-separated variable, so each consuming job resolves the
variable's distinct names once (`scripts/llm_provider_env.sh resolve`
→ a padded JSON array output) and passes exactly those providers'
secrets through a fixed set of generic slots (`LLM_SLOT<i>_<FIELD>`,
each a `secrets[format('{0}_API_KEY', ...)]` lookup keyed on the
resolved name; `scripts/llm_provider_env.sh export` turns them back
into the `{NAME}_*` env vars the tests read). Adding a provider to a
variable therefore needs no code change — only the matching secrets;
`tests/unit/test_workflow_e2e_provider_keys.py` and
`tests/unit/test_llm_provider_env_script.py` pin the wiring.

### Shared Helpers (`tests/e2e/e2e_helpers.py`)

Consolidated helpers used by all LLM-dependent e2e tests:

- `login(client)` — authenticate httpx client
- `get_task(client, task_id)` — fetch task state
- `get_messages(client, task_id)` — fetch task messages
- `create_task(client, title, *, store_id, description, profile_id, plan_mode)` — create task with logging
- `create_store(client, name)` — create store
- `poll_task_status(client, task_id, targets, *, fail_statuses, timeout)` — poll until target status (returns on fail_status for caller to decide)
- `answer_question(client, task_id, request_id, answers, base_url=None)` — submit answer for pending question
- `get_secret(*keys)` — resolve env var secrets

The helpers all read one module-global target, `BASE_URL`, at CALL time.
`point_at_server(base_url)` moves that target — plus the worker's
provider profile (`setup_worker_profile`) and an SSE auto-answer — onto
a server the module owns, for the duration of the module, and restores
it afterwards; it refuses the shared server's port. `login_client`
(login with retries), `fetch_presets` and `answer_question` take an
explicit `base_url` too, for the helpers shared between modules — the
catalog trigger lives in one module and is driven by another, each
against its own server.

### The per-case 10-minute budget (`tests/e2e/case_budget.py`)

Every e2e case runs against one hard deadline of 600 s. The shared
poll helpers (`poll_task_status`, `question_park_flow.poll`,
`ads_api_first_helpers.wait_for_write`) cap their waits at the case's
remaining budget, so a stalled case fails fast with
`<case-id> exceeded the 10-minute e2e budget` — its task ids included —
instead of sitting on a worker until the step timeout kills the run.
A single case may declare its own measured cap with
`@pytest.mark.case_budget(seconds)` (for a load-bearing case whose
real-agent work can run past 600 s at provider peak hours); the default
stays 600 s for every other case.
The deadline is never enforced by signalling an xdist worker (killing
an execnet worker hangs the controller); a case that blocks outside
the poll helpers is still caught when it ends: the autouse fixture in
`tests/e2e/conftest.py` fails any case that overran, even one whose
assertions passed.

On any failure — a timeout, an assertion, or the overrun itself — the
fixture exports every task the case created into
`logs/agent-dumps/<case-id>/` (task row and messages over the API, the
task's `AGENT_DEBUG` lines from the server log, and its Claude
transcripts with thinking blocks) and only then stops the still-running
tasks through `POST /api/tasks/<id>/agent/stop`. CI uploads the dumps
with the server logs. Not a way to go green: no retry, no skip — the
budget exists so a stalled case fails loudly and leaves evidence.

### Running e2e against YOUR server (local development)

By default the suite logs in as the seeded admin
(`admin@vibe-seller.local` / `admin`) — what CI provisions on a clean
`~/.vibe-seller`. On a box where that password has been changed, every
e2e fails at fixture setup with a 401, because `api_client` authenticates
before any test body runs.

Point the suite at your own already-running server and account instead.
Name the server with `E2E_BASE_URL` (there is no default):

```bash
E2E_BASE_URL=http://127.0.0.1:<port> \
E2E_ADMIN_IDENTIFIER=<your username or email> \
E2E_ADMIN_PASSWORD=<your password> \
  pytest tests/e2e/test_ad_declaration_scoping.py --e2e
```

Both variables are required together — a half-configured override falls
back to the seeded admin rather than logging in as someone you did not
intend. Unset, behaviour is byte-identical to before, so **CI needs no
new secrets**; it keeps using the seeded admin and its existing LLM keys.

Two caveats when running this way:

- You are driving a **real** server with **real** agent credits, against
  whatever stores that server has. Tests create their own ephemeral
  stores (`e2e-*`), but they run beside your real ones.
- `./restart.sh` and `pytest` must not run at the same time — they
  contend, and the suite writes to the same `logs/backend_<port>.log` you
  read for diagnostics.

### Asserting on a real agent without pinning its habits

`test_ad_declaration_scoping.py` drives a real agent against
`fake_ads_console.py`, an in-process stand-in ad console serving TWO
campaigns, and asks about ONE. It is the template for "did the model
respect a boundary?" tests, and the split it makes is the point:

- **Assert on the stub's access log, not the agent's prose.** The
  console records every page it served, so "the excluded campaign was
  never opened" is ground truth. A report can describe restraint it did
  not exercise; the server cannot be talked around.
- **Assert mechanism conditionally.** The test checks the
  `vibe_seller_declare_ad_task` record only *if one exists* — the
  declaration requirement rides on the ad skills, which a localhost stub
  does not oblige a model to load. CI on `glm-4.7` produced a correctly
  scoped review that declared nothing; failing on that would pin one
  model's habits instead of the contract. Absent is fail-safe (no
  declaration → no widening obligation inferred); **wider than asked**
  is the regression, and that is asserted whenever a declaration is
  present.
- **Give each test its own stub.** The fixture is function-scoped: the
  whole-store test visits both campaigns, and a shared server would leave
  that visit in the log for the scoped test to trip over — only when
  xdist happens to land them on the same worker.

The same split drives the other real-agent suites:
`test_ad_tsv_contract.py` checks that an enumerate ask pages through
the console and writes nothing, and that an approved change lands
exactly; the four-TSV audit coverage lives in
`test_ad_tsv_summary.py` (the missing-margin and threshold cases
keep the full loop), and `test_knowledge_upkeep.py` checks that a
stale store note is rewritten in place and that a task which learned
nothing leaves knowledge untouched.

### The hosted MCP endpoint

Two layers, for two kinds of break:

- **The contract** — `test_agent_mcp*.py` (mock-CLI job): a Python
  JSON-RPC client calls every tool against a real server whose task
  agent is the mock CLI. Exact, fast, no model.
- **A real client** — `test_mcp_real_client.py` (gated `e2e-test` job):
  the Claude Code CLI, connected through an MCP config with a `vst_`
  token on a server the module owns (auth on), is asked in plain words
  to attach a file to a new task, follow it, and download the file the
  task wrote. Both it and the server's agent run on the worker's
  provider. It checks the task directory (the attachment byte for
  byte, a code word that exists only in it), the client's downloaded
  copy, and that no command of the client went into the server's home.
  This is what catches a client rejecting a schema, a config shape
  drifting, or a real model's argument spelling.
- **Real one-sentence requests** — `test_mcp_agent_*.py` (gated
  `e2e-test` job; shared scaffolding in `mcp_agent_helpers.py`): the
  MCP-redesign behaviour cases (report download, ambiguous store,
  mail→WeCom digest setup, ads binding with consent, the store-docs
  import, late-file and browser-failure recovery), each run with the
  Claude Code CLI on the worker's provider against a mock-CLI server
  the test owns, asserted on ground truth — task rows, files on
  disk, the recorded MCP traffic — never the model's prose. The full
  case table, the other clients (Codex, Hermes) and the recording +
  fault-injection proxy live in `tests/e2e/mcp_eval/` — a local-only
  harness pytest never collects (no `test_*.py` names); see its
  README for how to run it.

### `api_client` Fixture (conftest.py)

Module-scoped fixture providing an authenticated httpx client with a **background SSE listener** that auto-answers any `AskUserQuestion` from any task. Prevents tests from hanging when LLM agents ask unexpected questions during planning or execution.

- **Scope**: `module` — one SSE thread per test file
- **Auto-answer**: replies "Please proceed." to all `task_questions` SSE events
- **Reconnect**: SSE stream auto-reconnects on disconnect
- **Teardown**: force-closes SSE stream to break blocking read, joins thread

Tests that use `api_client` get question handling automatically — no per-test SSE boilerplate needed.

### Parallel Execution (pytest-xdist)

E2E tests run in parallel via `pytest-xdist`, one worker per `E2E_PROVIDER_MAP` entry:

```bash
E2E_VIBE_HOME=~/.vibe-seller-e2e E2E_BASE_URL=http://127.0.0.1:7799 \
E2E_PROVIDER_MAP=<providerA>,<providerB> \
  pytest tests/e2e/ --e2e -n 2 --dist load --maxschedchunk 1 -v
```

- **`--dist load --maxschedchunk 1`, and longest test first.** The controller hands the head of the collection to whichever worker frees up (xdist still keeps two tests pending per worker), so collection order is start order — and `tests/e2e/conftest.py` sorts the tier by the measured seconds in `tests/e2e/durations.json`, longest first. A 6-worker run measured 4880s of work in 1344s of wall time (four workers idle for the last ~600s) because two ~400s tests started at 910s; ordered longest-first the same durations finish in ~814s, the floor. Regenerate the file after a green CI run:
  ```bash
  gh api repos/zpoint/vibe-seller/actions/jobs/<e2e-test-job-id>/logs > /tmp/e2e.log
  .venv/bin/python scripts/e2e_durations.py /tmp/e2e.log
  ```
  `--dist worksteal` cannot use that ordering: it cuts the collection into contiguous chunks up front and steals only from another worker's tail, so a long test late in a chunk still starts late. `--dist loadgroup` is not an option to lean on either — its `@group` nodeid rename does not take effect on pytest 9.2 (pytest-xdist #1386), and no test here carries the mark.
- **Order must be identical in every worker.** Each worker runs the collection itself (the controller never does) and xdist aborts the run when the lists differ, so the sort key is measured seconds and then collection position — no clock, no set iteration, nothing per-worker.
- **Each worker is its own process** with its own Playwright browser and httpx clients. A module-scoped fixture therefore runs once **per worker**, not once per module: when xdist splits a module's tests over two workers, each worker does its own setup — which for a module that owns a server means a server and a home each (`tests/e2e/own_server.py`), so they cannot see each other's state.
- **A worker's servers are stopped before it ends.** `OwnServer` books every server it starts, and a session-scoped fixture checks them after the module fixtures have finalised: a port still answered or a leftover pid file fails the run. It skips the shared server's port — that one is meant to outlive a session.
- Most tests share the one server started outside pytest; a test that touches server-global state starts **its own** server — see [Server-global state: own a server, don't lock one](#server-global-state-own-a-server-dont-lock-one).
- CDPMuxProxy enables concurrent browser tasks without interference

### Concurrency Environment Variables

| Variable | Layer | Default | Purpose |
|---|---|---|---|
| `E2E_PROVIDER_MAP` | Test runner | (empty) | Comma-separated provider per worker (e.g., `<providerA>,<providerA>,<providerB>`); the number of entries is the number of xdist workers (CI's `e2e-test`, `chatbot-e2e.yml` and the Docker runner pass `-n` from it). Each worker creates a profile for its assigned provider so tasks are spread across APIs. |
| `MAX_AGENT_CONCURRENCY` | Server (`app/ai/claude_backend.py`) | 2 | Max simultaneous Claude CLI agent subprocesses. Semaphore gate — exceeding this blocks new tasks until a slot opens. |

**Relationship**: `MAX_AGENT_CONCURRENCY` must be ≥ 2× the number of `E2E_PROVIDER_MAP` entries to avoid test timeouts from semaphore contention. CI runs one worker per `E2E_PROVIDER_MAP` entry (a repo variable) with `MAX_AGENT_CONCURRENCY=16`; tests that need two models (profile switch, compaction) take the first two *distinct* providers from the map.

**The CI e2e run stops at the first failure** (`--maxfail=1`): every test spends real provider credits, so a red run should not run the rest of the tier. When several independent failures are expected (a large harness change), drop the flag for that run to see them all at once.

**`--maxfail` under xdist** — pytest-xdist alone does not stop on `--maxfail`: each worker runs every test it was already handed before it shuts down, so an early failure drains the suite on fewer workers and can outlive the step timeout, which then kills the run before pytest prints the failure. `tests/e2e/fail_fast.py` makes it stop: from the `--maxfail`-th failure on, workers skip every test they have not started; tests already running finish.

### Log Tracing

With parallel tests, logs are interleaved. Trace by task ID:

- **Server side**: `AGENT_DEBUG [task_id]` prefix on every agent log line
- **Pytest side**: `e2e` logger; helper functions log `task_id` in messages so you can grep for it
- **Debug a failure**: `grep {task_id[:8]}` in both pytest output and server log
- **Owned servers log separately**: `start.sh` writes `logs/backend_<port>.log`
  and `logs/backend_stdout_<port>.log` in the checkout for each server a
  test owns. The CI artifact `e2e-server-logs` carries them next to the
  shared server's logs, so a failure in a test on its own server is
  diagnosable from CI.

## Mock CLI E2E Tests

For browser integration tests without real LLM credentials, use `MOCK_CLI` mode:

```bash
# Start server with mock CLI (outputs deterministic stream-json events)
MOCK_CLI=tests/e2e/mock_cli.py VIBE_HOME=~/.vibe-seller-e2e ./start.sh 7799

# Run Playwright tests against mock server
E2E_VIBE_HOME=~/.vibe-seller-e2e E2E_BASE_URL=http://localhost:7799 pytest tests/e2e/test_conversation_ui.py -m e2e
```

The mock CLI script (`tests/e2e/mock_cli.py`) simulates the Claude CLI stream-json protocol — it outputs thinking deltas, tool_use blocks, ExitPlanMode control requests, and results. The real `ClaudeCodeBackend` processes these through the full pipeline (`_handle_event` → `_emit_message`/`_emit_ephemeral` → SSE → frontend), so the test covers the entire stack.

The mock is launched with the same `--permission-mode` as the real CLI and refuses ExitPlanMode exactly when the real CLI does: outside `plan` mode it answers a tool error and a result instead of the control request (pinned against the real binary by `tests/integration/test_claude_cli_plan_mode.py`). Run by hand, it needs `--permission-mode plan` for the plan flow.

Configure mock behavior via `MOCK_CLI_SCENARIO` env var (JSON):
```bash
MOCK_CLI_SCENARIO='{"plan":"## Custom Plan","skip_plan":true}' ...
```

CI runs this automatically in the `e2e-mock-cli` job (no LLM secrets required).

**The scripted chat agents** (`tests/e2e/test_chatbot_platforms_mock.py`,
see [Chat bot e2e](#chat-bot-e2e)): the same mock CLI plays a chat bot's
agent and its tasks. Its launch is recognised by the chat prompt file
(`app/prompts/chat_channel.md`) it is given, and the product passes it the
session's own `--mcp-config` (the HTTP `/api/mcp` endpoint carrying the
binding's token and `x-vibe-chat` header) — the mock emits the assistant's
`tool_use` event, calls the real MCP tool over HTTP, emits its `tool_result`,
then its reply. A read-only notice session (`--max-turns`) words a report by
calling `get_task` and returning the result. The task agents it starts carry
`[[MOCK_CHAT_TASK:<kind>]]` in the brief (`ask`, `report`, `file`,
`result:<text>`): `ask` reads the markets URL the brief names and asks
through the real `AskUserQuestion` control path; `report` writes
`revenue.csv`; `file` reads `uploads/units.csv`; every one submits its result
through the real in-task `vibe_seller_set_task_result` tool.

**The scripted catalog tidy** (`test_knowledge_promotion_e2e.py`, `test_ad_tsv_summary_mock.py`): the mock recognises a catalog-sync fanout task by its `CATALOG_DESC_L2`/`CATALOG_DESC_L3` prompt and performs the tidy — every move is a call over the real workspace-file tools, so the product's own gates judge it: the tier gate (a store's run never writes `knowledge/`; the global run never writes a store file), the system-file guard (`STORE.md` and the shared notes are never deleted) and the catalog table gate. Seeds mark each passage's destination with the tag convention documented in `mock_cli.py`. The knowledge tidy is split the same way as the rest of the suite: the judgement — which file each passage belongs in — stays on a real agent (`test_knowledge_mixed_notes_e2e.py`, one messy store); the machinery — the exchange, the gates, the quiet night, the correction bookkeeping — is pinned here in the mock tier.

**Auto titles** (`app/task_title.py`): the mock suite pins the one-box dialogs and the derived placeholder — `test_create_task_dialog.py` (task) and `test_schedule_review_ui.py::TestOneBox` (schedule create + edit). The mock CLI generates no AI title, so the upgrade itself runs only in `test_auto_title_live.py` (real model, `e2e-test` job): a question-shaped prompt must get a short NAME, not the answer, pushed live over SSE; and an every-minute schedule's first CRON fire must carry the AI title that landed after its job was registered (Run Now reads the row in the route, so it would not catch a fire using the registration-time title).

**Ads authorization lapse** (`test_ads_grant_lapse_mock.py`, mock CLI against the fake ads service): the marker `[[MOCK_ADS_CALL]]` (or `MOCK_CLI_SCENARIO={"ads_call": true}` for every task) makes one live read of the task's store through the real in-task tool `vibe_seller_ads_call` and reports what came back: an answer, the typed refusal, or the tool not being offered. `[[MOCK_ADS_CALL_AFTER:<file>]]` makes the same read only once `<file>` exists; the mock writes `<file>.ready` while it waits, so a test can lapse or unbind the store while the task runs.

**Ads workspace** (`test_ads_workspace_flow_mock.py`, mock CLI against the ads stand-in): `[[MOCK_ADS_WORKSPACE]]` opens a review and, after the go-ahead, applies what was approved. `[[MOCK_ADS_HOLD]]` keeps that run going so a test can stop it; `[[MOCK_ADS_HOLD_UNCLAIMED]]` / `[[MOCK_ADS_HOLD_CLAIMED]]` hold it before / after it claims the plan, until the test releases it.

**Which ads tools an agent sees** (`test_ads_tool_access_mock.py`, and `test_ads_tool_access.py` with a real model): `[[MOCK_ADS_TOOLS]]` reports the ads tools the task was offered and what a call to each answers, in the four states — nothing, Ads API only, workspace only, both.

The stand-in is `tests/e2e/fake_ads_service.py`; its workspace paths are invented. It listens on loopback; `E2E_ADS_BIND_HOST` / `E2E_ADS_PUBLIC_HOST` change where it listens and the host its links name, for a preview opened from another machine.

**Question park / decline** (`test_question_park_{mock,live}.py`, `test_question_decline_{mock,live}.py`, journeys in `question_park_flow.py`): each module owns its server (`owned_agent_stack(..., auto_answer=False)` — the default auto-answer would answer the very question under test) with one agent slot. Mock markers: `[[MOCK_ASK_PARK]]` asks and waits with no deadline of its own, and reports the answer a resumed run was handed; `[[MOCK_ASK_ON_EXECUTE]]` asks only in an execute turn (put it in the schedule's description — the execute prompt is the description) and reports a decline. The live modules drive a real model against `fake_seller_shipping.py`, a local two-option shipping page whose access log is the ground truth. `tests/e2e/evidence.py` writes screenshots, task rows, transcripts, the SSE stream and the server log per test under `$E2E_EVIDENCE_DIR` (default `tests/e2e/artifacts/evidence`).

## Fixtures

### Database Fixtures

- `async_engine` — SQLAlchemy async engine for tests
- `async_db_session` — Fresh database session for each test
- `test_user` — Authenticated test user
- `test_store` — Chrome backend test store
- `test_task` — Pre-created test task

### API Fixtures

- `async_client` — HTTP client with database override
- `authenticated_client` — Authenticated HTTP client
- `auth_token` — JWT token for test user
- `auth_headers` — Authorization headers

### Mock Fixtures

- `mock_agent_manager` — Mocked AI agent manager
- `mock_browser_manager` — Mocked browser manager
- `override_get_db` — Database dependency override

## Frontend Tests

Vitest + React Testing Library. Run from `frontend/` directory:

```bash
cd frontend && npx vitest run        # All frontend tests
cd frontend && npx vitest run --watch # Watch mode
```

Test helpers in `src/test/helpers.tsx`:
- `makeConversationItem(type, overrides)` — factory for all conversation item types including `tool_call`, `thinking`
- `renderConversationStream(overrides)` — renders ConversationStream with defaults and optional prop overrides

## Environment Variables

Tests use:
```bash
SECRET_KEY=test-secret-key-for-testing-only
DATABASE_URL=sqlite+aiosqlite:///:memory:
MOCK_CLI=tests/e2e/mock_cli.py       # E2E mock CLI mode (no LLM needed)
MOCK_CLI_SCENARIO='{"plan":"...","skip_plan":false}'  # Optional mock CLI config
```
