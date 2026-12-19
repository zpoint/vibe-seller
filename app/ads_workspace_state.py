"""The ads workspace availability, as the ads service reports it.

The service's store answers carry a tenant-level ``workspace:
{"available": bool}`` (once a tenant has had an authorized store it stays
true, 2026-12-19). The last word is kept here, in ``app_settings`` — so an
installation that once had the workspace keeps its entry even while the
service is unreachable, and one that never had it stays hidden.

The web UI reads it from ``GET /api/ads/workspace``; the store refresh
(:func:`app.ads_stores.refresh`) is what records the service's answer.
"""

from __future__ import annotations

from typing import Any

from app.models.app_settings import AppSettings

#: ``app_settings`` key holding the last reported ``workspace.available``.
WORKSPACE_KEY = 'ads_workspace_available'

#: The file whose reads/writes own the key, for tests and greps.
_TRUE = 'true'
_FALSE = 'false'


async def available(session) -> bool:
    """Whether this installation has the ads workspace (default: no)."""
    row = await session.get(AppSettings, WORKSPACE_KEY)
    return bool(row and row.value == _TRUE)


async def record(session, workspace: Any) -> bool:
    """Store the service's ``workspace`` object; returns whether it changed.

    Only a mapping carrying a boolean ``available`` says anything; any
    other shape is ignored. The caller commits.
    """
    if not isinstance(workspace, dict):
        return False
    said = workspace.get('available')
    if not isinstance(said, bool):
        return False
    value = _TRUE if said else _FALSE
    row = await session.get(AppSettings, WORKSPACE_KEY)
    if row is None:
        session.add(AppSettings(key=WORKSPACE_KEY, value=value))
        return True
    if row.value == value:
        return False
    row.value = value
    return True
