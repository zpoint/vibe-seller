"""E2E: what the user sees when a model switch is refused, mock CLI.

A task whose conversation has a picture cannot go on under a text-only
model: like any failed turn, the message stays in the conversation and
the task turns "failed" with the reason, in one sentence. A model that
sees pictures picks the conversation up again; a conversation without a
picture just switches. (The real CLI's side of it:
tests/integration/test_model_switch_cli.py.)

Requires:
  MOCK_CLI=tests/e2e/mock_cli.py ./start.sh <port>
  E2E_BASE_URL=http://localhost:<port> pytest --e2e <this file>
"""

import os
import time
import uuid

import httpx
from playwright.sync_api import expect
import pytest

from tests.e2e.conftest import BASE_URL
from tests.e2e.e2e_helpers import login
from tests.e2e.mock_cli import ECHO_TURN_MARKER, OPEN_PICTURE_MARKER

if not os.environ.get('MOCK_CLI'):
    pytest.skip('MOCK_CLI not set', allow_module_level=True)

pytestmark = [pytest.mark.e2e]

VISION, TEXT = 'MiniMax-M3.1-Flash', 'glm-5.3'
REFUSED = {
    'en': 'Switch failed: glm-5.3 does not support images.',
    'zh': '切换失败：glm-5.3 不支持图片。',
}


@pytest.fixture
def api():
    client = httpx.Client(base_url=BASE_URL, timeout=30)
    login(client)
    yield client
    client.close()


@pytest.fixture
def profiles(api):
    """One profile on each model, removed after the test."""
    ids = {}
    for model in (VISION, TEXT):
        ids[model] = f'e2e-switch-{model.lower()}-{uuid.uuid4().hex[:6]}'
        env = {
            'ANTHROPIC_BASE_URL': 'http://127.0.0.1:9',
            'ANTHROPIC_AUTH_TOKEN': 'placeholder',
            'ANTHROPIC_MODEL': model,
            'CLAUDE_CODE_AUTO_COMPACT_WINDOW': '200000',
        }
        api.post(
            '/api/profiles',
            json={'id': ids[model], 'name': ids[model], 'env': env},
        ).raise_for_status()
    yield ids
    for profile_id in ids.values():
        api.delete(f'/api/profiles/{profile_id}')


def _completed(api, task_id: str) -> dict:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        task = api.get(f'/api/tasks/{task_id}').json()
        if task['status'] == 'completed':
            return task
        assert task['status'] != 'failed', task['error']
        time.sleep(0.3)
    raise AssertionError(f'task still {task["status"]}')


def _finished_task(api, profile_id: str, description: str) -> str:
    created = api.post(
        '/api/tasks',
        json={
            'title': f'Switch {uuid.uuid4().hex[:8]}',
            'description': description,
            'profile_id': profile_id,
            'plan_mode': False,
        },
    )
    created.raise_for_status()
    task_id = created.json()['id']
    _completed(api, task_id)
    return task_id


def _open(page, task_id: str, lang: str = 'en') -> None:
    page.evaluate(
        "lang => localStorage.setItem('vibe-seller-language', lang)", lang
    )
    page.goto(f'{BASE_URL}/tasks/{task_id}')
    page.get_by_test_id('chat-input').wait_for(timeout=15000)


def _send(page, profile_id: str, text: str) -> None:
    """Pick the model and send; back once the server took the message."""
    option = page.locator(f'option[value="{profile_id}"]')
    page.locator('select', has=option).first.select_option(profile_id)
    page.get_by_test_id('chat-input').fill(text)
    with page.expect_response(
        lambda r: r.request.method == 'POST' and r.url.endswith('/messages')
    ) as sent:
        page.get_by_test_id('chat-input').press('Enter')
    assert sent.value.status == 200


@pytest.mark.parametrize('lang', ['en', 'zh'])
def test_a_refused_switch_fails_the_task_and_says_why(
    authenticated_page, api, profiles, lang
):
    page = authenticated_page
    task_id = _finished_task(api, profiles[VISION], OPEN_PICTURE_MARKER)
    _open(page, task_id, lang)
    question = 'what colour is it?'
    _send(page, profiles[TEXT], question)

    error = page.get_by_test_id('task-error')
    for _ in range(2):  # live, and after a reload
        expect(error).to_contain_text(REFUSED[lang], timeout=10000)
        expect(page.get_by_text(REFUSED[lang])).to_have_count(1)  # said once
        expect(page.get_by_text(question, exact=True)).to_be_visible()
        page.reload()
    task = api.get(f'/api/tasks/{task_id}').json()
    assert task['status'] == 'failed'
    assert task['ai_profile_id'] == profiles[VISION]

    # On a model that sees pictures the task goes on, and the agent gets
    # the question nobody has answered.
    page.get_by_test_id('chat-input').wait_for(timeout=15000)
    _send(page, profiles[VISION], f'{ECHO_TURN_MARKER} go on')
    done = _completed(api, task_id)
    assert question in done['result']
    expect(error).to_have_count(0, timeout=10000)


def test_a_conversation_without_a_picture_switches(
    authenticated_page, api, profiles
):
    page = authenticated_page
    task_id = _finished_task(api, profiles[VISION], ECHO_TURN_MARKER)
    _open(page, task_id)
    again = f'{ECHO_TURN_MARKER} go on, please'
    _send(page, profiles[TEXT], again)

    expect(page.get_by_test_id('chat-input')).to_have_value('')
    expect(page.get_by_test_id('task-error')).to_have_count(0)
    assert _completed(api, task_id)['ai_profile_id'] == profiles[TEXT]
