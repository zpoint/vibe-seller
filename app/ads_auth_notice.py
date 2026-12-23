"""The note an ad task carries when its store's API authorization is ending.

A person learns that a store's Amazon Ads authorization ends from the
bar at the top of the app — but the one watching an ad task may not be
looking there, and a member never sees that bar (only an admin can
renew). So the first time a task does advertising work for a store that
needs renewing — it declares an ad task, or calls the ads service — a
``notice`` is written into its transcript, once per task. The page shows
it under the task's title, worded from the store's state at the time it
is shown, and drops it once the store is renewed.

The notice only names the store: what to say (how many days are left,
whether it already lapsed) is read live, so a renewal made while the
task runs is reflected at once. A store whose authorization a person
removed in Settings mid-task is noted ``removed``: its ads now go
through the browser, and the note says so.
"""

from __future__ import annotations

import json
import logging

from sqlalchemy import select

from app import ads_auth_state
from app.ai.unseen_images import NOTICE_ROLE, record_notice
from app.models.store import Store
from app.models.task_message import TaskMessage

logger = logging.getLogger(__name__)

KIND = 'ads_auth'

#: Tasks already noticed in this process (the transcript is the record).
_noticed: set[str] = set()


async def maybe(
    db, task_id: str | None, store: Store | None, *, removed: bool = False
) -> None:
    """Note on *task_id* that *store* needs renewing, once.

    ``removed``: a person removed the store's authorization in Settings
    while the task ran (the caller knows; the store's state alone reads
    the same as a store never authorized). The note says so, and stays.
    """
    if not task_id or store is None or task_id in _noticed:
        return
    needs = ads_auth_state.of(store)['state'] in ads_auth_state.NEEDS_RENEWAL
    if not (removed or needs):
        return
    try:
        already = await db.scalar(
            select(TaskMessage.id)
            .where(
                TaskMessage.task_id == task_id,
                TaskMessage.role == NOTICE_ROLE,
                TaskMessage.content.contains(f'"kind": "{KIND}"'),
            )
            .limit(1)
        )
        if already is None:
            body = {'kind': KIND, 'store_id': store.id}
            if removed:
                body['removed'] = True
            await record_notice(task_id, json.dumps(body))
        _noticed.add(task_id)
    except Exception:
        # A note the person may miss must not fail the agent's call.
        logger.warning('could not note ads renewal on task', exc_info=True)
