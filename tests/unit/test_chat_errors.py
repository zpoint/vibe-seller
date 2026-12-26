"""Model API failures in chat: the shared classifier, the mirrored
wording, and the chat session's error turns.

The chat server has no model to word a failed turn (the model is what
failed), so it sends the product's own sentence for the failure's
category — the same category a task records and the web UI renders.
"""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.chat_channels import errors, texts
from app.chat_channels.agent import ChatAgentSession
from app.errors import categorize_error_text, terminal_error_category

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
LOCALES = ROOT / 'frontend' / 'src' / 'i18n' / 'locales'


@pytest.mark.parametrize('language', ['zh', 'en'])
def test_chat_error_sentences_match_the_frontend_locales(language):
    """One source of truth: the chat copies the web UI's sentences and
    this test fails the moment they differ."""
    data = json.loads(
        (LOCALES / language / 'translation.json').read_text(encoding='utf-8')
    )['tasks']
    for category, line in errors.AI_ERRORS.items():
        key = f'error_{category}'
        assert key in data, f'{key} missing from {language} locale'
        assert line.of(language) == data[key]


@pytest.mark.parametrize(
    'text, category',
    [
        ('API Error: 402 Insufficient Balance', 'billing_error'),
        ('Credit balance is too low', 'billing_error'),
        ('API Error: 402 Payment Required', 'billing_error'),
        ('API Error: 401 Invalid x-api-key', 'auth_failed'),
        (
            'Failed to authenticate. API Error: 401 Incorrect API key',
            'auth_failed',
        ),
        ('API Error: 429 Too Many Requests', 'rate_limit'),
        (
            'API Error: 429 {"error":{"type":"insufficient_quota"}}',
            'billing_error',
        ),
        ('API Error: 429 账户余额不足，请充值', 'billing_error'),
        ('余额不足', 'billing_error'),
    ],
)
def test_provider_failure_bodies_get_the_shared_category(text, category):
    assert categorize_error_text(text) == category
    assert terminal_error_category('unknown', text) == category


def test_an_unrecognised_error_stays_unknown_with_its_detail():
    text = 'API Error: 400 model acme-9000 does not exist'
    assert terminal_error_category('unknown', text) == 'unknown'
    said = errors.turn_failure('unknown', 'en', text)
    assert texts.FAILED.en in said
    assert 'acme-9000' in said


@pytest.mark.parametrize(
    'detail, secret',
    [
        ('Incorrect API key provided: sk-acme-secret-123456', 'sk-acme'),
        ('Authorization: Bearer vst_abc123def456ghi789', 'vst_abc'),
        ('{"api_key": "abcd1234efgh5678"}', 'abcd1234efgh5678'),
        ('failed token=supersecretvalue', 'supersecretvalue'),
        ('hash ' + 'a1b2c3d4' * 6, 'a1b2c3d4a1b2c3d4'),
    ],
)
def test_a_provider_detail_never_carries_a_secret(detail, secret):
    clean = errors.safe_detail(detail)
    assert secret not in clean
    assert '***' in clean


def test_known_category_sentences_are_used_as_written():
    assert errors.turn_failure('billing_error', 'en') == errors.AI_ERRORS[
        'billing_error'
    ].of('en')
    assert 'Settings → AI' in errors.turn_failure('auth_failed', 'en')
    assert '充值' in errors.turn_failure('billing_error', 'zh')
    assert '设置 → AI' in errors.turn_failure('auth_failed', 'zh')


def test_an_unknown_failure_without_detail_keeps_the_generic_line():
    assert errors.turn_failure('unknown', 'zh', '   ') == texts.FAILED.zh


def _bare_chat():
    session = ChatAgentSession.__new__(ChatAgentSession)
    session.task_id = '__chat_errors_utest__'
    session.profile_id = 'test-profile'
    session._pending = {}
    session._cron_calls = {}
    session._on_result = None
    session._reply = asyncio.get_running_loop().create_future()
    session._result_text = ''
    session._last_result_event = ''
    session._last_result_is_error = False
    session._is_error_result = False
    session._error_category = None
    session._fatal_error = None
    session._credential_rejections = 0
    session._connection_failures = 0
    session.turn_in_flight = True
    session._compacted = False
    session._command = False
    session.cli_session_id = ''
    session._config_on_disk = False
    session.stop = AsyncMock()
    return session


def _retry(error: str, status: int | None) -> dict:
    return {
        'type': 'system',
        'subtype': 'api_retry',
        'attempt': 1,
        'max_retries': 10,
        'retry_delay_ms': 600,
        'error_status': status,
        'error': error,
        'session_id': 's',
    }


def _error_result(text: str, error: str | None = None) -> dict:
    return {
        'type': 'result',
        'subtype': 'success',
        'is_error': True,
        'result': text,
        'error': error,
    }


async def test_a_chat_error_result_is_not_returned_as_the_reply():
    session = _bare_chat()
    await session._handle_event({
        'type': 'assistant',
        'error': 'unknown',
        'message': {
            'content': [
                {'type': 'text', 'text': 'API Error: 402 Insufficient Balance'}
            ]
        },
    })
    await session._handle_event(
        _error_result('API Error: 402 Insufficient Balance')
    )
    assert session._reply.result() == ''
    assert session.error_category == 'billing_error'


async def test_a_rejected_key_result_is_auth_failed():
    session = _bare_chat()
    await session._handle_event(
        _error_result(
            'Failed to authenticate. API Error: 401 Incorrect API key '
            'provided: sk-acme-secret-123456'
        )
    )
    assert session.error_category == 'auth_failed'
    assert 'sk-acme' not in session._reply.result()


async def test_a_successful_turn_has_no_error_category():
    session = _bare_chat()
    await session._handle_event({'type': 'result', 'result': 'Two stores.'})
    assert session._reply.result() == 'Two stores.'
    assert session.error_category is None


async def test_chat_stops_after_the_second_credential_rejection():
    session = _bare_chat()
    await session._handle_event(_retry('authentication_failed', 401))
    await asyncio.sleep(0)
    session.stop.assert_not_awaited()
    assert session.error_category is None

    await session._handle_event(_retry('authentication_failed', 401))
    await asyncio.sleep(0)
    session.stop.assert_awaited_once()
    assert session.error_category == 'auth_failed'


async def test_chat_stops_a_dead_endpoint_after_its_streak():
    session = _bare_chat()
    for _ in range(4):
        await session._handle_event(_retry('unknown', None))
    await asyncio.sleep(0)
    session.stop.assert_not_awaited()
    await session._handle_event(_retry('unknown', None))
    await asyncio.sleep(0)
    session.stop.assert_awaited_once()
    assert session.error_category == 'connection_failed'


async def test_an_answered_rate_limit_keeps_retrying_until_its_result():
    session = _bare_chat()
    for _ in range(6):
        await session._handle_event(_retry('rate_limit', 429))
    await asyncio.sleep(0)
    session.stop.assert_not_awaited()
    await session._handle_event(
        _error_result('API Error: 429 Too Many Requests')
    )
    assert session.error_category == 'rate_limit'


async def test_a_new_turn_clears_the_previous_error():
    session = _bare_chat()
    await session._handle_event(
        _error_result('API Error: 402 Insufficient Balance')
    )
    assert session.error_category == 'billing_error'
    session._clear_errors()
    assert session.error_category is None
    assert session._last_result_event == ''
