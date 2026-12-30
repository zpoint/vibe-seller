"""What the ads service serves about the stores and the installation.

The service decides and words everything an agent is told about ads;
this side keeps its answers and uses them as they came:

- per store (its ``/me/stores`` rows): ``ads_skills`` — the served
  skill(s) the store's task loads (``app/ads_routing.py``);
  ``ads_label`` — the store's mode in a few words, for the list a task
  for every store sees; ``ads_mode_note`` — what the store's own task is
  told (``task_runner_context.ads_store_note``);
- for the installation (the ``/me/stores`` answer itself):
  ``acting_store`` — the service names the store a task acts for from
  the client's ``X-Acting-Store`` header, which every ads call from a
  task relies on (``routers/ads.py``); ``ads_overview_note`` — what a
  task for every store is told.

Nothing here decides or words anything: a service that sends a field
leaves it here, one that sends none leaves it empty, and nothing is
injected in its place.
"""

from __future__ import annotations

import json
from typing import Any

from app.models.app_settings import AppSettings
from app.models.store import Store

#: The installation's served fields, as the last store answer gave them.
INSTALLATION_KEY = 'ads_served_installation'


def record(store: Store, rows: list[dict]) -> None:
    """Keep *store*'s served fields from its rows (one per marketplace
    and platform), each distinct value once, in the order they came."""
    skills: list[str] = []
    labels: list[str] = []
    notes: list[str] = []
    for row in rows:
        for skill in row.get('ads_skills') or []:
            if isinstance(skill, str) and skill and skill not in skills:
                skills.append(skill)
        for value, into in (
            (row.get('ads_label'), labels),
            (row.get('ads_mode_note'), notes),
        ):
            if isinstance(value, str) and value.strip() and value not in into:
                into.append(value)
    store.ads_skills = json.dumps(skills) if skills else None
    store.ads_label = '; '.join(labels) if labels else None
    store.ads_mode_note = '\n\n'.join(notes) if notes else None


def skills(store: Store) -> list[str]:
    """The served skills *store*'s task loads (empty when none)."""
    try:
        value = json.loads(store.ads_skills or '[]')
    except (ValueError, TypeError):
        return []
    return [str(v) for v in value] if isinstance(value, list) else []


def note(store: Store) -> str | None:
    """The served sentence(s) for *store*'s task, or None."""
    return (store.ads_mode_note or '').strip() or None


def label(store: Store) -> str | None:
    """The served few words for *store* in an all-stores list, or None."""
    return (store.ads_label or '').strip() or None


async def record_installation(session, body: Any) -> None:
    """Keep the installation's served fields from a ``/me/stores``
    answer (the caller commits)."""
    body = body if isinstance(body, dict) else {}
    note_text = body.get('ads_overview_note')
    value = json.dumps({
        'acting_store': body.get('acting_store') is True,
        'actions': _actions(body),
        'overview_note': (
            note_text
            if isinstance(note_text, str) and note_text.strip()
            else None
        ),
    })
    row = await session.get(AppSettings, INSTALLATION_KEY)
    if row is None:
        session.add(AppSettings(key=INSTALLATION_KEY, value=value))
    else:
        row.value = value


async def _installation(session) -> dict:
    row = await session.get(AppSettings, INSTALLATION_KEY)
    try:
        value = json.loads(row.value) if row is not None else {}
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _actions(body: dict) -> dict[str, dict[str, str]]:
    """The well-formed rows of a served ``actions`` table."""
    table = body.get('actions')
    return {
        str(name): {'method': row['method'], 'path': row['path']}
        for name, row in (table.items() if isinstance(table, dict) else ())
        if isinstance(row, dict)
        and isinstance(row.get('method'), str)
        and isinstance(row.get('path'), str)
        and row['path'].startswith('/')
    }


async def actions(session) -> dict[str, dict[str, str]]:
    """Where the service says each of this client's own asks goes:
    ``{name: {method, path}}``, a path with ``{placeholders}``."""
    value = (await _installation(session)).get('actions')
    return value if isinstance(value, dict) else {}


async def acting_store(session) -> bool:
    """Whether the service said it names the store a task acts for."""
    return (await _installation(session)).get('acting_store') is True


async def overview_note(session) -> str | None:
    """The served note for a task for every store, or None."""
    value = (await _installation(session)).get('overview_note')
    return value if isinstance(value, str) and value.strip() else None
