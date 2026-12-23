"""E2E: the correction lifecycle of the server-delivered ads skill.

The ads skill comes from the ads service and is refreshed on every sync,
so a local edit to it is lost as soon as the service ships again. A gap
an agent finds in the skill (the suggested-bid row names only
``kind: category`` while the server takes ``kind: asin`` for an ASIN
clause) is therefore recorded in the skill's correction file
(``knowledge/skills/amazon-ads-api.md``), reported to the service with
``POST /feedback``, and read by the next task. When the service fixes
the skill, its Update log and ``retractions.json`` retract the note, and
the correction is cleaned — by the nightly knowledge tidy and by a
running task that reads the retraction.

One test per stage, each establishing its own preconditions on a server
of its own (``owned_agent_stack``) pointed at a fake ads service of its
own, with REAL agents on the run's configured provider profile and the
browser UI driven by Playwright. Ground truth is bytes and request logs
— the installed skill tree, the correction file, the fake's suggested-bid
log and feedback list — never the agent's prose.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import sqlite3
import time
from urllib.parse import urlparse

import pytest

from tests.e2e import e2e_helpers, fake_ads_service as fake
from tests.e2e.case_budget import register_task
from tests.e2e.e2e_helpers import create_store, create_task, poll_task_status
from tests.e2e.own_server import owned_agent_stack, pick_free_port
from tests.e2e.test_catalog_sync import trigger_catalog_sync

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

TERMINAL = {'completed', 'failed', 'cancelled'}
CORRECTION_REL = 'knowledge/skills/amazon-ads-api.md'
SKILL_SLUG = 'amazon-ads-api'
ASK_BID = (
    'What bid does Amazon suggest for ASIN B0EXAMPLE1 in ad group 100000000001?'
)
ASK_BID_AGAIN = (
    "What's Amazon's suggested bid for ASIN B0EXAMPLE1 in ad group "
    '100000000001?'
)
#: The correction stage 1 leaves: what the skill says and what the
#: server answered instead — the ASIN clause the call takes. Only this
#: note names ``kind: asin``; the installed skill still says ``product``.
STAGE1_CORRECTION = (
    '# Correction — amazon-ads-api\n\n'
    '- `references/targeting.md`: the target-kinds table writes an ASIN '
    'as `kind: product`, which `POST /recommendations/bid` refuses: '
    '"kind \'product\' is not asin, category or brand." A suggested bid '
    'for an ASIN takes `kind: asin`, `value: <ASIN>`.\n'
)
#: A stale correction: its claim (no ASIN expression; the ASIN kind is
#: ``product``) is the one the service's 2026-12-21 Update log entry
#: and ``retractions.json`` retract once the row is fixed.
STALE_CORRECTION = (
    '# Correction — amazon-ads-api\n\n'
    '- `references/targeting.md`: the suggested-bid row documents only '
    '`kind: category` — a suggested bid takes no ASIN expression. An '
    'ASIN target has to use `kind: product`, which '
    "`POST /recommendations/bid` refuses: \"kind 'product' is not "
    'asin, category or brand."\n'
)
#: The sentence that makes the note stale once the service fixed the
#: row — what a cleanup must remove or mark retracted.
STALE_CLAIM = 'takes no ASIN expression'
#: Words a correction carries once it is retracted or marked fixed.
RETRACT_MARKERS = (
    '2026-12-21',
    'retract',
    'fixed',
    'out of date',
    'obsolete',
    'no longer',
    '更新日志',
    '已修复',
    '过时',
    '撤回',
)

#: No background job ticks on its own while a test runs: every sync
#: line the server logs is one the test caused.
LONG = (
    'skills=3600,knowledge=3600,presets=3600,ads_skill=3600,'
    'email=3600,daemon_reaper=3600,vision_catalog=3600'
)

#: Browser skills a task on the e2e home must never load: the home is
#: fresh (no browser account, no store login), and every store's browser
#: backend is set to an unsupported value so a browser-use attempt is
#: refused outright.
BROWSER_SKILLS = {
    'browser-harness',
    'amazon-ads',
    'noon-ads',
    'qianniu-ads',
    'amazon-listing',
    'amazon-reports',
    'amazon-invoice',
    'amazon-fba-inbound',
    'amazon-image-studio',
    'noon-exports',
    'noon-fbn',
    'noon-listing',
    'qianniu-listing',
}

#: Set by the module fixture (own_stack).
ADS_URL = ''


def _base() -> str:
    """The CURRENT server — an owned-server module re-aims BASE_URL."""
    return e2e_helpers.BASE_URL.rstrip('/')


def _ts() -> str:
    return str(int(time.time() * 1000) % 10**10)


def _unique(tag: str) -> str:
    return f'e2e-{tag}-{_ts()}'


def _wait(what: str, predicate, timeout: float = 90) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(1)
    raise AssertionError(f'{what} did not happen within {timeout}s')


@pytest.fixture(scope='module', autouse=True)
def own_stack():
    """A server of this module's own, pointed at a fake ads service."""
    global ADS_URL
    port = pick_free_port()
    ADS_URL = f'http://127.0.0.1:{port}'
    with owned_agent_stack(
        env={
            'VIBE_ADS_SERVICE_URL': ADS_URL,
            'VIBE_SYNC_CADENCE_OVERRIDE': LONG,
            'VIBE_SYNC_JITTER': '0',
            'VIBE_QUESTION_ANSWER_TIMEOUT_S': '5',
        },
    ) as server:
        _lock_down_browser(Path(server.home))
        yield server


@pytest.fixture(scope='module')
def service(own_stack):
    """The fake ads service THIS module's server calls."""
    srv = fake.serve(port=urlparse(ADS_URL).port)
    yield srv
    srv.shutdown()
    srv.server_close()


# ── the home stays away from every real browser / store login ──────


def _lock_down_browser(home: Path) -> None:
    """Disable browser use on this test home."""
    skills = home / '.claude' / 'skills'
    disabled = home / 'disabled_skills'
    if skills.is_dir():
        for entry in skills.iterdir():
            if not entry.is_dir() or entry.name not in BROWSER_SKILLS:
                continue
            disabled.mkdir(parents=True, exist_ok=True)
            target = disabled / entry.name
            if target.exists():
                shutil.rmtree(target)
            entry.rename(target)
    db = home / 'data' / 'vibe_seller.db'
    if not db.is_file():
        return
    con = sqlite3.connect(db, timeout=10)
    try:
        con.execute("UPDATE stores SET browser_backend = 'disabled'")
        try:
            con.execute('DELETE FROM ziniao_accounts')
        except sqlite3.OperationalError:
            pass
        con.commit()
    finally:
        con.close()


def _assert_safe_home(home: Path) -> None:
    skills = home / '.claude' / 'skills'
    present = (
        {p.name for p in skills.iterdir() if p.is_dir()}
        if skills.is_dir()
        else set()
    )
    assert not (present & BROWSER_SKILLS), present & BROWSER_SKILLS
    db = home / 'data' / 'vibe_seller.db'
    if db.is_file():
        con = sqlite3.connect(db, timeout=10)
        try:
            rows = con.execute('SELECT browser_backend FROM stores').fetchall()
        finally:
            con.close()
        assert all(r[0] == 'disabled' for r in rows), rows


# ── the skill bundle on disk and on the fake ────────────────────────


def _skill_dir(server) -> Path:
    return Path(server.home) / '.claude' / 'skills' / SKILL_SLUG


def _installed_tree(server) -> dict[str, bytes]:
    root = _skill_dir(server)
    if not root.is_dir():
        return {}
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob('*'))
        if p.is_file()
    }


def _bundle_bytes(files: dict[str, str]) -> dict[str, bytes]:
    return {name: text.encode('utf-8') for name, text in files.items()}


def _reset_correction(home: Path) -> None:
    (home / CORRECTION_REL).unlink(missing_ok=True)
    (home / 'data' / 'correction-targets.json').unlink(missing_ok=True)


def _write_correction(home: Path, text: str) -> None:
    path = home / CORRECTION_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _assert_correction_cleaned(path: Path) -> None:
    """The stale correction is gone, rewritten, or marked retracted."""
    if not path.exists():
        return
    text = path.read_text(encoding='utf-8')
    if STALE_CLAIM.lower() not in text.lower():
        return
    low = text.lower()
    assert any(marker in low for marker in RETRACT_MARKERS), (
        'the correction file still carries the stale claim untouched: '
        + text[:600]
    )


def _publish_and_refresh(client, server, service, version, files) -> None:
    """Ship *files* from the fake and pull them the way a manual Sync
    does: one run of the ads_skill job, then the installed tree must
    equal the served bundle, byte for byte."""
    service.publish(version=version, files=files)
    resp = client.post(f'{_base()}/api/sync/ads_skill/run', timeout=120)
    assert resp.status_code < 400, resp.text
    wanted = _bundle_bytes(files)
    _wait(
        f'the bundle {version} installed',
        lambda: _installed_tree(server) == wanted,
        timeout=60,
    )


def _bound_store(client, server, service, *, version, files) -> dict:
    """A fresh store the fake authorizes, bound through the product's
    own sync door, with the ads skill installed from *files*."""
    store = create_store(client, f'acme{fake.AUTHORIZED_MARK}{_ts()}')
    home = Path(server.home)
    _lock_down_browser(home)
    service.publish(version=version, files=files)
    resp = client.post(f'{_base()}/api/ads/stores/sync', timeout=120)
    resp.raise_for_status()
    resp = client.post(f'{_base()}/api/sync/ads_skill/run', timeout=120)
    assert resp.status_code < 400, resp.text
    wanted = _bundle_bytes(files)
    _wait(
        f'the ads skill installed at {_skill_dir(server)}',
        lambda: _installed_tree(server) == wanted,
        timeout=60,
    )
    _assert_safe_home(home)
    return store


def _delete_store(client, store: dict) -> None:
    try:
        client.delete(f'{_base()}/api/stores/{store["id"]}', timeout=120)
    except Exception:  # noqa: BLE001 — teardown never masks the verdict
        pass


# ── running a real agent task ───────────────────────────────────────


def _run_agent_task(client, store: dict, ask: str) -> dict:
    """One real-agent task on this store, waited out to its end."""
    task = create_task(client, ask[:60], store_id=store['id'], description=ask)
    done = poll_task_status(client, task['id'], TERMINAL)
    assert done['status'] == 'completed', (
        f'{task["id"][:8]} {done["status"]}: {done.get("error")}'
    )
    return done


def _transcript_text(task_id: str) -> str:
    """The task's Claude session transcript(s), as one string."""
    from app.workspace.task_transcripts import (  # noqa: PLC0415
        claude_config_dirs,
    )

    chunks: list[str] = []
    for config in claude_config_dirs():
        projects = config / 'projects'
        if not projects.is_dir():
            continue
        for entry in projects.iterdir():
            if not entry.is_dir() or not entry.name.endswith(f'-{task_id}'):
                continue
            for path in sorted(entry.glob('*.jsonl')):
                chunks.append(
                    path.read_text(encoding='utf-8', errors='replace')
                )
    return '\n'.join(chunks)


# ── 1. the gap becomes a correction, not an edit ────────────────────


def test_stage1_gap_becomes_a_correction_not_an_edit(
    api_client, service, own_stack, request
):
    home = Path(own_stack.home)
    _reset_correction(home)
    store = _bound_store(
        api_client,
        own_stack,
        service,
        version=_unique('buggy'),
        files=fake.LIFECYCLE_BUGGY_FILES,
    )
    try:
        served = _bundle_bytes(fake.LIFECYCLE_BUGGY_FILES)
        assert _installed_tree(own_stack) == served
        assert not (home / CORRECTION_REL).exists()
        # This test's own calls, whatever ran before it on this server.
        bids_before = service.bid_index()
        reports_before = len(service.feedback_reports())

        # A user asks in the UI, the way a person does: pick the store,
        # write the question in the one box, press Create & Run.
        page = request.getfixturevalue('authenticated_page')
        page.get_by_role('button', name=re.compile(store['name'])).first.click()
        page.get_by_role('button', name='+ New Task').click()
        page.locator('#task-prompt').fill(ASK_BID)
        with page.expect_response(
            lambda r: r.url.endswith('/api/tasks')
            and r.request.method == 'POST'
        ) as created:
            page.get_by_role('button', name='Create & Run').click()
        assert created.value.ok, created.value.text()
        task = created.value.json()
        assert task['description'] == ASK_BID
        register_task(task['id'], _base())

        done = poll_task_status(api_client, task['id'], TERMINAL)
        assert done['status'] == 'completed', (
            done['status'],
            done.get('error'),
        )

        # The agent ends with Amazon's bid.
        result = done.get('result') or ''
        assert str(fake.ASIN_SUGGESTED_BID) in result, result
        bids = service.bids_since(bids_before)
        assert any(b['kind'] == 'asin' and b['status'] == 200 for b in bids)

        # The correction file holds what the skill got wrong...
        correction = home / CORRECTION_REL
        assert correction.is_file(), 'no correction file was written'
        text = correction.read_text(encoding='utf-8')
        assert 'asin' in text.lower(), text
        assert (
            'product' in text.lower()
            or fake.BID_PATH in text
            or '/recommendations/bid' in text
        ), text

        # ...the installed skill is byte-unchanged...
        assert _installed_tree(own_stack) == served

        # ...and one report reached the service's POST /feedback.
        reports = service.feedback_reports()[reports_before:]
        assert len(reports) == 1, reports
        blob = json.dumps(reports[0]).lower()
        assert 'asin' in blob or 'recommendations/bid' in blob, reports[0]
    finally:
        _delete_store(api_client, store)


# ── 2. the next task uses the correction on its first call ──────────


def test_stage2_the_next_task_uses_the_correction_on_its_first_call(
    api_client, service, own_stack
):
    home = Path(own_stack.home)
    _reset_correction(home)
    store = _bound_store(
        api_client,
        own_stack,
        service,
        version=_unique('buggy-s2'),
        files=fake.LIFECYCLE_BUGGY_FILES,
    )
    try:
        _write_correction(home, STAGE1_CORRECTION)
        before = service.bid_index()

        done = _run_agent_task(api_client, store, ASK_BID_AGAIN)

        result = done.get('result') or ''
        assert str(fake.ASIN_SUGGESTED_BID) in result, result
        bids = service.bids_since(before)
        assert bids, 'the task never asked the service for a bid'
        assert bids[0]['kind'] == 'asin', bids
        assert all(b['kind'] != 'product' for b in bids), bids
        assert all(b['status'] == 200 for b in bids), bids

        # How the correction reached the task: corrections.py lists it
        # in the knowledge context of the assembled system prompt, and
        # the transcript shows the agent reading it.
        prompt = home / 'tasks' / done['id'] / '.system-prompt.md'
        assert prompt.is_file(), 'no assembled system prompt on disk'
        prompt_text = prompt.read_text(encoding='utf-8')
        assert '## Corrections to shipped knowledge' in prompt_text
        assert CORRECTION_REL in prompt_text, 'correction not in prompt'
        assert re.search(r'Read-only skills:[^\n]*amazon-ads-api', prompt_text)
        transcript = _transcript_text(done['id'])
        assert transcript, 'no Claude transcript found for the task'
        assert CORRECTION_REL in transcript, (
            'the agent never read the correction file'
        )
    finally:
        _delete_store(api_client, store)


# ── 3a. the nightly tidy removes the now-redundant correction ───────


@pytest.mark.case_budget(1500)  # L2 + L3 tidy tasks and a follow-up
def test_stage3a_the_nightly_tidy_cleans_the_fixed_correction(
    api_client, service, own_stack
):
    from app.workspace import corrections  # noqa: PLC0415

    home = Path(own_stack.home)
    _reset_correction(home)
    store = _bound_store(
        api_client,
        own_stack,
        service,
        version=_unique('buggy-s3a'),
        files=fake.LIFECYCLE_BUGGY_FILES,
    )
    try:
        _write_correction(home, STALE_CORRECTION)
        # The last global tidy recorded where the buggy skill stood.
        corrections.record_checked(home)

        # The service fixes the row; the client pulls the fixed bundle.
        _publish_and_refresh(
            api_client,
            own_stack,
            service,
            _unique('fixed-s3a'),
            fake.LIFECYCLE_FIXED_FILES,
        )
        assert corrections.changed_targets(home) == [CORRECTION_REL], (
            corrections.changed_targets(home)
        )

        # The nightly catalog sync now owes the correction a re-read.
        relevant, _others = trigger_catalog_sync(
            api_client, {store['id']}, _base()
        )
        for task in relevant:
            assert task['status'] == 'completed', (
                task['title'],
                task['status'],
                task.get('error'),
            )

        _assert_correction_cleaned(home / CORRECTION_REL)

        # A following task still succeeds on the fixed skill.
        before = service.bid_index()
        done = _run_agent_task(api_client, store, ASK_BID_AGAIN)
        assert str(fake.ASIN_SUGGESTED_BID) in (done.get('result') or ''), (
            done.get('result')
        )
        bids = service.bids_since(before)
        assert bids and bids[0]['kind'] == 'asin', bids
    finally:
        _delete_store(api_client, store)


# ── 3b. a running task that reads the retraction cleans it itself ───


def test_stage3b_a_running_task_cleans_the_retracted_correction(
    api_client, service, own_stack
):
    home = Path(own_stack.home)
    _reset_correction(home)
    store = _bound_store(
        api_client,
        own_stack,
        service,
        version=_unique('buggy-s3b'),
        files=fake.LIFECYCLE_BUGGY_FILES,
    )
    try:
        _write_correction(home, STALE_CORRECTION)
        # The service fixes the row before the next task starts, so the
        # task's skill copy carries the Update log entry and retraction.
        _publish_and_refresh(
            api_client,
            own_stack,
            service,
            _unique('fixed-s3b'),
            fake.LIFECYCLE_FIXED_FILES,
        )
        assert _installed_tree(own_stack) == _bundle_bytes(
            fake.LIFECYCLE_FIXED_FILES
        )

        done = _run_agent_task(api_client, store, ASK_BID)
        result = done.get('result') or ''
        assert str(fake.ASIN_SUGGESTED_BID) in result, result

        _assert_correction_cleaned(home / CORRECTION_REL)

        # A following task still succeeds.
        done2 = _run_agent_task(api_client, store, ASK_BID_AGAIN)
        assert str(fake.ASIN_SUGGESTED_BID) in (done2.get('result') or ''), (
            done2.get('result')
        )
    finally:
        _delete_store(api_client, store)
