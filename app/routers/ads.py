"""Binding this deployment's stores to the Amazon Ads service.

The routes here are about binding rather than advertising: the
advertising itself is the service's job and reaches the agent through one
MCP tool. There is nothing to configure — the installation registers
itself with the service the first time the stores are synced, and what
lets the service act on a store is that store owner's Amazon consent.

The authorization hand-off is deliberately one-way. We mint nothing and
receive nothing back: the client asks the service for a consent URL, shows
it to the person, and later notices that a store became authorized. The
whole OAuth round trip happens on the service's own domain, so this
deployment never needs a public address and there is no return URL of ours
for anyone to point somewhere else.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import logging
from pathlib import Path
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from app import (
    ads_auth_notice,
    ads_auth_state,
    ads_client,
    ads_consent,
    ads_consent_tab,
    ads_path_guard,
    ads_skill,
    ads_stores,
    ads_workspace,
    ads_workspace_state,
    telemetry,
)
from app.ads_envelope import AUTHORIZATION_LAPSED
from app.ai.ad_scope_access import ads_call_refusal
from app.auth import get_current_user, require_admin
from app.browser.base import is_antidetect
from app.config import VIBE_SELLER_DIR
from app.database import get_db
from app.events.bus import event_bus
from app.models.store import Store
from app.models.task import Task
from app.models.user import User
from app.telemetry_events import TelemetryEvent
from app.workspace import corrections, managed_skills

logger = logging.getLogger(__name__)

router = APIRouter(prefix='/api/ads', tags=['ads'])


def _skill_correction_note() -> str:
    """Name this install's ads-skill correction file when one exists.

    A 400 from the service can mean the shipped skill describes a call
    wrongly; the correction file (``app/workspace/corrections.py``)
    records what this install found wrong instead. The sentence states
    the file's existence for the agent's next step — the refusal itself
    is still the service's own answer.
    """
    slug = managed_skills.ADS_SKILL
    path = ''
    try:
        installed = managed_skills.installed_service_skills(VIBE_SELLER_DIR)
        path = corrections.for_skill(slug)
        present = slug in installed and (VIBE_SELLER_DIR / path).is_file()
    except OSError:
        present = False
    if not present:
        return ''
    return (
        f' This install keeps a correction file for the ads skill at '
        f'{path} — it records where the shipped skill disagrees with '
        'the service.'
    )


@router.post('/stores/sync')
async def sync_stores(
    db=Depends(get_db), _user: User = Depends(require_admin)
) -> dict:
    """Upload our stores, record which are authorized. Admin only.

    The first sync registers this installation with the service and sends
    it every store's id and name — a deployment-wide decision, like every
    other integration setting, so not one any member can make.

    Also the polling endpoint: the consent finishes on the service's
    domain and nothing calls back here, so this is how a deployment finds
    out that a store became authorized.
    """
    try:
        rows = await ads_stores.refresh(db, skill_on_any_authorized=True)
    except ads_client.AdsServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    # Where each store's authorization stands, derived in one place
    # (app/ads_auth_state.py) for the settings table to show as is.
    return {
        'stores': rows,
        'auth': ads_stores.auth_summary(await _all_stores(db)),
    }


class UnbindIn(BaseModel):
    #: Also delete the store's ad history on the service. Kept by default,
    #: so authorizing again carries on where it stopped.
    purge: bool = False


@router.post('/stores/{store_id}/unbind')
async def unbind_store(
    store_id: str,
    payload: UnbindIn = UnbindIn(),
    db=Depends(get_db),
    _user: User = Depends(require_admin),
) -> dict:
    """Withdraw one store's Amazon authorization. Admin only.

    After this the service will not act on the store for this
    installation — whoever holds this installation's key — until its
    owner consents again. The store's platforms and countries are left as
    they are: an authorization ending says nothing about where it sells.
    """
    store = await db.get(Store, store_id)
    if store is None:
        raise HTTPException(status_code=404, detail='Store not found')
    telemetry.send(
        TelemetryEvent.ADS_STORE_UNBOUND,
        {'store_id': store_id, 'purge': payload.purge},
    )
    try:
        body = await ads_client.unbind(db, store_id, purge=payload.purge)
    except ads_client.AdsServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    stores = await _all_stores(db)
    if not any(s.ads_authorized for s in stores):
        # The skill is for authorized stores only; with none left it
        # would only be routed away from every task.
        await ads_skill.remove()
    # The store no longer needs renewing (a lapsed one is let go): the
    # settings row shows it at once, and every open page's top bar
    # re-reads.
    await event_bus.emit(ads_stores.CHANGED_EVENT, {'result': 'changed'})
    return {**body, 'auth': ads_stores.auth_summary(stores)}


async def _all_stores(db) -> list[Store]:
    return (await db.execute(select(Store))).scalars().all()


@router.get('/stores/{store_id}/auth-url')
async def store_auth_url(
    store_id: str,
    region: str = 'EU',
    db=Depends(get_db),
    _user: User = Depends(require_admin),
) -> dict:
    """A consent link for one store, plus how to open it.

    **Where the link is opened matters more than the link.** The consent
    screen has to see the seller's own Amazon session, and for a store on
    an anti-detect backend that session lives inside that browser's store
    window — not in the operator's everyday browser. Getting this wrong
    produces a successful authorization of the wrong Amazon account, which
    is worse than a failure.
    """
    store = (
        await db.execute(select(Store).where(Store.id == store_id))
    ).scalar_one_or_none()
    if store is None:
        raise HTTPException(status_code=404, detail='Store not found')

    try:
        # The service mints a link only for a store it knows, and the
        # list it knows is the one last uploaded. A store added since, an
        # upload that failed, or a registration this very request makes
        # (a first install, a replaced key) leaves this one out, and the
        # link is refused with 404 "No store". So the list goes up first:
        # uploaded when it changed, otherwise read, through the one
        # refresh every reader of the stores uses.
        await ads_stores.refresh(db)
        body = await ads_client.auth_url(
            db,
            store_id,
            region=region,
            browser_backend=store.browser_backend,
        )
    except ads_client.AdsServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # Any anti-detect backend must open the auth URL
    # in the store's own browser for the right IP + seller login. The
    # 'ziniao' value selects that instruction; its text already reads
    # "...or the browser this store uses", so it covers every vendor.
    needs_antidetect = is_antidetect(store.browser_backend)
    body['open_in'] = 'ziniao' if needs_antidetect else 'browser'
    body['instruction_key'] = (
        'ads.authorize.openInZiniao'
        if needs_antidetect
        else 'ads.authorize.openHere'
    )
    # From now until the consent ends or the link expires, the server
    # watches for the outcome itself (app/ads_consent.py), so the page
    # shows it without anyone clicking 「授权完成」.
    if body.get('url'):
        await ads_consent.begin(
            db, store_id, str(body['url']), int(body.get('expires_in') or 1800)
        )
    return body


@router.post('/stores/{store_id}/open-consent')
async def open_consent(
    store_id: str,
    db=Depends(get_db),
    _user: User = Depends(require_admin),
) -> dict:
    """Open the store's waiting consent link in the store's own browser.

    A convenience beside the copied link, never instead of it: when the
    browser cannot be opened the answer says so (409, ``detail.code``),
    and the person pastes the link as before. Admin only, like minting
    the link.
    """
    store = await db.get(Store, store_id)
    if store is None:
        raise HTTPException(status_code=404, detail='Store not found')
    try:
        status = await ads_consent_tab.open_tab(db, store_id)
    except ads_consent_tab.OpenError as exc:
        logger.info('consent tab for %s not opened: %s', store_id, exc)
        telemetry.send(
            TelemetryEvent.ADS_CONSENT_BROWSER_OPENED,
            {'ok': False, 'code': exc.code, 'backend': store.browser_backend},
        )
        raise HTTPException(status_code=409, detail={'code': exc.code})
    telemetry.send(
        TelemetryEvent.ADS_CONSENT_BROWSER_OPENED,
        {'ok': True, 'status': status, 'backend': store.browser_backend},
    )
    return {'status': status}


#: Stable codes POST /api/ads/workspace-link answers a refusal with.
WORKSPACE_UNAVAILABLE = 'ads_workspace_unavailable'
ADS_SERVICE_UNAVAILABLE = 'ads_service_unavailable'


@router.post('/workspace-link')
async def workspace_link(
    db=Depends(get_db), _user: User = Depends(get_current_user)
) -> dict:
    """A one-time link to the hosted ads workspace, for any signed-in user.

    The installation's key stays on this side: the browser only ever
    receives the one-time URL. A service that holds no authorized store
    for this installation answers 403 ``no_authorized_store`` — the
    workspace is not available yet, so 409 ``ads_workspace_unavailable``.
    Any other failure — the service unreachable, or failing — is 503
    ``ads_service_unavailable``. The 409 therefore happens only when the
    service itself says the workspace is not available (403
    ``no_authorized_store``), which also hides the entry.
    """
    try:
        body = await ads_workspace.request_link(db)
    except ads_client.AdsServiceError as exc:
        if exc.status == 403 and exc.code == 'no_authorized_store':
            ads_workspace_state.record({'available': False})
            raise HTTPException(
                status_code=409,
                detail={
                    'code': WORKSPACE_UNAVAILABLE,
                    'message': (
                        'No store is authorized for Amazon Ads yet. '
                        'Authorize one in Settings → Integrations.'
                    ),
                },
            )
        raise HTTPException(
            status_code=503,
            detail={
                'code': ADS_SERVICE_UNAVAILABLE,
                'message': str(exc),
            },
        )
    url = body.get('url') if isinstance(body, dict) else None
    if not url:
        raise HTTPException(
            status_code=503,
            detail={
                'code': ADS_SERVICE_UNAVAILABLE,
                'message': 'The ads service did not return a workspace link.',
            },
        )
    return {'url': url}


@router.get('/workspace')
async def workspace_available(
    _user: User = Depends(get_current_user),
) -> dict:
    """Whether the ads workspace entry shows, for any signed-in user.

    Exactly the ``workspace.available`` the ads service gave on the last
    store sync this process made: false until then, false when the
    service was unreachable, and false whenever it says so.
    """
    return {'available': ads_workspace_state.available()}


@router.get('/attention')
async def renewal_attention(
    db=Depends(get_db), user: User = Depends(get_current_user)
) -> dict:
    """Stores whose Amazon Ads authorization needs renewing.

    Read from this deployment's own records — no call to the service —
    for the bar at the top of the app (admins only: ``admin`` says
    whether this user can renew) and the note on an ad task, which a
    member sees too, worded for someone who has to ask an admin.
    """
    return {
        'admin': user.role == 'admin',
        'items': ads_auth_state.attention(await _all_stores(db)),
    }


class CallIn(BaseModel):
    path: str
    method: str = 'GET'
    params: dict | None = None
    body: dict | None = None
    #: A store name or id. Resolved to the service's ``store_key`` here,
    #: so the agent never learns the service's identifiers and the key
    #: never enters its context.
    store: str | None = None
    marketplace: str | None = None
    #: The calling task. A large answer arrives as a file, saved into this
    #: task's folder so the agent can open it.
    task_id: str | None = None


@router.post('/call')
async def agent_call(
    payload: CallIn,
    db=Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict:
    """The agent's only door to the ads service.

    Generic on purpose. A typed route per service endpoint would make
    every new endpoint a vibe-seller release that every deployment has to
    take before it can be used; a pass-through makes it a skill update.
    What constrains the agent is the skill, which the service can revise
    at any time — not a schema frozen into a released client.
    """
    ads_client.note_api_call()
    path = payload.path if payload.path.startswith('/') else '/' + payload.path
    if path.startswith(ads_client.RESERVED_PREFIXES):
        raise HTTPException(
            status_code=403,
            detail=(
                f'{path} is part of binding, which a person does in '
                f'Settings — not something a task may call.'
            ),
        )

    params = dict(payload.params or {})
    store = await _store_for_task(db, payload.task_id, payload.store)
    await ads_auth_notice.maybe(db, payload.task_id, store)
    if store is not None and ads_auth_state.of(store)['state'] in LAPSED:
        # Its authorization lapsed: its ads go through the browser, and
        # the agent is told so without a call to the service. A renewal
        # is a consent made from Settings, which records it here.
        raise _no_api(store)
    if store is not None and not store.ads_authorized:
        # No Ads API authorization at all — a person removed it in
        # Settings while this task ran (a store never authorized is not
        # offered the API). Its ads go through the browser, told typed
        # like a lapse, with the same note on the task — and with no
        # call to the service: both the removal and a new consent are
        # recorded here as Settings makes them.
        await ads_auth_notice.maybe(db, payload.task_id, store, removed=True)
        raise _no_api(store)
    if store is not None:
        try:
            params['store_key'] = ads_client.resolve_store_key(
                store, payload.marketplace
            )
        except ads_client.AdsServiceError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # The path guard reads the skill bundle's declared path list (the
    # service's own words on which paths it answers), so it runs off
    # the loop — the budget closes guessed paths only, never a
    # documented one.
    barred = await asyncio.to_thread(
        ads_path_guard.refusal, payload.task_id, path
    )
    if barred:
        raise HTTPException(status_code=400, detail=barred)
    # Access-time scope: a campaign-narrowed declaration may not READ
    # the excluded campaigns through this door either (CI 201i — the
    # report gate ran too late to stop the read). The check reads the
    # declaration file, so it runs off the loop (one thread hop).
    scope_barred = await asyncio.to_thread(
        ads_call_refusal,
        payload.task_id,
        {
            'path': path,
            'params': params,
            'body': payload.body,
        },
    )
    if scope_barred:
        raise HTTPException(status_code=403, detail=scope_barred)
    try:
        result = await ads_client.call(
            db,
            path,
            method=payload.method,
            params=params or None,
            json_body=payload.body,
        )
    except ads_client.AdsServiceError as exc:
        ads_path_guard.record(
            payload.task_id, path, ads_path_guard.outcome_for(exc)
        )
        if store is not None and exc.code == AUTHORIZATION_LAPSED:
            # The service's typed word that this store's authorization no
            # longer works (it may have found out on this very call). The
            # store leaves the API now — not at the next daily read —
            # the task page shows the re-authorize note, and the agent
            # hears it typed, then the service's own reason is read in.
            await ads_stores.record_lapse(db, store)
            await ads_auth_notice.maybe(db, payload.task_id, store)
            await ads_stores.settle(db)
            await db.refresh(store)
            raise _no_api(store)
        detail = str(exc)
        if exc.unknown_route:
            detail += ads_path_guard.NOT_A_PATH
        if exc.status == 400:
            detail += await asyncio.to_thread(_skill_correction_note)
        raise HTTPException(status_code=400, detail=detail)
    ads_path_guard.record(
        payload.task_id, path, ads_path_guard.Outcome.ANSWERED
    )
    if isinstance(result, ads_client.AdsFile):
        # The file write (and its mkdir) is one thread hop.
        return {
            'result': await asyncio.to_thread(
                _save_file, result, payload.task_id
            )
        }
    return {'result': result}


#: The states in which a store's authorization no longer works.
LAPSED = (ads_auth_state.EXPIRED, ads_auth_state.REVOKED)

#: The code an agent's ads call is answered with when its store cannot
#: use the Ads API (any more): its ads go through the browser.
ADS_API_UNAVAILABLE = 'ads_api_unavailable'


def _no_api(store: Store) -> HTTPException:
    """The typed answer for a store whose ads now go through the browser.

    A running task learns it from its next ads call, with the one thing
    to do about it: carry on in the store's browser. Its re-authorizing
    is a person's, in Settings; the task page shows them the prompt.
    """
    state = ads_auth_state.of(store)['state']
    why = {
        ads_auth_state.REVOKED: 'is no longer valid (revoked)',
        ads_auth_state.EXPIRED: 'has expired',
    }.get(state, 'was removed (the store is not authorized)')
    return HTTPException(
        status_code=409,
        detail={
            'code': ADS_API_UNAVAILABLE,
            'state': state or 'not_authorized',
            'message': (
                f"Store {store.name!r}'s Amazon Ads API authorization "
                f'{why}, so its ads go through the browser now, like a '
                'store without the API. Do not call the ads service for '
                'this store again in this task: continue the ad work in '
                "the store's own ad console. In your reply, tell the user "
                'the store needs re-authorizing in Settings → '
                'Integrations → Amazon Ads (the task page already shows '
                'them the prompt).'
            ),
        },
    )


#: A task id as the scheduler mints it. Anything else is refused before it
#: becomes part of a path.
_TASK_ID = re.compile(
    r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
)


def _save_file(answer: ads_client.AdsFile, task_id: str | None) -> dict:
    """Write a file answer into the task's folder; return where it is.

    The rows go to disk, not into the reply: a reply this large is exactly
    what the service declined to put in the agent's context.
    """
    if not task_id or not _TASK_ID.match(task_id):
        raise HTTPException(
            status_code=400,
            detail=(
                "This answer is a file, and a file is saved into a task's "
                'folder: call it from a task.'
            ),
        )
    folder = VIBE_SELLER_DIR / 'tasks' / task_id / 'ads-data'
    folder.mkdir(parents=True, exist_ok=True)
    stem = Path(Path(answer.filename).name).stem or 'ads-data'
    stamp = datetime.now(UTC).strftime('%Y%m%dT%H%M%S')
    path = folder / f'{stem}-{stamp}.csv'
    path.write_bytes(answer.content)
    return {
        **answer.meta,
        'file': str(path),
        'bytes': len(answer.content),
        'note': (
            'Too large for a reply, so saved as a CSV file. Open and filter '
            'it there; do not ask for the same data again.'
        ),
    }


async def _store_for_task(db, task_id: str | None, needle: str | None):
    """The store this call may reach, from the task that is making it.

    A task belongs to one store, and its agent may reach that store's
    advertising and no other: naming another store is refused, and naming
    none means its own. Only a task with no store (an all-stores run) may
    name any. A call with no task is refused — the agent's tool always
    sends its task, and nothing else calls this route.
    """
    if not task_id or not _TASK_ID.match(task_id):
        raise HTTPException(
            status_code=400,
            detail='Ads calls are made from a task; this one names none.',
        )
    task = await db.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail='Unknown task.')
    if not task.store_id:
        return await _find_store(db, needle) if needle else None
    own = await db.get(Store, task.store_id)
    if needle and needle not in (own.id, own.name):
        raise HTTPException(
            status_code=403,
            detail=(
                f'This task works on store {own.name!r}; it may not reach '
                f'{needle!r}. Run a task on that store, or a task with no '
                f'store, to look at it.'
            ),
        )
    return own


async def _find_store(db, needle: str) -> Store:
    """A store by id or by name, with an error that names the options."""
    stores = (await db.execute(select(Store))).scalars().all()
    for store in stores:
        if store.id == needle:
            return store
    matches = [s for s in stores if s.name == needle]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise HTTPException(
            status_code=404,
            detail=(
                f'No store {needle!r}. Known: '
                f'{", ".join(sorted(s.name for s in stores))}'
            ),
        )
    raise HTTPException(
        status_code=400, detail=f'{needle!r} matches several stores.'
    )
