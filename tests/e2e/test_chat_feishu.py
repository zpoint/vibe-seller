"""A Feishu bot, private and group, with a real agent behind it."""

import pytest

from tests.e2e import chat_harness
from tests.e2e.chat_standin_feishu import FeishuStandIn

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

CHATS = pytest.mark.parametrize('group', [False, True], ids=['dm', 'group'])


@pytest.fixture(scope='module')
def stack():
    with chat_harness.chat_stack(FeishuStandIn()) as stack:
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


def test_a_question_is_clicked_and_a_rerun_is_confirmed(stack):
    chat_harness.case_question_and_rerun(stack, group=False)


def test_a_schedule_is_made_and_the_chat_survives_a_restart(stack):
    chat_harness.case_schedule_and_resume(stack, group=False)
