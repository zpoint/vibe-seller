import asyncio
from datetime import UTC, datetime
import logging
from pathlib import Path

from sqlalchemy import update
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app import knowledge_contract, schema_cleanup
from app.config import (
    AI_BOT_USER_ID,
    DATABASE_URL,
    DEFAULT_USER_ID,
    VIBE_SELLER_DIR,
)
from app.env_options import Options
from app.models import _all_models as _all_models  # register all models
from app.models.app_settings import AppSettings
from app.models.base import Base
from app.models.schedule import Schedule
from app.models.schedule_constants import (
    SYSTEM_ADS_PLANS_ID,
    SYSTEM_CATALOG_SYNC_ID,
    PhaseMode,
    StalenessCheck,
)
from app.models.user import User
from app.password import hash_password
from app.schedule_review_migration import migrate_forced_plan_schedules
from app.store_platforms import migrate_defaulted_platforms
from app.store_slugs import SlugAssignment, migrate_store_slugs
from app.subtask_results import children_fingerprint
from app.wait_reason_migration import code_legacy_wait_reasons

logger = logging.getLogger(__name__)

# No cap on open connections (``max_overflow=-1``; five stay pooled). A
# request's session keeps its connection from the sign-in lookup until
# the response is sent, so under a cap, requests that were slow for any
# reason (a remote service, a client being started) took every
# connection and all the others waited behind them. A SQLite connection
# is a file handle: there is nothing to ration.
engine = create_async_engine(DATABASE_URL, echo=False, max_overflow=-1)
async_session = async_sessionmaker(
    engine, class_=AsyncSession, expire_on_commit=False
)


#: Columns a model no longer maps, dropped on boot. A column the ORM
#: stops writing must leave the table too: an installation whose table
#: ``create_all`` made with that column NOT NULL and no default (any
#: fresh install of the release that added it) would otherwise refuse
#: every INSERT after upgrading — ``NOT NULL constraint failed``. Each
#: entry is ``(table, column)``; a column already gone is skipped, so
#: this is safe to run forever. SQLite >= 3.35 drops columns in place.
RETIRED_COLUMNS: tuple[tuple[str, str], ...] = (
    # Replaced by tasks.children_snapshot (sub-task summary hand-off).
    ('tasks', 'children_unreported'),
)


def _drop_retired_columns(conn) -> None:
    """Drop every :data:`RETIRED_COLUMNS` entry still on its table."""
    for table, column in RETIRED_COLUMNS:
        cols = {
            row[1]
            for row in conn.exec_driver_sql(
                f'PRAGMA table_info({table})'
            ).fetchall()
        }
        if column in cols:
            conn.exec_driver_sql(f'ALTER TABLE {table} DROP COLUMN {column}')
            logger.info('Dropped retired column %s.%s', table, column)


def _ensure_added_columns(conn) -> None:
    """Idempotently ADD columns introduced after a table first shipped.

    ``create_all`` creates missing tables but never ALTERs an existing
    one, so columns added to a model later don't appear on databases
    created before the column existed. vibe-seller has no alembic, so
    we run a tiny PRAGMA-guarded ALTER here on every boot. Each entry
    is ``(table, column, sqlite_type)`` and is skipped when the column
    is already present — safe to re-run forever.
    """
    added: list[tuple[str, str, str]] = [
        ('api_tokens', 'kind', 'TEXT'),
        ('chat_sessions', 'unsent', 'TEXT'),
        ('chat_sessions', 'history', 'TEXT'),
        ('chat_sessions', 'context_tokens', 'INTEGER'),
        ('chat_watches', 'reported_at', 'TEXT'),
        ('chat_watches', 'files_sent', 'TEXT'),
        ('chat_sessions', 'pending', 'TEXT'),
        ('schedules', 'finalize_description', 'TEXT'),
        # Backfilled below — see _backfill_finalize_enabled_at.
        ('schedules', 'finalize_enabled_at', 'TEXT'),
        ('tasks', 'is_finalize', 'BOOLEAN NOT NULL DEFAULT 0'),
        ('schedules', 'fanout_serial', 'BOOLEAN NOT NULL DEFAULT 0'),
        # Plan review (app/plan_states.py): a proposal awaiting the
        # owner's approval, and their requested changes.
        ('schedules', 'proposed_plan', 'TEXT'),
        ('schedules', 'plan_feedback', 'TEXT'),
        ('schedules', 'plan_error_code', 'VARCHAR(32)'),
        # Backfill: these shipped on the model but were never
        # added here, so any DB created before each one landed is
        # still missing the column. Harmless to re-run; the PRAGMA
        # guard skips every DB that already has them.
        ('tasks', 'plan_mode', 'BOOLEAN NOT NULL DEFAULT 0'),
        ('tasks', 'is_plan_only', 'BOOLEAN NOT NULL DEFAULT 0'),
        ('tasks', 'plan_version', 'INTEGER'),
        ('tasks', 'plan_approved_at', 'TEXT'),
        # Outcome model: submission is retained separately from the
        # accepted deliverable, and streamed prose no longer shares a
        # column with it. See app/task_outcome.py.
        ('tasks', 'accepted_result', 'TEXT'),
        ('tasks', 'submitted_result', 'TEXT'),
        ('tasks', 'review_gaps', 'TEXT'),
        ('tasks', 'submission_count', 'INTEGER NOT NULL DEFAULT 0'),
        ('tasks', 'transcript_tail', 'TEXT'),
        # User pref: re-pin owned schedules on default-profile change.
        ('users', 'sync_profile_to_schedules', 'BOOLEAN NOT NULL DEFAULT 0'),
        # Settings → Remote Control's one-time web-access interest poll.
        ('users', 'web_access_poll_answer', 'TEXT'),
        # The UI language the user's page last reported. See
        # app/user_language.py.
        ('users', 'ui_language', 'TEXT'),
        # What a store can actually produce (FBA / ads / FBN), as opposed
        # to where it sells. See app/deliverables/manifest.py.
        ('stores', 'capabilities', "TEXT NOT NULL DEFAULT '{}'"),
        # Binding to an external Amazon Ads service. See app/ads_client.py.
        ('stores', 'ads_store_keys', "TEXT NOT NULL DEFAULT '{}'"),
        ('stores', 'ads_authorized', 'BOOLEAN NOT NULL DEFAULT 0'),
        # The authorization's life, as the ads service reports it. See
        # app/ads_auth_state.py.
        ('stores', 'ads_authorized_at', 'TEXT'),
        ('stores', 'ads_expires_at', 'TEXT'),
        ('stores', 'ads_lapse_reason', 'TEXT'),
        ('stores', 'ads_lapsed_at', 'TEXT'),
        # When a system schedule's fire last ran its check (one that may
        # start no task). See app/ads_plan_tasks.py.
        ('schedules', 'last_checked_at', 'TEXT'),
        # What the ads service serves for the store. See
        # app/ads_served.py.
        ('stores', 'ads_skills', 'TEXT'),
        ('stores', 'ads_label', 'TEXT'),
        ('stores', 'ads_mode_note', 'TEXT'),
        # The stored folder name. Filled — and made unique — right after
        # this by app/store_slugs.migrate_store_slugs.
        ('stores', 'slug', 'TEXT'),
        # Chat bots grew from WeCom-only to four platforms. The table
        # keeps its original name (`wecom_bots`) — see
        # app/models/chat_bot.py — so the platform of every existing row
        # is backfilled as 'wecom' by the column default, and `secret`
        # (DingTalk 加签 / Feishu 签名校验) starts out NULL.
        ('wecom_bots', 'platform', "TEXT NOT NULL DEFAULT 'wecom'"),
        ('wecom_bots', 'secret', 'TEXT'),
        # Keyword security (DingTalk 自定义关键词 / Feishu 关键词):
        # the server appends it to outgoing messages that lack it.
        ('wecom_bots', 'keyword', 'TEXT'),
        # WHICH security setting a bot relies on ('sign'/'keyword'/'ip'
        # list, see app/notifiers/base.resolve_security). Nullable and
        # deliberately NOT backfilled to 'none': a row that predates it
        # genuinely has no recorded setting, and inventing one would
        # claim the user chose IP-whitelisting where they may just have
        # left the fields blank. The read path derives the mode from
        # the stored fields instead (app/routers/chat_bots.py).
        ('wecom_bots', 'security_mode', 'TEXT'),
        # Custom MCP servers: the display name people typed (「西柚MCP」),
        # apart from the ASCII key tool names are built from.
        ('custom_mcp_servers', 'label', 'TEXT'),
        # Servers signed in to with a browser (app/custom_mcp_signin.py).
        ('custom_mcp_servers', 'oauth_enc', 'TEXT'),
        (
            'custom_mcp_servers',
            'oauth_expired',
            'BOOLEAN NOT NULL DEFAULT 0',
        ),
        ('tasks', 'source', 'TEXT'),
        ('schedules', 'source_task_id', 'TEXT'),
        ('tasks', 'cost_usd', 'REAL'),
        ('tasks', 'input_tokens', 'INTEGER'),
        ('tasks', 'output_tokens', 'INTEGER'),
        ('tasks', 'num_turns', 'INTEGER'),
        # Live usage meter (app/ai/usage_meter.py).
        ('tasks', 'cache_read_tokens', 'INTEGER'),
        ('tasks', 'cache_write_tokens', 'INTEGER'),
        ('tasks', 'context_tokens', 'INTEGER'),
        ('tasks', 'context_window', 'INTEGER'),
        ('tasks', 'image_session_id', 'TEXT'),
        ('tasks', 'usage_model', 'TEXT'),
        ('tasks', 'cost_basis', 'TEXT'),
        ('tasks', 'retry_count', 'INTEGER NOT NULL DEFAULT 0'),
        ('tasks', 'paused_seconds', 'INTEGER NOT NULL DEFAULT 0'),
        ('tasks', 'paused_since', 'TEXT'),
        # Outcomes a parent's agent was last handed for its sub-tasks
        # (app.task_children.children_snapshot).
        ('tasks', 'children_snapshot', 'TEXT'),
        # Per-mailbox send permission. Mailboxes that predate it come out
        # ON, so upgrading changes nothing; the user turns sending off
        # per mailbox under Settings → Email. Enforced in
        # app/email/sender.py.
        ('email_accounts', 'allow_send', 'BOOLEAN NOT NULL DEFAULT 1'),
        # The last sync's outcome, read by app/email/access.py: no error
        # (and no time yet) until the next sync records one.
        ('email_accounts', 'sync_error', 'TEXT'),
        ('email_accounts', 'synced_at', 'TEXT'),
        # The answer route marks 'service' on an answer the agent's
        # service credential gave (app/models/task_message.py).
        ('task_messages', 'actor', 'TEXT'),
    ]
    new_columns = set()
    for table, column, sqltype in added:
        cols = {
            row[1]
            for row in conn.exec_driver_sql(
                f'PRAGMA table_info({table})'
            ).fetchall()
        }
        if column not in cols:
            conn.exec_driver_sql(
                f'ALTER TABLE {table} ADD COLUMN {column} {sqltype}'
            )
            new_columns.add((table, column))
    if ('tasks', 'plan_approved_at') in new_columns:
        _backfill_plan_approved_at(conn)
    _drop_retired_columns(conn)
    _backfill_finalize_enabled_at(conn)
    backfill_schedule_day(conn)
    _backfill_children_snapshot(conn)
    migrate_defaulted_platforms(conn)


def _backfill_plan_approved_at(conn) -> None:
    """Record the approval of plans copied from a schedule.

    ``plan_version`` is set only by that copy. A fire the user sent a
    message to may hold a revision nobody approved, so it is left out
    (one that already ran counts by ``started_at``). Runs once, when the
    column is added.
    """
    conn.exec_driver_sql(
        'UPDATE tasks SET plan_approved_at = updated_at '
        'WHERE plan IS NOT NULL AND plan_version IS NOT NULL '
        'AND schedule_id IS NOT NULL AND is_plan_only = 0 '
        'AND NOT EXISTS (SELECT 1 FROM task_messages m '
        "WHERE m.task_id = tasks.id AND m.role = 'user')"
    )


def _backfill_children_snapshot(conn) -> None:
    """Give pre-upgrade completed parents their sub-task fingerprint.

    A parent completed before ``children_snapshot`` existed was past
    its summary — its agent had already written the final answer. Left
    NULL, a later follow-up or retry run would read its sub-tasks'
    outcomes as never delivered and queue a second summary turn.
    Fingerprint the sub-tasks such a parent ended with. Rows not yet
    past the summary (waiting, queued, running) stay NULL, so a summary
    it is still owed runs as before.
    """
    parents = conn.exec_driver_sql(
        "SELECT id FROM tasks WHERE status = 'completed' "
        'AND children_snapshot IS NULL'
    ).fetchall()
    for (task_id,) in parents:
        kids = conn.exec_driver_sql(
            'SELECT id, status, title, result, error, created_at '
            'FROM tasks WHERE parent_task_id = ?',
            (task_id,),
        ).fetchall()
        if not kids or any(
            kid[1] not in ('completed', 'failed') for kid in kids
        ):
            continue
        conn.exec_driver_sql(
            'UPDATE tasks SET children_snapshot = ? WHERE id = ?',
            (children_fingerprint(kids), task_id),
        )


def backfill_schedule_day(conn) -> None:
    """Give a weekly/monthly schedule written without a day the day the
    UI has always shown for it: 1 (Monday / the 1st).

    The day used to be optional over the API and MCP, and such a
    schedule fired EVERY DAY while its card read "weekly, Monday" (the
    UI's fallback). Writes now require the day and the trigger builder
    refuses one without it (``app.schedule_timing``), so a row left
    without one would never fire again; the day the owner was shown is
    the honest one to keep. Runs on every boot, and only ever touches
    rows a client too old to send the day wrote.
    """
    conn.exec_driver_sql(
        'UPDATE schedules SET schedule_day = 1 '
        "WHERE schedule_type IN ('weekly', 'monthly') "
        'AND schedule_day IS NULL'
    )


def _backfill_finalize_enabled_at(conn) -> None:
    """Arm existing finalize schedules as of NOW, not as of forever.

    A schedule that already had a ``finalize_description`` before the
    column existed is legitimately finalizing its batches, and must keep
    doing so. But it has no record of WHEN that started, and the honest
    reading of "unknown" here is "from this upgrade onward": every batch
    that finished before now already completed without a finalize step,
    so none of them is owed one. Stamping the upgrade instant keeps
    working schedules working while making the retroactive sweep — ten
    finalize tasks over month-old batches from one PUT — unreachable.

    Runs on every boot and is self-limiting: it only touches rows that
    have a finalize prompt and no stamp, which after the first boot is
    only rows whose prompt was written by a client too old to stamp it.
    """
    conn.exec_driver_sql(
        'UPDATE schedules SET finalize_enabled_at = ? '
        'WHERE finalize_enabled_at IS NULL '
        'AND finalize_description IS NOT NULL '
        "AND TRIM(finalize_description) != ''",
        (datetime.now(UTC).isoformat(),),
    )


async def upgrade_schema(db_engine, home: Path) -> list[SlugAssignment]:
    """Bring a database written by any earlier version up to this one.

    Creates missing tables, adds missing columns, drops the ones this
    version no longer has (app/schema_cleanup.py — after carrying the
    old email watermarks over), then gives every store from an older
    version the folder name (slug) it always had — before anything
    reads a store's folder (app/store_slugs.py). Idempotent; returns the
    slugs it had to assign (none once migrated).
    """
    async with db_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_added_columns)
        legacy_email = await conn.run_sync(
            schema_cleanup.read_legacy_email_watermarks
        )
    if legacy_email:
        await asyncio.to_thread(
            schema_cleanup.seed_email_sync_state, legacy_email
        )
    async with db_engine.begin() as conn:
        await conn.run_sync(schema_cleanup.drop_legacy_schema)
    await asyncio.to_thread(schema_cleanup.remove_screenshots_dir, home)
    return await migrate_store_slugs(db_engine, home)


async def enable_wal() -> None:
    """Let readers proceed while a write commits (stored in the file).

    In SQLite's default rollback journal a commit locks readers out, and
    one that outlasts the 5s busy wait answers a plain page load with
    ``database is locked``.
    """
    async with engine.connect() as conn:
        await conn.exec_driver_sql('PRAGMA journal_mode=WAL')


async def init_db():
    await enable_wal()
    await upgrade_schema(engine, VIBE_SELLER_DIR)

    async with async_session() as session:
        # ── Seed app settings (first boot only) ──
        auth_setting = await session.get(AppSettings, 'auth_required')
        if not auth_setting:
            session.add(
                AppSettings(
                    key='auth_required',
                    value='true'
                    if Options.AUTH_REQUIRED.get_bool()
                    else 'false',
                )
            )

        # Default headless = false: agent browsers show on the desktop
        # so users see activity. Flip to true in Settings → General
        # for server/headless environments.
        headless_setting = await session.get(AppSettings, 'browser_headless')
        if not headless_setting:
            session.add(AppSettings(key='browser_headless', value='false'))

        # ── Seed admin user ──
        admin_creds_set = await session.get(
            AppSettings, 'admin_credentials_set'
        )
        force_reset = Options.FORCE_ADMIN_RESET.get_bool()

        existing_admin = await session.get(User, DEFAULT_USER_ID)
        if not existing_admin:
            # First boot — create from env
            session.add(
                User(
                    id=DEFAULT_USER_ID,
                    username=Options.ADMIN_USERNAME.get().lower(),
                    email=Options.ADMIN_EMAIL.get(),
                    password_hash=hash_password(Options.ADMIN_PASSWORD.get()),
                    role='admin',
                )
            )
        elif not admin_creds_set or force_reset:
            # Env vars still apply (never set by user, or force
            # reset requested)
            existing_admin.username = Options.ADMIN_USERNAME.get().lower()
            existing_admin.email = Options.ADMIN_EMAIL.get()
            existing_admin.password_hash = hash_password(
                Options.ADMIN_PASSWORD.get()
            )
            existing_admin.role = 'admin'
            # Clear flag on force reset so user can set again
            if force_reset and admin_creds_set:
                await session.delete(admin_creds_set)
        # If admin_credentials_set and no force_reset: don't touch

        # ── Seed AI bot user ──
        existing_bot = await session.get(User, AI_BOT_USER_ID)
        if not existing_bot:
            session.add(
                User(
                    id=AI_BOT_USER_ID,
                    username='ai_bot',
                    email='ai@vibe-seller.local',
                    password_hash='disabled',
                    role='ai_bot',
                )
            )

        await session.commit()

    # ── Plan review became opt-in: convert forced-plan schedules once ──
    async with async_session() as session:
        await migrate_forced_plan_schedules(session)
        # Waiting tasks parked before reason codes (app/wait_reason_migration).
        await code_legacy_wait_reasons(session)

    # ── Seed system schedules (separate transaction) ──
    async with async_session() as session:
        catalog_sched = await session.get(
            Schedule,
            SYSTEM_CATALOG_SYNC_ID,
        )
        if not catalog_sched:
            # Fresh install — seed with all catalog-specific flags.
            session.add(
                Schedule(
                    id=SYSTEM_CATALOG_SYNC_ID,
                    title='Update Knowledge Catalogs',
                    description=(
                        'Regenerate knowledge catalogs in two '
                        'phases: L2 (global knowledge/) then '
                        'L3 (per-store). '
                        'Each level accumulates entries from '
                        'the level below. Old catalogs have '
                        'been removed — you MUST write new ones.'
                    ),
                    schedule_type='days',
                    schedule_time='03:00',
                    is_active=True,
                    plan_mode=False,
                    ai_profile_id='default',
                    is_system=True,
                    phase_mode=PhaseMode.TWO_PHASE,
                    staleness_check=StalenessCheck.CATALOG,
                    created_by=AI_BOT_USER_ID,
                )
            )
            await session.commit()
        # A system schedule always runs. One an older version let the
        # user pause runs again from this boot on (the job is registered
        # by rebuild_schedule_jobs, which reads is_active).
        # The ads workspace's schedule follows the workspace instead
        # (app/ads_plan_schedule.py): off while the workspace is off.
        await session.execute(
            update(Schedule)
            .where(
                Schedule.is_system.is_(True),
                Schedule.is_active.is_(False),
                Schedule.id != SYSTEM_ADS_PLANS_ID,
            )
            .values(is_active=True, updated_at=datetime.now(UTC).isoformat())
        )
        await session.commit()
        # Where this install's knowledge stands (app/knowledge_contract):
        # a fresh install has nothing from an older harness to clean; an
        # install that existed before the floor did owes one cleanup.
        if await session.get(AppSettings, knowledge_contract.FLOOR_KEY) is None:
            session.add(
                AppSettings(
                    key=knowledge_contract.FLOOR_KEY,
                    value=str(
                        knowledge_contract.KNOWLEDGE_CONTRACT
                        if not catalog_sched
                        else 1
                    ),
                )
            )
            await session.commit()


async def get_db():
    async with async_session() as session:
        yield session
