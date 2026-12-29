"""E2E: a non-Claude profile's task auto-compacts and still finishes.

Claude Code never compacts a model it does not know unless the profile
carries ``CLAUDE_CODE_AUTO_COMPACT_WINDOW``; without it a long session
grows until the provider refuses it and the task dies. This drives the
whole chain on a real provider: a profile saved from the worker's
preset carries its model's window, a task launched on it compacts once
the conversation passes that window, and the agent finishes the job.

The window is lowered to Claude Code's floor (100K, compacting near
80K) so the run stays cheap: what is under test is that the window
reaches the agent and compaction works, not the model's full size.

Requires: running server, ``E2E_PROVIDER_MAP`` + the provider's key.
"""

import json
import os
from pathlib import Path
import random

import pytest

from tests.e2e.conftest import BASE_URL
from tests.e2e.e2e_helpers import (
    build_profile_env,
    create_store,
    fetch_presets,
    poll_task_status,
    provider_list,
    run_tag,
    worker_name,
)

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

WINDOW_KEY = 'CLAUDE_CODE_AUTO_COMPACT_WINDOW'
#: Claude Code's floor: any smaller window is treated as this one.
TEST_WINDOW = '100000'
#: One file of plain common words: each word and line is one token in
#: every provider's tokenizer, so the file is ~80K tokens whatever
#: model the worker runs — past the compact line (near 80K, or lower
#: when the model reserves a large output budget), and small enough
#: that the session compacts once or twice and finishes rather than
#: refilling the window every turn. A 1000-line read (~16K tokens,
#: ~95KB) stays under the Read tool's 25K cap, so the asked-for "1000
#: lines at a time" is honoured.
FILES = 1
LINES = 5000
WORDS_PER_LINE = 15
SECRET = 'pineapple'
_WORDS = (
    'alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo'
    ' lima mike november oscar papa quebec romeo sierra tango uniform'
    ' victor whiskey xray yankee zulu'
).split()


def _worker_provider() -> str:
    providers = provider_list()
    if not providers:
        pytest.skip('E2E_PROVIDER_MAP not set')
    index = int(worker_name().removeprefix('gw') or 0)
    return providers[index % len(providers)]


def _part(index: int) -> bytes:
    rng = random.Random(index)
    lines = []
    for _ in range(LINES):
        words = ' '.join(rng.choice(_WORDS) for _ in range(WORDS_PER_LINE))
        lines.append(words)
    if index == 1:
        lines[1199] = f'MAGIC-LINE the secret word is {SECRET}'
    return ('\n'.join(lines) + '\n').encode()


def _transcripts(task_id: str) -> list[Path]:
    home = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude')
    # Recursive: an agent may delegate the reading to a subagent, and
    # the subagent's session then nests under <session>/subagents/ —
    # the compaction happens in ITS context, still this task's chain
    # (observed live: the reader subagent compacted 67.7K→18K while
    # the parent never crossed the window).
    return sorted((home / 'projects').glob(f'*{task_id}*/**/*.jsonl'))


def _auto_compactions(task_id: str) -> list[dict]:
    found = []
    for path in _transcripts(task_id):
        for line in path.read_text(
            errors='replace', encoding='utf-8'
        ).splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get('subtype') == 'compact_boundary':
                found.append(event.get('compactMetadata') or {})
    return found


@pytest.fixture(scope='module')
def store(api_client):
    created = create_store(api_client, f'e2e-autocompact-{run_tag()}')
    yield created
    api_client.delete(f'{BASE_URL}/api/stores/{created["id"]}', timeout=60)


@pytest.fixture(scope='module')
def profile_id(api_client):
    provider = _worker_provider()
    presets = fetch_presets(api_client)
    pid = f'e2e-autocompact-{provider}-{worker_name()}'
    env = build_profile_env(provider, presets)
    resp = api_client.post(
        f'{BASE_URL}/api/profiles',
        json={'id': pid, 'name': f'E2E auto-compact {provider}', 'env': env},
    )
    assert resp.status_code in (200, 409), resp.text
    yield pid
    api_client.delete(f'{BASE_URL}/api/profiles/{pid}')


def test_long_task_auto_compacts_and_finishes(api_client, store, profile_id):
    listed = api_client.get(f'{BASE_URL}/api/profiles').json()['profiles']
    stored = {p['id']: p for p in listed}[profile_id]
    # Saved from the preset, the profile carries its model's window.
    assert int(stored['env'][WINDOW_KEY]) >= int(TEST_WINDOW), stored['env']
    assert stored['context_window_missing'] is False

    resp = api_client.put(
        f'{BASE_URL}/api/profiles/{profile_id}',
        json={'env': {**stored['env'], WINDOW_KEY: TEST_WINDOW}},
    )
    resp.raise_for_status()

    resp = api_client.post(
        f'{BASE_URL}/api/tasks',
        json={
            'title': 'Read through the uploaded notes',
            'description': (
                'I uploaded big-notes.txt. Read it completely, 1000'
                ' lines at a time, without skipping or searching. Then'
                ' tell me the secret word on the MAGIC-LINE, and the'
                ' last line of the file.'
            ),
            'store_id': store['id'],
            'profile_id': profile_id,
            'defer_start': True,
        },
    )
    resp.raise_for_status()
    task_id = resp.json()['id']
    try:
        for i in range(1, FILES + 1):
            api_client.post(
                f'{BASE_URL}/api/attachments/{task_id}',
                files={'file': ('big-notes.txt', _part(i), 'text/plain')},
                timeout=60,
            ).raise_for_status()
        api_client.post(
            f'{BASE_URL}/api/tasks/{task_id}/start'
        ).raise_for_status()

        task = poll_task_status(
            api_client,
            task_id,
            {'completed'},
            fail_statuses={'failed', 'cancelled'},
            timeout=900,
        )
        compactions = _auto_compactions(task_id)
        assert task['status'] == 'completed', (task['status'], task['error'])
        # The conversation outgrew the window, and Claude Code compacted.
        assert any(c.get('trigger') == 'auto' for c in compactions), (
            f'no auto compaction in {_transcripts(task_id)}'
        )
        # ...and the agent carried on to the answer after it.
        assert SECRET in (task.get('result') or '').lower(), task['result']
    finally:
        api_client.delete(f'{BASE_URL}/api/tasks/{task_id}', timeout=60)
