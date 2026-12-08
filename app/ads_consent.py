"""Waiting for a consent to finish, so nobody has to say it did.

The consent finishes on the ads service's own domain and nothing calls
back here. The 「授权完成」 button asks the service once; this asks for
the person, in the background, from the moment a link is minted until
the service reports how that consent ended or the link expires — so the
settings page shows 已授权 when its owner comes back to it, the bar at
the top clears, and the store's ad tasks use the API, whether anyone
clicks or not.

**Only the service decides.** A consent counts as finished when the
service's row for the store carries a ``last_consent`` stamped after the
link was minted — the same rule the button uses. What a browser tab
showed (app/ads_consent_tab.py) only makes the next look come sooner.

**A restart loses nothing.** The links waiting for an answer are stored,
and the watchers resume at startup for those not yet expired.

**A failed look proves nothing.** The service unreachable, the network
down: the watcher looks again at the next tick until the link expires.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import json
import logging

from app import ads_client, ads_stores
from app.database import async_session
from app.events.bus import event_bus
from app.models.app_settings import AppSettings

logger = logging.getLogger(__name__)

#: AppSettings key holding ``{store_id: {url, minted_at, expires_at}}``.
PENDING_KEY = 'ads_pending_consents'
#: How often the service is asked while a consent is open.
POLL_SECONDS = 10.0

_watchers: dict[str, asyncio.Task] = {}
_pokes: dict[str, asyncio.Event] = {}


def _now() -> datetime:
    return datetime.now(UTC)


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


async def _load(db) -> dict[str, dict]:
    row = await db.get(AppSettings, PENDING_KEY)
    try:
        value = json.loads(row.value) if row else {}
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


async def _save(db, pending: dict[str, dict]) -> None:
    row = await db.get(AppSettings, PENDING_KEY)
    if row is None:
        db.add(AppSettings(key=PENDING_KEY, value=json.dumps(pending)))
    else:
        row.value = json.dumps(pending)
    await db.commit()


async def begin(db, store_id: str, url: str, expires_in: int) -> None:
    """Record a freshly minted link and start waiting for its consent."""
    minted = _now()
    entry = {
        'url': url,
        'minted_at': minted.isoformat(),
        'expires_at': (minted + timedelta(seconds=expires_in)).isoformat(),
    }
    pending = await _load(db)
    pending[store_id] = entry
    await _save(db, pending)
    _start(store_id, entry)


async def link(db, store_id: str) -> dict | None:
    """The store's link still waiting for consent, if it has one."""
    entry = (await _load(db)).get(store_id)
    if not entry or _parse(entry['expires_at']) <= _now():
        return None
    return entry


def poke(store_id: str) -> None:
    """Look now: something suggests the consent just finished."""
    event = _pokes.get(store_id)
    if event is not None:
        event.set()


async def resume_all() -> None:
    """At startup: keep waiting for every link that has not expired."""
    async with async_session() as db:
        pending = await _load(db)
        live = {
            store_id: entry
            for store_id, entry in pending.items()
            if _parse(entry['expires_at']) > _now()
        }
        if live != pending:
            await _save(db, live)
    for store_id, entry in live.items():
        _start(store_id, entry)


async def stop_all() -> None:
    for task in list(_watchers.values()):
        task.cancel()
    for task in list(_watchers.values()):
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
    _watchers.clear()
    _pokes.clear()


def _start(store_id: str, entry: dict) -> None:
    old = _watchers.pop(store_id, None)
    if old is not None and not old.done():
        old.cancel()
    _pokes[store_id] = asyncio.Event()
    _watchers[store_id] = asyncio.create_task(_watch(store_id, entry))


def outcome(rows: list[dict], store_id: str, minted_at: datetime) -> str | None:
    """How the consent of a link minted at *minted_at* ended, if it has.

    ``bound``, ``no_profiles`` or ``failed`` — the service's own word,
    stamped after the link existed. An earlier stamp is a previous
    attempt's and says nothing about this one.
    """
    for row in rows:
        if row.get('local_id') != store_id:
            continue
        consent = row.get('last_consent')
        if not isinstance(consent, dict):
            continue
        try:
            at = _parse(str(consent.get('at')))
        except ValueError:
            continue
        if at > minted_at and consent.get('result'):
            return str(consent['result'])
    return None


async def _watch(store_id: str, entry: dict) -> None:
    minted = _parse(entry['minted_at'])
    ends = _parse(entry['expires_at'])
    poked = _pokes[store_id]
    # Only an answer or the link's end lets the stored link go. A
    # cancellation (the server stopping) keeps it for the next start.
    settled = False
    try:
        while _now() < ends:
            try:
                await asyncio.wait_for(poked.wait(), timeout=POLL_SECONDS)
            except TimeoutError:
                pass
            poked.clear()
            try:
                async with async_session() as db:
                    rows = await ads_stores.refresh(db)
            except ads_client.AdsServiceError as exc:
                logger.info('consent watch for %s: %s', store_id, exc)
                continue
            except Exception:
                logger.warning(
                    'consent watch for %s failed a look',
                    store_id,
                    exc_info=True,
                )
                continue
            result = outcome(rows, store_id, minted)
            if result:
                await event_bus.emit(
                    ads_stores.CHANGED_EVENT,
                    {'store_id': store_id, 'result': result},
                )
                settled = True
                return
        settled = True
    finally:
        if settled:
            await _forget(store_id, entry)
        if _watchers.get(store_id) is asyncio.current_task():
            _watchers.pop(store_id, None)
            _pokes.pop(store_id, None)


async def _forget(store_id: str, entry: dict) -> None:
    """Drop the stored link — unless a newer one replaced it."""
    try:
        async with async_session() as db:
            pending = await _load(db)
            current = pending.get(store_id)
            if current and current.get('minted_at') == entry['minted_at']:
                del pending[store_id]
                await _save(db, pending)
    except Exception:
        logger.warning('could not forget consent link', exc_info=True)
