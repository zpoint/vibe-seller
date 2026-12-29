"""Run workspaces on a task: the card, its link, and the 执行 return.

An ad task's agent opens a run workspace with the ads service through
``vibe_seller_ads_workspace_call``. Every relayed call names its task
(``X-Origin-Task``, ``routers/ads.py``), so the service records the
workspace's origin task itself; this side keeps no record and reads no
answer. External agents reading the task over MCP see the same cards.

- **The card** is the service's: it answers each workspace with a ready ``card`` block in the person's
  language, shown as it came.
- **The link** is minted on the click that opens it and never stored;
  the task page it was opened from becomes the workspace's
  ``origin_task_url``, so its 执行 returns there.
- **The 执行 return** carries a one-time token (``ads_return``); the
  service answers it once with the go-ahead to post into the task as
  the person's own message — the same follow-up they could have typed
  — so the agent proceeds under the ad-task contract it already has:
  execution only after a user reply.
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlsplit

from app import ads_client, ads_workspace_state, user_language
from app.events.bus import event_bus

logger = logging.getLogger(__name__)

#: The SSE event an open task page re-reads its workspace cards on.
CHANGED_EVENT = 'ads_run_workspace'

_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$')


def valid_id(value: str | None) -> bool:
    """A workspace id as the service mints it; anything else stays out
    of a service path."""
    return bool(value and _ID.match(value))


async def nudge(task_id: str | None, method: str) -> None:
    """A workspace call that writes may have opened or changed one of the
    task's workspaces: an open task page re-reads its cards (nothing is
    read from the answer)."""
    if task_id and method.upper() != 'GET':
        await event_bus.emit(CHANGED_EVENT, {'task_id': task_id})


async def cards_for(db, task_id: str, lang: str | None = None) -> list[dict]:
    """The served card of every workspace this task's agents opened.

    None without asking while the workspace is off, or when this
    installation never registered with the service: a task page must not
    be what registers it.

    Raises:
        ads_client.AdsServiceError: unreachable, or it said no.
    """
    if not await ads_workspace_state.enabled(db):
        return []
    if not (await ads_client.get_config(db)).get('configured'):
        return []
    body = await ads_client.action(
        db,
        'task_cards',
        params={'origin_task': task_id, **user_language.params(lang)},
    )
    rows = body.get('workspaces') if isinstance(body, dict) else None
    out = []
    for ws in rows if isinstance(rows, list) else []:
        card = ws.get('card') if isinstance(ws, dict) else None
        if isinstance(card, dict) and card.get('origin_task') == task_id:
            out.append(card)
    return out


async def opened_by(db, workspace_id: str, task_id: str) -> bool:
    """Whether the service says *task_id* opened *workspace_id*.

    Raises:
        ads_client.AdsServiceError: unreachable.
    """
    cards = await cards_for(db, task_id)
    return any(c.get('workspace_id') == workspace_id for c in cards)


def task_url_ok(url: str, task_id: str) -> bool:
    """Whether *url* is this task's own page (any host the person uses).

    The workspace sends the person back to this URL, so only a task page
    of this task is accepted: an http(s) URL whose path ends in
    ``/tasks/<task_id>``.
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return (
        parts.scheme in ('http', 'https')
        and bool(parts.netloc)
        and parts.path.rstrip('/').endswith(f'/tasks/{task_id}')
    )


async def mint_link(
    db, workspace_id: str, origin_task_url: str | None, lang: str | None
) -> str:
    """A one-time link that opens this workspace, minted now.

    The task page the person opens it from becomes the workspace's
    origin, so its 执行 returns there — whatever host they reach this
    install by — and the page opens in their UI language (*lang*).

    Raises:
        ads_client.AdsServiceError: unreachable, or it said no.
    """
    body = await ads_client.action(
        db,
        'open_link',
        {'workspace_id': workspace_id},
        params=user_language.params(lang) or None,
        json_body={
            'chrome': 'none',
            **({'origin_task_url': origin_task_url} if origin_task_url else {}),
        },
    )
    url = body.get('url') if isinstance(body, dict) else None
    if not isinstance(url, str) or not url:
        raise ads_client.AdsServiceError(
            'The ads service did not return a workspace link.'
        )
    return url


async def redeem_return(
    db, workspace_id: str, token: str, lang: str | None
) -> dict[str, Any]:
    """The service's answer to a 执行 return: ``{post, message?,
    origin_task, reason?}`` — the go-ahead once, then ``post: false``.

    Raises:
        ads_client.AdsServiceError: unreachable, or it said no.
    """
    body = await ads_client.action(
        db,
        'go_ahead_return',
        {'workspace_id': workspace_id},
        params=user_language.params(lang) or None,
        json_body={'token': token},
    )
    return body if isinstance(body, dict) else {}
