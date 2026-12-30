"""A task's ads run workspaces: the card, its link, the 执行 return.

See :mod:`app.ads_run_workspaces` for the design. Three routes:

- ``GET  /api/tasks/{id}/ads-workspaces`` — the served cards, read now.
- ``POST /api/tasks/{id}/ads-workspaces/{ws}/link`` — a one-time link,
  minted on the click that opens it; the task page it was opened from
  becomes where the workspace's 执行 returns.
- ``POST /api/tasks/{id}/ads-workspaces/{ws}/execute`` — the return:
  its one-time token, redeemed with the service, which answers the
  go-ahead to post into the task as the person's own message, once.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app import ads_client, ads_run_workspaces, user_language
from app.auth import get_current_user
from app.database import get_db
from app.models.task import Task
from app.models.user import User
from app.routers.tasks_conversation import send_task_message

router = APIRouter(prefix='/api/tasks', tags=['tasks'])

#: Stable codes the task page translates.
NOT_FOR_TASK = 'ads_workspace_not_for_task'
SERVICE_UNAVAILABLE = 'ads_service_unavailable'
BAD_ORIGIN = 'invalid_origin_task_url'


async def _task(db, task_id: str) -> Task:
    task = await db.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail='Task not found')
    return task


def _not_for_task() -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={
            'code': NOT_FOR_TASK,
            'message': 'This task did not open that ads workspace.',
        },
    )


def _unavailable(exc: ads_client.AdsServiceError) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={'code': SERVICE_UNAVAILABLE, 'message': str(exc)},
    )


async def _opened_here(db, task_id: str, workspace_id: str) -> None:
    if not ads_run_workspaces.valid_id(workspace_id):
        raise _not_for_task()
    try:
        opened = await ads_run_workspaces.opened_by(db, workspace_id, task_id)
    except ads_client.AdsServiceError as exc:
        raise _unavailable(exc) from None
    if not opened:
        raise _not_for_task()


@router.get('/{task_id}/ads-workspaces')
async def list_ads_workspaces(
    task_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    lang: str | None = None,
) -> dict:
    """The run workspaces this task's agents opened, as served cards."""
    await _task(db, task_id)
    try:
        cards = await ads_run_workspaces.cards_for(
            db, task_id, user_language.clean(lang) or user.ui_language
        )
    except ads_client.AdsServiceError as exc:
        raise _unavailable(exc) from None
    return {'workspaces': cards}


class LinkIn(BaseModel):
    #: The task page the person is on (``location.origin`` + path).
    origin_task_url: str | None = None
    #: The page's UI language tag; else the user's last.
    lang: str | None = None


@router.post('/{task_id}/ads-workspaces/{workspace_id}/link')
async def ads_workspace_link(
    task_id: str,
    workspace_id: str,
    payload: LinkIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """A one-time link to this workspace, minted now, never stored."""
    await _task(db, task_id)
    origin = (payload.origin_task_url or '').strip() or None
    if origin is not None and not ads_run_workspaces.task_url_ok(
        origin, task_id
    ):
        raise HTTPException(
            status_code=400,
            detail={
                'code': BAD_ORIGIN,
                'message': "origin_task_url must be this task's page URL.",
            },
        )
    await _opened_here(db, task_id, workspace_id)
    try:
        url = await ads_run_workspaces.mint_link(
            db,
            workspace_id,
            origin,
            user_language.clean(payload.lang) or user.ui_language,
        )
    except ads_client.AdsServiceError as exc:
        raise _unavailable(exc) from None
    return {'url': url}


class ExecuteIn(BaseModel):
    #: The one-time ``ads_return`` token the 执行 redirect carried.
    token: str
    #: The page's UI language tag; else the user's last.
    lang: str | None = None


@router.post('/{task_id}/ads-workspaces/{workspace_id}/execute')
async def ads_workspace_execute(
    task_id: str,
    workspace_id: str,
    payload: ExecuteIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """The workspace's 执行 came back here: post the service's go-ahead.

    Posted exactly as a typed follow-up (``POST /messages``), so a
    finished task resumes, a running one hears it now, and a waiting
    one wakes. The service answers a token once: again, ``posted:
    false``.
    """
    # A person's go-ahead, like every task message: never the agent's
    # own service credential (checked before the token is spent).
    if getattr(request.state, 'auth_via', None) == 'service':
        raise HTTPException(
            status_code=403, detail='Task messages come from a person.'
        )
    await _task(db, task_id)
    token = payload.token.strip()
    if not token or not ads_run_workspaces.valid_id(workspace_id):
        raise _not_for_task()
    try:
        answer = await ads_run_workspaces.redeem_return(
            db,
            workspace_id,
            token,
            user_language.clean(payload.lang) or user.ui_language,
        )
    except ads_client.AdsServiceError as exc:
        if exc.status == 404:
            raise _not_for_task() from None
        raise _unavailable(exc) from None
    if answer.get('origin_task') != task_id:
        raise _not_for_task()
    message = answer.get('message')
    if answer.get('post') is not True or not isinstance(message, str):
        return {'posted': False, 'reason': answer.get('reason')}
    sent = await send_task_message(
        task_id, {'content': message}, request, db, user
    )
    return {'posted': True, 'message': sent}
