"""Every chat platform's mechanics, without a model.

Real-model chat e2e runs on WeCom only (``tests/e2e/test_chat_wecom.py``:
chat behaviour, the full scenario set; see ``docs/testing.md`` § Chat bot
e2e). The platform side — the adapter connecting (and reconnecting after
a server restart), the bind code, a store question answered end to end, a
question shown as a card whose button answers it, the re-run
confirmation, a result file sent and a file received, and a group chat —
is pinned here for every platform, against the same stand-ins and the
same product code, with the scripted fake agent
(``tests/e2e/mock_cli.py``) driving the chat and task agents: no model,
so these run free in the per-PR ``e2e-mock-cli`` jobs.
"""

import os

import pytest

from tests.e2e import chat_harness
from tests.e2e.chat_standins import STAND_INS

pytestmark = [pytest.mark.e2e]

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the chat platform mock e2e needs the mock CLI',
        allow_module_level=True,
    )


@pytest.fixture(
    scope='module',
    params=STAND_INS,
    ids=lambda stand_in: stand_in.platform,
)
def stack(request):
    with chat_harness.chat_stack(request.param(), mock=True) as stack:
        yield stack


@pytest.fixture(autouse=True)
def _isolated(stack):
    yield
    chat_harness.isolate(stack)


def test_the_bot_connects_and_the_bind_code_links_the_sender(stack):
    chat_harness.case_connected(stack)


def test_one_store_question_goes_to_that_store(stack):
    chat_harness.case_store_question(stack, group=False)


def test_a_question_card_is_clicked_and_a_rerun_is_confirmed(stack):
    chat_harness.case_question_and_rerun(stack, group=False)


@pytest.mark.parametrize('group', [False, True], ids=['dm', 'group'])
def test_report_file_comes_back(stack, group):
    chat_harness.case_report(stack, group=group)


def test_question_about_a_sent_file(stack):
    chat_harness.case_inbound_file(stack, group=False)


def test_question_about_a_sent_file_in_a_group(stack):
    if not stack.stand_in.group_files:
        pytest.skip('this platform cannot deliver group files to a bot')
    chat_harness.case_inbound_file(stack, group=True)


def test_a_group_chat_links_answers_and_reports_to_the_group(stack):
    chat_harness.case_group_chat(stack)
