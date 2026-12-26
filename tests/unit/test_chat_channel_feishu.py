"""The Feishu adapter against ``base.py``, over the real wire protocol."""

import asyncio
import json

import httpx
import pytest

from app import config
from app.chat_channels import feishu, feishu_frame
from app.chat_channels.base import Card, ChannelRefused, Pick
from app.chat_channels.registry import ADAPTERS
from tests.e2e import chat_standin_feishu as standin

pytestmark = pytest.mark.unit

# Serialized by the official SDK (lark-oapi 1.10.0, ``ws/pb/pbbp2``).
PING = bytes.fromhex('08001000180720002a0c0a0474797065120470696e67')
EVENT = bytes.fromhex(
    '08ac021085808080808080808001180720012a0d0a047479706512056576656e742a10'
    '0a0a6d6573736167655f696412026d312a080a0373756d1201312a080a037365711201'
    '302a0e0a0874726163655f6964120274313a046a736f6e42077b2261223a317d4a0378'
    '2d31'
)
CREDENTIALS = {'app_id': standin.APP_ID, 'app_secret': standin.APP_SECRET}


def _event(message_type, content, chat_type='p2p', mentions=None, **sender):
    return {
        'sender': {
            'sender_id': {'open_id': 'ou_user'},
            'sender_type': 'user',
            **sender,
        },
        'message': {
            'message_id': 'om_1',
            'chat_id': 'oc_1',
            'chat_type': chat_type,
            'message_type': message_type,
            'content': json.dumps(content),
            'mentions': mentions or [],
        },
    }


def _mention(key, open_id, name):
    return {'key': key, 'id': {'open_id': open_id}, 'name': name}


def test_frames_match_the_official_sdk_byte_for_byte():
    ping = feishu_frame.Frame(service=7, headers={'type': 'ping'})
    assert feishu_frame.encode(ping) == PING
    event = feishu_frame.decode(EVENT)
    assert event.seq_id == 300
    assert event.log_id == 2**63 + 5
    assert event.method == feishu_frame.DATA
    assert event.headers['message_id'] == 'm1'
    assert event.payload == b'{"a":1}'
    assert event.payload_type == 'json'
    assert feishu_frame.encode(event) == EVENT
    with pytest.raises(ValueError):
        feishu_frame.decode(EVENT[:-3])


def test_registered_with_its_two_credentials():
    adapter = ADAPTERS['feishu']
    assert [f.key for f in adapter.fields] == ['app_id', 'app_secret']
    assert [f.secret for f in adapter.fields] == [False, True]


def test_group_message_is_heard_only_when_it_mentions_the_bot():
    bot = _mention('@_user_1', 'ou_bot', 'Seller Bot')
    peer = _mention('@_user_2', 'ou_peer', 'Peer')
    message = feishu.parse_event(
        _event(
            'text',
            {'text': '@_user_1 ask @_user_2 about widget-006'},
            'group',
            [bot, peer],
        ),
        'ou_bot',
    )
    assert message.text == 'ask @Peer about widget-006'
    assert (message.chat_id, message.is_group) == ('oc_1', True)
    others = _event('text', {'text': '@_user_2 hi'}, 'group', [peer])
    assert feishu.parse_event(others, 'ou_bot') is None


def test_files_images_and_rich_text_become_attachments():
    file = feishu.parse_event(
        _event('file', {'file_key': 'file_1', 'file_name': 'sales.csv'}),
        'ou_bot',
    )
    assert (file.text, file.files[0].name) == ('', 'sales.csv')
    post = feishu.parse_event(
        _event(
            'post',
            {
                'title': 'Report',
                'content': [
                    [{'tag': 'text', 'text': 'see this'}],
                    [{'tag': 'img', 'image_key': 'img_1'}],
                ],
            },
        ),
        'ou_bot',
    )
    assert post.text == 'Report\nsee this'
    assert json.loads(post.files[0].ref) == ['om_1', 'img_1', 'image']


def test_other_bots_and_stickers_are_ignored():
    from_app = _event('text', {'text': 'hi'}, sender_type='app')
    assert feishu.parse_event(from_app, 'ou_bot') is None
    sticker = _event('sticker', {'file_key': 'file_1'})
    assert feishu.parse_event(sticker, 'ou_bot') is None


def test_an_audio_message_is_a_voice_request_not_ignored():
    message = feishu.parse_event(
        _event('audio', {'file_key': 'file_audio', 'duration': 2000}),
        'ou_bot',
    )
    assert message is not None
    assert (
        message.text,
        message.files,
        message.voice,
        message.voice_unread,
    ) == ('', (), True, True)


def test_a_card_cannot_mention_anyone():
    content = json.loads(feishu.card('<at id=all></at>'))
    assert '<' not in content['body']['elements'][0]['content']


def test_a_handshake_refused_for_good_is_not_retried():
    limit = {'handshake-status': '514', 'handshake-autherrcode': '1000040350'}
    with pytest.raises(ChannelRefused) as refused:
        feishu._refuse_handshake(limit)
    assert refused.value.code == 'connection_limit'
    # A passing failure returns, so the connection is opened again.
    feishu._refuse_handshake({'handshake-status': '514'})


@pytest.mark.parametrize(
    'status, raised',
    [(403, ChannelRefused), (502, ConnectionError), (429, ConnectionError)],
)
async def test_a_handshake_answer_that_is_not_json(monkeypatch, status, raised):
    """A 4xx page will not pass later: refused, not retried forever."""
    adapter = feishu.FeishuAdapter(dict(CREDENTIALS))
    page = httpx.MockTransport(
        lambda _: httpx.Response(status, text='<html>no</html>')
    )
    async with httpx.AsyncClient(transport=page) as client:

        async def held():
            return client

        monkeypatch.setattr(adapter, '_client', held)
        with pytest.raises(raised):
            await adapter._endpoint()


# ── Over the wire ────────────────────────────────────────


class _Bot:
    """The adapter, connected to a stand-in and collecting messages."""

    def __init__(self, platform, credentials=CREDENTIALS):
        self.platform = platform
        self.adapter = feishu.FeishuAdapter(dict(credentials))
        self.inbox: asyncio.Queue = asyncio.Queue()

    async def __aenter__(self):
        ready = asyncio.Event()
        self.task = asyncio.create_task(
            self.adapter.run(ready.set, self.inbox.put)
        )
        await asyncio.wait_for(ready.wait(), 5)
        await asyncio.to_thread(
            self.platform.until, lambda: self.platform.connected
        )
        return self

    async def __aexit__(self, *exc):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    async def heard(self):
        return await asyncio.wait_for(self.inbox.get(), 5)


@pytest.fixture
def platform(monkeypatch):
    server = standin.FeishuStandIn()
    server.start()
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    monkeypatch.setenv('VIBE_FEISHU_API_URL', server.url)
    yield server
    server.stop()


def _chat(group: bool) -> str:
    return standin.GROUP if group else standin.USER


async def _say(platform, text, *, group=False, **kwargs):
    where = standin.GROUP if group else None
    return await asyncio.to_thread(platform.say, text, group=where, **kwargs)


@pytest.mark.parametrize('group', [False, True])
async def test_progress_updates_one_card_then_answers(platform, group):
    async with _Bot(platform) as bot:
        await _say(platform, 'which store sold the most?', group=group)
        message = await bot.heard()
        assert message.text == 'which store sold the most?'
        assert message.is_group is group
        await bot.adapter.reply(message, 'checking…', final=False)
        await bot.adapter.reply(message, 'still checking…', final=False)
        await bot.adapter.reply(message, 'acme, 120 orders', final=True)
        assert platform.shown(_chat(group)) == ['acme, 120 orders']
        assert len(platform.updates) == 2
        # Acknowledged, and pinging as often as the endpoint asked.
        ack = platform.until(lambda: platform.acks)[0]
        assert json.loads(ack.payload) == {'code': 200}
        assert platform.pings >= 1


async def test_voice_over_the_standin_reaches_the_adapter(platform):
    async with _Bot(platform) as bot:
        await asyncio.to_thread(platform.deliver, standin.USER, voice=True)
        message = await bot.heard()
        assert (
            message.text,
            message.files,
            message.voice,
            message.voice_unread,
        ) == ('', (), True, True)


@pytest.mark.parametrize('group', [False, True])
async def test_send_and_a_file_out(platform, group):
    chat = _chat(group)
    async with _Bot(platform) as bot:
        # The bot can only write to a chat it has been spoken to in.
        await _say(platform, 'hello', group=group)
        await bot.heard()
        await bot.adapter.send(chat, group, 'task finished')
        await bot.adapter.send_file(chat, group, 'report.xlsx', b'PK-report')
        assert platform.texts(chat) == ['task finished']
        assert platform.files(chat) == [('report.xlsx', b'PK-report')]
        assert [u[0] for u in platform.uploads.values()] == ['xls']
        with pytest.raises(ValueError):
            await bot.adapter.send_file(chat, group, 'empty.csv', b'')


async def test_a_long_answer_is_split_into_several_cards(platform):
    async with _Bot(platform) as bot:
        await _say(platform, 'report')
        message = await bot.heard()
        text = 'x' * (feishu.MAX_BYTES + 10)
        await bot.adapter.reply(message, text, final=True)
        assert ''.join(platform.shown(standin.USER)) == text
        assert len(platform.shown(standin.USER)) == 2


async def test_private_file_is_downloaded(platform):
    async with _Bot(platform) as bot:
        await asyncio.to_thread(
            platform.send_user_file, 'sales.csv', b'store,total\nacme,5\n'
        )
        message = await bot.heard()
        assert [f.name for f in message.files] == ['sales.csv']
        data = await bot.adapter.download(message.files[0])
        assert data == b'store,total\nacme,5\n'


async def test_group_file_arrives_with_the_reply_that_mentions_the_bot(
    platform,
):
    async with _Bot(platform) as bot:
        sent = await asyncio.to_thread(
            platform.send_user_file,
            'sales.csv',
            b'a,b\n',
            group=standin.GROUP,
        )
        await _say(platform, 'total?', group=True, parent_id=sent)
        message = await bot.heard()
        assert message.text == 'total?'
        assert await bot.adapter.download(message.files[0]) == b'a,b\n'
        assert bot.inbox.empty()


async def test_a_bare_mention_replying_to_a_file_hands_it_over(platform):
    async with _Bot(platform) as bot:
        await asyncio.to_thread(
            platform.deliver,
            standin.USER,
            group=standin.GROUP,
            file=('sales.csv', b'a,b\n'),
        )
        message = await bot.heard()
        assert (message.text, message.files[0].name) == ('', 'sales.csv')


async def test_group_file_without_the_permission_is_said_so(platform):
    platform.may_read_group = False
    async with _Bot(platform) as bot:
        sent = await asyncio.to_thread(
            platform.send_user_file,
            'sales.csv',
            b'a,b\n',
            group=standin.GROUP,
        )
        await _say(platform, 'total?', group=True, parent_id=sent)
        message = await bot.heard()
        assert not message.files
        assert 'could not be read' in message.text


async def test_fragmented_and_repeated_events_arrive_once(platform):
    async with _Bot(platform) as bot:
        sent = await _say(platform, 'a long question ' * 20, parts=3)
        message = await bot.heard()
        assert message.text == ('a long question ' * 20).strip()
        # Feishu re-delivers what it thinks was not acknowledged.
        original = dict(platform.messages[sent])
        original.pop('from')
        sender = original.pop('sender')
        again = platform.event(original, sender)
        await asyncio.to_thread(platform.push, again)
        await _say(platform, 'next')
        assert (await bot.heard()).text == 'next'


async def test_run_returns_when_the_connection_drops(platform):
    async with _Bot(platform) as bot:
        await asyncio.to_thread(platform.disconnect)
        await asyncio.wait_for(bot.task, 5)


async def test_wrong_secret_is_refused_for_good(platform):
    adapter = feishu.FeishuAdapter({**CREDENTIALS, 'app_secret': 'wrong'})
    with pytest.raises(ChannelRefused) as refused:
        await adapter.run(lambda: None, asyncio.Queue().put)
    assert refused.value.code == 'bad_credentials'


@pytest.mark.parametrize('group', [False, True])
async def test_a_question_has_buttons_and_the_click_comes_back(platform, group):
    chat = _chat(group)
    question = Card(
        '0' * 32, 'report', 'Which market?', ('SA', 'AE'), ('SA', 'AE')
    )
    async with _Bot(platform) as bot:
        await _say(platform, 'hello', group=group)
        await bot.heard()
        assert await bot.adapter.send_question(chat, group, question)
        assert platform.cards(chat) == [(question.id, ['SA', 'AE'])]
        await asyncio.to_thread(
            platform.click,
            standin.USER,
            question.id,
            1,
            group=standin.GROUP if group else None,
        )
        click = await bot.heard()
        assert click.picked == Pick(question.id, 1)
        assert (click.sender_id, click.chat_id) == (standin.USER, chat)
        assert (click.is_group, click.text) == (group, '')
        answer = platform.until(lambda: platform.acks[1:])[-1]
        assert json.loads(answer.payload) == {'code': 200, 'data': 'e30='}
        await bot.adapter.settle_question(click, question, 'picked AE')
        assert platform.settled == ['picked AE']


async def test_a_dropped_connection_closes_its_http_client(platform):
    """Every reconnect left a connection pool behind."""
    async with _Bot(platform) as bot:
        client = bot.adapter._http
        assert client is not None
        await asyncio.to_thread(platform.disconnect)
        await asyncio.wait_for(bot.task, 5)
    assert client.is_closed
    assert bot.adapter._http is None
