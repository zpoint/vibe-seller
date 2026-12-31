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


_PICTURE = {'type': 'image', 'source': {'type': 'base64', 'data': ''}}


def _opened(*content, **event):
    result = {'type': 'tool_result', 'content': list(content)}
    return {'type': 'user', 'message': {'content': [result]}, **event}


@pytest.mark.parametrize(
    ('event', 'shown'),
    [
        (_opened(_PICTURE), True),
        ({'message': {'content': [_PICTURE]}}, True),
        (_opened({'type': 'text', 'text': '"type":"image"'}), False),
        # A sub-agent's picture is not in the main transcript.
        (_opened(_PICTURE, parent_tool_use_id='toolu_1'), False),
        ({'message': {'content': 'photo.png'}}, False),
        ({'message': {'content': [{'type': 'tool_result'}]}}, False),
    ],
)
def test_a_picture_counts_once_the_main_agent_is_shown_it(event, shown):
    assert model_switch.shows_image(event) is shown


@pytest.mark.parametrize(
    ('picture_in', 'model', 'refused'),
    [
        ('abc', 'glm-5.3[1m]', True),
        ('abc', 'MiniMax-M3.1-Flash[1m]', False),
        ('abc', 'a-model-nobody-listed', False),
        (None, 'glm-5.3[1m]', False),
        # The picture was in a session this one replaced.
        ('older', 'glm-5.3[1m]', False),
    ],
)
async def test_only_a_picture_meeting_a_text_only_model_is_refused(
    monkeypatch, picture_in, model, refused
):
    monkeypatch.setattr(
        ProfileManager,
        'get_env_for_profile',
        staticmethod(lambda _: {'ANTHROPIC_MODEL': model}),
    )
    task = SimpleNamespace(
        ai_profile_id='a', session_id='abc', image_session_id=picture_in
    )
    expected = 'glm-5.3' if refused else None
    assert await model_switch.text_only_model(task, 'p') == expected
    assert await model_switch.text_only_model(task, 'a') is None
