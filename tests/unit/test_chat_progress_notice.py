"""The progress notice asks for the task's step in the user's terms."""

from types import SimpleNamespace

import pytest

from app.chat_channels.progress import notice

pytestmark = pytest.mark.unit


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
