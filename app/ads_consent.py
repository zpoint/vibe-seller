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
and the watcher resumes at startup for those not yet expired.

**A failed look proves nothing.** The service unreachable, the network
down: the watcher looks again at the next tick until the link expires.

**One watcher for every waiting store.** A look reads the whole store
list, so one answers all of them: the service is asked once per tick
however many stores wait or links were minted. Each store is waited for
until its own latest link expires — as long as a person can still finish
the consent, the page must hear of it — and with no link left the
watcher ends. A deleted store is waited for no longer
(:func:`stop_waiting`): nobody is left to hear how its consent ended.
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

#: The latest link of every store waited for: what the watcher works
#: from. :data:`PENDING_KEY` is the copy a restart reads.
_live: dict[str, dict] = {}
_watcher: asyncio.Task | None = None
#: Set to have the watcher look now instead of at its next tick.
_poke = asyncio.Event()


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
    _live[store_id] = entry
    _ensure_watcher()


async def link(db, store_id: str) -> dict | None:
    """The store's link still waiting for consent, if it has one."""
    entry = (await _load(db)).get(store_id)
    if not entry or _parse(entry['expires_at']) <= _now():
        return None
    return entry


def poke(store_id: str) -> None:
    """Look now: something suggests the consent just finished."""
    if store_id in _live:
        _poke.set()


async def stop_waiting(store_id: str) -> None:
    """The store was deleted: let its link go, stored copy included."""
    entry = _live.get(store_id)
    if entry is not None:
        await _let_go(store_id, entry)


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
    _live.update(live)
    if _live:
        _ensure_watcher()


async def stop_all() -> None:
    """Stop watching; the stored links stay for the next start."""
    global _watcher
    task, _watcher = _watcher, None
    _live.clear()
    if task is None:
        return
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass


def _ensure_watcher() -> None:
    """Start the one watcher unless it is already running."""
    global _watcher, _poke
    if _watcher is None or _watcher.done():
        _poke = asyncio.Event()
        _watcher = asyncio.create_task(_watch(_poke))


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


async def _watch(poked: asyncio.Event) -> None:
    """Look every tick, or when poked, while any store is waited for.

    Only an answer or its link's end lets a stored link go. A
    cancellation (the server stopping) keeps them for the next start.
    """
    while True:
        now = _now()
        for store_id, entry in list(_live.items()):
            if _parse(entry['expires_at']) <= now:
                await _let_go(store_id, entry)
        # Nothing is awaited between this check and the return, so a
        # link minted meanwhile is either seen here or finds this
        # watcher done and starts the next.
        if not _live:
            return
        try:
            await asyncio.wait_for(poked.wait(), timeout=POLL_SECONDS)
        except TimeoutError:
            pass
        # The last store waited for was deleted during the wait. Like the
        # check above, nothing is awaited between this one and the return.
        if not _live:
            return
        # Cleared before the look: a poke during it means another look.
        poked.clear()
        # Also for a link that ended during the wait: its consent may
        # have finished in its last seconds.
        await _look()


async def _look() -> None:
    """Ask the service once and settle every store it answers for."""
    try:
        async with async_session() as db:
            rows = await ads_stores.refresh(db)
    except ads_client.AdsServiceError as exc:
        logger.info('consent watch: %s', exc)
        return
    except Exception:
        logger.warning('consent watch failed a look', exc_info=True)
        return
    for store_id, entry in list(_live.items()):
        result = outcome(rows, store_id, _parse(entry['minted_at']))
        if result:
            await event_bus.emit(
                ads_stores.CHANGED_EVENT,
                {'store_id': store_id, 'result': result},
            )
            await _let_go(store_id, entry)


async def _let_go(store_id: str, entry: dict) -> None:
    """Stop waiting on *entry* — unless a newer link replaced it."""
    if _live.get(store_id) is entry:
        del _live[store_id]
    await _forget(store_id, entry)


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
