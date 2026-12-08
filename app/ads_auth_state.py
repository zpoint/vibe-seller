"""Where a store's Amazon Ads authorization stands, in one place.

Amazon ends an advertiser's consent 365 days after it was given (tokens
issued on or after 2026-07-30), and refuses it earlier when the
advertiser revokes it. The ads service records both and reports them on
every store row (``authorized_at``, ``expires_at``, ``lapsed``); this
module turns those rows into the one state everything here shows — the
settings table, the bar at the top of the app, the note in an ad task:

* ``ok`` — authorized, more than :data:`EXPIRING_DAYS` days left (or no
  end at all);
* ``expiring`` — authorized, ending within :data:`EXPIRING_DAYS` days;
* ``expired`` / ``revoked`` — Amazon no longer honours it; the store's
  ad tasks run in the browser until a person authorizes it again;
* ``None`` — never authorized (or unbound).

A store's marketplaces usually share one consent. When they do not, the
earliest end speaks for the store: that is when its advertising first
stops working through the API.
"""

from __future__ import annotations

from datetime import UTC, datetime
import math
from typing import Any

#: How long before the end the store starts asking to be renewed.
EXPIRING_DAYS = 60

OK = 'ok'
EXPIRING = 'expiring'
EXPIRED = 'expired'
REVOKED = 'revoked'
#: States a person has to act on.
NEEDS_RENEWAL = (EXPIRED, REVOKED, EXPIRING)


def _parse(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _earliest(values) -> str | None:
    dated = [(d, v) for v in values if (d := _parse(v)) is not None]
    return min(dated)[1] if dated else None


def record(store, rows: list[dict]) -> None:
    """Write what the service says about *store*'s authorization.

    *rows* are the service's rows for this store (one per marketplace).
    """
    live = [r for r in rows if r.get('authorized') and r.get('store_key')]
    lapsed = [r for r in rows if isinstance(r.get('lapsed'), dict)]
    if live:
        store.ads_authorized_at = _earliest(
            r.get('authorized_at') for r in live
        )
        store.ads_expires_at = _earliest(r.get('expires_at') for r in live)
        store.ads_lapse_reason = None
        store.ads_lapsed_at = None
    elif lapsed:
        reasons = {r['lapsed'].get('reason') for r in lapsed}
        store.ads_authorized_at = _earliest(
            r.get('authorized_at') for r in lapsed
        )
        store.ads_expires_at = _earliest(r.get('expires_at') for r in lapsed)
        store.ads_lapse_reason = EXPIRED if EXPIRED in reasons else REVOKED
        store.ads_lapsed_at = (
            max((r['lapsed'].get('at') or '' for r in lapsed), default=None)
            or None
        )
    else:
        store.ads_authorized_at = None
        store.ads_expires_at = None
        store.ads_lapse_reason = None
        store.ads_lapsed_at = None


def of(store, now: datetime | None = None) -> dict:
    """The store's state and the dates that explain it."""
    now = now or datetime.now(UTC)
    ends = _parse(store.ads_expires_at)
    days_left = (
        max(0, math.ceil((ends - now).total_seconds() / 86400))
        if ends is not None
        else None
    )
    if store.ads_lapse_reason in (EXPIRED, REVOKED):
        state = store.ads_lapse_reason
    elif not store.ads_authorized:
        state = None
    elif ends is not None and ends <= now:
        # Ended on this clock before the service said so.
        state = EXPIRED
    elif days_left is not None and days_left <= EXPIRING_DAYS:
        state = EXPIRING
    else:
        state = OK
    return {
        'state': state,
        'authorized_at': store.ads_authorized_at,
        'expires_at': store.ads_expires_at,
        'days_left': days_left,
        'lapsed_at': store.ads_lapsed_at,
    }


def attention(stores, now: datetime | None = None) -> list[dict]:
    """Stores a person has to renew, the most urgent first.

    Lapsed ones first (they already run in the browser), then the ones
    ending soonest.
    """
    items = []
    for store in stores:
        info = of(store, now)
        if info['state'] not in NEEDS_RENEWAL:
            continue
        items.append({
            'store_id': store.id,
            'name': store.name,
            'state': info['state'],
            'days_left': info['days_left'],
            'expires_at': info['expires_at'],
        })
    order = {EXPIRED: 0, REVOKED: 0, EXPIRING: 1}
    items.sort(
        key=lambda i: (
            order[i['state']],
            i['days_left'] if i['days_left'] is not None else 0,
            i['name'],
        )
    )
    return items
