import logging
import os
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import telemetry
from app.ai.claude_backend_manager import agent_manager
from app.auth import get_current_user, is_auth_required
from app.browser.manager import kill_aux_daemons
from app.database import get_db
from app.env_options import Options
from app.events.bus import event_bus
from app.models.app_settings import AppSettings
from app.models.user import User
from app.scheduler.task_cleanup import (
    DEFAULT_TASK_RETENTION_DAYS,
    TASK_RETENTION_KEY,
)
from app.telemetry_events import TelemetryEvent
from app.uploads import MAX_UPLOAD_SIZE
from app.utils.timezone import get_server_timezone

logger = logging.getLogger(__name__)

router = APIRouter(prefix='/api/settings', tags=['settings'])

# Broadcast after a setting is saved so every open page re-reads what
# the setting gates (the SSE type has the same name).
SETTINGS_CHANGED_EVENT = 'settings_changed'

# Keys that can be read/written via the generic GET/PUT /api/settings.
ALLOWED_KEYS = {
    'auth_required',
    'browser_headless',
    'max_agent_concurrency',
    'default_schedule_timezone',
    'telemetry_enabled',
    'skills_auto_sync_enabled',
    TASK_RETENTION_KEY,
}

# Default for skills_auto_sync_enabled when the row is missing. The
# auto-sync is on by default; users opt out via Settings → General to
# pin the locally-bundled skills version and stop the 24h GitHub poll
# that runs before each task (see app.workspace.skills_sync).
SKILLS_AUTO_SYNC_DEFAULT = 'true'

MAX_CONCURRENCY_LIMIT = 10


def _bucket_setting_value(key: str, value: str):
    """Turn a setting value into a privacy-safe summary for telemetry."""
    if key in {
        'auth_required',
        'telemetry_enabled',
        'browser_headless',
        'skills_auto_sync_enabled',
    }:
        return value == 'true'
    if key == 'max_agent_concurrency':
        try:
            return int(value)
        except (ValueError, TypeError):
            return None
    if key == 'default_schedule_timezone':
        return telemetry.tz_continent_bucket(value)
    if key == TASK_RETENTION_KEY:
        try:
            return telemetry.retention_days_bucket(int(value))
        except (ValueError, TypeError):
            return None
    return None


# 0 keeps tasks forever (run data is still cleaned, see
# app/scheduler/run_data_cleanup.py); 3650 (10y) is the upper bound the
# UI offers, plenty for users who effectively want to keep forever.
MAX_TASK_RETENTION_DAYS = 3650


@router.get('')
async def get_settings(db: AsyncSession = Depends(get_db)):
    """Return app settings. Public when auth is off."""
    auth_on = await is_auth_required(db)
    if auth_on:
        # When auth is on, only return to authenticated users
        # (but we can't use Depends here for conditional auth,
        # so we just return settings publicly — they're not
        # sensitive. The PUT is admin-gated.)
        pass

    result = await db.execute(
        select(AppSettings).where(AppSettings.key.in_(ALLOWED_KEYS))
    )
    settings: dict[str, str] = {s.key: s.value for s in result.scalars()}
    # Return env-var default for concurrency if not in DB
    if 'max_agent_concurrency' not in settings:
        settings['max_agent_concurrency'] = Options.MAX_AGENT_CONCURRENCY.get()
    # Return server's local timezone as the default when unset
    if 'default_schedule_timezone' not in settings:
        settings['default_schedule_timezone'] = get_server_timezone()
    if TASK_RETENTION_KEY not in settings:
        settings[TASK_RETENTION_KEY] = str(DEFAULT_TASK_RETENTION_DAYS)
    if 'telemetry_enabled' not in settings:
        settings['telemetry_enabled'] = 'true'
    if 'browser_headless' not in settings:
        # Default: visible (false). Flip to 'true' in Settings → General
        # for server/headless environments.
        settings['browser_headless'] = 'false'
    if 'skills_auto_sync_enabled' not in settings:
        settings['skills_auto_sync_enabled'] = SKILLS_AUTO_SYNC_DEFAULT
    # The browser follows the backend: when the backend is not sending
    # (env opt-out, CI, pytest, or the user's switch), the frontend must
    # not init PostHog either — a CI job that forgot the env var would
    # otherwise ship Playwright sessions as installs.
    if not telemetry.is_enabled():
        settings['telemetry_enabled'] = 'false'
    # Server capability, not a stored setting — same shape as
    # max_agent_concurrency above. The upload dialog derives both its
    # hint text and its "too large" message from this, so the number
    # lives in app/uploads.py and nowhere else.
    settings['max_upload_size'] = str(MAX_UPLOAD_SIZE)
    install_id = telemetry.install_id()
    if install_id:
        settings['install_id'] = install_id
    return settings


@router.put('')
async def update_settings(
    body: dict,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update app settings. Admin only."""
    if current_user.role != 'admin':
        raise HTTPException(status_code=403, detail='Admin access required')

    # Keys that store boolean values — normalize to 'true'/'false'
    bool_keys = {
        'auth_required',
        'telemetry_enabled',
        'browser_headless',
        'skills_auto_sync_enabled',
    }
    int_keys = {'max_agent_concurrency', TASK_RETENTION_KEY}
    # (key, lo, hi) — clamp ranges per int key.
    int_ranges: dict[str, tuple[int, int]] = {
        'max_agent_concurrency': (1, MAX_CONCURRENCY_LIMIT),
        TASK_RETENTION_KEY: (0, MAX_TASK_RETENTION_DAYS),
    }
    tz_keys = {'default_schedule_timezone'}
    accepted_ints: dict[str, int] = {}

    accepted_settings: dict[str, str] = {}
    for key, value in body.items():
        if key not in ALLOWED_KEYS:
            continue
        # Normalize booleans
        if key in bool_keys:
            value = (
                'true'
                if str(value).strip().lower() in ('true', '1')
                else 'false'
            )
        elif key in int_keys:
            try:
                int_val = int(value)
            except (ValueError, TypeError):
                continue
            lo, hi = int_ranges[key]
            int_val = max(lo, min(hi, int_val))
            accepted_ints[key] = int_val
            value = str(int_val)
        elif key in tz_keys:
            tz = str(value)
            try:
                ZoneInfo(tz)
            except Exception:
                raise HTTPException(
                    status_code=400,
                    detail=f'Invalid timezone: {tz}',
                )
            value = tz
        else:
            value = str(value)
        accepted_settings[key] = value
        existing = await db.get(AppSettings, key)
        if existing:
            existing.value = value
        else:
            db.add(AppSettings(key=key, value=value))

    await db.commit()

    # Live-update agent concurrency if successfully validated
    if 'max_agent_concurrency' in accepted_ints:
        agent_manager.set_max_concurrent(accepted_ints['max_agent_concurrency'])

    # Update the telemetry opt-out cache BEFORE firing setting_changed
    # so a re-enable transition (false → true) actually emits — without
    # this, ``send`` no-ops on the very event recording the toggle.
    if 'telemetry_enabled' in accepted_settings:
        row = await db.get(AppSettings, 'telemetry_enabled')
        telemetry.set_db_disabled(bool(row and row.value == 'false'))
        # Every open page re-reads what the switch gates: the web-access
        # poll hides at once instead of waiting for its next request.
        await event_bus.emit(
            SETTINGS_CHANGED_EVENT,
            {
                'key': 'telemetry_enabled',
                'value': accepted_settings['telemetry_enabled'],
            },
        )

    # Project browser_headless onto BROWSER_USE_HEADLESS env so the
    # next agent / browser-use subprocess inherits the new value
    # without requiring a server restart. See main.py
    # `_apply_persisted_browser_headless` for the full story.
    if 'browser_headless' in body:
        row = await db.get(AppSettings, 'browser_headless')
        os.environ['BROWSER_USE_HEADLESS'] = (
            'true' if row and row.value == 'true' else 'false'
        )
        # Kill aux daemons so the next agent call respawns one with
        # the new wrapper flags (--headed). The UI warns the user
        # before this fires.
        try:
            await kill_aux_daemons()
        except Exception:
            logger.exception('kill_aux_daemons failed')

    # Telemetry — one event per accepted setting, with bucketed value.
    for key, value in accepted_settings.items():
        try:
            telemetry.send(
                TelemetryEvent.SETTING_CHANGED,
                {'key': key, 'to_value': _bucket_setting_value(key, value)},
            )
        except Exception:
            pass

    return {'ok': True}
