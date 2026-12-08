"""E2E: the mirror semantics + the schedule, against a real server.

Companion to ``test_sync_scheduler_e2e.py`` — but this file OWNS its
whole stack: its own fake GitHub, its own fake ads service and its own
server (a dedicated free port + a dedicated temp ``VIBE_HOME``),
started and stopped by the module fixture in ``tests/e2e/own_server.py``
terms. It never touches the shared e2e server or the shared home.

That ownership is the point: this suite RESTARTS its server mid-run —
that is how it gets a chosen cadence, a chosen ``install_id`` and a
chosen ``last_ok_at`` — and a restart of the SHARED server would fail
every other worker's in-flight tasks. ``own_server`` refuses the
shared port outright, so it cannot happen even by mistake.
"""

from datetime import UTC, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time

import httpx
import pytest

from tests.e2e import fake_ads_service
from tests.e2e.own_server import SYNC_SWITCHES_ON, OwnServer, pick_free_port
from tests.fixtures.fake_github import FakeGitHub

pytestmark = pytest.mark.e2e

# Set by the module fixture (owned_stack) to THIS suite's own stack —
# this module never reads the shared harness's base URL or home.
BASE_URL = ''
PORT = 0
FAKE = ''
VIBE_HOME = Path()
SKILLS = VIBE_HOME / '.claude' / 'skills'
RUN_RE = re.compile(r'sync:\S+ reason=\S+ status=\S+')
# While these rows run, nothing ticks on its own: every sync is one the
# test asked for, so `status == 'updated'` means THIS run wrote it.
LONG = 'skills=3600,knowledge=3600,presets=3600,email=3600,daemon_reaper=3600'

# The module's own server — created by owned_stack, used by
# restart_server() and stopped by the fixture.
_OWNED: OwnServer | None = None


def control(**body) -> None:
    httpx.post(
        f'{FAKE}/__control',
        headers={'x-control': json.dumps(body)},
        timeout=10,
    ).raise_for_status()


def counts() -> dict:
    return httpx.get(f'{FAKE}/__counts', timeout=10).json()['counts']


def server_log() -> Path:
    explicit = os.environ.get('E2E_SERVER_LOG')
    return (
        Path(explicit)
        if explicit
        else sorted(Path('logs').glob('backend_*.log'))[-1]
    )


def run_lines(name: str | None = None) -> list[str]:
    lines = [
        ln
        for ln in server_log()
        .read_text(errors='replace', encoding='utf-8')
        .splitlines()
        if RUN_RE.search(ln)
    ]
    return [ln for ln in lines if f'sync:{name} ' in ln] if name else lines


def wait_for(name: str, count: int, timeout: float = 90) -> list[str]:
    deadline = time.time() + timeout
    lines: list[str] = []
    while time.time() < deadline:
        lines = run_lines(name)
        if len(lines) >= count:
            return lines
        time.sleep(2)
    raise AssertionError(f'{name}: {len(lines)} run lines, wanted {count}')


def sync_job(name: str, timeout: float = 90) -> dict:
    resp = httpx.post(f'{BASE_URL}/api/sync/{name}/run', timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def status() -> dict:
    return httpx.get(f'{BASE_URL}/api/sync/status', timeout=10).json()


def job_row(name: str) -> dict:
    return next(j for j in status()['jobs'] if j['name'] == name)


def wait_health(timeout: float = 60) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if (
                httpx.get(f'{BASE_URL}/api/health', timeout=2).status_code
                == 200
            ):
                return
        except httpx.HTTPError:
            pass
        time.sleep(1)
    raise AssertionError(f'server on {BASE_URL} did not come up')


def restart_server(env: dict | None = None) -> None:
    """Restart THIS suite's own server — never the shared one."""
    assert _OWNED is not None, 'owned_stack fixture did not run'
    _OWNED.start(env=env)


def set_sync_state(job: str, *, last_ok_at: str) -> None:
    """Write the job's ``last_ok_at`` the way an operator's DB edit would."""
    db = sqlite3.connect(VIBE_HOME / 'data' / 'vibe_seller.db')
    try:
        db.execute(
            'UPDATE sync_state SET last_ok_at = ? WHERE job_name = ?',
            (last_ok_at, job),
        )
        db.commit()
    finally:
        db.close()


def install_id() -> str:
    return (
        (VIBE_HOME / 'data' / 'install_id').read_text(encoding='utf-8').strip()
    )


def set_install_id(value: str) -> None:
    (VIBE_HOME / 'data' / 'install_id').write_text(value, encoding='utf-8')


def utcnow() -> str:
    return datetime.now(UTC).isoformat()


@pytest.fixture(scope='module', autouse=True)
def owned_stack(tmp_path_factory):
    """THIS suite's own fake GitHub, ads fake and server.

    Everything the tests touch lives here: the fake GitHub serves on
    its own port (``/__control``-driven), the ads fake answers on its
    fixed port, and the server gets a free port + a temp ``VIBE_HOME``
    seeded by the app's own init. The shared e2e server and home are
    never read or written.
    """
    global _OWNED, BASE_URL, PORT, VIBE_HOME, SKILLS, FAKE

    fake = FakeGitHub()
    fake_url = fake.start().rstrip('/')
    # Its own ads fake on a free port, for its own server: the fixed port
    # belongs to the shared server's tests (see fake_ads_service.serve).
    ads = fake_ads_service.serve(port=0)
    ads_url = fake_ads_service.url_of(ads)

    home = tmp_path_factory.mktemp('sync-mirror-home')
    server = OwnServer(
        port=pick_free_port(),
        home=home,
        env={
            **fake.urls(),
            **SYNC_SWITCHES_ON,
            'VIBE_ADS_SERVICE_URL': ads_url,
        },
    )
    _OWNED = server
    BASE_URL = server.base_url
    PORT = server.port
    VIBE_HOME = server.home
    SKILLS = server.home / '.claude' / 'skills'
    FAKE = fake_url
    previous_log = os.environ.get('E2E_SERVER_LOG')
    previous_ads = os.environ.get('VIBE_ADS_SERVICE_URL')
    os.environ['E2E_SERVER_LOG'] = str(server.log)
    os.environ['VIBE_ADS_SERVICE_URL'] = ads_url

    server.start(
        env={'VIBE_SYNC_CADENCE_OVERRIDE': LONG, 'VIBE_SYNC_JITTER': '0'}
    )
    yield server

    server.stop()
    fake.stop()
    ads.shutdown()
    ads.server_close()
    if previous_log is None:
        os.environ.pop('E2E_SERVER_LOG', None)
    else:
        os.environ['E2E_SERVER_LOG'] = previous_log
    if previous_ads is None:
        os.environ.pop('VIBE_ADS_SERVICE_URL', None)
    else:
        os.environ['VIBE_ADS_SERVICE_URL'] = previous_ads


def ensure_widget_landed(content: str) -> Path:
    """Arrange ``widget-006/SKILL.md`` through the product path.

    Every test establishes its OWN preconditions: ``--dist
    worksteal`` splits a module's tests across workers, and each
    worker's owned stack has its own home — a test that leans on an
    earlier test's side effects fails on whichever worker did not run
    it (observed: a FileNotFoundError for widget-006 on the worker
    that never synced it). Same contract as the product: set the
    manifest, move upstream, sync, assert it landed.
    """
    control(
        action='set_manifest',
        files=['widget-006/SKILL.md'],
        content={'widget-006/SKILL.md': content},
    )
    control(action='upstream_changed')
    body = sync_job('skills')
    assert body['status'] in ('updated', 'unchanged'), body
    target = SKILLS / 'widget-006' / 'SKILL.md'
    assert target.read_text(encoding='utf-8') == content, (
        'precondition did not land'
    )
    return target


# ── 1. an upstream change lands ───────────────────────────────────


def test_upstream_change_lands_on_disk():
    before = job_row('skills').get('version')
    control(
        action='set_manifest',
        files=['widget-006/SKILL.md'],
        content={'widget-006/SKILL.md': 'brand new bytes'},
    )
    control(action='upstream_changed')
    body = sync_job('skills')

    assert body['status'] == 'updated', body
    assert (SKILLS / 'widget-006' / 'SKILL.md').read_text(encoding='utf-8') == (
        'brand new bytes'
    )
    row = job_row('skills')
    assert row['version'] and row['version'] != before


# ── 2. an upstream delete lands; a user skill survives ────────────


def test_upstream_delete_removes_what_it_dropped():
    (SKILLS / 'doomed-skill').mkdir(parents=True, exist_ok=True)
    (SKILLS / 'doomed-skill' / 'SKILL.md').write_text(
        'gone soon', encoding='utf-8'
    )
    meta = SKILLS / '.sync_meta.json'
    payload = (
        json.loads(meta.read_text(encoding='utf-8')) if meta.exists() else {}
    )
    payload.setdefault('synced_skills', []).extend([
        'doomed-skill',
        'widget-006',
    ])
    payload['synced_skills'] = sorted(set(payload['synced_skills']))
    meta.write_text(json.dumps(payload), encoding='utf-8')
    (SKILLS / 'widget-006').mkdir(parents=True, exist_ok=True)
    (SKILLS / 'widget-006' / 'EXTRA.md').write_text(
        'gone soon too', encoding='utf-8'
    )
    (SKILLS / 'user-made').mkdir(parents=True, exist_ok=True)
    (SKILLS / 'user-made' / 'SKILL.md').write_text('mine', encoding='utf-8')
    control(
        action='set_manifest',
        files=['widget-006/SKILL.md'],
        content={'widget-006/SKILL.md': 'just this one'},
    )
    control(action='upstream_changed')
    body = sync_job('skills')

    assert body['status'] == 'updated', body
    # the dropped whole skill AND the dropped file are gone on disk
    assert not (SKILLS / 'doomed-skill').exists()
    assert not (SKILLS / 'widget-006' / 'EXTRA.md').exists()
    # what sync does not own is untouched
    assert (SKILLS / 'user-made' / 'SKILL.md').read_text(
        encoding='utf-8'
    ) == 'mine'
    assert (SKILLS / 'widget-006' / 'SKILL.md').read_text(encoding='utf-8') == (
        'just this one'
    )
    assert any('deleted=' in ln for ln in run_lines('skills'))


# ── 3. a local edit: kept on a tick, reverted when upstream moves ──


def test_a_local_edit_survives_an_unchanged_upstream():
    """A TICK whose probe says "unchanged" must not touch the disk."""
    target = ensure_widget_landed('brand new bytes')
    target.write_text('locally edited', encoding='utf-8')
    restart_server(
        env={'VIBE_SYNC_CADENCE_OVERRIDE': 'skills=5', 'VIBE_SYNC_JITTER': '0'}
    )
    try:
        before = len(run_lines('skills'))
        wait_for('skills', before + 1, timeout=90)
        assert target.read_text(encoding='utf-8') == 'locally edited'
    finally:
        restart_server(
            env={'VIBE_SYNC_CADENCE_OVERRIDE': LONG, 'VIBE_SYNC_JITTER': '0'}
        )


def test_a_local_edit_is_reverted_when_upstream_moves():
    control(
        action='set_manifest',
        files=['widget-006/SKILL.md'],
        content={'widget-006/SKILL.md': 'upstream wins'},
    )
    control(action='upstream_changed')
    body = sync_job('skills')

    assert body['status'] == 'updated', body
    assert (SKILLS / 'widget-006' / 'SKILL.md').read_text(encoding='utf-8') == (
        'upstream wins'
    )


# ── 4. the mass-delete guard ──────────────────────────────────────


def test_an_empty_manifest_deletes_nothing():
    # Precondition (not an assertion change): on a FRESH owned home
    # there may be zero skill dirs, and "nothing changed" would pass
    # without proving the mass-delete guard.
    ensure_widget_landed('guard needs something to protect')
    before = sorted(p.name for p in SKILLS.iterdir() if p.is_dir())
    assert before, 'precondition: at least one skill dir must exist'
    control(action='set_manifest', files=[], content={})
    control(action='upstream_changed')
    body = sync_job('skills')

    assert body['status'] == 'failed', body
    assert sorted(p.name for p in SKILLS.iterdir() if p.is_dir()) == before


# ── 5. a failed download never deletes the file ───────────────────


def test_a_failed_download_keeps_the_local_file():
    ensure_widget_landed('upstream bytes')  # precondition only
    target = SKILLS / 'widget-006' / 'SKILL.md'
    target.write_text('keep these bytes', encoding='utf-8')
    control(
        action='set_manifest',
        files=['widget-006/SKILL.md', 'widget-006/EXTRA.md'],
        content={'widget-006/EXTRA.md': 'extra'},
    )
    control(action='fail_path', path='widget-006/SKILL.md')
    control(action='upstream_changed')
    try:
        body = sync_job('skills')
        assert body['status'] == 'failed', body
        assert target.read_text(encoding='utf-8') == 'keep these bytes'
        assert any('status=failed' in ln for ln in run_lines('skills'))
    finally:
        control(action='clear_failures')


# ── 6. needs_restart end to end, including the restart ────────────


def test_a_gate_change_needs_a_restart_until_the_server_restarts():
    control(
        action='set_manifest',
        files=['widget-006/SKILL.md', 'widget-006/gates/gate_one.py'],
        content={
            'widget-006/SKILL.md': 'doc',
            'widget-006/gates/gate_one.py': 'def check(*a, **k): return None',
        },
    )
    control(action='upstream_changed')
    sync_job('skills')

    assert job_row('skills')['needs_restart'] is True
    assert status()['needs_restart'] is True

    restart_server(
        env={'VIBE_SYNC_CADENCE_OVERRIDE': LONG, 'VIBE_SYNC_JITTER': '0'}
    )
    assert job_row('skills')['needs_restart'] is False
    assert status()['needs_restart'] is False


# ── 7. live schedule twist ────────────────────────────────────────


def test_twisting_last_ok_at_moves_the_next_run_and_never_duplicates():
    job = 'knowledge'
    anchor = utcnow()
    set_sync_state(job, last_ok_at=anchor)
    restart_server(
        env={
            'VIBE_SYNC_CADENCE_OVERRIDE': 'knowledge=600',
            'VIBE_SYNC_JITTER': '0',
        }
    )
    row = job_row(job)
    expected = datetime.fromisoformat(row['last_ok_at']) + timedelta(
        seconds=600
    )
    assert row['next_run_at'][:16] == expected.isoformat()[:16], row
    assert len([j for j in status()['jobs'] if j['name'] == job]) == 1


# ── 8. restart semantics ──────────────────────────────────────────


def test_not_overdue_restart_does_not_tick_and_overdue_ticks_at_once():
    job = 'knowledge'
    set_sync_state(job, last_ok_at=utcnow())
    restart_server(
        env={
            'VIBE_SYNC_CADENCE_OVERRIDE': 'knowledge=3600',
            'VIBE_SYNC_JITTER': '0',
        }
    )
    row = job_row(job)
    before_run = row['last_run_at']
    time.sleep(8)
    assert job_row(job)['last_run_at'] == before_run, job_row(job)

    set_sync_state(job, last_ok_at='2020-01-01T00:00:00+00:00')
    before = len(run_lines(job))
    restart_server(
        env={
            'VIBE_SYNC_CADENCE_OVERRIDE': 'knowledge=3600',
            'VIBE_SYNC_JITTER': '0',
        }
    )
    wait_for(job, before + 1, timeout=60)


# ── 9. per-install offset ─────────────────────────────────────────


def test_the_offset_is_per_install_and_matches_the_formula():
    job = 'skills'
    window = 3600  # DAILY jitter window
    anchor = utcnow()
    set_sync_state(job, last_ok_at=anchor)
    env = {
        'VIBE_SYNC_CADENCE_OVERRIDE': 'skills=86400',
        'VIBE_SYNC_JITTER': '1',
    }
    restart_server(env=env)
    first_id, first = install_id(), job_row(job)['next_run_at']

    set_install_id('another-install-id')
    try:
        restart_server(env=env)
        second_id, second = install_id(), job_row(job)['next_run_at']
    finally:
        set_install_id(first_id)

    def expected(install: str) -> str:
        digest = hashlib.sha256(f'{install}:{job}'.encode()).hexdigest()
        offset = int(digest[:8], 16) % window
        base = datetime.fromisoformat(anchor) + timedelta(seconds=86400)
        return (base + timedelta(seconds=offset)).isoformat()

    assert first_id != second_id
    assert first != second, 'two installs must not share their offset'
    assert first[:16] == expected(first_id)[:16], (first, expected(first_id))
    assert second[:16] == expected(second_id)[:16], (
        second,
        expected(second_id),
    )


# ── 10. concurrent task launches cost zero GitHub requests ────────


def test_concurrent_task_launches_do_not_poll_github():
    """N tasks at once share the in-flight sync; they never start one."""
    before = counts().get('commits', 0)
    token = os.environ.get('E2E_AUTH_TOKEN', '')
    codes = []
    with httpx.Client(timeout=60) as client:
        if token:
            client.cookies.set('auth_token', token)
        store = client.post(
            f'{BASE_URL}/api/stores',
            json={
                'name': 'launches',
                'platform': 'amazon',
                'countries': ['US'],
                'browser_backend': 'chrome',
            },
        )
        store_id = store.json().get('id') if store.status_code < 300 else None
        for i in range(5):
            codes.append(
                client.post(
                    f'{BASE_URL}/api/tasks',
                    json={
                        'title': f'launch {i}',
                        'description': 'concurrent launch probe',
                        'store_id': store_id,
                    },
                ).status_code
            )
    assert any(c < 300 for c in codes), codes
    time.sleep(3)
    assert counts().get('commits', 0) == before, counts()


# ── 11. ads authorization fires the job immediately ───────────────


def test_an_unbound_ads_service_skips_the_job_first():
    """Before anything is authorized there is nothing to install."""
    body = sync_job('ads_skill')
    assert body['status'] == 'skipped', body
    assert body.get('skip_reason') == 'precondition', body
    assert not (SKILLS / 'amazon-ads-api').exists()


def test_ads_authorization_runs_the_ads_skill_at_once():
    """A store becoming authorized runs the job right away.

    No skip here: if the fake ads service is not up, this FAILS —
    a skipped row is not coverage.
    """
    ads_url = os.environ['VIBE_ADS_SERVICE_URL']
    from tests.e2e import fake_ads_service

    assert (
        httpx.get(f'{ads_url}/skill/version', timeout=10).status_code == 200
    ), f'fake ads service not reachable at {ads_url}'
    version = fake_ads_service.VERSION
    before = len(run_lines('ads_skill'))
    token = os.environ.get('E2E_AUTH_TOKEN', '')
    with httpx.Client(timeout=60) as client:
        if token:
            client.cookies.set('auth_token', token)
        client.post(
            f'{BASE_URL}/api/stores',
            json={
                'name': 'acme-api-store',
                'platform': 'amazon',
                'countries': ['US'],
                'browser_backend': 'chrome',
            },
        )
        resp = client.post(f'{BASE_URL}/api/ads/stores/sync', json={})
    assert resp.status_code < 300, resp.text

    # a NEW event-driven run, counted before/after — not "a line once"
    wait_for('ads_skill', before + 1, timeout=60)
    assert any('reason=event' in ln for ln in run_lines('ads_skill')), (
        run_lines('ads_skill')[-3:]
    )

    # the bundle the service serves is on disk, with its bytes
    bundle = SKILLS / 'amazon-ads-api' / 'SKILL.md'
    assert bundle.exists(), sorted(p.name for p in SKILLS.iterdir())
    served = httpx.get(f'{ads_url}/skill/bundle', timeout=10).json()['files'][
        'SKILL.md'
    ]
    assert bundle.read_text(encoding='utf-8') == served

    # and the status row knows which version landed
    row = job_row('ads_skill')
    assert row['version'] == version, row
    assert row['last_ok_at'] is not None, row


# ── 12. the FAST jobs keep ticking ────────────────────────────────


def test_email_and_the_daemon_reaper_fire():
    restart_server(
        env={
            'VIBE_SYNC_CADENCE_OVERRIDE': 'email=5,daemon_reaper=5',
            'VIBE_SYNC_JITTER': '0',
        }
    )
    seen = set()
    deadline = time.time() + 90
    while time.time() < deadline and {'email', 'daemon_reaper'} - seen:
        for name in ('email', 'daemon_reaper'):
            if run_lines(name):
                seen.add(name)
        time.sleep(2)
    assert {'email', 'daemon_reaper'} <= seen, seen
