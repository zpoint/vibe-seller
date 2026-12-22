"""The ads workspace availability, as the ads service last reported it.

The service's store answers carry a tenant-level ``workspace:
{"available": bool}``. This module mirrors that answer and nothing else:
every store sync replaces it, so the service alone decides whether the
workspace entry shows, and turning it off there hides it here at the next
sync. Hidden by default — until a sync this process made says otherwise —
and whenever the service is unreachable or its answer carries no boolean
``available``. Nothing is persisted.

The web UI reads it from ``GET /api/ads/workspace``; the store refresh
(:func:`app.ads_stores.refresh`) is what records the service's answer.
"""

from __future__ import annotations

from typing import Any

_available = False


def available() -> bool:
    """Whether the ads service's last answer showed the workspace."""
    return _available


def record(workspace: Any) -> bool:
    """Mirror the service's ``workspace`` object; returns whether it changed.

    Only a mapping whose ``available`` is ``True`` shows the workspace;
    anything else — ``False``, a missing field, an unreachable service
    (``None``) — hides it.
    """
    global _available
    said = isinstance(workspace, dict) and workspace.get('available') is True
    changed = said != _available
    _available = said
    return changed


def reset() -> None:
    """Back to hidden, as at process start (tests)."""
    global _available
    _available = False
