"""E2E: a real agent's package installs read the source the server picked.

Owns its server with ``VIBE_PYPI_INDEXES`` pointing at a dead index and
a RELAY in front of the real PyPI (``tests/fake_pypi_index.py``) — the
race can only ever choose the relay. A real task whose prompt needs a
package the agent venv does not have must then fetch it through the
relay (the relay's log names the project) and install it with
``uv pip`` (the prompt and knowledge say so; if the agent reaches for
bare ``pip`` that is a prompt/knowledge bug to fix, never a test to
weaken).
"""

import logging
from pathlib import Path
import time

import pytest

from tests.e2e import e2e_helpers
from tests.e2e.e2e_helpers import create_task, poll_task_status, run_tag
from tests.e2e.own_server import owned_agent_stack
from tests.fake_pypi_index import FakeIndex, dead_url

logger = logging.getLogger(__name__)
logging.getLogger('httpx').setLevel(logging.WARNING)

pytestmark = [pytest.mark.e2e]

# The relay stands in front of the real PyPI: in CI that is the
# network the runner has; locally it is whatever this machine reaches.
UPSTREAM = 'https://pypi.org/simple/'


@pytest.fixture(scope='module')
def relay():
    """A pass-through index in front of the real PyPI, in this process."""
    index = FakeIndex(mode='relay', upstream=UPSTREAM).start()
    yield index
    index.stop()


@pytest.fixture(scope='module')
def server(tmp_path_factory, relay):
    """An owned server whose only usable PyPI source is the relay.

    ``tests/conftest.py`` turns extra sources off for the whole test
    process (and ``OwnServer`` passes the environment through), so the
    server env switches them back on the same way the sync e2e do
    (``SYNC_SWITCHES_ON``).
    """
    with owned_agent_stack(
        tmp_path_factory,
        'pkg-sources',
        env={
            'VIBE_SELLER_MIRROR': '',
            'VIBE_PYPI_INDEXES': f'{dead_url()},{relay.url}',
        },
    ) as srv:
        yield srv


def _agent_venv_ready(server, timeout_s: float = 300.0) -> bool:
    """Wait for the shared venv and its uv (what an agent installs with)."""
    from app.platform import venv_executable  # noqa: PLC0415 — e2e only

    venv = Path(server.home) / '.venv'
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if venv_executable(venv, 'uv').exists():
            return True
        time.sleep(2)
    return False


def test_a_task_installs_its_package_through_the_chosen_source(
    api_client, server, relay
):
    assert _agent_venv_ready(server), (
        'the owned server never finished preparing the agent venv — '
        f'see {server.log}'
    )
    before = set(relay.requests)
    store = api_client.post(
        f'{e2e_helpers.BASE_URL}/api/stores',
        json={'name': f'e2e-pkg-src-{run_tag()}'},
    )
    store.raise_for_status()
    task = create_task(
        api_client,
        '二维码图片',
        store_id=store.json()['id'],
        description=(
            '做一个二维码图片，内容是网址 https://example.com ，'
            '把图片保存到任务文件里。'
        ),
    )
    final = poll_task_status(
        api_client, task['id'], {'completed'}, fail_statuses={'failed'}
    )
    assert final['status'] == 'completed'
    assert final['result'], final

    # The install went through the relay: a project page the agent
    # asked for (not one the boot-time skill installs already fetched).
    new_pages = [
        p
        for p in set(relay.requests) - before
        if p.startswith('/simple/') and p != '/simple/pip/'
    ]
    assert new_pages, (
        'no package was fetched through the relay during the task — '
        'the agent solved it without installing anything'
    )
    logger.info('fetched through the relay: %s', sorted(new_pages))

    # The agent installed with uv, not bare pip — judged on the
    # COMMANDS it ran (the structured tool_use blocks AGENT_DEBUG
    # logs), never on raw log lines: the agent's thinking prose may
    # spell `pip install …` while its hands type `uv pip install`.
    commands = e2e_helpers.agent_bash_commands(
        server.log.read_text(encoding='utf-8', errors='replace'),
        task['id'][:8],
    )
    installs = [c for c in commands if 'pip install' in c]
    assert installs, (
        f'no install command in the agent transcript ({server.log})'
    )
    bare = [c for c in installs if 'uv pip install' not in c]
    assert not bare, f'the agent used bare pip: {bare[:3]}'
