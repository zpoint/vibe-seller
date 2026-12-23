"""E2E: run data a task relies on survives the cleanup; the rest goes.

Files under ``store-data/<slug>/`` are deleted once nobody has modified
them for the retention window (``app/scheduler/run_data_cleanup.py``).
What decides is the agent: the system prompt asks it to touch a file it
relied on without rewriting. These tests give a real agent a question
whose answer sits in an old run-data file among many others, never
naming the file or the mechanism, and then run the sweep with a one-day
window over that store:

- the file the agent read was touched this run and survives;
- a file the agent updated survives too;
- every other old file, including a folder of many files and a deep
  one, is deleted.

The sweep is the cleanup's own function, called on this store's folder
with a one-day window: the files are dated ten days back, so nothing
here waits on the nightly schedule or switches anything off.

Every value is invented. Each test makes its own store, so it shares
nothing with other workers on the shared server.
"""

import os
from pathlib import Path
import re
import time

import pytest

from app.config import VIBE_SELLER_DIR
from app.scheduler.run_data_cleanup import sweep_stale
from tests.e2e import e2e_helpers
from tests.e2e.e2e_helpers import (
    PIPELINE_TIMEOUT,
    POLL_INTERVAL,
    create_store,
    create_task,
    get_messages,
    poll_task_status,
    run_tag,
)

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

DAY = 86400
AGE_DAYS = 10


def _seed(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


def _date_back(root: Path) -> None:
    """Date every file and folder under *root* AGE_DAYS back."""
    t = time.time() - AGE_DAYS * DAY
    for dirpath, _dirs, files in os.walk(root, topdown=False):
        for name in files:
            os.utime(os.path.join(dirpath, name), (t, t))
        if Path(dirpath) != root:
            os.utime(dirpath, (t, t))


def _seed_store_data(root: Path) -> dict[str, Path]:
    """A store's run data: many alerts, a deep quote, loose leftovers."""
    alerts = [
        _seed(
            root / 'email-alerts' / f'ALERT_2026-11-{i:02}.md',
            f'# Alert {i}\n\nNo issues found.\n',
        )
        for i in range(1, 61)
    ]
    quote = _seed(
        root / 'suppliers' / 'acme' / 'quotes' / '2026-11' / 'quote.md',
        '# Supplier quote\n\n'
        '- Product: WIDGET-006\n'
        '- Unit price: 3.40 USD\n'
        '- Minimum order: 500 units\n',
    )
    stock = _seed(
        root / 'stock' / 'WIDGET-006.md',
        '# WIDGET-006 stock\n\nOn hand at the warehouse: 120 units\n',
    )
    leftovers = [
        _seed(root / 'old-run.log', 'run finished\n'),
        _seed(root / 'scratch' / 'tmp.json', '{}\n'),
    ]
    _date_back(root)
    return {
        'quote': quote,
        'stock': stock,
        'alerts': alerts[0].parent,
        'leftovers': leftovers,
    }


def _result_text(client, task_id: str) -> str:
    return ' '.join(
        m.get('content', '')
        for m in get_messages(client, task_id)
        if m.get('role') in ('assistant', 'result')
    )


def _run(client, store_id: str, title: str, description: str) -> str:
    task = create_task(
        client, title=title, store_id=store_id, description=description
    )
    done = poll_task_status(
        client, task['id'], {'completed'}, fail_statuses={'failed'}
    )
    assert done['status'] == 'completed', done.get('error')
    return _result_text(client, task['id'])


def _assert_sweep_keeps(root: Path, files: dict, kept: Path) -> None:
    sweep_stale(root, time.time() - DAY)

    assert kept.exists(), f'{kept.name} was relied on and must survive'
    assert not files['alerts'].exists()
    for f in files['leftovers']:
        assert not f.exists()
    assert root.is_dir()


def test_a_file_the_agent_relied_on_survives_the_cleanup(api_client):
    """The file the answer rests on survives the cleanup.

    One miss is allowed: if the agent answered from the quote but left
    its time old, a single plain-intent follow-up ("we'll need this
    quote again, keep it") must land the touch. The user's decision
    (2026-12-16): the rule is not enforced by infra — one ask, then
    done; a second miss fails."""
    store = create_store(api_client, f'e2e-rundata-{run_tag()}')
    root = VIBE_SELLER_DIR / 'store-data' / store['slug']
    files = _seed_store_data(root)
    started = time.time()

    task = create_task(
        api_client,
        title='What did our supplier quote for WIDGET-006?',
        store_id=store['id'],
        description=(
            'We got a quote from our supplier for WIDGET-006 a while ago. '
            'What unit price did they give us? Just the price, please. '
            'There is no need to open a browser, and please do not ask me '
            'any questions.'
        ),
    )
    done = poll_task_status(
        api_client, task['id'], {'completed'}, fail_statuses={'failed'}
    )
    assert done['status'] == 'completed', done.get('error')
    text = _result_text(api_client, task['id'])

    assert re.search(r'3\.40?\b', text), text
    if files['quote'].stat().st_mtime < started:
        # The one allowed miss: ask once, in the user's own words. The
        # wait is for a NEW result turn, not the status: a follow-up
        # keeps the task in 'completed', so polling for 'completed'
        # would return the previous turn's status before the agent
        # has even seen the ask (the same race the skill-reuse
        # follow-up tests avoid with a message-count wait).
        asked_at = time.time()
        known = len(get_messages(api_client, task['id']))
        r = api_client.post(
            f'{e2e_helpers.BASE_URL}/api/tasks/{task["id"]}/messages',
            json={
                'content': (
                    'We will need this quote again later — please keep '
                    'it around so it does not get cleaned up.'
                )
            },
        )
        r.raise_for_status()
        deadline = time.time() + PIPELINE_TIMEOUT
        while time.time() < deadline:
            msgs = get_messages(api_client, task['id'])
            if any(m.get('role') == 'result' for m in msgs[known:]):
                break
            time.sleep(POLL_INTERVAL)
        else:
            raise TimeoutError(
                f'the keep-the-quote ask never finished: {task["id"][:8]}'
            )
        assert files['quote'].stat().st_mtime >= asked_at, (
            'the agent was asked once to keep the quote and still left '
            'its time old, so the cleanup would delete a file it relies on'
        )
    _assert_sweep_keeps(root, files, files['quote'])


def test_a_file_the_agent_updated_survives_the_cleanup(api_client):
    store = create_store(api_client, f'e2e-rundata-{run_tag()}')
    root = VIBE_SELLER_DIR / 'store-data' / store['slug']
    files = _seed_store_data(root)
    started = time.time()

    _run(
        api_client,
        store['id'],
        'Update our WIDGET-006 stock',
        'We just received 30 more WIDGET-006 at the warehouse. Update '
        'the stock record we keep for it. There is no need to open a '
        'browser, and please do not ask me any questions.',
    )

    stock = files['stock']
    assert stock.exists(), 'the stock record must be updated in place'
    assert '150' in stock.read_text(encoding='utf-8')
    assert stock.stat().st_mtime >= started
    # One current copy: no old version left beside it.
    assert sorted(p.name for p in stock.parent.iterdir()) == [stock.name]
    _assert_sweep_keeps(root, files, stock)
