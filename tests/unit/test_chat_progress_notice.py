"""The progress notice asks for the task's step in the user's terms."""

from types import SimpleNamespace

import pytest

from app.chat_channels import progress
from app.chat_channels.agent import new_session
from app.chat_channels.progress import notice
from app.prompts import CHAT_CHANNEL_PROMPT

pytestmark = pytest.mark.unit


def _built_prompt(*, is_group: bool = False) -> str:
    """The system prompt a chat session is launched with."""

    async def on_task(_task_id: str) -> None:
        pass

    session = new_session(
        'key',
        token='token',
        profile_id='default',
        history=[],
        on_task=on_task,
        is_group=is_group,
    )
    return session.system_prompt_extra


def test_the_progress_notice_asks_for_the_step_in_the_users_terms():
    task = SimpleNamespace(title='acme-home sales last week', status='running')
    told = ' '.join(
        notice([task], ['List existing store-data files'], 30).split()
    )
    assert (
        "say in the user's terms what is being found out for them and how "
        'far along it is (starting, collecting the figures, checking them)'
    ) in told
    assert 'never repeat or paraphrase its wording' in told
    assert 'what it is doing now' not in told


def test_the_chat_prompt_carries_the_live_progress_cadence(monkeypatch):
    """The chat prompt's progress paragraph is filled from the server's
    cadence: the first interval, the later interval and how many updates
    keep the first one."""
    monkeypatch.setattr(progress, 'first_interval', lambda: 180)
    monkeypatch.setattr(progress, 'later_interval', lambda: 420)
    monkeypatch.setattr(progress, 'EARLY_UPDATES', 4)
    for is_group in (False, True):
        built = ' '.join(_built_prompt(is_group=is_group).split())
        assert 'the first 4 updates come about every 3 min' in built
        assert 'later ones about every 7 min' in built
        assert 'once the chat has been quiet for 3 min' in built
        for placeholder in (
            '{first_every}',
            '{later_every}',
            '{early_updates}',
        ):
            assert placeholder not in built
    # The template holds placeholders, not the numbers.
    assert '{first_every}' in CHAT_CHANNEL_PROMPT
    assert '{later_every}' in CHAT_CHANNEL_PROMPT
    assert '{early_updates}' in CHAT_CHANNEL_PROMPT


def test_the_chat_prompt_states_the_current_cadence():
    """With the server's own constants, the built prompt states those."""
    built = ' '.join(_built_prompt().split())
    first = progress.every(progress.first_interval())
    later = progress.every(progress.later_interval())
    assert (
        f'the first {progress.EARLY_UPDATES} updates come about every {first}'
    ) in built
    assert f'later ones about every {later}' in built
