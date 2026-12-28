"""The DingTalk chat adapter against recorded-shape frames and a local
DingTalk speaking the Stream wire protocol.
"""

import asyncio
import json

import pytest

from app import config
from app.chat_channels import texts
from app.chat_channels.base import Attachment, Card, ChannelRefused, Pick
from app.chat_channels.dingtalk import (
    DingTalkAdapter,
    DingTalkError,
    parse_message,
)
from app.chat_channels.registry import ADAPTERS
from tests.e2e import chat_standin_dingtalk
from tests.e2e.chat_standin_dingtalk import ROBOT_TOPIC, DingTalkStandIn

pytestmark = pytest.mark.unit

STAFF_ID = 'staff-1001'
GROUP_ID = 'cidExampleGroup=='

# The shape the platform documents (developerpedia, Stream protocol).
TEXT = {
    'conversationId': 'cidExample==',
    'chatbotUserId': '$:LWCP_v1:$bot',
    'msgId': 'msgExample==',
    'senderNick': 'Alex',
    'senderStaffId': 'staff-1001',
    'senderId': '$:LWCP_v1:$someone',
    'sessionWebhook': 'https://oapi.dingtalk.com/robot/sendBySession?s=1',
    'sessionWebhookExpiredTime': 1690367502152,
    'conversationType': '2',
    'conversationTitle': 'acme',
    'isInAtList': True,
    'text': {'content': ' which store sold the most? '},
    'robotCode': 'dingexamplebot',
    'msgtype': 'text',
}


def test_parse_group_and_private_text():
    group = parse_message(TEXT)
    assert (group.is_group, group.chat_id, group.sender_id) == (
        True,
        'cidExample==',
        'staff-1001',
    )
    assert group.text == 'which store sold the most?'
    assert group.message_id == 'msgExample=='
    assert json.loads(group.reply_to)['url'] == TEXT['sessionWebhook']

    private = parse_message({**TEXT, 'conversationType': '1'})
    # A later push is addressed by staff id, not by conversation.
    assert (private.is_group, private.chat_id) == (False, 'staff-1001')


def test_parse_files_voice_and_rich_text():
    def parse(msgtype, content):
        return parse_message({
            **TEXT,
            'conversationType': '1',
            'msgtype': msgtype,
            'content': content,
        })

    got = parse('file', {'downloadCode': 'c1', 'fileName': '../../sales.csv'})
    assert got.files == (Attachment('sales.csv', 'c1'),)
    assert got.text == ''
    assert parse('picture', {'downloadCode': 'c2'}).files == (
        Attachment('image.png', 'c2'),
    )
    assert parse('audio', {'recognition': 'status?'}).text == 'status?'
    rich = parse(
        'richText',
        {
            'richText': [
                {'text': 'look at '},
                {'downloadCode': 'c3', 'type': 'picture'},
                {'text': 'this'},
            ]
        },
    )
    assert rich.text == 'look at this'
    assert rich.files == (Attachment('image-1.png', 'c3'),)


def test_an_audio_without_recognition_is_a_voice_request():
    def parse(content):
        return parse_message({
            **TEXT,
            'conversationType': '1',
            'msgtype': 'audio',
            'content': content,
        })

    heard = parse({'recognition': 'status?', 'duration': 1000})
    assert (heard.text, heard.voice, heard.voice_unread) == (
        'status?',
        True,
        False,
    )
    empty = parse({'recognition': '', 'downloadCode': 'c1', 'duration': 1000})
    assert empty is not None
    assert (empty.text, empty.voice, empty.voice_unread, empty.files) == (
        '',
        True,
        True,
        (),
    )


def test_parse_ignores_what_cannot_be_answered():
    assert parse_message({**TEXT, 'text': {'content': '  '}}) is None
    assert parse_message({**TEXT, 'msgtype': 'unknown'}) is None
    nobody = {**TEXT, 'senderStaffId': '', 'conversationType': '1'}
    assert parse_message(nobody) is None
    # An outside group member has no staff id but is still a sender.
    outsider = parse_message({**TEXT, 'senderStaffId': ''})
    assert outsider.sender_id == TEXT['senderId']


def test_registered():
    assert ADAPTERS['dingtalk'] is DingTalkAdapter
    assert [f.key for f in DingTalkAdapter.fields if f.secret] == [
        'client_secret'
    ]


@pytest.fixture
def dingtalk(monkeypatch):
    fake = DingTalkStandIn()
    fake.start()
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    monkeypatch.setenv('VIBE_DINGTALK_API_URL', fake.url)
    try:
        yield fake
    finally:
        fake.stop()


def _adapter(secret=chat_standin_dingtalk.CLIENT_SECRET):
    return DingTalkAdapter({
        'client_id': chat_standin_dingtalk.CLIENT_ID,
        'client_secret': secret,
    })


def _connected(scenario):
    """Run *scenario(adapter, inbox, connection)* on a live connection."""

    async def main():
        adapter = _adapter()
        inbox: asyncio.Queue = asyncio.Queue()
        ready = asyncio.Event()
        connection = asyncio.create_task(adapter.run(ready.set, inbox.put))
        try:
            await asyncio.wait_for(ready.wait(), 10)
            await scenario(adapter, inbox, connection)
        finally:
            connection.cancel()

    asyncio.run(main())


async def _next(inbox):
    return await asyncio.wait_for(inbox.get(), 10)


async def _acked(dingtalk):
    assert await asyncio.to_thread(dingtalk.wait, lambda: dingtalk.acks, 10)
    return dingtalk.acks[0]


@pytest.mark.parametrize('group', [None, GROUP_ID], ids=['dm', 'group'])
def test_message_in_progress_once_then_answer(dingtalk, group):
    async def scenario(adapter, inbox, connection):
        await asyncio.to_thread(
            dingtalk.deliver, STAFF_ID, text='hi', group=group
        )
        message = await _next(inbox)
        assert (message.text, message.is_group) == ('hi', bool(group))
        await adapter.reply(message, texts.WORKING.zh, final=False)
        await adapter.reply(message, texts.WORKING.zh, final=False)
        await adapter.reply(message, 'done\nsecond line', final=True)
        await adapter.send(message.chat_id, message.is_group, 'pushed later')
        ack = await _acked(dingtalk)
        assert ack['code'] == 200 and ack['headers']['messageId']

    _connected(scenario)
    chat = group or STAFF_ID
    assert [post[0] for post in dingtalk.posts] == [chat] * 3
    assert dingtalk.texts(chat) == ['done\nsecond line', 'pushed later']
    assert [post[1] for post in dingtalk.posts] == [
        'markdown',  # progress and answer: the message's own webhook
        'markdown',
        'sampleMarkdown',  # the push: the robot API
    ]


def test_a_delivery_waits_for_the_stand_in_to_store_the_stream(monkeypatch):
    """The adapter can see its connection open before the stand-in's
    handler has stored the socket: deliver waits for it rather than
    pushing into none."""
    original = DingTalkStandIn._connection

    async def slow(stand_in, socket):
        await asyncio.sleep(0.2)
        await original(stand_in, socket)

    monkeypatch.setattr(DingTalkStandIn, '_connection', slow)
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    fake = DingTalkStandIn()
    fake.start()
    monkeypatch.setenv('VIBE_DINGTALK_API_URL', fake.url)
    try:

        async def scenario(adapter, inbox, connection):
            await asyncio.to_thread(fake.deliver, STAFF_ID, text='hi')
            assert (await _next(inbox)).text == 'hi'

        _connected(scenario)
    finally:
        fake.stop()


def test_voice_over_the_standin_reaches_the_adapter(dingtalk):
    async def scenario(adapter, inbox, connection):
        await asyncio.to_thread(dingtalk.deliver, STAFF_ID, voice='')
        message = await _next(inbox)
        assert (message.text, message.voice, message.voice_unread) == (
            '',
            True,
            True,
        )
        await asyncio.to_thread(dingtalk.deliver, STAFF_ID, voice='status?')
        heard = await _next(inbox)
        assert (heard.text, heard.voice, heard.voice_unread) == (
            'status?',
            True,
            False,
        )

    _connected(scenario)


def test_expired_reply_webhook_falls_back_to_the_api(dingtalk):
    async def main():
        message = parse_message({**TEXT, 'sessionWebhookExpiredTime': 1})
        await _adapter().reply(message, 'late answer', final=True)

    asyncio.run(main())
    assert [post[1] for post in dingtalk.posts] == ['sampleMarkdown']


def test_ping_is_echoed_and_disconnect_ends_the_connection(dingtalk):
    async def scenario(adapter, inbox, connection):
        await asyncio.to_thread(
            dingtalk.push, 'SYSTEM', 'ping', {'opaque': 'abc'}
        )
        ack = await _acked(dingtalk)
        assert json.loads(ack['data']) == {'opaque': 'abc'}
        await asyncio.to_thread(
            dingtalk.push, 'SYSTEM', 'disconnect', {'reason': 'expired'}
        )
        # Returns (to be reopened) rather than raising.
        await asyncio.wait_for(connection, 10)

    _connected(scenario)


def test_a_redelivered_callback_is_acked_but_other_topics_ignored(dingtalk):
    async def scenario(adapter, inbox, connection):
        await asyncio.to_thread(
            dingtalk.push, 'CALLBACK', ROBOT_TOPIC + '/other', TEXT
        )
        await _acked(dingtalk)
        assert inbox.empty()

    _connected(scenario)


def test_wrong_secret_is_refused(dingtalk):
    async def main():
        await _adapter('wrong').run(lambda: None, None)

    with pytest.raises(ChannelRefused) as refused:
        asyncio.run(main())
    assert refused.value.code == 'bad_credentials'


def test_download_a_private_file(dingtalk):
    async def scenario(adapter, inbox, connection):
        await asyncio.to_thread(
            dingtalk.deliver, STAFF_ID, file=('sales.csv', b'a,b\n1,2\n')
        )
        message = await _next(inbox)
        assert await adapter.download_named(message.files[0]) == (
            'sales.csv',
            b'a,b\n1,2\n',
        )
        with pytest.raises(DingTalkError):
            await adapter.download(Attachment('x', 'no-such-code'))

    _connected(scenario)


@pytest.mark.parametrize('group', [False, True], ids=['dm', 'group'])
def test_send_file_zips_types_dingtalk_refuses(dingtalk, group):
    chat = GROUP_ID if group else STAFF_ID

    async def main():
        adapter = _adapter()
        await adapter.send_file(chat, group, 'report.pdf', b'%PDF')
        await adapter.send_file(chat, group, 'report.csv', b'a,b\n')

    asyncio.run(main())
    assert [post[2] for post in dingtalk.posts] == [
        'report.pdf',
        'report.csv.zip',
    ]
    # The stand-in opens the zip, as the person receiving it would.
    assert dingtalk.files(chat) == [
        ('report.pdf', b'%PDF'),
        ('report.csv', b'a,b\n'),
    ]


def test_errors_never_carry_the_token(dingtalk):
    async def main():
        adapter = _adapter()
        await adapter._access_token()
        adapter.oapi = 'http://127.0.0.1:9'
        with pytest.raises(DingTalkError) as error:
            await adapter.send_file(STAFF_ID, False, 'a.pdf', b'x')
        assert adapter._token not in str(error.value)

    asyncio.run(main())


def _card(text='Which marketplace?', choices=('SA', 'AE')):
    return Card(
        id='0' * 32,
        title='acme ads',
        text=text,
        choices=choices,
        buttons=choices,
    )


@pytest.mark.parametrize('group', [None, GROUP_ID], ids=['dm', 'group'])
def test_a_card_click_comes_back_to_the_chat_it_went_to(dingtalk, group):
    chat = group or STAFF_ID

    async def scenario(adapter, inbox, connection):
        assert await adapter.send_question(chat, bool(group), _card())
        assert dingtalk.cards(chat) == [('0' * 32, ['SA', 'AE'])]
        await asyncio.to_thread(dingtalk.click, STAFF_ID, '0' * 32, 1)
        click = await _next(inbox)
        assert (click.chat_id, click.is_group) == (chat, bool(group))
        assert (click.sender_id, click.picked) == (
            STAFF_ID,
            Pick('0' * 32, 1),
        )
        await adapter.settle_question(click, _card(), 'picked AE')
        ack = await _acked(dingtalk)
        assert json.loads(ack['data']) == {'response': {}}

    _connected(scenario)
    assert dingtalk.settled == ['picked AE']


def test_a_card_that_cannot_be_shown_is_refused(dingtalk):
    async def main():
        adapter = _adapter()
        dingtalk.card_permission = False
        assert not await adapter.send_question(STAFF_ID, False, _card())

    asyncio.run(main())
    assert dingtalk.cards(STAFF_ID) == []


def _click(card_id, private):
    content = json.dumps({'cardPrivateData': private})
    return {'outTrackId': card_id, 'userId': STAFF_ID, 'content': content}


@pytest.mark.parametrize(
    'private',
    [
        # The documented shape: the button's id in actionIds.
        {'actionIds': ['1']},
        # DingTalk's own template: its component there, ours in params.
        {'actionIds': ['single_button_node_x'], 'params': {'id': '1'}},
        {'actionIds': ['single_button_node_x'], 'params': {'text': 'AE'}},
    ],
    ids=['actionIds', 'params-id', 'params-text'],
)
def test_the_clicked_button_is_read_wherever_it_is(private):
    adapter = _adapter()
    adapter._cards['card'] = (STAFF_ID, False, ('SA', 'AE'))
    click = adapter._parse_click(_click('card', private), 'm1')
    assert click.picked == Pick('card', 1)


@pytest.mark.parametrize(
    ('card_id', 'private'),
    [
        ('gone', {'actionIds': ['0']}),
        ('card', {'actionIds': ['node'], 'params': {'id': '7'}}),
    ],
    ids=['forgotten', 'no-such-button'],
)
def test_a_click_that_cannot_be_placed_is_logged(caplog, card_id, private):
    adapter = _adapter()
    adapter._cards['card'] = (STAFF_ID, False, ('SA', 'AE'))
    assert adapter._parse_click(_click(card_id, private), 'm1') is None
    assert 'card click ignored' in caplog.text
