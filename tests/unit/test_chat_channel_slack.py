"""The Slack adapter: recorded-shape events, then the whole wire."""

import asyncio

import httpx
import pytest

from app import config
from app.chat_channels.base import ChannelRefused
from app.chat_channels.registry import ADAPTERS
from app.chat_channels.slack import (
    SlackAdapter,
    SlackError,
    parse_click,
    parse_event,
    split_text,
)
from tests.e2e import chat_standin_slack as standin
from tests.e2e.chat_standin_slack import SlackStandIn

pytestmark = pytest.mark.unit

BOT = standin.BOT_ID
USER = 'acme-user'
DM = 'D-acme-user'
CHANNEL = 'acme-group'


def _payload(**event) -> dict:
    base = {'user': 'U0USER001', 'ts': '1.000001', 'channel': DM}
    return {'type': 'event_callback', 'event': {**base, **event}}


def test_a_dm_is_private_and_unthreaded():
    message = parse_event(
        _payload(
            type='message',
            channel_type='im',
            text='a &lt;b&gt; &amp; <https://example.com|site>',
        ),
        BOT,
    )
    assert message.text == 'a <b> & site (https://example.com)'
    assert not message.is_group
    assert (message.chat_id, message.reply_to) == (DM, '')
    assert message.message_id == f'{DM}:1.000001'


def test_a_mention_drops_the_bot_and_answers_in_thread():
    message = parse_event(
        _payload(
            type='app_mention',
            channel=CHANNEL,
            text=f'<@{BOT}> sales for <@U0OTHER01>?',
        ),
        BOT,
    )
    assert message.text == 'sales for @U0OTHER01?'
    assert message.is_group
    assert message.reply_to == '1.000001'


def test_a_file_without_text_is_a_message():
    message = parse_event(
        _payload(
            type='message',
            channel_type='im',
            subtype='file_share',
            text='',
            files=[
                {'id': 'F1', 'name': 'widget-006.csv'},
                {'id': 'F2', 'mode': 'tombstone'},
                # Slack Connect: no metadata until files.info.
                {'id': 'F3', 'file_access': 'check_file_info'},
            ],
        ),
        BOT,
    )
    assert [(f.name, f.ref) for f in message.files] == [
        ('widget-006.csv', 'F1'),
        ('F3', 'F3'),
    ]


@pytest.mark.parametrize(
    'meta',
    [
        {'name': 'voice.m4a', 'mimetype': 'audio/mp4', 'filetype': 'm4a'},
        {'name': 'clip.webm', 'mimetype': 'audio/webm'},
        {'name': 'note.mp3', 'filetype': 'mp3'},
    ],
)
def test_a_voice_note_is_marked_voice_not_a_file(meta):
    message = parse_event(
        _payload(
            type='message',
            channel_type='im',
            subtype='file_share',
            text='',
            files=[{'id': 'F1', **meta}],
        ),
        BOT,
    )
    assert message is not None
    assert (
        message.text,
        message.files,
        message.voice,
        message.voice_unread,
    ) == (
        '',
        (),
        True,
        True,
    )


def test_an_audio_clip_with_a_caption_keeps_the_caption_as_voice():
    """A voice clip sent with text: the caption is answered and the
    audio is still marked voice (the reply says it was not read)."""
    message = parse_event(
        _payload(
            type='message',
            channel_type='im',
            subtype='file_share',
            text='what is in this clip?',
            files=[
                {
                    'id': 'F1',
                    'name': 'voice.m4a',
                    'mimetype': 'audio/mp4',
                }
            ],
        ),
        BOT,
    )
    assert message is not None
    assert (
        message.text,
        message.files,
        message.voice,
        message.voice_unread,
    ) == (
        'what is in this clip?',
        (),
        True,
        True,
    )


@pytest.mark.parametrize(
    'event',
    [
        # The bot's own reply, another bot, an edit, a channel message
        # without a mention, an unrelated event.
        {'type': 'message', 'channel_type': 'im', 'user': BOT, 'text': 'x'},
        {'type': 'message', 'channel_type': 'im', 'bot_id': 'B1', 'text': 'x'},
        {'type': 'message', 'channel_type': 'im', 'subtype': 'message_changed'},
        {'type': 'message', 'channel_type': 'channel', 'text': 'x'},
        {'type': 'app_home_opened'},
    ],
)
def test_events_that_are_not_requests(event):
    assert parse_event(_payload(**event), BOT) is None


def test_a_click_carries_the_card_and_the_clicker():
    click = parse_click({
        'type': 'block_actions',
        'user': {'id': 'U0USER001'},
        'channel': {'id': CHANNEL},
        'container': {'message_ts': '2.000002'},
        'actions': [{'value': 'ab12:1:group', 'action_ts': '3.000003'}],
    })
    assert (click.picked.card_id, click.picked.choice) == ('ab12', 1)
    assert (click.sender_id, click.chat_id) == ('U0USER001', CHANNEL)
    assert click.is_group and click.text == ''
    assert click.reply_to == '2.000002'
    assert parse_click({'type': 'view_submission'}) is None


def test_long_text_is_cut_at_the_markdown_limit():
    assert [len(p) for p in split_text('a' * 25000)] == [12000, 12000, 1000]


def test_registered():
    assert ADAPTERS['slack'] is SlackAdapter


@pytest.fixture
def slack(monkeypatch):
    server = SlackStandIn()
    server.start()
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    monkeypatch.setenv('VIBE_SLACK_API_URL', server.url)
    yield server
    server.stop()


def _adapter(**override) -> SlackAdapter:
    return SlackAdapter({**SlackStandIn.credentials, **override})


@pytest.fixture
async def connected(slack):
    adapter = _adapter()
    ready, inbox = asyncio.Event(), asyncio.Queue()
    run = asyncio.create_task(adapter.run(ready.set, inbox.put))
    await asyncio.wait_for(ready.wait(), 10)
    yield adapter, inbox, run
    run.cancel()


@pytest.mark.parametrize('group', [False, True], ids=['dm', 'group'])
async def test_progress_then_final_edits_one_message(slack, connected, group):
    adapter, inbox, _ = connected
    ts = slack.deliver(
        USER,
        text='which store sold the most today?',
        group=CHANNEL if group else None,
    )
    message = await asyncio.wait_for(inbox.get(), 10)
    assert await asyncio.to_thread(slack.wait, lambda: slack.acks, 10)

    await adapter.reply(message, 'Looking…', final=False)
    await adapter.reply(message, 'a' * 12001, final=True)

    posted = slack.messages[CHANNEL if group else DM]
    assert [(len(m['text']), m['edits']) for m in posted] == [
        (12000, 1),
        (1, 0),
    ]
    assert {m['thread_ts'] for m in posted} == {ts if group else ''}


@pytest.mark.parametrize('group', [False, True], ids=['dm', 'group'])
async def test_files_both_ways(slack, connected, group):
    adapter, inbox, _ = connected
    slack.deliver(
        USER, file=('w.csv', b'a,b\n1,2\n'), group=CHANNEL if group else None
    )
    message = await asyncio.wait_for(inbox.get(), 10)
    assert await adapter.download_named(message.files[0]) == (
        'w.csv',
        b'a,b\n1,2\n',
    )

    await adapter.send_file(message.chat_id, group, 'r.csv', b'total\n3\n')
    await adapter.send(message.chat_id, group, 'Done.')

    chat = CHANNEL if group else USER
    assert slack.files(chat) == [('r.csv', b'total\n3\n')]
    assert slack.texts(chat) == ['Done.']


async def test_voice_over_the_standin_reaches_the_adapter(slack, connected):
    _, inbox, _ = connected
    slack.deliver(USER, voice=b'audio-clip')
    message = await asyncio.wait_for(inbox.get(), 10)
    assert (
        message.text,
        message.files,
        message.voice,
        message.voice_unread,
    ) == (
        '',
        (),
        True,
        True,
    )


async def test_the_bot_token_only_goes_to_slack(slack, connected):
    adapter, inbox, _ = connected
    slack.deliver(USER, file=('w.csv', b'x'))
    message = await asyncio.wait_for(inbox.get(), 10)
    original = slack.file_object
    slack.file_object = lambda file_id: {
        **original(file_id),
        'url_private_download': 'https://example.com/w.csv',
    }
    with pytest.raises(SlackError, match='file_not_hosted_by_slack'):
        await adapter.download(message.files[0])


@pytest.mark.parametrize(
    ('reason', 'refusal'),
    [('refresh_requested', None), ('link_disabled', 'socket_mode_off')],
)
async def test_disconnect(slack, connected, reason, refusal):
    _, _, run = connected
    slack.frame({'type': 'disconnect', 'reason': 'warning'})
    slack.frame({'type': 'disconnect', 'reason': reason})
    if refusal:
        with pytest.raises(ChannelRefused) as caught:
            await asyncio.wait_for(run, 10)
        assert caught.value.code == refusal
    else:
        assert await asyncio.wait_for(run, 10) is None


@pytest.mark.parametrize('field', ['bot_token', 'app_token'])
async def test_a_wrong_token_is_refused(slack, field):
    adapter = _adapter(**{field: 'xox-wrong'})
    with pytest.raises(ChannelRefused) as caught:
        await adapter.run(lambda: None, None)
    assert caught.value.code == 'bad_credentials'


async def test_a_tasks_words_ping_nobody(slack, connected):
    adapter, inbox, _ = connected
    slack.deliver(USER, text='hello')
    await asyncio.wait_for(inbox.get(), 10)
    await adapter.send(DM, False, 'note: <!channel> and <@U0USER001> <b>')
    sent = slack.messages[DM][-1]['text']
    assert sent == 'note: &lt;!channel> and &lt;@U0USER001> <b>'


@pytest.mark.parametrize(
    'code, closed', [('missing_scope', False), ('token_revoked', True)]
)
async def test_only_a_refused_token_drops_the_socket(monkeypatch, code, closed):
    """A missing scope made the bot reconnect on every file it sent."""
    adapter = _adapter()
    drops = []

    async def post(*_args, **_kwargs):
        return httpx.Response(200, json={'ok': False, 'error': code})

    async def drop():
        drops.append(True)

    monkeypatch.setattr(adapter, '_post_url', post)
    monkeypatch.setattr(adapter, '_drop_socket', drop)
    with pytest.raises(SlackError):
        await adapter._api('files.getUploadURLExternal')
    assert bool(drops) is closed


@pytest.mark.parametrize(
    'bot, app, other',
    [
        ('xoxb-111-222-new', 'xapp-1-A1-999-new', False),
        ('xoxb-333-222-s', 'xapp-1-A1-999-s', True),
        ('xoxb-111-222-s', 'xapp-1-A2-999-s', True),
        ('odd-token', 'xapp-1-A1-999-s', True),
    ],
    ids=['rotated', 'other-workspace', 'other-app', 'unknown-shape'],
)
def test_slack_tokens_name_their_workspace_and_app(bot, app, other):
    """Both fields are secret, so another app's tokens kept every link."""
    before = {'bot_token': 'xoxb-111-222-old', 'app_token': 'xapp-1-A1-999-o'}
    after = {'bot_token': bot, 'app_token': app}
    identity = SlackAdapter.bot_identity
    assert (identity(before) != identity(after)) is other
