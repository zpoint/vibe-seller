"""Centralized environment variable options for vibe-seller.

Follows the SkyPilot pattern (sky/utils/env_options.py): each enum
member is an (env_var_name, default_value) pair with typed accessors.
"""

import enum
import os


class Options(enum.Enum):
    """Environment variables for Vibe Seller.

    Each member is ``(env_var_name, default_value)``.
    Use ``.get()`` for strings, ``.get_bool()`` for booleans,
    ``.get_int(fallback)`` for integers.
    """

    # Auth
    ADMIN_USERNAME = ('ADMIN_USERNAME', 'admin')
    ADMIN_EMAIL = ('ADMIN_EMAIL', 'admin@vibe-seller.local')
    ADMIN_PASSWORD = ('ADMIN_PASSWORD', 'admin')
    JWT_SECRET = (
        'JWT_SECRET',
        'change-me-in-production-use-a-long-secret-key',
    )
    AUTH_REQUIRED = ('VIBE_AUTH_REQUIRED', 'false')
    FORCE_ADMIN_RESET = ('FORCE_ADMIN_RESET', 'false')

    # Server
    BACKEND_PORT = ('BACKEND_PORT', '7777')
    HOST = ('HOST', '0.0.0.0')
    FRONTEND_URL = ('FRONTEND_URL', '')
    LOG_DIR = ('LOG_DIR', '')

    # Logging
    LOG_LEVEL = ('LOG_LEVEL', 'INFO')

    # Backend log rotation (app/logging_setup.py). Rolls on size OR age,
    # whichever comes first; at most BACKUP_COUNT old files are kept, so
    # the on-disk ceiling is MAX_BYTES * (BACKUP_COUNT + 1). Defaults:
    # 5 GiB / 7 days / 1 backup → never more than 10 GiB or 2 weeks.
    # Both MAX_BYTES and ROTATE_DAYS at 0 disables rotation.
    LOG_MAX_BYTES = ('LOG_MAX_BYTES', str(5 * 1024**3))
    LOG_ROTATE_DAYS = ('LOG_ROTATE_DAYS', '7')
    LOG_BACKUP_COUNT = ('LOG_BACKUP_COUNT', '1')

    # AI Agent
    AGENT_DEBUG = ('AGENT_DEBUG', 'false')
    MOCK_CLI = ('MOCK_CLI', '')
    ANTHROPIC_MODEL = ('ANTHROPIC_MODEL', '')
    MAX_AGENT_CONCURRENCY = ('MAX_AGENT_CONCURRENCY', '2')
    ANTHROPIC_API_KEY = ('ANTHROPIC_API_KEY', '')
    MAX_REPEAT_TOOL_CALLS = ('VIBE_MAX_REPEAT_TOOL_CALLS', '6')
    # How long an AskUserQuestion may wait for an answer while its agent
    # holds a slot. Past it the agent is stopped and the task parks in
    # WAITING with the question; answering resumes it. 0 = wait forever.
    QUESTION_ANSWER_TIMEOUT_S = ('VIBE_QUESTION_ANSWER_TIMEOUT_S', '600')
    # The same bound for a plan waiting for review: past it the agent
    # stops and frees its slot, the task stays PLANNED with its plan, and
    # Confirm resumes the session to execute. 0 = wait forever.
    PLAN_REVIEW_TIMEOUT_S = ('VIBE_PLAN_REVIEW_TIMEOUT_S', '600')
    # How often WAITING tasks are checked (deadline, email match, a
    # parent whose children all ended). Tests lower it to watch a
    # deadline pass on a real server.
    WAITING_CHECK_INTERVAL_S = ('VIBE_WAITING_CHECK_INTERVAL_S', '900')

    # Turn lifecycle: how long a quiescent CLI process may linger
    # after its turn's result before stdin is closed to end it.
    # 0 = close at the result event (legacy behavior). The async
    # tier applies when background subagents were launched this
    # process (late notifications and NESTED spawns are invisible
    # to tracking and need the grace); the quiet tier otherwise.
    # HARD_IDLE closes a process that emits NO stream events at all
    # for that long, regardless of gates (0 = disabled). See
    # app/ai/claude_backend_turns.py.
    TURN_LINGER_S = ('VIBE_TURN_LINGER_S', '60')
    TURN_LINGER_QUIET_S = ('VIBE_TURN_LINGER_QUIET_S', '5')
    TURN_HARD_IDLE_S = ('VIBE_TURN_HARD_IDLE_S', '600')

    # Wall clock the turn hold may spend re-driving the agent before it
    # fails open with the open-work banner. Counted from the FIRST
    # re-drive, alongside (not instead of) the attempt cap in
    # app/ai/claude_backend_utils.py. Exists because five attempts at
    # 100-150s/turn outlast any budget a caller allows a run, so the
    # hold could consume the whole clock and have the run killed while
    # holding a finished deliverable. 0 = attempts only.
    # See app/ai/turn_hold_budget.py.
    TURN_HOLD_BUDGET_S = ('VIBE_TURN_HOLD_BUDGET_S', '300')

    # Hard bound on one parked-wait episode: a turn whose accepted result
    # was held because background work it launched was still tracked may
    # stay parked only this long. Liveness is verified on every park tick
    # from the CLI's own task records; this ceiling releases whatever
    # remains unverified and settles the parked result. 0 = no ceiling.
    # See app/ai/claude_backend_turns.py (parked work).
    PARKED_WORK_MAX_S = ('VIBE_PARKED_WORK_MAX_S', '1800')

    # Browser lifecycle: terminate a store's browser (main/aux/web)
    # when no active task is bound to it AND its CDP mux has been
    # idle this long (0 = never). TAB_CAP bounds how many tabs one
    # client (task) may keep open — the oldest is closed beyond it
    # (0 = unbounded). See app/browser/idle_sweep.py.
    BROWSER_IDLE_S = ('VIBE_BROWSER_IDLE_S', '300')
    TAB_CAP = ('VIBE_TAB_CAP', '12')

    # Parallel worker slots per task on a store's (or the web) browser.
    # `browser-use --worker N` hands the caller its OWN daemon AND its
    # own CDP mux client, so a subagent driving the browser at the same
    # time as its parent gets a separate tab instead of interleaving on
    # the parent's. The wrapper bakes this bound in at generation time
    # and validates N server-side; 0 disables the flag entirely.
    # See app/browser/wrapper.py and docs/browser.md § Parallel workers.
    BROWSER_WORKER_SLOTS = ('VIBE_BROWSER_WORKER_SLOTS', '3')

    # Circuit breaker on the dead-mux full-env relaunch in
    # BrowserManager.start_session: at most RELAUNCH_MAX relaunches per
    # store within RELAUNCH_WINDOW_S, after which the start fails with
    # an actionable error instead of restarting forever (0 = unbounded).
    # A wedged Ziniao client otherwise turns every browser-use call
    # into another stop/start cycle. See app/browser/manager.py.
    BROWSER_RELAUNCH_MAX = ('VIBE_BROWSER_RELAUNCH_MAX', '3')
    BROWSER_RELAUNCH_WINDOW_S = ('VIBE_BROWSER_RELAUNCH_WINDOW_S', '600')

    # Hard ceiling on one store's browser launch. start_session holds a
    # GLOBAL lock (deliberate — it serializes Ziniao startBrowser so the
    # shared client isn't hammered concurrently), so an unbounded
    # per-store retry loop starves every OTHER store's launch. Cap it so
    # a broken store fails fast instead of taking the machine with it
    # (0 = unbounded). See app/browser/manager.py.
    BROWSER_START_TIMEOUT_S = ('VIBE_BROWSER_START_TIMEOUT_S', '180')

    # How long a caller may WAIT for the manager's global launch lock
    # before being told the subsystem is busy. Without a ceiling here a
    # wedged holder makes every later `POST /browser/start` hang with no
    # response at all — the observed failure was a 240 s curl returning
    # HTTP 000, which the agent can only read as "the machine is
    # broken". The wrapper's call caps it further (X-Vibe-Start-Budget:
    # its start phase must end under the agent's 120 s command ceiling)
    # so the caller gets a real 503 it can act on instead of a timeout,
    # and it stays shorter than BROWSER_START_TIMEOUT_S so a peer's
    # legitimate launch is reported as "busy, retry" rather than waited
    # out.
    BROWSER_LOCK_WAIT_S = ('VIBE_BROWSER_LOCK_WAIT_S', '60')

    # After a Ziniao start that timed out (two 120 s launches), automatic
    # callers get that failure back at once for this long instead of
    # starting another kill-and-launch round each — a fan-out or a
    # retrying agent would otherwise kill and relaunch the client over
    # and over (and close the Ziniao a user just opened by hand to fix a
    # login prompt). Store setup (a user clicking) is not held back.
    # 0 = no cooldown. See app/browser/ziniao_startup.py.
    ZINIAO_START_COOLDOWN_S = ('VIBE_ZINIAO_START_COOLDOWN_S', '180')

    # Sync
    KNOWLEDGE_REPO_URL = ('KNOWLEDGE_REPO_URL', '')
    SKILLS_REPO_URL = ('SKILLS_REPO_URL', '')

    # Provider presets sync (app/ai/provider_presets_sync.py): pull
    # app/ai/provider_presets.py from the project's main so a running
    # install sees new providers without a release. The URL defaults
    # to the raw.githubusercontent copy of that file. How OFTEN it is
    # pulled is not an env var — it is the `presets` row of the central
    # sync scheduler (app/sync/jobs.py).
    # Browser engine (app/browser/chromium_engine.py): at boot, install
    # the Chromium the running Playwright needs if it's missing (an
    # upgrade that bumped Playwright), and gate Chrome launches on it.
    # tests/conftest.py turns it off so no test boot runs a Playwright
    # subprocess or reaches a CDN.
    ENSURE_BROWSER_ENGINE = ('VIBE_ENSURE_BROWSER_ENGINE', 'true')

    PROVIDER_PRESETS_URL = ('PROVIDER_PRESETS_URL', '')
    # Where the OpenRouter preset's live model list comes from (default:
    # OpenRouter's public /api/v1/models, no key needed). tests/conftest.py
    # points it at a dead local port like every other outside service.
    # See app/ai/model_sources.py.
    OPENROUTER_MODELS_URL = (
        'VIBE_OPENROUTER_MODELS_URL',
        'https://openrouter.ai/api/v1/models?limit=1000',
    )
    # Where the vision_catalog sync reads app/vision_models.py from
    # (default: main on GitHub). See app/vision_catalog.py.
    VISION_CATALOG_URL = ('VISION_CATALOG_URL', '')
    # Where the model_pricing sync reads the models.dev catalog from
    # (default: https://models.dev/api.json). See app/ai/model_pricing.py.
    MODEL_PRICING_URL = ('MODEL_PRICING_URL', '')

    # Central sync scheduler (app/sync/scheduler.py) knobs.
    # GITHUB_MAIN_SYNC=off stops the scheduled pulls from the project's
    # public GitHub main (skills, knowledge, provider presets, vision
    # catalog) — for a dev checkout, a branch or CI, whose tree is ahead
    # of main. EXTERNAL_SYNC=off stops scheduled calls to any other
    # outside host (models.dev, kie.ai, the ads service) — for CI tests.
    # Mail polling and the daemon reaper have no switch.
    # CADENCE_OVERRIDE compresses named jobs to seconds
    # ('skills=20,presets=30') and JITTER=0 zeroes the per-install
    # stagger so a compressed cadence fires on the nose (tests).
    GITHUB_MAIN_SYNC = ('VIBE_GITHUB_MAIN_SYNC', 'on')
    EXTERNAL_SYNC = ('VIBE_EXTERNAL_SYNC', 'on')
    # Retired: the single kill switch the two above replaced. Nothing
    # reads it except a boot warning naming the replacements, so a
    # setting left over from an older install is not silently ignored.
    SYNC_DISABLED_RETIRED = ('VIBE_SYNC_DISABLED', '')
    SYNC_CADENCE_OVERRIDE = ('VIBE_SYNC_CADENCE_OVERRIDE', '')
    SYNC_JITTER = ('VIBE_SYNC_JITTER', '')
    # How long a task launch waits for an in-flight sync before
    # proceeding on the tree it has (the applies are atomic, so waiting
    # only buys freshness). 0 disables the wait entirely.
    SYNC_READY_TIMEOUT_S = ('VIBE_SYNC_READY_TIMEOUT_S', '60')

    # GitHub API base for the skills/knowledge commit probe. Split out
    # from the raw-content URLs so a test (or a self-hosted mirror) can
    # point the probe at a fake without touching what gets downloaded.
    GITHUB_API_BASE = ('VIBE_GITHUB_API_BASE', 'https://api.github.com')

    # The caching mirror in front of the project's GitHub/PyPI URLs
    # (app/upstream.py; empty = https://dl.vibe-sellers.com, 'off' =
    # read the origins directly). Tried first, the origin on failure.
    UPSTREAM_MIRROR = ('VIBE_SELLER_MIRROR', '')

    # The sources package downloads are timed between
    # (app/download_sources.py), comma-separated, the official one
    # first. Empty = the built-in list. A source the user exported
    # (UV_DEFAULT_INDEX, npm_config_registry, ...) is used alone.
    PYPI_INDEXES = ('VIBE_PYPI_INDEXES', '')
    NPM_REGISTRIES = ('VIBE_NPM_REGISTRIES', '')
    PYTHON_BUILD_MIRRORS = ('VIBE_PYTHON_BUILD_MIRRORS', '')

    # In-app auto-update (app/auto_update.py): background download of
    # the new release, applied when an admin clicks "restart and
    # update". Unset = on, except under pytest/CI where it stays off
    # unless explicitly set to 1 (same convention as telemetry).
    # '' is the default so the code can tell "unset" from an explicit
    # value — see auto_update.enabled().
    AUTO_UPDATE = ('VIBE_SELLER_AUTO_UPDATE', '')
    # Where the update check reads PyPI's JSON document (URL or local
    # path; empty = https://pypi.org/pypi/vibe-seller/json). The mock
    # hook for tests/CI, like VIBE_SELLER_RELEASES_URL is for the
    # Windows installer release source.
    PYPI_JSON_URL = ('VIBE_SELLER_PYPI_JSON_URL', '')
    # Where the "what's new" release notes are read from (URL or local
    # path; empty = the GitHub releases API). The mock hook matching
    # VIBE_SELLER_PYPI_JSON_URL — GitHub's unauthenticated rate limit
    # (60/hr per IP) otherwise silently blanks the merged notes on a
    # shared exit IP.
    GITHUB_RELEASES_URL = ('VIBE_SELLER_GITHUB_RELEASES_URL', '')

    def __init__(self, env_var: str, default: str) -> None:
        super().__init__()
        self.env_var = env_var
        self.default = default

    def __repr__(self) -> str:
        return self.env_var

    def get(self) -> str:
        """Return the env var value, or its default."""
        return os.environ.get(self.env_var, self.default)

    def get_bool(self) -> bool:
        """Return ``True`` if the env var is ``'true'`` or ``'1'``."""
        return self.get().lower() in ('true', '1')

    def get_int(self) -> int:
        """Return the env var as an int, or the default on failure."""
        try:
            return int(self.get())
        except ValueError:
            return int(self.default)

    def get_float(self) -> float:
        """Return the env var as a float, or the default on failure."""
        try:
            return float(self.get())
        except ValueError:
            return float(self.default)
