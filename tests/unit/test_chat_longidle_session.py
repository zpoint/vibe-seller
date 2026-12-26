"""Small pieces of the long-idle chat behaviour: the per-turn date line,
the stored-history reader, and the context-size meter a chat reads."""

from datetime import datetime, timedelta, timezone

import pytest

from app.ai.model_pricing import UNPRICED, ModelPrice
from app.ai.usage_meter import UsageMeter
from app.chat_channels import resume
from app.chat_channels.conversation import clock_line
from app.models.chat_channel import ChatSession

pytestmark = pytest.mark.unit

PRICED = ModelPrice(rates=None, context=200_000)


def _usage_message(
    usage: dict, model: str = 'widget-model', msg_id: str = 'msg_1'
) -> dict:
    return {
        'type': 'stream_event',
        'event': {
            'type': 'message_start',
            'message': {'id': msg_id, 'model': model, 'usage': usage},
        },
    }


def test_the_date_line_names_the_local_date_time_and_offset():
    """The line states the moment in the machine's own zone and its UTC
    offset, whatever zone the test runs in."""
    given = datetime(2027, 1, 5, 8, 30, tzinfo=timezone(timedelta(hours=8)))
    local = given.astimezone()
    line = clock_line(given)
    assert line.startswith('[Vibe Seller] Current date and time: ')
    assert f'{local:%Y-%m-%d %H:%M}' in line
    assert local.strftime('%A') in line
    offset = local.strftime('%z')
    assert f'UTC{offset[:3]}:{offset[3:]}' in line


def test_the_meter_keeps_the_main_agents_latest_context_size():
    meter = UsageMeter(lambda model: PRICED if model else UNPRICED)
    assert meter.context_tokens is None
    meter.feed(
        _usage_message({
            'input_tokens': 100,
            'cache_read_input_tokens': 300_000,
            'cache_creation_input_tokens': 20_000,
            'output_tokens': 5,
        })
    )
    assert meter.context_tokens == 320_105
    # A subagent's call does not replace the main agent's context size.
    meter.feed({
        **_usage_message(
            {
                'input_tokens': 1_500_000,
                'output_tokens': 5,
            },
            msg_id='msg_sub',
        ),
        'parent_tool_use_id': 'toolu_sub',
    })
    assert meter.context_tokens == 320_105


def test_stored_history_is_read_only_when_it_is_a_list_of_turns():
    assert resume._history(None) == []
    row = ChatSession(
        binding_id='b',
        chat_id='c',
        session_id='s',
        history='not json',
    )
    assert resume._history(row) == []
    row.history = '{"role": "user"}'
    assert resume._history(row) == []
    row.history = (
        '[{"role": "user", "content": "hi"}, {"role": "system", "x": "y"},'
        ' {"role": "assistant", "content": 7},'
        ' {"role": "assistant", "content": "hello"}]'
    )
    assert resume._history(row) == [
        {'role': 'user', 'content': 'hi'},
        {'role': 'assistant', 'content': 'hello'},
    ]
