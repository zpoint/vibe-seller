"""Whether this install has the ads workspace turned on.

An admin's own switch in Settings → Integrations, off by default and
separate from the Ads API: it needs no authorized store. It is kept in
the database, so a restart or an ads service that cannot be reached
leaves it as the admin set it.
"""

from __future__ import annotations

from app.models.app_settings import AppSettings

KEY = 'ads_workspace_enabled'


async def enabled(session) -> bool:
    """Whether the ads workspace is turned on."""
    row = await session.get(AppSettings, KEY)
    return row is not None and row.value == '1'


async def set_enabled(session, on: bool) -> None:
    """Turn it on or off (the caller commits)."""
    value = '1' if on else '0'
    row = await session.get(AppSettings, KEY)
    if row is None:
        session.add(AppSettings(key=KEY, value=value))
    else:
        row.value = value
