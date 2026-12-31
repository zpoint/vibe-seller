"""The one rule for continuing a conversation on another model
(``app/ai/model_switch.py``). The real CLI is driven through it in
``tests/integration/test_model_switch_cli.py``."""

from types import SimpleNamespace

import pytest

from app.ai import model_switch
from app.ai.profiles import ProfileManager

pytestmark = pytest.mark.unit

REFUSED = 'API Error: 400 messages.1.content.0: Invalid `signature`'


def _session(**fields):
    return SimpleNamespace(**{'resume_session_id': 'abc', **fields})


@pytest.mark.parametrize(
    'text',
    [
        REFUSED,
        'API Error: 413 request too large',
        'API Error: 500 Internal server error',
        'No conversation found with session ID: abc',
    ],
)
def test_a_first_failure_of_the_conversation_starts_over(text):
    assert model_switch.first_request_failed(_session(), text)


@pytest.mark.parametrize('status', [401, 402, 403, 429, 502, 503, 504, 529])
def test_an_account_or_service_failure_is_reported_at_once(status):
    text = f'API Error: {status} whatever the provider says'
    assert not model_switch.first_request_failed(_session(), text)


@pytest.mark.parametrize('category', sorted(model_switch.ACCOUNT_FAILURES))
def test_a_known_account_category_is_reported_at_once(category):
    session = _session(_error_category=category)
    assert not model_switch.first_request_failed(session, 'something')


@pytest.mark.parametrize(
    'fields',
    [
        {'resume_session_id': None},
        {'model_answered': True},
        {'_fatal_error': 'key rejected'},
        {'_stopping': True},
        {'_question_park': object()},
        {'_plan_park': True},
    ],
)
def test_only_an_unanswered_resume_that_nobody_stopped_counts(fields):
    session = _session(**fields)
    assert not model_switch.first_request_failed(session, REFUSED)


def test_a_failed_switch_counts_even_with_error_text_as_the_result():
    """The CLI words the refusal as a result and exits 1: the exit-code
    rule alone took it for an answer."""
    ended = {'_proc': SimpleNamespace(returncode=1), '_result_text': REFUSED}
    assert not model_switch.resume_failed(_session(**ended))
    assert model_switch.resume_failed(_session(**ended, switch_failed=True))
    stopped = _session(**ended, switch_failed=True, _stopping=True)
    assert not model_switch.resume_failed(stopped)


@pytest.mark.parametrize(
    ('event', 'answer'),
    [
        ({'message': {'model': 'some-model'}}, True),
        ({'message': {'model': '<synthetic>'}}, False),
        ({'message': {'model': 'some-model'}, 'error': 'unknown'}, False),
    ],
)
def test_the_clis_own_error_message_is_not_an_answer(event, answer):
    assert model_switch.is_model_answer(event) is answer


@pytest.mark.parametrize(
    ('name', 'value'),
    [
        ('ANTHROPIC_BASE_URL', 'http://other.example'),
        ('ANTHROPIC_AUTH_TOKEN', 'key-2'),
        ('ANTHROPIC_API_KEY', 'key-2'),
        ('ANTHROPIC_MODEL', 'other-model'),
    ],
)
async def test_the_key_address_and_model_each_change_the_connection(
    monkeypatch, name, value
):
    env = {'ANTHROPIC_BASE_URL': 'http://a.example', 'ANTHROPIC_MODEL': 'm'}
    monkeypatch.setattr(
        ProfileManager, 'get_env_for_profile', staticmethod(lambda _: dict(env))
    )
    before = await model_switch.connection_key('p')
    assert before == await model_switch.connection_key('p')
    assert before != await model_switch.connection_key('q')
    env[name] = value
    after = await model_switch.connection_key('p')
    assert after != before
    assert value not in after
