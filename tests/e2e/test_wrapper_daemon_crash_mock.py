"""E2E: a task keeps its open page when its browser daemon dies.

The daemon crashes, the server's reaper passes, the task goes on. The
next daemon learns which tabs are the task's from ``.owners.json``;
without it the agent has lost the page it was working on.

No model. The reaper is run by hand here, which is server-wide, so this
module owns its server.
"""

import os
import signal

import httpx
import pytest

from app.browser.runtime_dir import browser_runtime_dir
from tests.e2e.e2e_helpers import create_store, login_client, run_tag
from tests.e2e.own_server import owned_agent_stack
from tests.e2e.wrapper_call import daemon_pid, run_wrapper, wrapper_result

pytestmark = [pytest.mark.e2e]


@pytest.fixture(scope='module')
def server():
    with owned_agent_stack(env={'VIBE_SKIP_FRONTEND_BUILD': '1'}) as own:
        yield own


@pytest.fixture
def api(server):
    with httpx.Client(timeout=180) as client:
        login_client(client, server.base_url)
        yield client


def test_a_task_keeps_its_tabs_when_its_daemon_dies(server, api):
    base = server.base_url
    slug = f'rt-crash-{run_tag()}'
    store = create_store(api, slug, browser_backend='chrome')
    api.post(
        f'{base}/api/stores/{store["id"]}/browser/start'
    ).raise_for_status()
    # Deferred: PENDING is an active status, and no agent starts.
    resp = api.post(
        f'{base}/api/tasks',
        json={
            'title': 'daemon crash probe',
            'store_id': store['id'],
            'defer_start': True,
        },
    )
    resp.raise_for_status()
    task = resp.json()['id']
    wrapper = server.home / 'bin' / slug / 'browser-use'
    read = (
        'import json\n'
        "print('RESULT ' + json.dumps({'title': js('document.title')}))\n"
    )

    opened = run_wrapper(
        wrapper,
        "new_tab('data:text/html,<title>WORKING PAGE</title>')\n"
        'wait_for_load()\n' + read,
        task_id=task,
    )
    assert wrapper_result(*opened)['title'] == 'WORKING PAGE'

    runtime = browser_runtime_dir(server.home)
    os.kill(daemon_pid(runtime, f'{slug}-{task[:8]}'), signal.SIGKILL)
    ran = api.post(f'{base}/api/sync/daemon_reaper/run')
    assert ran.json()['status'] != 'failed', ran.text

    resumed = run_wrapper(wrapper, read, task_id=task)
    assert wrapper_result(*resumed)['title'] == 'WORKING PAGE'
