"""Vision image-generation endpoints.

Three routes:
  - GET  /api/vision/config           — is a key set? (masked; any user)
  - PUT  /api/vision/config           — set the kie.ai key (admin only)
  - POST /api/tasks/{id}/image/generate — MCP-tool entry; the confirm gate
  - POST /api/tasks/{id}/image/confirm  — user's approve/edit/cancel

The generate route is the confirmation gate AND the generator. It fails
immediately with 400 if no key is configured (so the agent's tool call
errors out at once), otherwise it emits an ``image_request`` SSE event
and blocks on a per-request future until the user confirms (with a
possibly edited prompt/model) or cancels. Only on confirm does it call
kie.ai, save the PNG into the task workspace, emit an ``image_generated``
event, and return the saved path to the agent.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
from pathlib import Path
import re
import socket
from urllib.parse import urlparse
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
import httpx

from app import telemetry, vision
from app.ai.claude_backend_utils import get_next_seq
from app.auth import get_current_user
from app.database import async_session
from app.events.bus import event_bus
from app.models.task_message import TaskMessage
from app.models.user import User
from app.sync import jobs as sync_jobs
from app.sync.jobs import VISION_JOB
from app.sync.scheduler import REASON_EVENT, sync_scheduler, timers_armed
from app.telemetry_events import TelemetryEvent
from app.text_utils import sanitize_json
from app.update_check import release_client
from app.uploads import save_upload
from app.workspace.manager import VIBE_SELLER_DIR

router = APIRouter(prefix='/api', tags=['vision'])

logger = logging.getLogger(__name__)

_TASKS_DIR = VIBE_SELLER_DIR / 'tasks'
_GEN_SUBDIR = 'generated_images'
_REF_SUBDIR = 'generated_images/refs'
# Not an upload cap — the ceiling on a REMOTE image this server will
# buffer in memory and proxy back to the browser (see the preview
# proxy below). Deliberately separate from MAX_UPLOAD_SIZE, and
# deliberately small: this one is held whole in RAM.
_MAX_PROXIED_IMAGE = 15 * 1024 * 1024  # 15 MB

# task_id -> (kie.ai taskId, model id) for a generation whose poll budget
# ran out while the job was still running. kie.ai does not cancel the job
# when we stop polling — it finishes and is billed — so the handle is kept
# here and the agent's retry RESUMES it instead of buying the image twice.
# In-memory on purpose: a server restart loses at most one in-flight job,
# and the taskId is also logged at WARNING for manual recovery.
_INFLIGHT: dict[str, tuple[str, str]] = {}

_KINDS = frozenset({
    'main',
    'secondary',
    'gallery',
    'lifestyle',
    'infographic',
    'dimension',
    'aplus',
    'banner',
    'fun',
})


def _take_inflight(task_id: str, model: str) -> str | None:
    """Pop and return a resumable kie.ai taskId for this task + model."""
    entry = _INFLIGHT.get(task_id)
    if not entry or entry[1] != model:
        return None
    _INFLIGHT.pop(task_id, None)
    return entry[0]


def _image_props(model_id: str, kind: str) -> dict:
    try:
        usd = vision.get_model(model_id).usd
    except Exception:
        usd = None
    label = (kind or '').strip().lower()
    return {
        'kind': label if label in _KINDS else ('other' if label else 'none'),
        'price_bucket': telemetry.price_bucket(usd),
    }


def _safe_name(name: str) -> str:
    """Sanitise an agent-supplied output filename to a .png basename."""
    base = Path(name or '').name or 'image.png'
    base = re.sub(r'[^A-Za-z0-9._-]', '_', base)
    if not base.lower().endswith('.png'):
        base = base + '.png'
    return base


# ─────────────────────────── config ───────────────────────────

# A card's references (the agent's plus any added on confirm) are capped
# here, where every confirm path (web card, MCP, raw HTTP) passes: the
# models take a bounded number of input images and fail AFTER the user
# confirmed when sent more.
MAX_CARD_REFERENCES = 14

# Strong refs to fire-and-forget tasks (asyncio keeps only weak ones).
_BACKGROUND: set[asyncio.Task] = set()


async def _refresh_catalog() -> None:
    try:
        await sync_scheduler.trigger(
            sync_jobs.VISION_JOB, reason=REASON_EVENT, force=True
        )
    except Exception:
        logger.warning(
            'vision catalog refresh after key save failed', exc_info=True
        )


@router.get('/vision/config')
async def get_vision_config(current_user: User = Depends(get_current_user)):
    key = vision.get_kie_api_key()
    return {
        'kie_api_key_set': bool(key),
        'kie_api_key_masked': vision.mask_key(key),
        'models': vision.catalog_public(),
        'default_model': vision.default_model(),
        # Surfaced so e2e tests can refuse to run against a server that
        # would hit the real image API (they must be offline-only).
        'fake': vision.is_fake(),
    }


@router.put('/vision/config')
async def put_vision_config(
    body: dict,
    current_user: User = Depends(get_current_user),
):
    if current_user.role != 'admin':
        raise HTTPException(status_code=403, detail='Admin access required')
    body = sanitize_json(body)
    vision.save_vision_config(body.get('kie_api_key', ''))
    key = vision.get_kie_api_key()
    telemetry.send(TelemetryEvent.VISION_KEY_SAVED, {'key_set': bool(key)})
    catalog_job = sync_scheduler.jobs.get(VISION_JOB)
    if key and catalog_job and timers_armed(catalog_job):
        # The scheduled run skips while no key is set and re-arms a day
        # out, so a freshly activated install would wait that long for
        # live prices. Run it now, in the background: the save must not
        # wait on kie.ai. Gated like the schedule itself: a server that
        # does not pull from GitHub main does not start this pull either.
        task = asyncio.create_task(_refresh_catalog())
        _BACKGROUND.add(task)
        task.add_done_callback(_BACKGROUND.discard)
    return {
        'kie_api_key_set': bool(key),
        'kie_api_key_masked': vision.mask_key(key),
    }


# ─────────────────────── generate (MCP) ───────────────────────


@router.post('/tasks/{task_id}/image/generate')
async def generate_task_image(
    task_id: str,
    body: dict,
    current_user: User = Depends(get_current_user),
):
    """Confirm-gated image generation. Called by the MCP tool.

    Fails at once if no kie.ai key is configured. Otherwise emits an
    ``image_request`` event, waits for the user to confirm/edit/cancel,
    then generates + saves the image and returns its workspace path.

    The body is untyped, so ``SafeStr`` cannot reach it: sanitize here
    instead. The prompt goes out over httpx, which encodes UTF-8 with
    ``ensure_ascii=False`` — a lone surrogate would raise before the
    request is made. See app.text_utils.
    """
    body = sanitize_json(body)
    if not vision.get_kie_api_key() and not vision.is_fake():
        raise HTTPException(
            status_code=400,
            detail=(
                'kie.ai API key not configured. Ask the user to set it in '
                'Settings → AI → Vision before generating images.'
            ),
        )

    task_dir = (_TASKS_DIR / task_id).resolve()
    if not task_dir.is_relative_to(_TASKS_DIR.resolve()):
        raise HTTPException(status_code=400, detail='Invalid task id')

    prompt = (body.get('prompt') or '').strip()
    if not prompt:
        raise HTTPException(status_code=400, detail='prompt is required')
    # A fresh proposal may only name a selectable model; the model of a
    # job still in flight for this task (a 504 resume) is kept.
    inflight = _INFLIGHT.get(task_id)
    model = vision.resolve_proposal_id(
        body.get('model'), keep=inflight[1] if inflight else None
    )
    reference_images = body.get('reference_images') or []
    output_name = _safe_name(body.get('output_name') or 'image.png')
    kind = body.get('kind') or ''  # optional label e.g. "main"/"infographic"

    # Single-pending-per-task: a new request kills any older live card
    # for this task (agent retry, task retry) so the UI never shows two
    # actionable confirms at once.
    superseded = vision.supersede_pending(task_id)
    if superseded:
        await event_bus.emit(
            'image_request_expired',
            {'task_id': task_id, 'request_id': superseded},
        )

    request_id = uuid.uuid4().hex
    card = {
        'prompt': prompt,
        'model': model,
        'models': vision.catalog_public(include=model),
        'reference_images': reference_images,
        'output_name': output_name,
        'kind': kind,
    }
    # Keep the card payload so a client that opens the task AFTER this
    # event fires can recover the confirm via GET …/image/pending — the
    # recovered card carries the same catalog as the live SSE event.
    fut = vision.create_confirm(request_id, task_id, card)
    await event_bus.emit(
        'image_request',
        {'task_id': task_id, 'request_id': request_id, **card},
    )

    # NO timeout — mirror AskUserQuestion: the tool call simply waits
    # for the user, however long they take.
    try:
        decision = await fut
    finally:
        vision.discard_confirm(request_id, task_id)

    if decision.get('action') == 'superseded':
        return {
            'status': 'superseded',
            'message': (
                'This request was replaced by a newer image request. '
                'Do NOT retry it — the newer request is the live one.'
            ),
        }
    if decision.get('action') == 'interrupted':
        # The user sent a chat message instead of confirming the card.
        # The message arrives as the next user turn; the agent should
        # read it and act, not proceed with the un-confirmed proposal.
        return {
            'status': 'interrupted',
            'message': (
                'The user sent a message instead of confirming this '
                'image — do NOT generate the proposed image. Read the '
                "user's next message and act on it; re-propose an image "
                'only if that still fits what they now want.'
            ),
        }
    if decision.get('action') != 'confirm':
        return {
            'status': 'cancelled',
            'message': 'User cancelled this image generation.',
        }

    # User-edited values win over the agent's proposal.
    final_prompt = (decision.get('prompt') or prompt).strip()
    # The user picks from the card's list, so an id outside the catalog
    # means a stale or forged card: keep the agent's (resolved) choice.
    final_model = decision.get('model') or model
    if not vision.is_known_model(final_model):
        final_model = model
    # References the user added in the confirm card (uploaded files →
    # workspace-relative paths, or pasted URLs) are appended.
    added = [r for r in (decision.get('added_references') or []) if r]
    final_refs = list(reference_images) + added

    # Signal generation-in-progress. The kie.ai call below can take a
    # minute or more; without this the UI would show only the generic
    # "agent is working" spinner. The frontend flips the confirm card into
    # a "generating…" state on this event and clears it on image_generated.
    await event_bus.emit(
        'image_generating',
        {
            'task_id': task_id,
            'request_id': request_id,
            'model': final_model,
            'kind': kind,
        },
    )

    # An in-flight kie.ai job for this task + model is resumed rather than
    # re-created: our poll budget running out does not cancel the job, so
    # a retry that creates a new one pays a second time for an image the
    # first call already bought. Model must match — resuming another
    # model's job would return the wrong image.
    resume_id = _take_inflight(task_id, final_model)
    try:
        png = await vision.generate_image(
            prompt=final_prompt,
            model=final_model,
            reference_images=final_refs,
            task_dir=task_dir,
            resume_task_id=resume_id,
        )
    except vision.GenerationTimeout as e:
        # Keep the handle so the agent's retry collects this same job.
        _INFLIGHT[task_id] = (e.kie_task_id, final_model)
        telemetry.send(
            TelemetryEvent.IMAGE_GENERATED,
            {
                'ok': False,
                'error_category': 'timeout',
                **_image_props(final_model, kind),
            },
        )
        logger.warning(
            'Image generation for task %s still running after %ss '
            '(model %s, kie taskId %s) — handle kept for resume',
            task_id,
            e.waited_s,
            e.model_id,
            e.kie_task_id,
        )
        raise HTTPException(
            status_code=504,
            detail=(
                f'Generation is still running on kie.ai after {e.waited_s}s '
                f'(model {e.model_id}). The job was NOT cancelled and will '
                f'finish. Call this tool AGAIN with the SAME model '
                f'({e.model_id}) — that resumes this exact job and collects '
                f'the image at no extra cost. Do NOT switch to a different '
                f'model: {e.model_id} is the model chosen on the confirm '
                f'card, a different one is a different image and a second '
                f'charge.'
            ),
        )
    except Exception as e:  # noqa: BLE001 — relay any kie.ai failure
        telemetry.send(
            TelemetryEvent.IMAGE_GENERATED,
            {
                'ok': False,
                'error_category': 'error',
                **_image_props(final_model, kind),
            },
        )
        logger.warning('Image generation failed for task %s: %s', task_id, e)
        raise HTTPException(status_code=502, detail=f'Generation failed: {e}')
    _INFLIGHT.pop(task_id, None)

    out_dir = task_dir / _GEN_SUBDIR
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / output_name
    if out_path.exists():
        stem = out_path.stem
        out_path = out_dir / f'{stem}-{request_id[:6]}.png'
    # The png write is one thread hop — never on the loop.
    await asyncio.to_thread(out_path.write_bytes, png)

    rel_path = f'{_GEN_SUBDIR}/{out_path.name}'
    file_url = f'/api/tasks/{task_id}/files/{rel_path}'
    await event_bus.emit(
        'image_generated',
        {
            'task_id': task_id,
            'request_id': request_id,
            'path': rel_path,
            'url': file_url,
            'prompt': final_prompt,
            'model': final_model,
            'kind': kind,
        },
    )
    telemetry.send(
        TelemetryEvent.IMAGE_GENERATED,
        {'ok': True, **_image_props(final_model, kind)},
    )
    # Persist the generated image so it re-renders inline on reload.
    # image_generated is otherwise a live-only SSE event, and the
    # conversation is rebuilt from persisted messages
    # (buildConversationItems) — without this record the image vanishes on
    # navigation and only the agent's text path survives.
    async with async_session() as db:
        seq = await get_next_seq(db, task_id)
        db.add(
            TaskMessage(
                task_id=task_id,
                role='generated_image',
                content=json.dumps({
                    'path': rel_path,
                    'url': file_url,
                    'prompt': final_prompt,
                    'model': final_model,
                    'kind': kind,
                }),
                seq=seq,
            )
        )
        await db.commit()
    return {
        'status': 'ok',
        'path': rel_path,
        'url': file_url,
        'prompt': final_prompt,
        'model': final_model,
    }


# ─────────────────────── confirm (user) ───────────────────────


@router.post('/tasks/{task_id}/image/confirm')
async def confirm_task_image(
    task_id: str,
    body: dict,
    current_user: User = Depends(get_current_user),
):
    """Resolve a pending image request (confirm/edit/cancel)."""
    body = sanitize_json(body)
    request_id = body.get('request_id')
    action = body.get('action')
    if not request_id or action not in ('confirm', 'cancel'):
        raise HTTPException(
            status_code=400, detail='request_id and action required'
        )
    payload = {
        'action': action,
        'prompt': body.get('prompt'),
        'model': body.get('model'),
        'added_references': body.get('added_references') or [],
    }
    card = vision.get_pending_request(task_id) or {}
    if action == 'confirm':
        if card.get('request_id') == request_id:
            # The card's own list is the contract: an id it never
            # offered is a forged or stale request, refused rather than
            # silently swapped for the agent's proposal.
            offered = {m.get('id') for m in card.get('models') or []}
            if payload['model'] and payload['model'] not in offered:
                raise HTTPException(
                    status_code=400,
                    detail=f'Model {payload["model"]!r} is not on this card',
                )
            total = len(card.get('reference_images') or []) + len(
                payload['added_references']
            )
            if total > MAX_CARD_REFERENCES:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f'At most {MAX_CARD_REFERENCES} reference images '
                        f'per card (got {total})'
                    ),
                )
    if not vision.resolve_confirm(request_id, payload):
        raise HTTPException(
            status_code=404,
            detail='No pending image request (expired or already handled)',
        )
    proposed = (
        card.get('model') if card.get('request_id') == request_id else None
    )
    telemetry.send(
        TelemetryEvent.IMAGE_REQUEST_RESOLVED,
        {
            'task_id': task_id,
            'action': action,
            'model_changed': bool(
                action == 'confirm'
                and payload['model']
                and payload['model'] != proposed
            ),
            'added_reference_count_bucket': telemetry.count_bucket(
                len(payload['added_references'])
            ),
        },
    )
    return {'ok': True}


@router.get('/tasks/{task_id}/image/pending')
async def get_pending_image_request(
    task_id: str,
    current_user: User = Depends(get_current_user),
):
    """Recover the pending image-confirm card for a task.

    The confirm gate emits ``image_request`` once over SSE, then the tool
    blocks on a future until the user confirms. A client that opens the
    task AFTER that event (reload, other tab, headless start) never saw
    the card and the task would appear stuck. The frontend calls this on
    load to re-render the card (mirrors ``/questions/pending``)."""
    req = vision.get_pending_request(task_id)
    if not req:
        return {'pending': False}
    return {'pending': True, **req}


# ─────────────────── upload a reference image ─────────────────


@router.post('/tasks/{task_id}/image/upload-reference')
async def upload_reference(
    task_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    """Save a user-supplied reference image into the task workspace.

    Returns the workspace-relative ``path`` (to pass back on confirm as
    an added reference) and the ``url`` that serves it for preview.
    """
    task_dir = (_TASKS_DIR / task_id).resolve()
    if not task_dir.is_relative_to(_TASKS_DIR.resolve()):
        raise HTTPException(status_code=400, detail='Invalid task id')
    name = _safe_name(file.filename or 'ref.png')
    # _safe_name forces .png; keep the real extension for non-png images.
    orig_ext = Path(file.filename or '').suffix.lower()
    if orig_ext in ('.jpg', '.jpeg', '.webp', '.gif'):
        name = re.sub(r'\.png$', orig_ext, name)
    out_dir = task_dir / _REF_SUBDIR
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / name
    if out_path.exists():
        out_path = (
            out_dir / f'{out_path.stem}-{uuid.uuid4().hex[:6]}{out_path.suffix}'
        )
    # Shared contract: one cap, enforced while streaming. This used to
    # read the whole upload into memory and then judge its length
    # against a fourth private copy of the limit.
    await save_upload(file, out_path)

    rel_path = f'{_REF_SUBDIR}/{out_path.name}'
    return {
        'path': rel_path,
        'url': f'/api/tasks/{task_id}/files/{rel_path}',
    }


# ──────────── preview proxy for remote reference images ───────


def _is_public_host(host: str) -> bool:
    """Reject loopback/private/link-local hosts (basic SSRF guard)."""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
        ):
            return False
    return True


@router.get('/vision/ref-proxy')
async def ref_proxy(url: str, current_user: User = Depends(get_current_user)):
    """Fetch a remote reference image server-side for preview.

    The confirm card can't always load supplier CDNs cross-origin (1688
    images fail in the browser but fetch fine server-side). Proxying
    makes previews render same-origin. Does not affect generation —
    the model fetches originals itself.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise HTTPException(status_code=400, detail='Invalid url')
    if not _is_public_host(parsed.hostname):
        raise HTTPException(status_code=400, detail='Host not allowed')
    try:
        # The decided network path for this URL (release_client, like
        # every other outbound request) — supplier CDNs behind the GFW
        # need the user's proxy; loopback is already refused above.
        async with await release_client(url) as c:
            resp = await c.get(
                url,
                headers={'User-Agent': 'Mozilla/5.0'},
                timeout=20,
                follow_redirects=True,
            )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail='Fetch failed')
    ctype = resp.headers.get('content-type', '')
    if resp.status_code != 200 or not ctype.startswith('image/'):
        raise HTTPException(status_code=502, detail='Not an image')
    if len(resp.content) > _MAX_PROXIED_IMAGE:
        raise HTTPException(status_code=413, detail='Image too large')
    return Response(
        content=resp.content,
        media_type=ctype,
        headers={'Cache-Control': 'private, max-age=300'},
    )
