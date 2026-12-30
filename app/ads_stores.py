"""Reading the ads service's word on our stores, with what follows from it.

Every path that refreshes the stores — the settings panel, the watcher
that waits for a consent to finish (app/ads_consent.py), the daily job —
goes through :func:`refresh`, so each one also records a newly bound
store, brings the ads skill along when a store became authorized, and
tells open pages that something changed. A path that skipped any of that
would leave the top bar or a task's routing behind the truth.
"""

from __future__ import annotations

from datetime import UTC, datetime
import logging

from sqlalchemy import select

from app import (
    ads_auth_state,
    ads_client,
    ads_served,
    ads_skill,
    ads_workspace_state,
    telemetry,
)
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
            s.ads_skills,
        )
        for s in stores
    }


#: What follows the workspace switch: the system schedule that starts
#: approved ad changes. ``app/ads_plan_tasks.py`` registers it, because
#: the schedule sits above the scheduler, which this module is under.
_follow_workspace = None


def follow_workspace(follower) -> None:
    global _follow_workspace
    _follow_workspace = follower


async def set_workspace(db, on: bool, *, lang: str | None = None) -> None:
    """Turn the ads workspace on or off for this install.

    On needs the service: the stores are synced with the switch on, so
    the first task already has the served texts, and a service that
    cannot be reached (or cannot do it) leaves the switch off. Off always
    works; the service hears it now or at the next sync.

    Raises:
        ads_client.AdsServiceError: it could not be turned on.
    """
    was = await ads_workspace_state.enabled(db)
    await ads_workspace_state.set_enabled(db, on)
    await db.commit()
    try:
        await refresh(db, lang=lang)
        if on and not await ads_served.actions(db):
            raise ads_client.AdsServiceError(
                'The ads service this installation is bound to does not '
                'offer the ads workspace yet.'
            )
    except ads_client.AdsServiceError as exc:
        if on:
            await ads_workspace_state.set_enabled(db, was)
            await db.commit()
            raise
        logger.warning('ads workspace turned off; service not told: %s', exc)
    if _follow_workspace is not None:
        await _follow_workspace(db, on)
    await event_bus.emit(CHANGED_EVENT, {'result': 'changed'})


async def refresh(
    db, *, skill_on_any_authorized: bool = False, lang: str | None = None
) -> list[dict]:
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
    rows = await ads_client.sync_stores(db, **({'lang': lang} if lang else {}))
    stores = (await db.execute(select(Store))).scalars().all()
    after = _snapshot(stores)
    newly_bound = [
        s.id
        for s in stores
        if s.ads_authorized and not before.get(s.id, (False,))[0]
    ]
    for store_id in newly_bound:
        telemetry.send(TelemetryEvent.ADS_STORE_BOUND, {'store_id': store_id})
    # A store the service newly serves a skill wants it now too (its
    # own agent's mode uses the same one).
    newly_served = [
        s.id
        for s in stores
        if s.ads_skills and not before.get(s.id, (None,) * 4)[3]
    ]
    if (
        newly_bound
        or newly_served
        or (skill_on_any_authorized and any(r.get('authorized') for r in rows))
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
    if after != before:
        await event_bus.emit(CHANGED_EVENT, {'result': 'changed'})
    return rows


def auth_summary(stores) -> dict[str, dict]:
    """Each store's authorization state, keyed by its id."""
    return {s.id: ads_auth_state.of(s) for s in stores}


async def settle(db) -> None:
    """Read the stores again now, for a caller that must know.

    The relay of an agent's call refused for a dead grant uses this to
    bring in the service's own reason and dates. A failed read leaves
    what was recorded; the daily re-read tries again.
    """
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
