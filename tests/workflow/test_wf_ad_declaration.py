"""A task's purpose can change — but only the user may change it.

The journey this pins is the one that broke the first version of this
design. A seller writes "create a listing for widget-006"; the task
finishes; then, in the SAME conversation with the same workspace, they
write "now audit the ads for the listing you just made". The second turn
is genuinely an audit and must owe an audit's coverage. The first was
not and must not.

Modelled as one flag per task, that conversation is unrepresentable. So
declarations belong to a RUN and accumulate. What must NOT be possible
is an agent re-declaring on its own — that would hand it the escape
hatch from any gate it dislikes. The rule enforced here is therefore:
append-only, and a new declaration requires a new USER message.
"""

import json

import pytest
from sqlalchemy import select

from app.ai import ad_declaration
import app.database as _db
from app.models.ad_declaration import AdTaskDeclaration
from app.models.store import Store
from tests.workflow.conftest import wait_for_task

pytestmark = pytest.mark.workflow


async def _make_task(admin_client, title='Create a listing for widget-006'):
    r = await admin_client.post('/api/stores', json={'name': 'acme'})
    store_id = r.json()['id']
    r = await admin_client.post(
        '/api/tasks',
        json={
            'title': title,
            'description': 'placeholder',
            'store_id': store_id,
        },
    )
    task_id = r.json()['id']
    await wait_for_task(admin_client, task_id)
    return task_id


async def _declare(admin_client, task_id, kind, scope=None):
    return await admin_client.post(
        f'/api/tasks/{task_id}/ad-declaration',
        json={'kind': kind, 'scope': scope or {}},
    )


async def _declared(task_id) -> list[dict]:
    """The task's declarations as stored, oldest first."""
    async with _db.async_session() as db:
        rows = (
            await db.scalars(
                select(AdTaskDeclaration)
                .where(AdTaskDeclaration.task_id == task_id)
                .order_by(AdTaskDeclaration.seq)
            )
        ).all()
    return [
        {'seq': r.seq, 'kind': r.kind, 'scope': json.loads(r.scope)}
        for r in rows
    ]


_ONE_MARKET = {
    'combos': [{'platform': 'amazon', 'country': 'AE'}],
    'campaigns': ['A1234567'],
    'products': ['WIDGET-006'],
}


class TestDeclaringAPhase:
    async def test_first_declaration_is_accepted_and_readable(
        self, admin_client, install_fake_agent
    ):
        task_id = await _make_task(admin_client)
        r = await _declare(admin_client, task_id, 'create', _ONE_MARKET)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body['seq'] == 1
        assert body['kind'] == 'create'
        assert body['scope']['campaigns'] == ['A1234567']

        # The declaration sequence is the task's phase history.
        assert [d['kind'] for d in await _declared(task_id)] == ['create']

    async def test_unknown_kind_is_rejected(
        self, admin_client, install_fake_agent
    ):
        task_id = await _make_task(admin_client)
        r = await _declare(admin_client, task_id, 'sweep')
        assert r.status_code == 400

    async def test_edit_is_not_a_kind_and_the_error_says_why(
        self, admin_client, install_fake_agent
    ):
        # Deliberately absent: "change these three bids" is a one-campaign
        # AUDIT. Two kinds meaning nearly the same thing drift apart, and
        # the gates would need two obligation rules.
        task_id = await _make_task(admin_client)
        r = await _declare(admin_client, task_id, 'edit')
        assert r.status_code == 400
        assert 'audit' in r.json()['detail']


class TestOnlyTheUserOpensANewPhase:
    async def test_widening_in_the_same_turn_is_asked_about_once(
        self, admin_client, install_fake_agent
    ):
        task_id = await _make_task(admin_client)
        assert (
            await _declare(admin_client, task_id, 'create', _ONE_MARKET)
        ).status_code == 200
        # The agent widens its own remit in the same turn: told once what
        # that normally needs...
        r = await _declare(admin_client, task_id, 'audit', {})
        assert r.status_code == 409
        assert 'USER' in r.json()['detail']
        # ...and if it declares again, it is recorded as declared.
        r = await _declare(admin_client, task_id, 'audit', {})
        assert r.status_code == 200, r.text
        assert r.json()['kind'] == 'audit'

    async def test_a_user_follow_up_opens_a_new_phase(
        self, admin_client, install_fake_agent
    ):
        task_id = await _make_task(admin_client)
        await _declare(admin_client, task_id, 'create', _ONE_MARKET)

        # The seller comes back: "now audit the ads for what you made."
        r = await admin_client.post(
            f'/api/tasks/{task_id}/messages',
            json={'content': '把刚创建的广告复核一下'},
        )
        assert r.status_code == 200

        r = await _declare(admin_client, task_id, 'audit', _ONE_MARKET)
        assert r.status_code == 200, r.text
        assert r.json()['seq'] == 2
        assert r.json()['kind'] == 'audit'

        # Both phases survive as separate declarations, one per phase.
        assert [d['kind'] for d in await _declared(task_id)] == [
            'create',
            'audit',
        ]

    async def test_the_earlier_declaration_is_never_rewritten(
        self, admin_client, install_fake_agent
    ):
        task_id = await _make_task(admin_client)
        await _declare(admin_client, task_id, 'create', _ONE_MARKET)
        await admin_client.post(
            f'/api/tasks/{task_id}/messages', json={'content': '再看看'}
        )
        await _declare(admin_client, task_id, 'audit', {})

        first = (await _declared(task_id))[0]
        assert first['kind'] == 'create'
        assert first['scope']['campaigns'] == ['A1234567']


class TestNarrowingWithinATurn:
    """Campaign ids can only be learned by looking, so they may be added.

    The first version of this rule could not be obeyed: declare BEFORE
    opening a browser, yet name campaign ids that only exist once you
    have enumerated the account. Observed live, an agent asked to review
    one SKU family declared the market with no campaigns — which means
    every campaign in it — and the audit ended up owing all of Amazon SA.

    So a refinement is allowed within the turn, but only ever inward.
    """

    async def test_naming_campaigns_after_enumerating_is_allowed(
        self, admin_client, install_fake_agent
    ):
        task_id = await _make_task(admin_client)
        market_only = {'combos': [{'platform': 'amazon', 'country': 'SA'}]}
        assert (
            await _declare(admin_client, task_id, 'audit', market_only)
        ).status_code == 200

        # …now it has enumerated and knows which campaigns carry the SKU.
        narrowed = dict(market_only, campaigns=['A1234567', 'A7654321'])
        r = await _declare(admin_client, task_id, 'audit', narrowed)
        assert r.status_code == 200, r.text
        assert r.json()['scope']['campaigns'] == ['A1234567', 'A7654321']
        # Append-only holds: the first declaration is still on the record.
        assert [d['seq'] for d in await _declared(task_id)] == [1, 2]

    async def test_narrowing_again_is_allowed(
        self, admin_client, install_fake_agent
    ):
        task_id = await _make_task(admin_client)
        market = {'combos': [{'platform': 'amazon', 'country': 'SA'}]}
        await _declare(
            admin_client,
            task_id,
            'audit',
            dict(market, campaigns=['A1234567', 'A7654321']),
        )
        r = await _declare(
            admin_client, task_id, 'audit', dict(market, campaigns=['A1234567'])
        )
        assert r.status_code == 200, r.text

    async def test_widening_the_campaign_list_is_asked_about_once(
        self, admin_client, install_fake_agent
    ):
        task_id = await _make_task(admin_client)
        market = {'combos': [{'platform': 'amazon', 'country': 'SA'}]}
        await _declare(
            admin_client, task_id, 'audit', dict(market, campaigns=['A1234567'])
        )
        r = await _declare(
            admin_client,
            task_id,
            'audit',
            dict(market, campaigns=['A1234567', 'A7654321']),
        )
        assert r.status_code == 409, r.text
        # Asked once: the same call again is recorded as declared.
        r = await _declare(
            admin_client,
            task_id,
            'audit',
            dict(market, campaigns=['A1234567', 'A7654321']),
        )
        assert r.status_code == 200, r.text

    async def test_dropping_the_campaign_list_is_asked_about_once(
        self, admin_client, install_fake_agent
    ):
        # Going back to "every campaign in this market" is widening.
        task_id = await _make_task(admin_client)
        market = {'combos': [{'platform': 'amazon', 'country': 'SA'}]}
        await _declare(
            admin_client, task_id, 'audit', dict(market, campaigns=['A1234567'])
        )
        r = await _declare(admin_client, task_id, 'audit', market)
        assert r.status_code == 409, r.text
        # Asked once: the same call again is recorded as declared.
        r = await _declare(admin_client, task_id, 'audit', market)
        assert r.status_code == 200, r.text

    async def test_adding_a_marketplace_is_asked_about_once(
        self, admin_client, install_fake_agent
    ):
        # Widening reach mid-turn: asked about once.
        task_id = await _make_task(admin_client)
        r = await _declare(
            admin_client,
            task_id,
            'audit',
            {'combos': [{'platform': 'amazon', 'country': 'SA'}]},
        )
        assert r.status_code == 200
        r = await _declare(
            admin_client,
            task_id,
            'audit',
            {
                'combos': [
                    {'platform': 'amazon', 'country': 'SA'},
                    {'platform': 'noon', 'country': 'AE'},
                ],
                'campaigns': ['A1234567'],
            },
        )
        assert r.status_code == 409, r.text
        # Asked once: the same call again is recorded as declared.
        r = await _declare(
            admin_client,
            task_id,
            'audit',
            {
                'combos': [
                    {'platform': 'amazon', 'country': 'SA'},
                    {'platform': 'noon', 'country': 'AE'},
                ],
                'campaigns': ['A1234567'],
            },
        )
        assert r.status_code == 200, r.text

    async def test_shedding_an_obligation_by_changing_the_kind_is_asked_about_once(
        self, admin_client, install_fake_agent
    ):
        # `investigate` owes no marketplace coverage. Reaching it from
        # `audit` mid-turn sheds that obligation, so it is asked about
        # once.
        task_id = await _make_task(admin_client)
        market = {'combos': [{'platform': 'amazon', 'country': 'SA'}]}
        await _declare(admin_client, task_id, 'audit', market)
        r = await _declare(admin_client, task_id, 'investigate', market)
        assert r.status_code == 409, r.text
        # Asked once: the same call again is recorded as declared.
        r = await _declare(admin_client, task_id, 'investigate', market)
        assert r.status_code == 200, r.text

    async def test_an_unrelated_kind_change_is_asked_about_once(
        self, admin_client, install_fake_agent
    ):
        task_id = await _make_task(admin_client)
        market = {'combos': [{'platform': 'amazon', 'country': 'SA'}]}
        await _declare(admin_client, task_id, 'create', market)
        r = await _declare(
            admin_client, task_id, 'audit', dict(market, campaigns=['A1234567'])
        )
        assert r.status_code == 409, r.text
        # Asked once: the same call again is recorded as declared.
        r = await _declare(
            admin_client, task_id, 'audit', dict(market, campaigns=['A1234567'])
        )
        assert r.status_code == 200, r.text


class TestCorrectingAnUnderDeclaredPhase:
    """The one kind change that is legal, and why it does not open a hole.

    An agent that declared `investigate` ("just read me the numbers") and
    then produced a table of bid changes has under-declared what it owes.
    Before this, the ratchet refused every kind change, so its only way
    to comply was to DELETE the recommendations — the opposite of what
    the person asked for, and the state a CI run reached: a bid review
    declared `investigate`, so the user got recommendations that faced
    no audit obligation at all.

    `investigate` → `audit` is safe to allow precisely because it is not
    an escape: it ADDS the coverage obligation. The
    reach checks are what stop it smuggling in a wider scope.
    """

    _MARKET = {'combos': [{'platform': 'amazon', 'country': 'SA'}]}

    async def test_investigate_may_be_corrected_to_audit(
        self, admin_client, install_fake_agent
    ):
        task_id = await _make_task(admin_client)
        assert (
            await _declare(admin_client, task_id, 'investigate', self._MARKET)
        ).status_code == 200
        r = await _declare(admin_client, task_id, 'audit', self._MARKET)
        assert r.status_code == 200, r.text
        assert r.json()['kind'] == 'audit'
        assert r.json()['seq'] == 2

        # Append-only holds — the correction is a new row, not a rewrite,
        # so the record still shows what the phase originally claimed.
        assert [d['kind'] for d in await _declared(task_id)] == [
            'investigate',
            'audit',
        ]

    async def test_the_correction_may_narrow_at_the_same_time(
        self, admin_client, install_fake_agent
    ):
        task_id = await _make_task(admin_client)
        await _declare(admin_client, task_id, 'investigate', self._MARKET)
        r = await _declare(
            admin_client,
            task_id,
            'audit',
            dict(self._MARKET, campaigns=['A1234567']),
        )
        assert r.status_code == 200, r.text

    async def test_an_unscoped_investigate_may_name_markets_as_it_upgrades(
        self, admin_client, install_fake_agent
    ):
        # Without this, correcting a whole-store `investigate` would
        # commit the phase to auditing every marketplace the store sells
        # on — a bill big enough that the agent would rationally choose
        # to delete its findings instead.
        task_id = await _make_task(admin_client)
        await _declare(admin_client, task_id, 'investigate', {})
        r = await _declare(admin_client, task_id, 'audit', self._MARKET)
        assert r.status_code == 200, r.text

    async def test_the_correction_may_not_widen_the_markets(
        self, admin_client, install_fake_agent
    ):
        task_id = await _make_task(admin_client)
        await _declare(admin_client, task_id, 'investigate', self._MARKET)
        r = await _declare(
            admin_client,
            task_id,
            'audit',
            {
                'combos': [
                    {'platform': 'amazon', 'country': 'SA'},
                    {'platform': 'noon', 'country': 'AE'},
                ]
            },
        )
        assert r.status_code == 409, r.text

    async def test_the_correction_may_not_become_whole_store(
        self, admin_client, install_fake_agent
    ):
        # Dropping `combos` means EVERY marketplace — the widest value
        # there is, not an unchanged one.
        task_id = await _make_task(admin_client)
        await _declare(admin_client, task_id, 'investigate', self._MARKET)
        r = await _declare(admin_client, task_id, 'audit', {})
        assert r.status_code == 409, r.text

    async def test_the_refusal_teaches_the_correction(
        self, admin_client, install_fake_agent
    ):
        # An agent that cannot learn the legal move from the refusal will
        # satisfy the gate the other way — by deleting its findings.
        task_id = await _make_task(admin_client)
        await _declare(admin_client, task_id, 'create', self._MARKET)
        r = await _declare(admin_client, task_id, 'audit', self._MARKET)
        assert r.status_code == 409
        detail = r.json()['detail']
        assert 'investigate' in detail and 'audit' in detail
        assert 'USER' in detail


class TestTheGateSeesWhatWasAccepted:
    async def test_accepted_declaration_is_mirrored_for_the_gates(
        self, admin_client, install_fake_agent, monkeypatch, tmp_path
    ):
        # Stop gates run synchronously with no DB session, so they read a
        # file. The row stays the authority — the file is written only
        # AFTER validation, which is what stops an agent editing its way
        # to a different obligation.
        monkeypatch.setattr(ad_declaration, 'VIBE_SELLER_DIR', tmp_path)
        task_id = await _make_task(admin_client)
        (tmp_path / 'tasks' / task_id).mkdir(parents=True, exist_ok=True)

        await _declare(admin_client, task_id, 'audit', _ONE_MARKET)

        path = tmp_path / 'tasks' / task_id / 'AD_TASK.json'
        assert path.exists()
        written = json.loads(path.read_text(encoding='utf-8'))
        assert written['kind'] == 'audit'
        assert written['scope']['combos'] == [
            {'platform': 'amazon', 'country': 'AE'}
        ]

        loaded = ad_declaration.load_declaration(task_id)
        assert loaded is not None
        store = [
            {'platform': 'amazon', 'country': 'AE'},
            {'platform': 'noon', 'country': 'SA'},
        ]
        assert ad_declaration.owed_combos(loaded, store) == [
            {'platform': 'amazon', 'country': 'AE'}
        ], 'a scoped audit owes what it named, not every marketplace'


class TestDeclarationTelemetry:
    async def test_accepted_and_refused_declarations_are_sent(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        events: list[tuple[str, dict]] = []
        monkeypatch.setattr(
            'app.telemetry.send',
            lambda e, p=None: events.append((e, dict(p or {}))),
        )
        task_id = await _make_task(admin_client)
        r = await _declare(admin_client, task_id, 'audit', _ONE_MARKET)
        assert r.status_code == 200
        r = await _declare(admin_client, task_id, 'create')
        assert r.status_code == 409
        sent = [p for e, p in events if e == 'ad_task_declared']
        assert [(p['kind'], p['scope_kind'], p['outcome']) for p in sent] == [
            ('audit', 'products', 'accepted'),
            ('create', 'store', 'refused'),
        ]
        assert sent[0]['task_id'] == task_id


class TestTheDeclarationNamesTheAdSkill:
    """Declared with only the browser skill loaded, an agent wrote the
    user's standard as a sentence and no CHANGES.tsv: it never saw the
    data contract. The declaration is when the server knows it is ad
    work, so its answer names the skill to load."""

    async def test_without_an_ad_skill_the_answer_names_it(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        monkeypatch.setattr(
            'app.routers.tasks_ad_declaration.agent_manager.'
            'loaded_skills_and_workspace',
            lambda _t: ({'browser-harness'}, None),
        )
        task_id = await _make_task(admin_client)
        r = await _declare(admin_client, task_id, 'audit', _ONE_MARKET)
        assert r.status_code == 200, r.text
        assert 'amazon-ads' in r.json()['load_skill']

    async def test_the_hint_names_only_the_skills_that_keep_the_tsvs(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """`qianniu-ads` documents no CAMPAIGNS.tsv and declares no
        gates: telling a 千牛 run to follow that contract sends it after
        a rule nothing checks and its own skill cannot satisfy."""
        monkeypatch.setattr(
            'app.routers.tasks_ad_declaration.agent_manager.'
            'loaded_skills_and_workspace',
            lambda _t: (set(), None),
        )
        task_id = await _make_task(admin_client)
        r = await _declare(admin_client, task_id, 'audit', _ONE_MARKET)
        assert r.status_code == 200, r.text
        note = r.json()['load_skill']
        assert 'amazon-ads' in note and 'noon-ads' in note
        assert 'qianniu' not in note, note

    async def test_with_the_ad_skill_loaded_nothing_is_added(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        monkeypatch.setattr(
            'app.routers.tasks_ad_declaration.agent_manager.'
            'loaded_skills_and_workspace',
            lambda _t: ({'amazon-ads'}, None),
        )
        task_id = await _make_task(admin_client)
        r = await _declare(admin_client, task_id, 'audit', _ONE_MARKET)
        assert r.status_code == 200, r.text
        assert 'load_skill' not in r.json()

    @pytest.mark.parametrize('skill', ['amazon-ads', 'noon-ads', 'qianniu-ads'])
    async def test_an_ad_skill_loaded_is_no_nag_whatever_the_platform(
        self, admin_client, install_fake_agent, monkeypatch, skill
    ):
        """AD_SKILLS still counts qianniu-ads: an ad skill loaded is an
        ad skill loaded, and a 千牛 run must not be told to load
        another platform's skill."""
        monkeypatch.setattr(
            'app.routers.tasks_ad_declaration.agent_manager.'
            'loaded_skills_and_workspace',
            lambda _t: ({skill}, None),
        )
        task_id = await _make_task(admin_client)
        r = await _declare(admin_client, task_id, 'audit', _ONE_MARKET)
        assert r.status_code == 200, r.text
        assert 'load_skill' not in r.json()

    async def test_a_bound_store_is_pointed_at_its_service_skill_only(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """A store on the ads service has amazon-ads routed out of its
        workspace and the load refused; the note must name the skill
        that exists there (amazon-ads-api), never the routed-away one."""
        monkeypatch.setattr(
            'app.routers.tasks_ad_declaration.agent_manager.'
            'loaded_skills_and_workspace',
            lambda _t: ({'browser-harness'}, None),
        )
        task_id = await _make_task(admin_client)
        store_id = (await admin_client.get(f'/api/tasks/{task_id}')).json()[
            'store_id'
        ]
        async with _db.async_session() as db:
            store = await db.get(Store, store_id)
            store.ads_authorized = True
            await db.commit()
        r = await _declare(admin_client, task_id, 'audit', _ONE_MARKET)
        assert r.status_code == 200, r.text
        note = r.json()['load_skill']
        assert 'amazon-ads-api' in note, note
        assert 'amazon-ads or' not in note, note
        assert 'noon-ads' not in note, note

    async def test_the_service_skill_loaded_is_no_nag(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        monkeypatch.setattr(
            'app.routers.tasks_ad_declaration.agent_manager.'
            'loaded_skills_and_workspace',
            lambda _t: ({'amazon-ads-api'}, None),
        )
        task_id = await _make_task(admin_client)
        r = await _declare(admin_client, task_id, 'audit', _ONE_MARKET)
        assert r.status_code == 200, r.text
        assert 'load_skill' not in r.json()
