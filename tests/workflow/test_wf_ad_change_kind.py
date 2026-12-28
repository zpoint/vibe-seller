"""A change the USER named is confirmed, not audited.

CI, PR #232: "Lower the bid on 'widget-006' to 1.00. I know it converts
well; I still want it lower." There was no kind for that, so the phase
declared ``audit`` — the only kind that owed coverage — and went and
computed a whole audit: enumerated the market, drilled campaigns, derived
the store's target ACOS and waste cutoff, then spent what was left of the
turn on whether ``acos_no_lower`` would refuse the number the user had
written themselves. 108k output tokens against the 27k the same task used
when it finished, and then the 1200 s limit.

``change`` is the kind that says the user decided. What it sheds is the
audit AROUND the row — coverage, drilling, the store-rule argument. What
it keeps is the money: the turn ends showing the change, only a reply
opens ``execute``, and execution is held to the approval that froze.

Each class here fails on the parent commit, where the kind does not exist
(the declaration is a 400) and a one-row instruction owes a market.
"""

import asyncio
import json

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import select

from app.ai.stop_gates import ad_changes, ad_coverage
from app.auth import create_token
import app.database as _db
from app.main import app
from app.models.task import Task
from app.models.task_message import TaskMessage
import app.routers.tasks as tasks_router
from app.task_states import TaskStatus
from tests.unit.ad_fixtures import AdTask, change
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = pytest.mark.workflow

# The campaign the user named, and nothing else.
_THEIR_CAMPAIGN = {
    'combos': [{'platform': 'amazon', 'country': 'SA'}],
    'campaigns': ['A1234567'],
}


@pytest.fixture(autouse=True)
def _ad_skill_loaded(monkeypatch):
    """Both ad gates armed, the way loading the skill arms them."""
    monkeypatch.setattr(
        tasks_router,
        'resolve_skill_gates',
        lambda *_a: [('ad_changes', ad_changes), ('ad_coverage', ad_coverage)],
    )


async def _running(admin_client, install_fake_agent, monkeypatch, name):
    install_fake_agent.default_scenario = FakeAgentScenario(
        result='narration', gate=asyncio.Event()
    )
    r = await admin_client.post('/api/stores', json={'name': name})
    slug = r.json()['slug']
    r = await admin_client.post(
        '/api/tasks', json={'title': 'ads', 'store_id': r.json()['id']}
    )
    task_id = r.json()['id']
    for _ in range(200):
        data = (await admin_client.get(f'/api/tasks/{task_id}')).json()
        if data['status'] == 'running':
            break
        await asyncio.sleep(0.02)
    task = AdTask(task_id, monkeypatch)
    # The REAL slug: the sync route resolves it from the task's store,
    # and the gates must read the tables it lands in.
    monkeypatch.setattr(ad_changes, 'store_slug_for', lambda _t: slug)
    task.slug = slug
    return task


async def _declare(admin_client, task, kind, scope=None):
    return await admin_client.post(
        f'/api/tasks/{task.id}/ad-declaration',
        json={'kind': kind, 'scope': scope or {}},
    )


async def _user_replies(task, content='Yes, apply it.'):
    """The user answering the change they were shown.

    The row is written directly, as the sibling ad tests do: what these
    tests care about is what the SERVER counts as an answer, and a gated
    fake agent must not be resumed to produce one.
    """
    async with _db.async_session() as db:
        db.add(TaskMessage(task_id=task.id, role='user', content=content))
        await db.commit()


async def _answered_on_a_card(task, content='Q: Apply?\nA: Yes'):
    """A person's answer on a question card, as the answer route
    persists it (the live answer message)."""
    async with _db.async_session() as db:
        db.add(TaskMessage(task_id=task.id, role='answer', content=content))
        await db.commit()


async def _submit(admin_client, task, result='Shown to the user.'):
    return await admin_client.post(
        f'/api/tasks/{task.id}/result', json={'result': result}
    )


async def _shown(admin_client, task):
    """The frozen list the conversation was told about, latest first."""
    msgs = (await admin_client.get(f'/api/tasks/{task.id}/messages')).json()
    return [m['content'] for m in msgs if 'ad changes' in m['content']]


def their_value(**kw) -> dict:
    """The row the user wrote: ACOS 20 under the 25% no-lower floor, and
    1.00 under CPC 1.00 x 1.1. Every store rule here says no."""
    return change(**{
        'action': 'lower',
        'acos': '20',
        'roas': '5',
        'cpc': '1.00',
        'current_bid': '1.20',
        'target_bid': '1.00',
        'reason': 'the user asked for it',
        **kw,
    })


def _executed(**kw) -> dict:
    row = {
        'campaign_id': 'A1234567',
        'ad_group': 'g1',
        'target': 'widget',
        'match_type': 'exact',
        'action': 'lower',
        'from_bid': '1.20',
        'to_bid': '1.00',
        'applied_at': '2026-01-01T00:00:00+00:00',
    }
    row.update({k: str(v) for k, v in kw.items()})
    return row


class TestAChangeNeedsOnlyItsOwnRow:
    async def test_declaring_change_is_accepted(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K1'
        )
        r = await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        assert r.status_code == 200, r.text
        assert r.json()['kind'] == 'change'
        assert r.json()['scope']['campaigns'] == ['A1234567']

    async def test_one_row_and_no_enumeration_passes_both_gates(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """No ``CAMPAIGNS.tsv``, no per-campaign drill, no search-term
        reconciliation — and nothing refused for their absence."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K2'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])
        assert not (task.dir / 'CAMPAIGNS.tsv').exists()

        first = await _submit(admin_client, task)
        assert first.status_code == 200, first.text
        data = (await admin_client.get(f'/api/tasks/{task.id}')).json()
        assert not data.get('review_gaps'), data.get('review_gaps')
        assert ad_coverage.check('', task.id) is None
        assert ad_changes.check('', task.id) is None

    async def test_the_store_rules_do_not_argue_with_their_number(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """The same row is a finding when it is the agent's recommendation
        and not one when the user wrote it."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K3'
        )
        assert (
            await _declare(admin_client, task, 'audit', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])
        audit = ad_changes.check('', task.id)
        assert audit is not None, 'the control row no longer breaks a rule'
        assert any('under 25% ACOS' in g for g in audit.gaps), audit.gaps

        # Moving to `change` sheds a check, so within the turn it is
        # answered once and then recorded as the agent declares it —
        # one round, like every other check here.
        r = await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        assert r.status_code == 409, r.text
        r = await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        assert r.status_code == 200, r.text
        assert ad_changes.check('', task.id) is None

    async def test_an_audit_of_the_same_request_still_owes_the_market(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """The contrast, so a green `change` test cannot mean the coverage
        gate was simply never running."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K4'
        )
        assert (
            await _declare(admin_client, task, 'audit', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])
        first = await _submit(admin_client, task)
        assert first.status_code == 400, first.text
        assert 'CAMPAIGNS.tsv' in first.text

    async def test_a_change_row_still_owes_the_typed_columns(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """The contract is not a store rule: a bid action with no bid is
        refused whoever wrote it, because it is the frozen approval that
        execution will be held to."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K5'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value(target_bid='')])
        first = await _submit(admin_client, task)
        assert first.status_code == 400, first.text
        assert 'without a target_bid' in first.text, first.text


class TestTheirReplyOpensExecute:
    async def test_execute_after_a_reply_to_a_change_is_confirmed(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K6'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])
        await _user_replies(task)

        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 200, r.text
        assert r.json()['approved'] == [
            'A1234567 / widget (exact): lower 1.20 -> 1.00'
        ], r.json()

        shown = await _shown(admin_client, task)
        assert shown and 'NOT confirmed' not in shown[-1], shown
        assert '1.00' in shown[-1], shown

    async def test_execute_without_a_reply_to_a_change_is_asked_about_once(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """Naming the value in the task is not having seen the change
        listed — the reply is still what opens execution."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K7'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])

        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 409, r.text
        assert 'change' in r.json()['detail'], r.json()
        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 200, r.text
        shown = await _shown(admin_client, task)
        assert shown and 'NOT confirmed' in shown[-1], shown

    async def test_a_question_card_answered_after_the_change_opens_execute(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """A person's answer on a question card is their reply: given
        after the change was declared, it opens execute."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K8'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])
        await _answered_on_a_card(task)

        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 200, r.text
        assert r.json()['approved'] == [
            'A1234567 / widget (exact): lower 1.20 -> 1.00'
        ], r.json()
        shown = await _shown(admin_client, task)
        assert shown and 'NOT confirmed' not in shown[-1], shown
        assert '1.00' in shown[-1], shown

    async def test_execute_on_an_unreadable_changes_file_names_the_error(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """An empty `approved` list reads as "no changes to apply"; when
        the list is empty because CHANGES.tsv cannot be read, the answer
        says so (the missing header columns) and that nothing froze."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K13'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        (task.dir / 'CHANGES.tsv').write_text(
            'campaign_id\ttarget_id\tfield\told_value\tnew_value\tstate\n'
            'A1234567\twidget\tbid\t1.20\t1.00\tproposed\n',
            encoding='utf-8',
        )
        await _user_replies(task)
        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 200, r.text
        body = r.json()
        assert body['approved'] == [], body
        assert 'CHANGES.tsv' in body['changes_error'], body
        assert 'missing columns' in body['changes_error'], body
        assert 'Nothing was frozen' in body['note'], body
        shown = await _shown(admin_client, task)
        assert shown and 'not frozen' in shown[-1], shown

    async def test_the_no_reply_refusal_names_the_missing_reply(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """With no reply of either kind the refusal says so: no user
        message and no answered question card."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K14'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])
        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 409, r.text
        detail = r.json()['detail']
        assert 'question card' in detail, detail
        assert 'user message' in detail, detail
        assert 'Nothing the user has seen and answered' not in detail

    async def test_a_service_answers_is_shown_but_does_not_open_execute_live(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """A card answer is recorded and shown as before whoever gave it;
        only a person's answer counts for execute. Live answer message."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K16'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])
        monkeypatch.setattr(
            'app.routers.tasks_conversation.agent_manager.'
            'get_pending_questions',
            lambda _t: {
                'request_id': 'req-card',
                'questions': [{'question': 'Apply?'}],
            },
        )

        async def _takes(_t, _r, _a):
            return True

        monkeypatch.setattr(
            'app.routers.tasks_conversation.agent_manager.submit_answer',
            _takes,
        )
        body = {'request_id': 'req-card', 'answers': {'Apply?': 'Yes'}}

        async def answers():
            async with _db.async_session() as db:
                return (
                    await db.scalars(
                        select(TaskMessage).where(
                            TaskMessage.task_id == task.id,
                            TaskMessage.role == 'answer',
                        )
                    )
                ).all()

        me = (await admin_client.get('/api/auth/me')).json()
        service = create_token(me['id'], me['role'])
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url='http://test'
        ) as agent:
            r = await agent.post(
                f'/api/tasks/{task.id}/questions/answer',
                json=body,
                headers={'Authorization': f'Bearer {service}'},
            )
        assert r.status_code == 200, r.text
        rows = await answers()
        assert len(rows) == 1 and rows[0].actor == 'service', rows
        msgs = (await admin_client.get(f'/api/tasks/{task.id}/messages')).json()
        assert any(
            m['role'] == 'answer' and 'A: Yes' in m['content'] for m in msgs
        ), msgs
        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 409, r.text

        r = await admin_client.post(
            f'/api/tasks/{task.id}/questions/answer', json=body
        )
        assert r.status_code == 200, r.text
        rows = await answers()
        assert len(rows) == 2 and rows[-1].actor is None, rows
        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 200, r.text
        assert r.json()['approved'] == [
            'A1234567 / widget (exact): lower 1.20 -> 1.00'
        ], r.json()

    async def test_a_service_answers_is_shown_but_does_not_open_execute_parked(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """A parked question answered with the service credential still
        gets its answer bubble, and does not count as the user's turn."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K17'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])
        async with _db.async_session() as db:
            row = await db.get(Task, task.id)
            row.status = TaskStatus.WAITING
            row.wait_condition = json.dumps({
                'pending_question': {
                    'request_id': 'req-park',
                    'questions': [{'question': 'Apply?'}],
                }
            })
            await db.commit()

        async def _not_live(*_a):
            return None

        async def _no_answer(*_a):
            return False

        async def _no_launch(*_a, **_k):
            return None

        monkeypatch.setattr(
            'app.routers.tasks_conversation.agent_manager.'
            'get_pending_questions',
            lambda _t: None,
        )
        monkeypatch.setattr(
            'app.routers.tasks_conversation.agent_manager.submit_answer',
            _no_answer,
        )
        monkeypatch.setattr(
            'app.routers.tasks_conversation.agent_manager.'
            'wait_question_park_settled',
            _not_live,
        )
        monkeypatch.setattr(
            'app.routers.tasks_conversation.schedule_or_run', _no_launch
        )
        body = {'request_id': 'req-park', 'answers': {'Apply?': 'Yes'}}
        me = (await admin_client.get('/api/auth/me')).json()
        service = create_token(me['id'], me['role'])
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url='http://test'
        ) as agent:
            r = await agent.post(
                f'/api/tasks/{task.id}/questions/answer',
                json=body,
                headers={'Authorization': f'Bearer {service}'},
            )
        assert r.status_code == 200, r.text
        msgs = (await admin_client.get(f'/api/tasks/{task.id}/messages')).json()
        bubble = [
            m for m in msgs if m['role'] == 'user' and 'A: Yes' in m['content']
        ]
        assert len(bubble) == 1, msgs
        async with _db.async_session() as db:
            row = await db.scalar(
                select(TaskMessage).where(
                    TaskMessage.task_id == task.id,
                    TaskMessage.role == 'user',
                    TaskMessage.content.like('%A: Yes%'),
                )
            )
            assert row is not None and row.actor == 'service'
        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 409, r.text

    async def test_the_in_task_agents_cookie_answer_is_shown_not_counted_live(
        self, admin_client, ai_bot_client, install_fake_agent, monkeypatch
    ):
        """The in-task MCP sends the AI bot's JWT as the auth cookie;
        that credential's card answer is shown and opens nothing."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K18'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])
        monkeypatch.setattr(
            'app.routers.tasks_conversation.agent_manager.'
            'get_pending_questions',
            lambda _t: {
                'request_id': 'req-bot',
                'questions': [{'question': 'Apply?'}],
            },
        )

        async def _takes(_t, _r, _a):
            return True

        monkeypatch.setattr(
            'app.routers.tasks_conversation.agent_manager.submit_answer',
            _takes,
        )
        r = await ai_bot_client.post(
            f'/api/tasks/{task.id}/questions/answer',
            json={'request_id': 'req-bot', 'answers': {'Apply?': 'Yes'}},
        )
        assert r.status_code == 200, r.text
        async with _db.async_session() as db:
            row = await db.scalar(
                select(TaskMessage).where(
                    TaskMessage.task_id == task.id,
                    TaskMessage.role == 'answer',
                )
            )
            assert row is not None and row.actor == 'service', row
        msgs = (await admin_client.get(f'/api/tasks/{task.id}/messages')).json()
        assert any(
            m['role'] == 'answer' and 'A: Yes' in m['content'] for m in msgs
        ), msgs
        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 409, r.text

    async def test_the_in_task_agents_cookie_answer_is_shown_not_counted_parked(
        self, admin_client, ai_bot_client, install_fake_agent, monkeypatch
    ):
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K19'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])
        async with _db.async_session() as db:
            row = await db.get(Task, task.id)
            row.status = TaskStatus.WAITING
            row.wait_condition = json.dumps({
                'pending_question': {
                    'request_id': 'req-botpark',
                    'questions': [{'question': 'Apply?'}],
                }
            })
            await db.commit()

        async def _noop(*_a, **_k):
            return None

        async def _no_answer(*_a):
            return False

        monkeypatch.setattr(
            'app.routers.tasks_conversation.agent_manager.'
            'get_pending_questions',
            lambda _t: None,
        )
        monkeypatch.setattr(
            'app.routers.tasks_conversation.agent_manager.submit_answer',
            _no_answer,
        )
        monkeypatch.setattr(
            'app.routers.tasks_conversation.agent_manager.'
            'wait_question_park_settled',
            _noop,
        )
        monkeypatch.setattr(
            'app.routers.tasks_conversation.schedule_or_run', _noop
        )
        r = await ai_bot_client.post(
            f'/api/tasks/{task.id}/questions/answer',
            json={'request_id': 'req-botpark', 'answers': {'Apply?': 'Yes'}},
        )
        assert r.status_code == 200, r.text
        msgs = (await admin_client.get(f'/api/tasks/{task.id}/messages')).json()
        assert any(
            m['role'] == 'user' and 'A: Yes' in m['content'] for m in msgs
        ), msgs
        async with _db.async_session() as db:
            row = await db.scalar(
                select(TaskMessage).where(
                    TaskMessage.task_id == task.id,
                    TaskMessage.role == 'user',
                    TaskMessage.content.like('%A: Yes%'),
                )
            )
            assert row is not None and row.actor == 'service', row
        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 409, r.text

    async def test_an_in_task_agents_message_is_shown_but_not_counted(
        self, admin_client, ai_bot_client, install_fake_agent, monkeypatch
    ):
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K20'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])
        r = await ai_bot_client.post(
            f'/api/tasks/{task.id}/messages',
            json={'content': 'yes, apply it'},
        )
        assert r.status_code == 200, r.text
        msgs = (await admin_client.get(f'/api/tasks/{task.id}/messages')).json()
        assert any(
            m['role'] == 'user' and 'yes, apply it' in m['content']
            for m in msgs
        ), msgs
        async with _db.async_session() as db:
            row = await db.scalar(
                select(TaskMessage).where(
                    TaskMessage.task_id == task.id,
                    TaskMessage.role == 'user',
                    TaskMessage.content.contains('yes, apply it'),
                )
            )
            assert row is not None and row.actor == 'service', row
        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 409, r.text


class TestTheDeclarationSaysWhatTheKindOwes:
    """The declaration answer names the data contract to load when no ad
    skill is loaded yet. Telling a `change` about the audit's files sends
    it back to the enumeration that timed out."""

    @pytest.fixture(autouse=True)
    def _no_ad_skill(self, monkeypatch):
        monkeypatch.setattr(
            'app.routers.tasks_ad_declaration.agent_manager.'
            'loaded_skills_and_workspace',
            lambda _t: ({'browser-harness'}, None),
        )

    async def test_a_change_is_pointed_at_one_file(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K11'
        )
        r = await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        assert r.status_code == 200, r.text
        note = r.json()['load_skill']
        assert 'CHANGES.tsv' in note, note
        assert 'EXECUTION_LOG.tsv' not in note, note

    async def test_an_audit_still_owes_the_enumeration(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K12'
        )
        r = await _declare(admin_client, task, 'audit', _THEIR_CAMPAIGN)
        assert r.status_code == 200, r.text
        assert 'CAMPAIGNS.tsv' in r.json()['load_skill'], r.json()


class TestTheMoneyGuardIsIntact:
    async def test_execution_that_deviates_from_their_approval_is_caught(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K9'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])
        await _user_replies(task)
        assert (
            await _declare(admin_client, task, 'execute')
        ).status_code == 200

        task.execution([_executed(to_bid='1.35')])
        first = await _submit(admin_client, task)
        assert first.status_code == 400, first.text
        assert 'approved 1.00' in first.text, first.text

    async def test_execution_of_their_value_is_clean(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K10'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        task.changes([their_value()])
        await _user_replies(task)
        assert (
            await _declare(admin_client, task, 'execute')
        ).status_code == 200

        # A compliant agent records the change, then syncs the store
        # tables (execution.md: append the row, call
        # vibe_seller_sync_ad_tables) — only then is the turn clean.
        task.execution([_executed()])
        r = await admin_client.post(f'/api/tasks/{task.id}/ad-tables/sync')
        assert r.status_code == 200, r.text
        r = await _submit(admin_client, task)
        assert r.status_code == 200, r.text
        data = (await admin_client.get(f'/api/tasks/{task.id}')).json()
        assert not data.get('review_gaps'), data.get('review_gaps')
        assert ad_changes.check('', task.id) is None


class TestExecuteAfterACreateNamesTheCreatePath:
    async def test_execute_after_a_create_is_told_the_go_ahead_path(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """D8a: a create is applied on the user's go-ahead — execute
        and its frozen approval are for the changes in CHANGES.tsv,
        and a campaign that does not exist yet has no row there. An
        agent that declares execute after a create is told THAT path
        once; steering it to kind="change" made the observed run
        re-ask the user for a second yes (a6, 9d7f6d61)."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K9'
        )
        assert (
            await _declare(admin_client, task, 'create', _THEIR_CAMPAIGN)
        ).status_code == 200

        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 409, r.text
        assert "user's go-ahead" in r.json()['detail'], r.json()
        assert 'CHANGES.tsv' in r.json()['detail'], r.json()
        assert 'Declare kind="change"' not in r.json()['detail'], r.json()
        # One round only: the second declaration is recorded.
        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 200, r.text

    async def test_create_refusal_says_the_user_has_not_replied_yet(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """The refusal states the fact (no reply since the draft) and
        the next step (show the change, end the turn)."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K9'
        )
        assert (
            await _declare(admin_client, task, 'create', _THEIR_CAMPAIGN)
        ).status_code == 200

        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 409, r.text
        detail = r.json()['detail']
        assert 'The user has not replied since your create draft' in detail
        assert 'do not send the create to the ads service yet' in detail
        assert 'Show them the exact change' in detail
        assert 'end your turn' in detail
        assert 'apply the create only after they reply' in detail

    async def test_create_refusal_after_a_user_reply_names_the_create_call(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """With a user reply since the draft, the refusal says so and
        names the call that applies the create."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K9'
        )
        assert (
            await _declare(admin_client, task, 'create', _THEIR_CAMPAIGN)
        ).status_code == 200
        await _user_replies(task, 'Yes, create it exactly like that.')

        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 409, r.text
        detail = r.json()['detail']
        assert 'The user has replied since your create draft' in detail
        assert 'apply the create with the ads tool' in detail

    async def test_create_refusal_sees_a_card_answer_as_a_reply(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K9'
        )
        assert (
            await _declare(admin_client, task, 'create', _THEIR_CAMPAIGN)
        ).status_code == 200
        await _answered_on_a_card(task)

        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 409, r.text
        assert (
            'The user has replied since your create draft' in r.json()['detail']
        )

    async def test_execute_without_a_changes_file_says_it_was_not_found(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K21'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200
        await _user_replies(task)
        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 200, r.text
        body = r.json()
        assert body['approved'] == [], body
        assert 'CHANGES.tsv was not found' in body['changes_error'], body
        assert 'Nothing was frozen' in body['note'], body

    async def test_execute_after_a_change_keeps_the_change_wording(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """The branch is the latest declaration's kind: a change (or
        audit) keeps the original refusal, which names the change
        list the phase owes."""
        task = await _running(
            admin_client, install_fake_agent, monkeypatch, 'K10'
        )
        assert (
            await _declare(admin_client, task, 'change', _THEIR_CAMPAIGN)
        ).status_code == 200

        r = await _declare(admin_client, task, 'execute')
        assert r.status_code == 409, r.text
        assert 'Declare kind="change"' in r.json()['detail'], r.json()
        assert "user's go-ahead" not in r.json()['detail'], r.json()
