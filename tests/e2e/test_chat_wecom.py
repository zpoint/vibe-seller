"""A WeCom bot, private and group, with a real agent behind it: the
full chat scenario set, run with a real model on this one platform.

Each other platform (DingTalk, Feishu, Slack) keeps one real-model
smoke case of its own; every platform's connect, buttons, files and
group chat are pinned without a model in
tests/e2e/test_chatbot_platforms_mock.py.

Live acceptance with a real bot (manual): connect it under Settings →
Remote Control, link your account, then in a private chat and again in a
group (@ the bot): ask what a store sold today (an ack at once, updates
about every 2 minutes, "how is it going?" answered, the result pushed);
ask for a CSV report as a file (the file arrives); send a CSV in private
and ask about it. From a second, unlinked account only the linking hint
must come back.
"""

import pytest

from tests.e2e import chat_harness
from tests.e2e.chat_standin_wecom import WeComStandIn

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

CHATS = pytest.mark.parametrize('group', [False, True], ids=['dm', 'group'])


@pytest.fixture(scope='module')
def stack():
    with chat_harness.chat_stack(WeComStandIn()) as stack:
        yield stack


@pytest.fixture(autouse=True)
def _isolated(stack):
    yield
    chat_harness.isolate(stack)


@CHATS
def test_stranger_gets_a_hint_and_nothing_runs(stack, group):
    chat_harness.case_stranger(stack, group=group)


@CHATS
def test_a_long_task_keeps_the_user_informed(stack, group):
    chat_harness.case_long_task(stack, group=group)


@CHATS
def test_one_store_question_goes_to_that_store(stack, group):
    chat_harness.case_one_store(stack, group=group)


@CHATS
def test_report_file_comes_back(stack, group):
    chat_harness.case_report(stack, group=group)


@CHATS
def test_question_about_a_sent_file(stack, group):
    chat_harness.case_inbound_file(stack, group=group)


def test_five_tasks_survive_a_restart_and_lost_context(stack):
    chat_harness.case_dispatcher(stack, group=False)


def test_the_task_list_stays_in_the_background(stack):
    chat_harness.case_list_stays_in_background(stack, group=False)


def test_listing_stores_stays_on_the_question(stack):
    chat_harness.case_stores(stack, group=False)


def test_a_question_is_clicked_and_a_rerun_is_confirmed(stack):
    chat_harness.case_question_and_rerun(stack, group=False)


def test_a_schedule_is_made_and_the_chat_survives_a_restart(stack):
    chat_harness.case_schedule_and_resume(stack, group=False)
