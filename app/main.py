import asyncio
from contextlib import asynccontextmanager
import logging
import os
import re

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import (
    ads_consent,
    ads_consent_tab,
    auto_update,
    telemetry,
    telemetry_mcp,
    upgrade_restart,
)
from app.agent_mcp import router as agent_mcp_router
from app.ai import profiles as ai_profiles
from app.ai.claude_backend_manager import agent_manager
from app.ai.context_window import upgrade_profiles_file
from app.ai.skill_gate_loader import preload_skill_gates
from app.api_token_scope import ApiTokenScopeMiddleware
from app.browser import chromium_engine
from app.browser.manager import browser_manager
from app.chat_channels.manager import chat_manager
from app.cli_integrations import gws_legacy, manager as cli_manager
from app.cli_integrations.login import login_manager as cli_login_manager
from app.config import (
    BACKEND_PORT,
    CORS_ORIGINS,
    FRONTEND_DIST,
    LOG_DIR,
)
from app.database import async_session, init_db
from app.env_options import Options
from app.interactive_only import InteractiveOnlyMiddleware
from app.logging_setup import build_file_handler
from app.models.app_settings import AppSettings
from app.models.schedule import Schedule
from app.models.store import Store
from app.models.task import Task
from app.models.user import User
from app.plugins import get_extension_context
from app.port_check import PortCheckMiddleware
from app.release_channel import channel_of
from app.rest_secret_guard import SecretGuardMiddleware
from app.routers.ads import router as ads_router
from app.routers.app_settings import router as app_settings_router
from app.routers.attachment_uploads import (
    router as attachment_uploads_router,
)
from app.routers.attachments import router as attachments_router
from app.routers.auth import router as auth_router
from app.routers.browser import router as browser_router
from app.routers.browser_vendors import router as browser_vendors_router
from app.routers.chat_bots import router as chat_bots_router
from app.routers.chat_channels import router as chat_channels_router
from app.routers.cli_integrations import router as cli_integrations_router
from app.routers.custom_mcp import router as custom_mcp_router
from app.routers.dida365_oauth import (
    refresh_token_if_needed as _refresh_dida365_token,
    router as dida365_oauth_router,
)
from app.routers.email_accounts import router as email_accounts_router
from app.routers.profiles import router as profiles_router
from app.routers.schedule_attachments import (
    router as schedule_attachments_router,
)
from app.routers.schedule_drafts import router as schedule_drafts_router
from app.routers.schedule_review import router as schedule_review_router
from app.routers.schedules import router as schedules_router
from app.routers.secrets import router as secrets_router
from app.routers.skill_uploads import router as skill_uploads_router
from app.routers.sse import router as sse_router
from app.routers.stores import router as stores_router
from app.routers.sync import router as sync_router
from app.routers.system import router as system_router
from app.routers.task_mailboxes import router as task_mailboxes_router
from app.routers.tasks import router as tasks_router
from app.routers.tasks_ad_declaration import (
    router as tasks_ad_declaration_router,
)
from app.routers.tasks_ad_tables import router as tasks_ad_tables_router
from app.routers.tasks_ads_workspaces import (
    router as tasks_ads_workspaces_router,
)
from app.routers.tasks_attention import router as tasks_attention_router
from app.routers.tasks_conversation import router as tasks_conversation_router
from app.routers.tasks_files import router as tasks_files_router
from app.routers.tasks_report_declaration import (
    router as tasks_report_declaration_router,
)
from app.routers.tasks_schedule_state import (
    router as tasks_schedule_state_router,
)
from app.routers.telemetry import router as telemetry_router
from app.routers.users import router as users_router
from app.routers.vision import router as vision_router
from app.routers.web_access_poll import router as web_access_poll_router
from app.routers.workspace import router as workspace_router
from app.routers.workspace_assistant import router as ws_assistant_router
from app.routers.ziniao_accounts import router as ziniao_accounts_router
from app.scheduler.cron import (
    rebuild_schedule_jobs,
    start_scheduler,
    stop_scheduler,
)
from app.scheduler.task_cleanup import boot_catchup as _task_cleanup_boot
from app.scheduler.task_queue import task_queue_scheduler
from app.sync import jobs as sync_jobs
from app.sync.migrate import migrate_legacy_state
from app.sync.scheduler import REASON_BOOT, sync_scheduler, timers_armed
from app.sync.state import clear_restart_flags
from app.task_finalize import stop_agents_for_shutdown
from app.telemetry_events import TelemetryEvent
from app.uploads import UploadBodyLimitMiddleware
from app.url_redact import install_log_redaction
from app.version import get_version
from app.workspace import ads_tables_migrate
from app.workspace.claude_memory_cleanup import purge_on_boot
from app.workspace.env_prepare import env_prepare
from app.workspace.knowledge_sync import knowledge_sync
from app.workspace.manager import workspace_manager
from app.workspace.skills_sync import skills_sync

log_file = LOG_DIR / f'backend_{BACKEND_PORT}.log'

_log_level = getattr(logging, Options.LOG_LEVEL.get().upper(), logging.INFO)
logging.basicConfig(
    level=_log_level,
    format='%(asctime)s %(name)s %(levelname)s %(message)s',
    handlers=[
        # Bounded: DEBUG level (--dev) grew this to 5 GB unrotated.
        build_file_handler(log_file),
        logging.StreamHandler(),
    ],
)
# httpx logs every request URL at INFO, and a URL can carry a key
# (webhook ?key=, an MCP server's ?mcp_token=).
install_log_redaction()


logger = logging.getLogger(__name__)


async def _apply_persisted_concurrency() -> None:
    """Read max_agent_concurrency from DB and apply to backend."""
    try:
        async with async_session() as db:
            row = await db.get(AppSettings, 'max_agent_concurrency')
            if row:
                val = max(1, min(10, int(row.value)))
                agent_manager.set_max_concurrent(val)
    except Exception:
        logger.debug('No persisted concurrency setting', exc_info=True)


async def _apply_persisted_telemetry_flag() -> None:
    """Sync the cached telemetry opt-out flag from AppSettings."""
    try:
        async with async_session() as db:
            row = await db.get(AppSettings, telemetry.SETTINGS_KEY)
            disabled = bool(row and row.value == 'false')
            telemetry.set_db_disabled(disabled)
    except Exception:
        logger.debug('No persisted telemetry flag', exc_info=True)


async def _apply_persisted_browser_headless() -> None:
    """Project ``browser_headless`` setting onto BROWSER_USE_HEADLESS env.

    The setting drives two distinct code paths:
      * The Playwright Chrome backend (`app/browser/chrome.py`) reads the
        ``headless`` value injected by ``BrowserManager`` directly from
        the DB.
      * The browser-use CLI — used for ``-aux`` sessions on Ziniao
        stores, which bypass the CDP proxy — spawns its OWN Chrome and
        honours the ``BROWSER_USE_HEADLESS`` env var. Children (agent
        subprocesses → wrapper → browser-use) inherit this server
        process's environment, so exporting it here covers both paths.
    """
    try:
        async with async_session() as db:
            row = await db.get(AppSettings, 'browser_headless')
            headless = bool(row and row.value == 'true')
        os.environ['BROWSER_USE_HEADLESS'] = 'true' if headless else 'false'
    except Exception:
        logger.debug('No persisted browser_headless setting', exc_info=True)


async def _ads_auth_boot() -> None:
    """One ads store sync at boot, as a tick would make it.

    Skipped where the ads job does not tick (its source switched off) and,
    by the job's own precondition, on an installation not registered with
    the ads service. A failure is the job's to log; boot goes on.
    """
    job = sync_scheduler.jobs.get(sync_jobs.ADS_AUTH_JOB)
    if job is None or not timers_armed(job):
        return
    try:
        await sync_scheduler.trigger(sync_jobs.ADS_AUTH_JOB, reason=REASON_BOOT)
    except Exception:
        logger.info('boot ads store sync failed', exc_info=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    # Load plugins (OSS builtin + any externally-installed plugin wheels)
    # before
    # anything reads gates / browser backends / skill sources. Idempotent
    # — module-load route wiring may have triggered it already.
    plugin_ctx = get_extension_context()
    # Apply persisted concurrency setting (overrides env default)
    await _apply_persisted_concurrency()
    await _apply_persisted_telemetry_flag()
    await _apply_persisted_browser_headless()
    telemetry.init()
    # Periodic roll-up of /api/mcp usage counters (app/telemetry_mcp.py).
    mcp_usage_flush_task = asyncio.create_task(telemetry_mcp.usage_flush_loop())
    # Every non-Claude profile carries its context window before any
    # task (or a task resumed after this restart) launches with it:
    # without one Claude Code never compacts a [1m] model and the
    # task dies at the provider's limit (app/ai/context_window.py).
    # A failed upgrade leaves the file as it was and must not keep the
    # server down: the profiles still load, unfilled.
    try:
        await asyncio.to_thread(
            upgrade_profiles_file, ai_profiles.PROFILES_PATH
        )
    except Exception:
        logger.exception('context window upgrade of profiles failed')
    # Mark any DB sessions left as 'running' from a prior
    # server instance as idle — in-memory state is fresh.
    await browser_manager.cleanup_stale_sessions()
    start_scheduler()
    await rebuild_schedule_jobs()
    await _refresh_dida365_token()
    await task_queue_scheduler.start()
    # Workspace init at boot: dirs/symlinks + one-shot store-data
    # layout migration (old run artifacts → store-data/<YYYY-MM>/).
    # create_venv=False: a cold `uv venv` + tool bootstrap can take
    # minutes and must NOT block /api/health (it was hanging server
    # startup past the boot health-check window). The venv is built in
    # the background below; agent runs await it via their own
    # ensure_init() before launching, so nothing runs without it.
    await workspace_manager.ensure_init(create_venv=False)
    # Agents run with Claude Code auto-memory off; drop what earlier
    # releases left so nothing can read it back (claude_memory_cleanup).
    await purge_on_boot()
    # Drop half-built sync trees BEFORE anything copies the skills tree
    # (skills_sync._staging_root): a sync interrupted by a crash must not
    # leave a staging dir behind for the next task workspace to pick up.
    skills_sync.sweep_staging()
    knowledge_sync.sweep_staging()
    # A catalog run moves the old catalog aside while it rebuilds; a
    # server stopped mid-run would leave every task without one.
    restored = knowledge_sync.restore_orphaned_catalogs()
    if restored:
        logger.info('Restored catalogs after an interrupted run: %s', restored)
    # The earlier Google Workspace switch (a personal gws) is retired
    # before any task copies the skills tree.
    async with async_session() as db:
        await gws_legacy.migrate(db)
    # An enabled workplace CLI's umbrella carries this release's rules
    # for the agent (re-authorize, never sign in), even when its CLI
    # version — what the daily update compares — did not move.
    await cli_manager.refresh_umbrellas()
    # Sync built-in knowledge + skills from package (local, no network).
    # The venv → bootstrap → skill-dep chain (EnvPrepare) is kicked as
    # ONE background task below — cold network installs must not delay
    # /api/health past CI/user boot windows.
    await knowledge_sync.fetch()
    await skills_sync.fetch()
    # Load skill-bundled exit gates ONCE from the just-synced tree. Gates
    # never hot-reload — a restart is the only way to pick up changed gate
    # code, so synced (possibly remote) Python can't inject into a running
    # server. See app/ai/skill_gate_loader.py.
    preload_skill_gates()
    # THIS restart is the one that picked the gates up, so whatever a
    # previous run flagged as "needs restart" has just been served.
    await clear_restart_flags()
    # Bring any pre-scheduler bookkeeping across BEFORE the jobs are
    # registered: the first run's timing is computed from the imported
    # ``last_ok_at``, so importing later would make an upgraded install
    # re-poll immediately. Idempotent — see app/sync/migrate.py.
    await migrate_legacy_state()
    # Every periodic remote sync lives on one scheduler now
    # (app/sync/jobs.py). Registered after the local sync above so the
    # first remote tick cannot race the boot-time copy.
    await sync_jobs.register_jobs(sync_scheduler)
    # The ONE background environment chain: venv → pip/uv bootstrap →
    # skill deps, lightest first. Replaces the two racing tasks (the
    # deferred dep install that no-op'd on a fresh install because the
    # venv did not exist yet, plus the bare venv build) and retries on
    # its sync-job cadence while anything is unfinished.
    env_prepare_task = asyncio.create_task(env_prepare.run_once())
    # One-shot: drop ignored runtime paths (the app DB above all) from the
    # workspace history. Can take minutes on a large history, so never
    # awaited here; a marker in .git makes every later boot a no-op.
    # Cancelled and drained at shutdown with the rest: cancelling kills the
    # git child (ignored_paths._git), and filter-branch moves refs only at
    # its very end, so an interrupted rewrite simply runs again next boot.
    history_task = asyncio.create_task(
        workspace_manager.purge_ignored_history()
    )
    # One-shot: fold the legacy per-campaign ad files into the store's
    # three tables and delete them (app.workspace.ads_tables_migrate).
    # Also in the background — it can walk thousands of files on a
    # long-lived install — under the same per-store locks as the sync,
    # and a root marker makes every later boot O(1).
    ads_tables_task = asyncio.create_task(
        asyncio.to_thread(ads_tables_migrate.run_if_needed)
    )
    # A machine that is off at 03:30 never runs the daily task cleanup
    # (the in-memory scheduler has no catch-up). A few minutes after
    # boot, in the background, one run is made up if the last one is
    # over 24 h ago (app/scheduler/task_cleanup.py).
    task_cleanup_task = asyncio.create_task(_task_cleanup_boot())
    # The ads workspace entry mirrors the service's last answer, held in
    # memory only (app/ads_workspace_state.py): one store sync at boot,
    # so a restart does not hide it until the next daily run.
    ads_boot_task = asyncio.create_task(_ads_auth_boot())
    # Consents a person started before a restart are still waited for
    # (app/ads_consent.py): the page shows the outcome without a click.
    await ads_consent.resume_all()
    # Enrich app_started with rough install scale.
    try:
        async with async_session() as db_counts:
            store_count = (
                await db_counts.execute(select(func.count(Store.id)))
            ).scalar() or 0
            task_count = (
                await db_counts.execute(select(func.count(Task.id)))
            ).scalar() or 0
            schedule_count = (
                await db_counts.execute(
                    select(func.count(Schedule.id)).where(
                        Schedule.is_active.is_(True)
                    )
                )
            ).scalar() or 0
            user_count = (
                await db_counts.execute(select(func.count(User.id)))
            ).scalar() or 0
        props = {
            'store_count': store_count,
            'total_task_count': task_count,
            'active_schedule_count': schedule_count,
            'user_count': user_count,
        }
    except Exception:
        props = {}
    # base_properties() (app_version, os, …) is merged in by send().
    telemetry.send(TelemetryEvent.APP_STARTED, props)
    telemetry.set_person_properties({
        'app_version': telemetry.APP_VERSION,
        'release_channel': channel_of(telemetry.APP_VERSION),
    })
    # The daemon reaper runs on its sync job (every 5 min) and once at
    # boot — the only run that gets reason=boot: orphans from a crashed
    # server should not have to wait a cadence to be cleaned up.
    try:
        await sync_scheduler.trigger(sync_jobs.REAPER_JOB, reason=REASON_BOOT)
    except Exception:
        logger.warning('boot daemon reap failed', exc_info=True)
    # The ads skill bundle and the AI provider-preset catalog are kept
    # fresh by their sync jobs (app/sync/jobs.py) instead of a boot
    # task each: a job that has never run fires at once, and the ads
    # skill also runs the moment it can matter (routers/ads.py triggers
    # it when a store becomes authorized).
    # Install the Chromium the running Playwright needs if it's missing —
    # an upgrade that bumped Playwright leaves Chrome stores without it,
    # and only this (new) process can know. Background, never awaited;
    # Chrome launches meanwhile fail fast with a clear "downloading"
    # error. Off under tests (VIBE_ENSURE_BROWSER_ENGINE).
    chromium_engine.start_background_check()
    # Start any plugin-registered background services (e.g. a customer
    # alerting/monitoring service). Core ships none, so this is a no-op
    # in an OSS-only install. A done-callback surfaces a crashing service
    # (otherwise the exception sits unretrieved on the task until the
    # shutdown await, effectively swallowed).

    def _log_service_done(name):
        def _cb(task: asyncio.Task) -> None:
            if task.cancelled():
                return
            exc = task.exception()
            if exc is not None:
                logger.error('Plugin service %r crashed', name, exc_info=exc)

        return _cb

    service_tasks = []
    for svc_name, factory in plugin_ctx.services:
        logger.info('Starting plugin service: %s', svc_name)
        svc_task = asyncio.create_task(factory())
        svc_task.add_done_callback(_log_service_done(svc_name))
        service_tasks.append(svc_task)
    # Restart onto an upgraded install once idle (app/upgrade_restart.py).
    upgrade_task = asyncio.create_task(
        upgrade_restart.watch(task_queue_scheduler, agent_manager)
    )
    # Background download of the new release (app/auto_update.py):
    # first check ~60 s after boot, then every 6 h; exits at once when
    # this install can't update itself (unsupported shape or switched
    # off).
    auto_update_task = asyncio.create_task(auto_update.watch())
    # Apply a ready pip update by itself once the machine is idle
    # (app/update_idle.py); one check a minute, and it never interrupts
    # a task.
    idle_apply_task = asyncio.create_task(
        auto_update.idle_watch(task_queue_scheduler, agent_manager)
    )
    await chat_manager.start()
    yield
    # Before anything its agent sessions use goes away.
    await chat_manager.stop()
    # Cancel background tasks
    for t in [
        mcp_usage_flush_task,
        env_prepare_task,
        history_task,
        ads_tables_task,
        task_cleanup_task,
        ads_boot_task,
        upgrade_task,
        auto_update_task,
        idle_apply_task,
        *service_tasks,
    ]:
        if not t.done():
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass
    await ads_consent.stop_all()
    await ads_consent_tab.close_all()
    # Kills an in-flight `playwright install` child.
    await chromium_engine.stop()
    # A workplace-CLI login waiting for a scan must not outlive us.
    await cli_login_manager.shutdown()
    await task_queue_scheduler.stop()
    stop_scheduler()
    # In-flight sync runs are OUR asyncio tasks, not APScheduler's —
    # shutdown(wait=False) leaves them running. Cancel + await them so
    # a graceful stop never leaves a sync writing into a torn-down
    # server (that is what surfaces as "Task was destroyed but it is
    # pending!").
    await sync_scheduler.drain()
    # Reap running task agents so a graceful (SIGTERM) shutdown never
    # orphans a `claude -p` subtree — an orphan keeps calling
    # `browser/start` on the next server and thrashes the shared Ziniao
    # client. (stop.sh SIGTERMs first to reach this path; it also kills
    # any leftover agents as a -9 fallback.)
    try:
        await stop_agents_for_shutdown()
    except Exception as e:
        logger.warning('stop_all during shutdown failed: %s', e)
    telemetry_mcp.flush_mcp_usage()
    telemetry.shutdown()
    # Last: a shutdown requested by the upgrade watcher comes back as the
    # new version (same PID, argv, env). A no-op for any other shutdown.
    upgrade_restart.reexec_if_requested()


app = FastAPI(title='Vibe Seller', version=get_version(), lifespan=lifespan)

# Order matters. add_middleware inserts at the front of the list, so
# the LAST one registered is the OUTERMOST. CORS must wrap the body
# limit: a 413 emitted outside CORS reaches a cross-origin caller as
# an opaque network error rather than a readable status. The REST
# secret guard is added FIRST so it ends up INNERMOST — closest to the
# routes — and its 400 (a masked secret refused on the way in) flows
# out through the body limit and CORS like any other readable error.
# Registered before anything parses bodies: it rewrites the request
# `receive` channel before FastAPI's JSON parser runs, and masks
# stored secrets out of JSON responses for EVERY caller
# (app/rest_secret_guard.py).
# The token SCOPE guard sits just outside it (added second): the
# credential/user-management routes it refuses (403) are answered
# before their bodies are parsed at all (app/api_token_scope.py).
# Its sibling refuses EVERY machine credential on the few routes only a
# person at the web UI may call (app/interactive_only.py).
app.add_middleware(SecretGuardMiddleware)
app.add_middleware(ApiTokenScopeMiddleware)
app.add_middleware(InteractiveOnlyMiddleware)
app.add_middleware(UploadBodyLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(CORS_ORIGINS),
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)
# Outermost: logs one ERROR if this server is not on the port it hands
# its agents (app/port_check.py). Never blocks a request.
app.add_middleware(PortCheckMiddleware, configured_port=BACKEND_PORT)


# Routers
app.include_router(auth_router)
app.include_router(ads_router)
app.include_router(app_settings_router)
app.include_router(users_router)
app.include_router(stores_router)
app.include_router(sync_router)
# Before tasks_router: GET /api/tasks/attention must not be captured by
# GET /api/tasks/{task_id}.
app.include_router(tasks_attention_router)
app.include_router(tasks_router)
app.include_router(tasks_conversation_router)
app.include_router(tasks_ad_declaration_router)
app.include_router(tasks_ad_tables_router)
app.include_router(tasks_ads_workspaces_router)
app.include_router(tasks_files_router)
app.include_router(tasks_report_declaration_router)
app.include_router(tasks_schedule_state_router)
app.include_router(task_mailboxes_router)
app.include_router(telemetry_router)
app.include_router(browser_router)
app.include_router(sse_router)
app.include_router(secrets_router)
app.include_router(attachments_router)
app.include_router(workspace_router)
app.include_router(skill_uploads_router)
app.include_router(attachment_uploads_router)
app.include_router(schedule_attachments_router)
# Before schedules_router: GET /api/schedules/attention must not be
# captured by GET /api/schedules/{schedule_id}.
app.include_router(schedule_review_router)
app.include_router(schedules_router)
app.include_router(schedule_drafts_router)
app.include_router(ziniao_accounts_router)
app.include_router(browser_vendors_router)
app.include_router(email_accounts_router)
app.include_router(profiles_router)
app.include_router(dida365_oauth_router)
app.include_router(ws_assistant_router)
app.include_router(chat_bots_router)
app.include_router(chat_channels_router)
app.include_router(web_access_poll_router)
app.include_router(cli_integrations_router)
app.include_router(custom_mcp_router)
app.include_router(system_router)
app.include_router(vision_router)
# Hosted MCP endpoint for external agents (see app/agent_mcp/). Mounted
# AFTER the REST routers so /api/mcp is matched by its own route and
# never by the SPA fallback.
app.include_router(agent_mcp_router)


@app.get('/api/health')
async def health():
    return {'status': 'ok', 'version': get_version()}


@app.get('/api/version')
async def version():
    """The running server's version — used by the UI footer and the
    Windows updater (to tell whether a newer release is available, and
    to confirm an upgrade actually took effect).

    ``pending_version`` is set while the server waits for running task
    agents to finish before restarting onto a newer install."""
    return {
        'version': get_version(),
        'pending_version': upgrade_restart.pending_version(),
    }


# Plugin wiring: mount any plugin-registered backend routers + frontend
# bundle routes BEFORE the catch-all static mount (else the SPA mount
# shadows them). Done at module load so route order is deterministic.
# OSS-only installs register none of these, so this is inert.
def _wire_plugins(fastapi_app: FastAPI) -> None:
    ctx = get_extension_context()
    for router, prefix in ctx.routers:
        if prefix:
            fastapi_app.include_router(router, prefix=prefix)
        else:
            fastapi_app.include_router(router)
    for route, handler, _early in ctx.frontend_bundles:
        fastapi_app.add_api_route(route, handler, methods=['GET'])


_wire_plugins(app)


@app.middleware('http')
async def _revalidate_plugin_bundles(request, call_next):
    """Plugin JS lives at fixed, unhashed routes: keep it cached but
    revalidated, so a plugin upgrade is not hidden behind the browser's
    heuristic cache. A handler's own Cache-Control wins."""
    response = await call_next(request)
    if request.url.path in _plugin_bundle_paths():
        response.headers.setdefault('Cache-Control', 'no-cache')
    return response


def _plugin_bundle_paths() -> set[str]:
    return {r for r, _h, _e in get_extension_context().frontend_bundles}


@app.get('/api/plugins')
async def list_plugins():
    """List active plugins' frontend bundles for the dashboard loader.

    The OSS React shell fetches this and dynamically loads each
    ``js_extension_path``; ``requires_early_init`` plugins resolve before
    the app makes API calls. Returns ``[]`` in an OSS-only install (no
    frontend plugins) — the contract is live, the payload is empty.
    """
    ctx = get_extension_context()
    return [
        {'js_extension_path': route, 'requires_early_init': early}
        for route, _handler, early in ctx.frontend_bundles
    ]


_IMMUTABLE = 'public, max-age=31536000, immutable'
# What Vite emits under assets/: ``<name>-<hash>.<ext>`` (JS, CSS, chunks,
# fonts, images). Anything under assets/ NOT shaped like this is treated
# as mutable.
_HASHED_ASSET = re.compile(r'^assets/.+-[A-Za-z0-9_-]{8,}\.[A-Za-z0-9]+$')


def url_form(path: str) -> str:
    """StaticFiles hands ``get_response`` an OS path — backslashes on
    Windows. Every ``assets/`` / ``api/`` check is on the URL form."""
    return path.replace('\\', '/')


def cache_control_for(url_path: str) -> str:
    """Cache policy for one served frontend file, in one place, so an
    upgrade always reaches the UI:

    - A hashed build asset (``assets/index-<hash>.js``) never changes
      under its name, so it is cached for good — a new release ships NEW
      names, which is the invalidation.
    - Anything else (the HTML shell that NAMES those assets, icons, any
      unhashed file) gets ``no-cache``: the browser keeps its copy but
      revalidates by ETag on every load — a cheap 304 while unchanged,
      the new bytes the moment it changes. With neither header a browser
      caches by Last-Modified (~10% of the file's age), keeps booting the
      OLD shell after an upgrade, and runs the old frontend against the
      new API (a stale update dialog, seen on a freshly reinstalled
      Windows box).
    """
    if _HASHED_ASSET.match(url_path):
        return _IMMUTABLE
    return 'no-cache'


class SPAStaticFiles(StaticFiles):
    """Static files with a client-side-routing (history API) fallback.

    The frontend is a single-page app with real path URLs (``/settings``,
    ``/tasks/<id>``, …) that exist only in the browser router. A hard
    load of such a path (refresh, bookmark, deep-link) reaches the server
    as ``GET /settings`` — there is no such file, so plain StaticFiles
    404s. This is the standard SPA fallback: any unmatched, non-``/api``
    path serves ``index.html`` so the app boots and its router renders
    the route. Not migration scaffolding — the permanent counterpart of
    path-based client routing.
    """

    async def get_response(self, path, scope):
        url_path = url_form(path)
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            # A missing build asset is a real 404, never the HTML shell:
            # the shell served under a .js URL would be cached as one.
            if exc.status_code == 404 and not url_path.startswith((
                'api/',
                'assets/',
            )):
                response = await super().get_response('index.html', scope)
                url_path = 'index.html'
            else:
                raise
        response.headers['Cache-Control'] = cache_control_for(url_path)
        return response


# Serve frontend static files (after API routes)
if FRONTEND_DIST.exists():
    app.mount(
        '/',
        SPAStaticFiles(directory=str(FRONTEND_DIST), html=True),
        name='static',
    )
