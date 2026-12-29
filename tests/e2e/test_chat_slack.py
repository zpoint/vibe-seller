"""A Slack app, private chat, with a real agent behind it: the
platform's real-model smoke case.

The full real-model scenario set runs on WeCom
(``tests/e2e/test_chat_wecom.py``). This file keeps ONE real-model case
so Slack's real adapter, chat agent and a real task agent are proven
together against the provider. Its other behaviour (connect, buttons,
files, group chat) is pinned for every platform, without a model, in
``tests/e2e/test_chatbot_platforms_mock.py``.

Live acceptance with a real app: docs/chat-channel-slack.md, then the
steps in ``test_chat_wecom.py``.
"""

import pytest

from tests.e2e import chat_harness
from tests.e2e.chat_standin_slack import SlackStandIn

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]


@pytest.fixture(scope='module')
def stack():
    with chat_harness.chat_stack(SlackStandIn()) as stack:
        yield stack


@pytest.fixture(autouse=True)
def _isolated(stack):
    yield
    chat_harness.isolate(stack)


def test_one_store_question_goes_to_that_store(stack):
    chat_harness.case_one_store(stack, group=False)
