"""WeCom voice messages: the smart bot sends the platform's transcript
in ``voice.content`` (single chat only, per
developer.work.weixin.qq.com/document/path/100719). A voice with no
transcript still reaches the server instead of being dropped."""

import asyncio

import pytest

from app import config
from app.chat_channels.wecom import WeComAdapter, parse_message
from tests.e2e.chat_standin_wecom import WeComStandIn

pytestmark = pytest.mark.unit

USER = 'acme-user'


def _frame(body: dict) -> dict:
    base = {
        'msgid': 'm1',
        'aibotid': 'aib-acme-test',
        'chattype': 'single',
        'from': {'userid': USER},
    }
    return {'headers': {'req_id': 'r1'}, 'body': {**base, **body}}


def test_a_voice_transcript_is_used_as_text():
    message = parse_message(
        _frame({'msgtype': 'voice', 'voice': {'content': 'which store sold?'}})
    )
    assert (message.text, message.voice, message.files) == (
        'which store sold?',
        True,
        (),
    )


def test_a_voice_without_a_transcript_is_not_dropped():
    message = parse_message(
        _frame({'msgtype': 'voice', 'voice': {'content': ''}})
    )
    assert message is not None
    assert (message.text, message.voice) == ('', True)


def test_a_text_message_is_not_marked_voice():
    message = parse_message(
        _frame({'msgtype': 'text', 'text': {'content': 'hi'}})
    )
    assert (message.text, message.voice) == ('hi', False)


@pytest.mark.parametrize('said', ['status?', ''])
async def test_voice_over_the_standin_reaches_the_adapter(monkeypatch, said):
    server = WeComStandIn()
    server.start()
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    monkeypatch.setenv('VIBE_WECOM_API_URL', server.url)
    adapter = WeComAdapter(dict(WeComStandIn.credentials))
    ready, inbox = asyncio.Event(), asyncio.Queue()
    run = asyncio.create_task(adapter.run(ready.set, inbox.put))
    try:
        await asyncio.wait_for(ready.wait(), 10)
        await asyncio.to_thread(server.deliver, USER, voice=said)
        message = await asyncio.wait_for(inbox.get(), 10)
        assert (message.text, message.voice) == (said, True)
    finally:
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        server.stop()
