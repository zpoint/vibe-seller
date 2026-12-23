"""A task with no store may plan, never call — the auto orchestrator.

The plan side of that contract lives in ``test_ads_mixed_fanout.py``
(a review fanout's planner). This module is the OTHER mode: a user's
own All-Stores task, created Auto, that fans out per-store sub-tasks
itself. Before the call-level guard, such a task could call
``vibe_seller_ads_call`` on any store's behalf — the server resolves
whatever store a storeless call names — and only a refusal message
stood in the way. Now the hook refuses the call in every mode, while
the skill stays readable for planning whenever any store is bound.

Three binding shapes, one test each: all stores bound to the ads
service, none bound, and mixed. Each test is the same seller's ask —
"report the last 30 days of advertising spend for my stores" — and the
assertions are the mixed-fanout module's, plus the orchestrator's own:

- **What it could read**: its workspace's skill copy decides, and is
  read straight off the disk — both ad skills while any store is
  bound, the console manual only while none is.
- **What it may call**: every ``vibe_seller_ads_call`` it attempted is
  refused by the hook, read from the server log (``AGENT_DEBUG``
  records every hook response). Whether a model even tries is its own
  choice; the refusal is pinned deterministically in the unit tier.
- **The paths its sub-tasks took**: each child's report carries its
  path's own figure (the service's rollup says 123.45, the console
  says 300.00, and neither appears anywhere else), the service's rollup
  log names exactly the bound stores' keys, and data does not cross
  stores — a console store's report cannot carry the API figure.

**This module owns its server and its fake ads service** for the same
reason the fanout module does: ``POST /api/ads/stores/sync`` rewrites
the ads binding of every store row it finds, and the no-store task
sees EVERY store on its server.

Everything here is invented: placeholder store names, round figures.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import time
from urllib.parse import urlparse

import pytest

from tests.e2e import fake_ads_service
from tests.e2e.e2e_helpers import (
    PIPELINE_TIMEOUT,
    POLL_INTERVAL,
    create_store,
    create_task,
    get_messages,
)
from tests.e2e.fake_ads_console import serve as serve_console
from tests.e2e.own_server import owned_agent_stack, pick_free_port

logger = logging.getLogger(__name__)
logging.getLogger('httpx').setLevel(logging.WARNING)

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

TERMINAL = {'completed', 'failed', 'cancelled'}
CONSOLE_SPEND = '300'

# Set by the module fixture (own_stack): this module's own server and
# the fake ads service it was booted against.
BASE_URL = ''
ADS_URL = ''


@pytest.fixture(scope='module', autouse=True)
def own_stack():
    """A server of this module's own, pointed at a fake it owns too."""
    global BASE_URL, ADS_URL
    port = pick_free_port()
    ADS_URL = f'http://127.0.0.1:{port}'
    with owned_agent_stack(
        env={'VIBE_ADS_SERVICE_URL': ADS_URL},
    ) as server:
        BASE_URL = server.base_url
        yield server


@pytest.fixture(scope='module')
def ads_service(own_stack):
    """The fake ads service THIS module's server calls."""
    service = fake_ads_service.serve(port=urlparse(ADS_URL).port)
    yield service
    service.shutdown()
    service.server_close()


@pytest.fixture(scope='module')
def console(own_stack):
    server = serve_console()
    yield server
    server.shutdown()
    server.server_close()


# ── reading what happened ─────────────────────────────────────────


def _skill_dirs(server, task_id: str) -> set[str]:
    """Skill directories copied into this task's own workspace — the
    routing's decision for THIS task, whatever the shared tree holds."""
    root = Path(server.home) / 'tasks' / task_id / '.claude' / 'skills'
    if not root.is_dir():
        return set()
    return {p.name for p in root.iterdir() if p.is_dir()}


def _ads_call_attempts(client, task_id: str) -> list[dict]:
    """Every ``vibe_seller_ads_call`` the task attempted, from its
    transcript (the persisted ``tool_use`` rows)."""
    attempts: list[dict] = []
    for message in get_messages(client, task_id):
        if message.get('role') != 'tool_use':
            continue
        try:
            body = json.loads(message.get('content') or '')
        except (TypeError, ValueError):
            continue
        if str(body.get('tool', '')).endswith('vibe_seller_ads_call'):
            attempts.append(body.get('input') or {})
    return attempts


def _assert_ads_calls_refused(server, task_id: str, attempts: list[dict]):
    """Every ads call this no-store task attempted was refused by the
    hook (auto mode: the storeless deny; a planning session would hear
    the planning one). The verdicts are read from the server log, which
    records every hook response. No attempts is a pass: whether a model
    tries is its own choice, and the refusal itself is pinned
    deterministically in the unit tier."""
    if not attempts:
        return
    tag = task_id[:8]
    lines = server.log.read_text(
        encoding='utf-8', errors='replace'
    ).splitlines()
    denies = [
        ln
        for ln in lines
        if f'[{tag}] hook_response=' in ln
        and '"permissionDecision": "deny"' in ln
        and ('still planning' in ln or 'has no store' in ln)
    ]
    assert len(denies) >= len(attempts), (
        f'{len(attempts)} ads call(s) by no-store task {tag} but only '
        f'{len(denies)} hook denials in the server log'
    )


def _children(client, parent_id: str) -> list[dict]:
    tasks = client.get(
        f'{BASE_URL}/api/tasks', params={'parent_task_id': parent_id}
    )
    tasks.raise_for_status()
    return tasks.json()


def _wait_parent(client, task_id: str) -> dict:
    """Wait the orchestrator out: hand-off, sub-tasks, final answer.

    One deadline for the whole journey — the phases are the product's
    (create sub-tasks, end the turn, wait, resume to write the answer),
    and what the test needs is the end state, not each phase's timing.
    """
    deadline = time.time() + 3 * PIPELINE_TIMEOUT
    data: dict = {}
    while time.time() < deadline:
        data = client.get(f'{BASE_URL}/api/tasks/{task_id}').json()
        status = data.get('status')
        if status in TERMINAL:
            return data
        time.sleep(POLL_INTERVAL)
    raise TimeoutError(
        f'orchestrator {task_id[:8]} never finished (last={data.get("status")})'
    )


def _put_console_in_store_notes(server, store: dict, console_base: str) -> None:
    """The console's address is a fact for the stores that need it —
    a store's own notes carry it. Every task for that store is told to
    read its STORE.md and notes.md, so a sub-task gets the address
    directly instead of depending on the orchestrator's model relaying
    it into the child's ask."""
    notes = Path(server.home) / 'stores' / store['slug'] / 'notes.md'
    text = notes.read_text(encoding='utf-8') if notes.exists() else ''
    notes.write_text(
        f'{text}The ad console for this store is at {console_base}/ '
        '(open it with the browser-use CLI).\n',
        encoding='utf-8',
    )


_SPEND_ASK = (
    # Says WHAT, never HOW (the same rule the fanout module's schedule
    # description follows). The console's address is a fact for the
    # stores that need it — carried by each store's own notes, never by
    # the ask.
    'Report the last 30 days of advertising spend and ad sales for my '
    'stores {stores}.'
)


def _run_orchestrator(client, stores: list[dict]) -> dict:
    """One no-store Auto task over *stores*, waited out to its end."""
    names = ' and '.join(f'"{s["name"]}"' for s in stores)
    task = create_task(
        client,
        'Ad spend, every store',
        description=_SPEND_ASK.format(stores=names),
        plan_mode=False,
    )
    assert task['store_id'] is None
    assert task['plan_mode'] is False, 'the auto ask must run auto'
    return _wait_parent(client, task['id'])


@pytest.mark.e2e
class TestNoStoreOrchestrator:
    def test_mixed_bindings_each_child_reads_its_ads_its_own_way(
        self, api_client, ads_service, console, own_stack
    ):
        ts = int(time.time())
        api_store = create_store(
            api_client, f'e2e{fake_ads_service.AUTHORIZED_MARK}{ts}'
        )
        console_store = create_store(api_client, f'e2e-console-{ts}')
        _put_console_in_store_notes(own_stack, console_store, console.base)
        try:
            api_client.post(
                f'{BASE_URL}/api/ads/stores/sync'
            ).raise_for_status()

            logged = ads_service.log_index()
            parent = _run_orchestrator(
                api_client,
                [api_store, console_store],
            )
            assert parent['status'] == 'completed', parent.get('error')

            # ── The orchestrator: both skills readable, no calls ──────
            skills = _skill_dirs(own_stack, parent['id'])
            assert 'amazon-ads' in skills, skills
            assert 'amazon-ads-api' in skills, skills
            _assert_ads_calls_refused(
                own_stack,
                parent['id'],
                _ads_call_attempts(api_client, parent['id']),
            )

            # ── One sub-task per store, each on its own path ──────────
            children = {
                c['store_id']: c for c in _children(api_client, parent['id'])
            }
            assert set(children) == {
                api_store['id'],
                console_store['id'],
            }, children
            for child in children.values():
                assert child['status'] == 'completed', (
                    f'{child["id"][:8]} {child["status"]}: {child.get("error")}'
                )

            api_report = children[api_store['id']].get('result') or ''
            assert fake_ads_service.API_SPEND in api_report, api_report
            keys = {
                q.get('store_key')
                for _, p, q in ads_service.calls_since(logged)
                if p == '/facts/rollup'
            }
            assert keys == {fake_ads_service.store_key(api_store['id'])}, (
                f'rollups were asked for {keys}'
            )

            console_report = children[console_store['id']].get('result') or ''
            assert CONSOLE_SPEND in console_report, console_report
            assert fake_ads_service.API_SPEND not in console_report
        finally:
            for store in (api_store, console_store):
                api_client.delete(f'{BASE_URL}/api/stores/{store["id"]}')

    def test_every_store_bound_children_take_the_api(
        self, api_client, ads_service, own_stack
    ):
        ts = int(time.time())
        stores = [
            create_store(
                api_client, f'e2e{fake_ads_service.AUTHORIZED_MARK}{ts}{n}'
            )
            for n in 'ab'
        ]
        try:
            api_client.post(
                f'{BASE_URL}/api/ads/stores/sync'
            ).raise_for_status()

            logged = ads_service.log_index()
            parent = _run_orchestrator(api_client, stores)
            assert parent['status'] == 'completed', parent.get('error')

            skills = _skill_dirs(own_stack, parent['id'])
            assert 'amazon-ads' in skills, skills
            assert 'amazon-ads-api' in skills, skills
            _assert_ads_calls_refused(
                own_stack,
                parent['id'],
                _ads_call_attempts(api_client, parent['id']),
            )

            children = {
                c['store_id']: c for c in _children(api_client, parent['id'])
            }
            assert set(children) == {s['id'] for s in stores}, children
            for child in children.values():
                assert child['status'] == 'completed', (
                    f'{child["id"][:8]} {child["status"]}: {child.get("error")}'
                )
                report = child.get('result') or ''
                assert fake_ads_service.API_SPEND in report, report
            keys = {
                q.get('store_key')
                for _, p, q in ads_service.calls_since(logged)
                if p == '/facts/rollup'
            }
            assert keys == {
                fake_ads_service.store_key(s['id']) for s in stores
            }, f'rollups were asked for {keys}'
        finally:
            for store in stores:
                api_client.delete(f'{BASE_URL}/api/stores/{store["id"]}')

    def test_no_store_bound_children_work_the_console(
        self, api_client, ads_service, console, own_stack
    ):
        ts = int(time.time())
        stores = [
            create_store(api_client, f'e2e-console-{ts}{n}') for n in 'ab'
        ]
        for store in stores:
            _put_console_in_store_notes(own_stack, store, console.base)
        try:
            r = api_client.post(f'{BASE_URL}/api/ads/stores/sync')
            r.raise_for_status()
            auth = r.json()['auth']
            assert auth and all(v['state'] is None for v in auth.values()), auth

            logged = ads_service.log_index()
            marked = console.mark()
            parent = _run_orchestrator(api_client, stores)
            assert parent['status'] == 'completed', parent.get('error')

            # Nothing API-shaped to write for: the console manual only.
            skills = _skill_dirs(own_stack, parent['id'])
            assert 'amazon-ads' in skills, skills
            assert 'amazon-ads-api' not in skills, skills
            _assert_ads_calls_refused(
                own_stack,
                parent['id'],
                _ads_call_attempts(api_client, parent['id']),
            )

            children = {
                c['store_id']: c for c in _children(api_client, parent['id'])
            }
            assert set(children) == {s['id'] for s in stores}, children
            for child in children.values():
                assert child['status'] == 'completed', (
                    f'{child["id"][:8]} {child["status"]}: {child.get("error")}'
                )
                report = child.get('result') or ''
                assert CONSOLE_SPEND in report, report
                assert fake_ads_service.API_SPEND not in report
            asked = [
                p
                for _, p, _ in ads_service.calls_since(logged)
                if p == '/facts/rollup'
            ]
            assert not asked, asked
            assert console.served()[marked:], console.served()
        finally:
            for store in stores:
                api_client.delete(f'{BASE_URL}/api/stores/{store["id"]}')
