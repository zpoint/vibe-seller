"""Reading the ads service's word on our stores, with what follows from it.

Every path that refreshes the stores — the settings panel, the watcher
that waits for a consent to finish (app/ads_consent.py), the daily job —
goes through :func:`refresh`, so each one also records a newly bound
store, brings the ads skill along when a store became authorized, and
tells open pages that something changed. A path that skipped any of that
would leave the top bar or a task's routing behind the truth.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import logging

from sqlalchemy import select

from app import (
    ads_answer_state,
    ads_auth_state,
    ads_client,
    ads_skill,
    ads_workspace_state,
    telemetry,
)
from app.database import async_session
from app.events.bus import event_bus
from app.models.store import Store
from app.sync.scheduler import REASON_EVENT, sync_scheduler
from app.telemetry_events import TelemetryEvent

logger = logging.getLogger(__name__)

#: The SSE event an open page re-reads the stores on.
CHANGED_EVENT = 'ads_auth'


def _snapshot(stores) -> dict[str, tuple]:
    return {
        s.id: (
            bool(s.ads_authorized),
            s.ads_expires_at,
            s.ads_lapse_reason,
        )
        for s in stores
    }


async def refresh(db, *, skill_on_any_authorized: bool = False) -> list[dict]:
    """Upload/read the stores and record what the service said.

    The ads skill is brought along when a store became authorized. The
    settings panel's own sync keeps its long-standing rule — any
    authorized store answers with a refresh (*skill_on_any_authorized*)
    — while the watcher and the daily job, which look far more often,
    ask only when one newly did.

    Raises:
        ads_client.AdsServiceError: the service could not be reached or
            refused the call.
    """
    stores = (await db.execute(select(Store))).scalars().all()
    before = _snapshot(stores)
    workspace_before = ads_workspace_state.available()
    try:
        rows = await ads_client.sync_stores(db)
    except ads_client.AdsServiceError:
        # No answer: the workspace follows the service, so it hides.
        if ads_workspace_state.record(None):
            await event_bus.emit(CHANGED_EVENT, {'result': 'changed'})
        raise
    workspace_changed = ads_workspace_state.available() != workspace_before
    stores = (await db.execute(select(Store))).scalars().all()
    after = _snapshot(stores)
    newly_bound = [
        s.id
        for s in stores
        if s.ads_authorized and not before.get(s.id, (False,))[0]
    ]
    for store_id in newly_bound:
        telemetry.send(TelemetryEvent.ADS_STORE_BOUND, {'store_id': store_id})
    if newly_bound or (
        skill_on_any_authorized and any(r.get('authorized') for r in rows)
    ):
        # An authorized store wants the current skill now, not at the
        # next scheduled run. The refresh itself is the ads_skill sync
        # job; this is just its event trigger.
        try:
            await sync_scheduler.trigger(
                ads_skill.JOB_NAME, reason=REASON_EVENT, force=True
            )
        except Exception:
            logger.warning(
                'ads skill refresh after authorization failed',
                exc_info=True,
            )
    if after != before or workspace_changed:
        await event_bus.emit(CHANGED_EVENT, {'result': 'changed'})
    return rows


def auth_summary(stores) -> dict[str, dict]:
    """Each store's authorization state, keyed by its id."""
    return {s.id: ads_auth_state.of(s) for s in stores}


#: The read an answer's changed ``X-Stores-State`` started, while it runs.
_pending: dict[str, asyncio.Task | None] = {'task': None}


async def _refresh_on_its_own() -> None:
    try:
        async with async_session() as db:
            await refresh(db)
    except ads_client.AdsServiceError as exc:
        # The next answer that still differs asks again.
        logger.warning('ads stores re-read failed: %s', exc)


def _refresh_soon() -> None:
    """Read the stores again, off the call that noticed — once at a time.

    Any answer from the service can say the stores changed (a lapse it
    found, a renewal); the call that carried it is the agent's or the
    page's and must not wait for the re-read.
    """
    running = _pending['task']
    if running is not None and not running.done():
        return
    _pending['task'] = asyncio.get_running_loop().create_task(
        _refresh_on_its_own()
    )


async def settle(db) -> None:
    """Bring the stores up to date now, for a caller that must know.

    The relay of an agent's call that the service refused uses this to
    answer with the store's state as it is now. A re-read already
    running is awaited rather than doubled.
    """
    running = _pending['task']
    if running is not None and not running.done():
        await running
        return
    try:
        await refresh(db)
    except ads_client.AdsServiceError as exc:
        logger.warning('ads stores re-read failed: %s', exc)


async def record_lapse(db, store: Store) -> None:
    """The service just refused *store*'s authorization: stop using it.

    Recorded here at once, from the typed refusal itself, before any
    re-read: the store is no longer authorized (its ad tasks go through
    the browser), it reads lapsed (the top bar and Settings ask for a
    re-authorization) and open pages hear it. The re-read that follows
    (:func:`settle`) brings the service's own reason and dates; until it
    lands, a refused grant reads revoked.
    """
    if (
        store.ads_lapse_reason
        in (
            ads_auth_state.EXPIRED,
            ads_auth_state.REVOKED,
        )
        and not store.ads_authorized
    ):
        return
    store.ads_authorized = False
    store.ads_lapse_reason = ads_auth_state.REVOKED
    store.ads_lapsed_at = datetime.now(UTC).isoformat()
    await db.commit()
    await event_bus.emit(CHANGED_EVENT, {'result': 'changed'})


ads_answer_state.on_stale(_refresh_soon)
