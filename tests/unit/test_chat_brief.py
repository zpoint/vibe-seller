"""The chat agent's brief examples are the product docs' own use cases,
and the user's message travels under whatever brief it writes."""

from pathlib import Path

import pytest

from app.chat_channels import words
from app.chat_channels.agent import ChatAgentSession, new_session
from app.chat_channels.mcp_text import chat_tool_definitions
from app.prompts import CHAT_CHANNEL_PROMPT

pytestmark = pytest.mark.unit

DOCS = Path(__file__).resolve().parents[2] / 'docs'


def _quotes(page: str) -> list[str]:
    """The ``>`` blocks of a docs page, each joined into one line."""
    blocks, current = [], ''
    for line in (DOCS / page).read_text(encoding='utf-8').splitlines():
        if line.startswith('> '):
            current += line[2:].strip()
        elif current:
            blocks.append(current)
            current = ''
    return blocks


@pytest.mark.parametrize(
    'page',
    [
        'example-daily-report.md',
        'example-ads-acos.md',
        'example-listing-check.md',
        'example-email-wecom.md',
    ],
)
def test_prompt_example_matches_its_doc(page):
    """docs/ is not shipped, so the prompt carries copies: pinned here."""
    assert _quotes(page)[0] in CHAT_CHANNEL_PROMPT


def test_the_session_names_its_conversation_to_the_server():
    session = ChatAgentSession(
        token='vst_test', on_task=None, session_key='k1', prompt=''
    )
    headers = session._mcp_config()['mcpServers']['vibe-seller']['headers']
    assert headers[words.HEADER] == 'k1'


async def test_looking_at_a_task_does_not_follow_it():
    """The chat may read any task; only starting or steering one makes
    the server report it from then on."""
    followed: list[str] = []

    async def on_task(task_id: str) -> None:
        followed.append(task_id)

    session = ChatAgentSession(
        token='vst_test', on_task=on_task, session_key='k', prompt=''
    )

    async def call(tool: str, task_id: str) -> None:
        use = {
            'type': 'tool_use',
            'id': tool,
            'name': f'mcp__vibe-seller__{tool}',
            'input': {'task_id': task_id},
        }
        done = {'type': 'tool_result', 'tool_use_id': tool, 'content': '{}'}
        for block in (use, done):
            await session._note_tasks({'message': {'content': [block]}})

    for tool in ('get_task', 'list_tasks', 'task_files'):
        await call(tool, 'from-the-web')
    assert followed == []
    await call('send_message', 'steered')
    assert followed == ['steered']


async def test_a_placeholder_for_a_tool_not_offered_is_no_call(caplog):
    """The API's stand-in block for a tool the session was not given is
    not a tool the chat called, so it is not logged as one."""
    session = ChatAgentSession(
        token='vst_test', on_task=None, session_key='k', prompt=''
    )
    block = {
        'type': 'tool_use',
        'id': 'x',
        'name': 'DeferredToolPlaceholder',
        'input': {},
    }
    with caplog.at_level('INFO', logger='app.chat_channels.agent'):
        await session._note_tasks({'message': {'content': [block]}})
    assert 'chat tool' not in caplog.text
    assert session._pending == {}


async def test_a_short_spelling_of_its_own_tool_is_no_call(caplog):
    """A tool_use named without the MCP prefix is refused by the CLI
    ("No such tool available"), so nothing ran and it is not logged as
    a chat tool call."""
    session = ChatAgentSession(
        token='vst_test', on_task=None, session_key='k', prompt=''
    )
    block = {
        'type': 'tool_use',
        'id': 'x',
        'name': 'list_stores',
        'input': {},
    }
    with caplog.at_level('INFO', logger='app.chat_channels.agent'):
        await session._note_tasks({'message': {'content': [block]}})
    assert 'chat tool' not in caplog.text
    assert session._pending == {}


@pytest.mark.parametrize(
    ('is_group', 'said', 'unsaid'),
    [(False, 'private chat', 'group chat'), (True, 'group chat', 'private')],
    ids=['dm', 'group'],
)
def test_the_session_knows_where_its_replies_land(is_group, said, unsaid):
    """A private chat was told its result would be "sent to the group"."""
    session = new_session(
        'k',
        token='vst_test',
        profile_id='',
        history=[],
        on_task=None,
        is_group=is_group,
    )
    where = session.system_prompt_extra.rsplit('\n', 1)[-1]
    assert said in where and unsaid not in where


def test_a_wording_turn_only_words_the_notice():
    """A notice session has read tools only; it is told so, rather than
    reading the chat's scheduling tools into its own reach."""
    wording = new_session(
        'k-notice',
        token='vst_test',
        profile_id='',
        history=[],
        on_task=None,
        is_group=False,
        read_only=True,
    )
    assert 'wording turn' in wording.system_prompt_extra
    assert 'private chat' in wording.system_prompt_extra
    chat = new_session(
        'k',
        token='vst_test',
        profile_id='',
        history=[],
        on_task=None,
        is_group=False,
    )
    assert 'wording turn' not in chat.system_prompt_extra


def test_weekdays_are_counted_from_the_date_line_with_dates():
    """A reply named the wrong weekday; the chat's per-turn date line
    gives the weekday, and any weekday must come with its date."""
    flat = ' '.join(CHAT_CHANNEL_PROMPT.split())
    assert 'with the date and its weekday' in flat
    assert 'take "today", "yesterday" and relative periods from' in flat
    assert 'never guess one' in flat
    assert 'give its YYYY-MM-DD date with it' in flat


def test_the_all_stores_example_is_a_fanout_schedule():
    """The quoted docs example says "this store" because it is a
    per-store schedule; as a one-off chat brief it contradicted the
    create_task store_id rule."""
    flat = ' '.join(CHAT_CHANNEL_PROMPT.split())
    assert 'Every store on a schedule' in flat
    assert '`phase_mode: "fanout"`' in flat
    assert 'All stores. User' not in flat


def test_schedules_point_at_the_lookup_the_tools_offer():
    """The lookup facts are shared tool text; a chat can also ask for
    plan review, approved on the web page."""
    chat = {d['name']: d for d in chat_tool_definitions()}
    listed = chat['list_schedules']['description']
    schedule = chat['create_schedule']['description']
    assert 'last_run_status' in listed
    assert 'review_plan=true works from a chat' in schedule
    assert 'wait_task' not in listed and 'wait_task' not in schedule


def test_every_one_store_example_shows_store_id():
    """With the store only inside each example brief, the chat left
    ``store_id`` out of some one-store calls."""
    examples = CHAT_CHANNEL_PROMPT.split('## Task briefs: examples', 1)[1]
    briefs = [line.strip() for line in examples.splitlines() if 'Brief' in line]
    one_store = [b for b in briefs if 'acme' in b]
    assert len(one_store) >= 5
    for brief in one_store:
        assert brief.startswith('`store_id: "acme"`. Brief: '), brief
        assert 'acme' not in brief.split('Brief: ', 1)[1], brief
