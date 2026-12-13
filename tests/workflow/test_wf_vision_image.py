"""Workflow tests for the confirm-gated image generation flow.

Exercises the real API + event bus (kie.ai stubbed via VISION_FAKE):
  - config PUT (admin) then GET returns masked, never the secret
  - generate fails immediately (400) when no key is configured
  - the full gate: generate emits image_request, blocks; confirm with an
    edited prompt resolves it; the PNG is saved and image_generated fires
  - cancel returns a cancelled status and writes nothing
"""

import asyncio
from datetime import UTC, datetime
import json
import shutil
import uuid

import httpx
import pytest

from app import vision
from app.events.bus import event_bus
from app.models.task import Task
from app.routers import vision as vision_router
from app.workspace.manager import VIBE_SELLER_DIR

pytestmark = pytest.mark.workflow

_TASKS_DIR = VIBE_SELLER_DIR / 'tasks'


async def _drain_until(queue, event_type, timeout=5.0):
    """Return the first bus payload of ``event_type`` within timeout."""

    async def _loop():
        while True:
            raw = await queue.get()
            data = json.loads(raw)
            if data.get('type') == event_type:
                return data

    return await asyncio.wait_for(_loop(), timeout)


async def test_config_put_get_masked(admin_client, tmp_path, monkeypatch):
    monkeypatch.setattr(vision, 'VISION_CONFIG_PATH', tmp_path / 'vision.json')
    monkeypatch.delenv('KIE_API_KEY', raising=False)

    r = await admin_client.put(
        '/api/vision/config', json={'kie_api_key': 'sk-secret-9876'}
    )
    assert r.status_code == 200
    assert r.json()['kie_api_key_set'] is True

    g = await admin_client.get('/api/vision/config')
    body = g.json()
    assert body['kie_api_key_set'] is True
    assert body['kie_api_key_masked'].endswith('9876')
    assert 'secret' not in body['kie_api_key_masked']  # body never leaks
    # models is the rich catalog (id + provider + label + price hints).
    ids = [m['id'] for m in body['models']]
    assert 'nano-banana-pro-2k' in ids
    assert body['default_model'] == 'nano-banana-pro-2k'
    assert all(
        {'provider', 'label', 'usd', 'cny'} <= set(m) for m in body['models']
    )


async def test_generate_fails_without_key(admin_client, monkeypatch):
    monkeypatch.delenv('KIE_API_KEY', raising=False)
    monkeypatch.delenv('VISION_FAKE', raising=False)
    monkeypatch.setattr(vision, 'load_vision_config', lambda: {})

    tid = str(uuid.uuid4())
    r = await admin_client.post(
        f'/api/tasks/{tid}/image/generate',
        json={'prompt': 'a main image', 'model': 'nano-banana-pro-2k'},
    )
    assert r.status_code == 400
    assert 'not configured' in r.json()['detail']


async def test_confirm_flow_saves_and_emits(admin_client, monkeypatch):
    monkeypatch.setenv('VISION_FAKE', '1')  # no network
    tid = str(uuid.uuid4())
    task_dir = _TASKS_DIR / tid
    queue = event_bus.subscribe()
    try:
        gen = asyncio.create_task(
            admin_client.post(
                f'/api/tasks/{tid}/image/generate',
                json={
                    'prompt': '主图：纯白背景',
                    'model': 'nano-banana-pro-2k',
                    'output_name': 'main.png',
                    'kind': 'main',
                },
            )
        )
        req = await _drain_until(queue, 'image_request')
        assert req['task_id'] == tid
        assert req['prompt'] == '主图：纯白背景'
        request_id = req['request_id']

        # User edits the prompt, then confirms.
        c = await admin_client.post(
            f'/api/tasks/{tid}/image/confirm',
            json={
                'request_id': request_id,
                'action': 'confirm',
                'prompt': '主图：纯白背景，产品占85%',
                'model': 'nano-banana-pro-2k',
            },
        )
        assert c.json()['ok'] is True

        gen_resp = await asyncio.wait_for(gen, timeout=10)
        body = gen_resp.json()
        assert body['status'] == 'ok'
        assert body['prompt'] == '主图：纯白背景，产品占85%'  # edit won
        assert body['path'] == 'generated_images/main.png'

        saved = task_dir / 'generated_images' / 'main.png'
        assert saved.is_file()
        assert saved.read_bytes()[:8] == b'\x89PNG\r\n\x1a\n'

        # A generating-in-progress event fires between confirm and the
        # finished image, so the UI can show a real "generating…" state.
        gen_ing = await _drain_until(queue, 'image_generating')
        assert gen_ing['request_id'] == request_id
        assert gen_ing['model'] == 'nano-banana-pro-2k'

        gen_evt = await _drain_until(queue, 'image_generated')
        assert gen_evt['request_id'] == request_id
        assert (
            gen_evt['url']
            == f'/api/tasks/{tid}/files/generated_images/main.png'
        )

        # The image is persisted as a message so it re-renders on reload
        # (image_generated alone is a live-only SSE event).
        msgs = (await admin_client.get(f'/api/tasks/{tid}/messages')).json()
        gen_msgs = [m for m in msgs if m['role'] == 'generated_image']
        assert len(gen_msgs) == 1
        payload = json.loads(gen_msgs[0]['content'])
        assert payload['path'] == 'generated_images/main.png'
        assert payload['url'] == (
            f'/api/tasks/{tid}/files/generated_images/main.png'
        )
    finally:
        event_bus.unsubscribe(queue)
        shutil.rmtree(task_dir, ignore_errors=True)


async def test_no_pending_image_request(admin_client):
    r = await admin_client.get(f'/api/tasks/{uuid.uuid4()}/image/pending')
    assert r.status_code == 200
    assert r.json() == {'pending': False}


async def test_pending_image_request_recoverable(admin_client, monkeypatch):
    """A client that opens the task AFTER image_request fired can recover
    the confirm card via GET …/image/pending, then confirm it."""
    monkeypatch.setenv('VISION_FAKE', '1')
    tid = str(uuid.uuid4())
    task_dir = _TASKS_DIR / tid
    queue = event_bus.subscribe()
    try:
        gen = asyncio.create_task(
            admin_client.post(
                f'/api/tasks/{tid}/image/generate',
                json={
                    'prompt': '主图：纯白背景',
                    'model': 'nano-banana-pro-2k',
                    'reference_images': ['uploads/ref.png'],
                    'output_name': 'main.png',
                    'kind': 'main',
                },
            )
        )
        req = await _drain_until(queue, 'image_request')
        rid = req['request_id']

        # Recover the card (no SSE replay — this is the reconnect path).
        p = (await admin_client.get(f'/api/tasks/{tid}/image/pending')).json()
        assert p['pending'] is True
        assert p['request_id'] == rid
        assert p['prompt'] == '主图：纯白背景'
        assert p['reference_images'] == ['uploads/ref.png']
        assert p['kind'] == 'main'
        # models is the rich catalog (id + provider + label + price hints),
        # the same shape the live image_request event carries.
        assert 'nano-banana-pro-2k' in [m['id'] for m in p['models']]

        # Confirming it clears the pending state.
        c = await admin_client.post(
            f'/api/tasks/{tid}/image/confirm',
            json={'request_id': rid, 'action': 'confirm'},
        )
        assert c.json()['ok'] is True
        await asyncio.wait_for(gen, timeout=10)
        p2 = (await admin_client.get(f'/api/tasks/{tid}/image/pending')).json()
        assert p2 == {'pending': False}
    finally:
        event_bus.unsubscribe(queue)
        shutil.rmtree(task_dir, ignore_errors=True)


async def test_followup_interrupts_pending_confirm(
    admin_client, install_fake_agent, override_async_session, monkeypatch
):
    """A follow-up sent while the confirm card is shown (NOT generating)
    INTERRUPTS the gate: the parked generate returns ``interrupted`` (no
    image made) and the card is retired via ``image_request_interrupted``,
    instead of buffering behind the blocked tool call."""
    monkeypatch.setenv('VISION_FAKE', '1')
    tid = str(uuid.uuid4())
    task_dir = _TASKS_DIR / tid
    now = datetime.now(UTC).isoformat()
    async with override_async_session() as db:
        db.add(
            Task(
                id=tid,
                title='white bg main',
                created_by='system',
                status='running',
                created_at=now,
                updated_at=now,
            )
        )
        await db.commit()
    # So POST /messages takes the live send_message path (no real spawn).
    install_fake_agent._running[tid] = True

    queue = event_bus.subscribe()
    try:
        gen = asyncio.create_task(
            admin_client.post(
                f'/api/tasks/{tid}/image/generate',
                json={
                    'prompt': '主图：纯白背景',
                    'model': 'nano-banana-pro-2k',
                    'output_name': 'main.png',
                    'kind': 'main',
                },
            )
        )
        req = await _drain_until(queue, 'image_request')

        # User sends a chat message instead of confirming the card.
        m = await admin_client.post(
            f'/api/tasks/{tid}/messages',
            json={'content': '其实只有一张图，两张都是参考图'},
        )
        assert m.status_code == 200

        # The parked generate returns interrupted — nothing was generated.
        resp = await asyncio.wait_for(gen, timeout=10)
        assert resp.json()['status'] == 'interrupted'
        assert not (task_dir / 'generated_images').exists()

        # The card is retired with the truthful interrupted event (NOT the
        # "replaced by a newer request" expired event).
        ev = await _drain_until(queue, 'image_request_interrupted')
        assert ev['request_id'] == req['request_id']

        # And the follow-up was delivered to the agent, not dropped.
        assert any(
            c.task_id == tid and c.action == 'send_message'
            for c in install_fake_agent.calls
        )

        # Once interrupted, the card is no longer recoverable as pending.
        p = (await admin_client.get(f'/api/tasks/{tid}/image/pending')).json()
        assert p == {'pending': False}
    finally:
        event_bus.unsubscribe(queue)
        shutil.rmtree(task_dir, ignore_errors=True)


async def test_upload_reference_saves_file(admin_client):
    tid = str(uuid.uuid4())
    task_dir = _TASKS_DIR / tid
    try:
        r = await admin_client.post(
            f'/api/tasks/{tid}/image/upload-reference',
            files={
                'file': ('my ref.png', b'\x89PNG\r\n\x1a\nfake', 'image/png')
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert body['path'].startswith('generated_images/refs/')
        assert (task_dir / body['path']).is_file()
        assert body['url'] == f'/api/tasks/{tid}/files/{body["path"]}'
    finally:
        shutil.rmtree(task_dir, ignore_errors=True)


async def test_added_references_merged_into_generation(
    admin_client, monkeypatch
):
    monkeypatch.setenv('VISION_FAKE', '1')
    captured = {}

    async def _fake_gen(*, prompt, model, reference_images, task_dir, **kw):
        captured['refs'] = reference_images
        return b'\x89PNG\r\n\x1a\nx'

    monkeypatch.setattr(vision, 'generate_image', _fake_gen)

    tid = str(uuid.uuid4())
    task_dir = _TASKS_DIR / tid
    queue = event_bus.subscribe()
    try:
        gen = asyncio.create_task(
            admin_client.post(
                f'/api/tasks/{tid}/image/generate',
                json={
                    'prompt': 'p',
                    'model': 'nano-banana-pro-2k',
                    'reference_images': ['https://example.com/a.jpg'],
                },
            )
        )
        req = await _drain_until(queue, 'image_request')
        await admin_client.post(
            f'/api/tasks/{tid}/image/confirm',
            json={
                'request_id': req['request_id'],
                'action': 'confirm',
                'added_references': ['generated_images/refs/mine.png'],
            },
        )
        await asyncio.wait_for(gen, timeout=10)
        # Agent's reference plus the user-added one both reach generation.
        assert captured['refs'] == [
            'https://example.com/a.jpg',
            'generated_images/refs/mine.png',
        ]
    finally:
        event_bus.unsubscribe(queue)
        shutil.rmtree(task_dir, ignore_errors=True)


async def test_new_request_supersedes_pending(admin_client, monkeypatch):
    """Single-pending-per-task: a second generate for the same task
    resolves the first as 'superseded' and emits image_request_expired
    for the old card. Confirms never time out otherwise."""
    monkeypatch.setenv('VISION_FAKE', '1')
    tid = str(uuid.uuid4())
    task_dir = _TASKS_DIR / tid
    queue = event_bus.subscribe()
    try:
        gen1 = asyncio.create_task(
            admin_client.post(
                f'/api/tasks/{tid}/image/generate',
                json={'prompt': 'first', 'model': 'nano-banana-pro-2k'},
            )
        )
        req1 = await _drain_until(queue, 'image_request')

        gen2 = asyncio.create_task(
            admin_client.post(
                f'/api/tasks/{tid}/image/generate',
                json={'prompt': 'second', 'model': 'nano-banana-pro-2k'},
            )
        )
        expired = await _drain_until(queue, 'image_request_expired')
        assert expired['request_id'] == req1['request_id']

        body1 = (await asyncio.wait_for(gen1, timeout=10)).json()
        assert body1['status'] == 'superseded'

        req2 = await _drain_until(queue, 'image_request')
        assert req2['prompt'] == 'second'
        await admin_client.post(
            f'/api/tasks/{tid}/image/confirm',
            json={'request_id': req2['request_id'], 'action': 'confirm'},
        )
        body2 = (await asyncio.wait_for(gen2, timeout=10)).json()
        assert body2['status'] == 'ok'
    finally:
        event_bus.unsubscribe(queue)
        shutil.rmtree(task_dir, ignore_errors=True)


# Chat-attachment upload coverage moved to
# tests/workflow/test_wf_chat_attachments.py (stage-until-send redesign).


async def test_ref_proxy_rejects_bad_and_private_urls(admin_client):
    # Non-http scheme is rejected.
    r = await admin_client.get(
        '/api/vision/ref-proxy', params={'url': 'ftp://x/y'}
    )
    assert r.status_code == 400
    # SSRF guard: loopback/private hosts are rejected.
    for host in ('127.0.0.1', 'localhost', '10.0.0.5', '169.254.1.1'):
        rp = await admin_client.get(
            '/api/vision/ref-proxy',
            params={'url': f'http://{host}/x.png'},
        )
        assert rp.status_code == 400, host


async def test_cancel_flow_writes_nothing(admin_client, monkeypatch):
    monkeypatch.setenv('VISION_FAKE', '1')
    tid = str(uuid.uuid4())
    task_dir = _TASKS_DIR / tid
    queue = event_bus.subscribe()
    try:
        gen = asyncio.create_task(
            admin_client.post(
                f'/api/tasks/{tid}/image/generate',
                json={'prompt': 'x', 'model': 'nano-banana-pro-2k'},
            )
        )
        req = await _drain_until(queue, 'image_request')
        await admin_client.post(
            f'/api/tasks/{tid}/image/confirm',
            json={'request_id': req['request_id'], 'action': 'cancel'},
        )
        body = (await asyncio.wait_for(gen, timeout=10)).json()
        assert body['status'] == 'cancelled'
        assert not (task_dir / 'generated_images').exists()
    finally:
        event_bus.unsubscribe(queue)
        shutil.rmtree(task_dir, ignore_errors=True)


async def test_timeout_then_retry_resumes_same_kie_job(
    admin_client, monkeypatch
):
    """A poll-budget timeout must not orphan the paid-for image.

    kie.ai does not cancel a job when we stop polling — it finishes and is
    billed. So the router keeps the taskId and the agent's retry with the
    SAME model resumes that job instead of creating (and paying for) a
    second one. Regression: a live 4K generation timed out at 4m17s, the
    agent silently switched to a cheaper 2K model, and the 4K image the
    user had chosen on the confirm card was paid for and thrown away.
    """
    monkeypatch.setenv('VISION_FAKE', '1')
    calls = []

    async def _gen(*, prompt, model, reference_images, task_dir, **kw):
        calls.append({'model': model, 'resume': kw.get('resume_task_id')})
        if len(calls) == 1:
            raise vision.GenerationTimeout('kie-job-7', 600, model)
        return b'\x89PNG\r\n\x1a\nx'

    monkeypatch.setattr(vision, 'generate_image', _gen)

    tid = str(uuid.uuid4())
    task_dir = _TASKS_DIR / tid
    queue = event_bus.subscribe()
    try:
        for attempt in range(2):
            gen = asyncio.create_task(
                admin_client.post(
                    f'/api/tasks/{tid}/image/generate',
                    json={'prompt': 'p', 'model': 'nano-banana-pro-4k'},
                )
            )
            req = await _drain_until(queue, 'image_request')
            await admin_client.post(
                f'/api/tasks/{tid}/image/confirm',
                json={'request_id': req['request_id'], 'action': 'confirm'},
            )
            resp = await asyncio.wait_for(gen, timeout=10)
            if attempt == 0:
                # 504, and the message must steer the agent back to the
                # same model rather than a cheaper substitute.
                assert resp.status_code == 504
                detail = resp.json()['detail']
                assert 'nano-banana-pro-4k' in detail
                assert 'SAME model' in detail
                assert 'no extra cost' in detail
            else:
                assert resp.status_code == 200

        # First call created a job; the retry resumed that exact job.
        assert calls[0]['resume'] is None
        assert calls[1]['resume'] == 'kie-job-7'
        # Handle is consumed — a third call would start fresh, not
        # re-collect a job already downloaded.
        assert tid not in vision_router._INFLIGHT
    finally:
        event_bus.unsubscribe(queue)
        vision_router._INFLIGHT.pop(tid, None)
        shutil.rmtree(task_dir, ignore_errors=True)


async def test_inflight_handle_is_not_reused_for_a_different_model(
    admin_client, monkeypatch
):
    """Resuming another model's job would return the wrong image, so the
    handle only applies to a retry of the SAME model."""
    tid = str(uuid.uuid4())
    vision_router._INFLIGHT[tid] = ('kie-job-9', 'nano-banana-pro-4k')
    try:
        assert vision_router._take_inflight(tid, 'gpt-image-2-2k') is None
        # Non-matching lookup must not consume the handle either.
        assert vision_router._INFLIGHT[tid] == (
            'kie-job-9',
            'nano-banana-pro-4k',
        )
        assert (
            vision_router._take_inflight(tid, 'nano-banana-pro-4k')
            == 'kie-job-9'
        )
        assert tid not in vision_router._INFLIGHT
    finally:
        vision_router._INFLIGHT.pop(tid, None)


async def test_confirm_and_generation_telemetry(admin_client, monkeypatch):
    monkeypatch.setenv('VISION_FAKE', '1')
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        'app.telemetry.send',
        lambda e, p=None: events.append((e, dict(p or {}))),
    )
    tid = str(uuid.uuid4())
    queue = event_bus.subscribe()
    try:
        gen = asyncio.create_task(
            admin_client.post(
                f'/api/tasks/{tid}/image/generate',
                json={
                    'prompt': 'white background',
                    'model': 'nano-banana-pro-2k',
                    'kind': 'main',
                },
            )
        )
        req = await _drain_until(queue, 'image_request')
        c = await admin_client.post(
            f'/api/tasks/{tid}/image/confirm',
            json={
                'request_id': req['request_id'],
                'action': 'confirm',
                'model': 'nano-banana-pro-2k',
                'added_references': ['uploads/ref.png'],
            },
        )
        assert c.json()['ok'] is True
        await asyncio.wait_for(gen, timeout=10)
    finally:
        event_bus.unsubscribe(queue)
        shutil.rmtree(_TASKS_DIR / tid, ignore_errors=True)
    resolved = [p for e, p in events if e == 'image_request_resolved']
    assert resolved == [
        {
            'task_id': tid,
            'action': 'confirm',
            'model_changed': False,
            'added_reference_count_bucket': '1-5',
        }
    ]
    generated = [p for e, p in events if e == 'image_generated']
    assert len(generated) == 1
    assert generated[0]['ok'] is True
    assert 'model' not in generated[0]
    assert generated[0]['kind'] == 'main'
    assert generated[0]['price_bucket'] != 'unknown'


@pytest.mark.parametrize(
    ('kind', 'sent'),
    [
        ('Infographic', 'infographic'),
        ('', 'none'),
        ('widget-006', 'other'),
        ('acme-shop', 'other'),
    ],
)
def test_image_kind_is_reported_from_a_fixed_set(kind, sent):
    props = vision_router._image_props('nano-banana-pro-2k', kind)
    assert props['kind'] == sent
    assert 'model' not in props


async def test_ref_proxy_rides_the_decided_path(admin_client, monkeypatch):
    """The reference-image fetch goes through release_client.

    Fails on the pre-fix code, where the route built a bare
    ``httpx.AsyncClient`` (env-proxy only, no decided path).
    """
    calls: list = []

    async def fake_release_client(*sources):
        calls.append(sources)

        def handler(request):
            return httpx.Response(
                200,
                content=b'\x89PNG\r\n\x1a\n',
                headers={'content-type': 'image/png'},
            )

        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(vision_router, 'release_client', fake_release_client)
    # The SSRF host check (which resolves DNS) has its own negative
    # test above; stub it here so this test stays about the client.
    monkeypatch.setattr(vision_router, '_is_public_host', lambda host: True)
    r = await admin_client.get(
        '/api/vision/ref-proxy', params={'url': 'https://example.com/x.png'}
    )
    assert r.status_code == 200
    assert r.content.startswith(b'\x89PNG')
    assert calls == [('https://example.com/x.png',)]
