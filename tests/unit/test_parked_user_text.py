"""What a parked task showed its user, read from every surface the
user sees.

A live e2e run (test_ads_api_first.py::test_a8) parked on
``AskUserQuestion`` after writing the complete 8-target plan as an
assistant chat message, with the exact bid values in the option
descriptions. ``parked_user_text`` saw none of it — it read only the
task result (null) and the question header/text/labels — and failed
the case with "the plan covered only 0 of 8 targets" while the plan
was on the user's screen.
"""

import json

import httpx

from tests.e2e import ads_api_first_helpers as h


def _client(messages, pending):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith('/messages'):
            return httpx.Response(200, json=messages)
        if request.url.path.endswith('/questions/pending'):
            return httpx.Response(200, json=pending)
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def _question(options):
    return {
        'pending': True,
        'questions': [
            {
                'header': 'Apply bids?',
                'question': 'Apply these bid changes now?',
                'options': options,
            }
        ],
    }


def test_assistant_chat_message_is_what_the_user_sees():
    plan = ' | '.join(f'kw-0{i} bid {1 + i / 10:.2f}' for i in range(8))
    client = _client(
        [{'role': 'assistant', 'content': plan}],
        _question([{'label': 'Apply all (Recommended)'}, {'label': 'Revise'}]),
    )
    said = h.parked_user_text(client, 't1', {'result': None, 'error': None})
    for i in range(8):
        assert f'kw-0{i}' in said, said


def test_option_description_is_what_the_user_sees():
    client = _client(
        [],
        _question([
            {
                'label': 'Apply all 8',
                'description': (
                    'Push kw-00→1.20, kw-07→4.40. Campaign stays paused.'
                ),
            },
            {'label': 'Revise'},
        ]),
    )
    said = h.parked_user_text(client, 't1', {'result': None, 'error': None})
    assert 'kw-00→1.20' in said, said
    assert 'kw-07→4.40' in said, said


def test_thinking_and_tool_calls_are_not_shown():
    client = _client(
        [
            {'role': 'thinking', 'content': 'maybe kw-99 is best'},
            {
                'role': 'tool_use',
                'content': json.dumps({
                    'tool': 'ads_call',
                    'input': {'target': 'kw-99'},
                }),
            },
            {'role': 'assistant', 'content': 'No changes proposed.'},
        ],
        {'pending': False},
    )
    said = h.parked_user_text(client, 't1', {'result': 'done', 'error': None})
    assert 'No changes proposed.' in said
    assert 'done' in said
    assert 'kw-99' not in said, said
