"""Unit tests for the ads-notes retraction contract
(app/ads_notes_contract.py).

The contract answers one question per scope: does it owe a constrained
pass that removes or corrects ONLY notes matching the installed ads
skill's retraction list? The debt is keyed to the event that makes the
notes stale — a new bundle version installed — and cleared only when
the catalog run that owed it completes.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
import json
import sys

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app import ads_client, ads_notes_contract, ads_skill
from app.ads_notes_tidy import create_ads_tidy_task
from app.knowledge_contract import L2_SCOPE, store_scope
from app.models.app_settings import AppSettings
from app.models.base import Base
from app.models.schedule import Schedule
from app.models.schedule_constants import (
    SYSTEM_CATALOG_SYNC_ID,
    PhaseMode,
    StalenessCheck,
)
from app.models.store import Store
from app.models.task import Task
from app.prompts import (
    CATALOG_DESC_L2,
    CATALOG_DESC_L3,
    CATALOG_REORG_PROMPT,
    CATALOG_TIDY_PROMPT_L3,
    ads_notes_retract_prompt,
    render_prompt,
)
from app.scheduler import fanout, task_queue as task_queue_module
from app.task_runner import TaskHeader, build_system_extra
from app.task_states import TaskStatus

pytestmark = pytest.mark.unit

RETRACTIONS = {
    'retractions': [
        {
            'date': '2026-12-08',
            'calls': ['GET /facts/funnel', 'POST /facts/funnel'],
            'fixed': 'The funnel is there.',
            'retracts': 'The funnel is unavailable.',
        }
    ]
}


@pytest.fixture
def skill_tree(tmp_path, monkeypatch):
    """An installed ads skill whose retractions.json is writable."""
    root = tmp_path / 'skills' / ads_skill.SKILL_NAME
    root.mkdir(parents=True)
    (root / 'SKILL.md').write_text('# skill', encoding='utf-8')
    (root / 'retractions.json').write_text(
        json.dumps(RETRACTIONS), encoding='utf-8'
    )
    monkeypatch.setattr(ads_skill, 'skill_dir', lambda: root)
    return root


async def _db(monkeypatch):
    engine = create_async_engine(
        'sqlite+aiosqlite://',
        connect_args={'check_same_thread': False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    return maker


async def _stores(maker, *authorized_ids: str):
    async with maker() as db:
        for i in range(3):
            db.add(
                Store(
                    id=f'store-{i}',
                    name=f'Store {i}',
                    slug=f'store-{i}',
                    ads_authorized=f'store-{i}' in authorized_ids,
                )
            )
        await db.commit()


class TestRetractionsText:
    def test_entries_become_prompt_lines(self, skill_tree):
        text = ads_notes_contract.retractions_text()
        assert 'GET /facts/funnel, POST /facts/funnel' in text
        assert 'The funnel is there.' in text
        assert 'The funnel is unavailable.' in text

    def test_no_file_means_no_list(self, skill_tree):
        (skill_tree / 'retractions.json').unlink()
        assert ads_notes_contract.retractions_text() is None

    def test_a_broken_file_means_no_list(self, skill_tree):
        (skill_tree / 'retractions.json').write_text('{', encoding='utf-8')
        assert ads_notes_contract.retractions_text() is None

    def test_an_empty_list_means_no_list(self, skill_tree):
        (skill_tree / 'retractions.json').write_text(
            '{"retractions": []}', encoding='utf-8'
        )
        assert ads_notes_contract.retractions_text() is None


class TestVersionInstalled:
    async def test_every_scope_with_an_authorized_store_owes(
        self, monkeypatch, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0', 'store-2')
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v2')
            await db.commit()
        async with maker() as db:
            assert await ads_notes_contract.owed(db, L2_SCOPE)
            assert await ads_notes_contract.owed(db, store_scope('store-0'))
            assert await ads_notes_contract.owed(db, store_scope('store-2'))
            # A store that never authorized ads has no ads notes to
            # retract.
            assert not await ads_notes_contract.owed(db, store_scope('store-1'))

    async def test_a_bundle_without_a_list_owes_nothing(
        self, monkeypatch, skill_tree
    ):
        (skill_tree / 'retractions.json').unlink()
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v2')
            await db.commit()
        async with maker() as db:
            assert not await ads_notes_contract.owed(db, L2_SCOPE)
            assert not await ads_notes_contract.owed(db, store_scope('store-0'))

    async def test_the_same_version_re_pull_re_owes_nothing(
        self, monkeypatch, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v2')
            await db.commit()
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v2')
            await db.commit()
            row = await db.get(
                AppSettings, f'{ads_notes_contract.KEY_PREFIX}{L2_SCOPE}'
            )
        assert row.value == 'v2'

    async def test_a_newer_version_moves_the_debt(
        self, monkeypatch, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v2')
            await db.commit()
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v3')
            await db.commit()
            row = await db.get(
                AppSettings, f'{ads_notes_contract.KEY_PREFIX}{L2_SCOPE}'
            )
        assert row.value == 'v3'

    async def test_mark_cleaned_clears_the_debt_on_completion(
        self, monkeypatch, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v2')
            await db.commit()
        async with maker() as db:
            assert await ads_notes_contract.owed(db, L2_SCOPE)
            await ads_notes_contract.mark_cleaned(db, L2_SCOPE)
            await db.commit()
            assert not await ads_notes_contract.owed(db, L2_SCOPE)

    async def test_a_scope_whose_list_vanished_is_not_owed(
        self, monkeypatch, skill_tree
    ):
        """The service was unbound and the skill removed: the pass
        could only guess, so the dangling key changes no behaviour."""
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v2')
            await db.commit()
        (skill_tree / 'retractions.json').unlink()
        async with maker() as db:
            assert not await ads_notes_contract.owed(db, L2_SCOPE)


class TestSyncBundleHook:
    """The debt is keyed to the event that makes notes stale."""

    async def _service(self, monkeypatch, maker, files):
        @asynccontextmanager
        async def fake_async_session():
            yield_maker = maker
            async with yield_maker() as session:
                yield session

        async def fake_call(_session, path, **_kw):
            if path == '/skill/version':
                return {'version': 'v9'}
            return {'version': 'v9', 'files': files}

        monkeypatch.setattr(ads_skill, 'async_session', fake_async_session)
        monkeypatch.setattr(ads_client, 'call', fake_call)
        monkeypatch.setattr(ads_client, 'get_config', _configured)

    async def test_an_update_with_a_retraction_list_owes_scopes(
        self, monkeypatch, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-1')
        await self._service(
            monkeypatch,
            maker,
            {
                'SKILL.md': '# v9',
                'retractions.json': json.dumps(RETRACTIONS),
            },
        )
        async with maker() as db:
            result = await ads_skill.sync_bundle(db, force=True)
        assert result['updated'] is True
        async with maker() as db:
            assert await ads_notes_contract.owed(db, L2_SCOPE)
            assert await ads_notes_contract.owed(db, store_scope('store-1'))

    async def test_an_update_without_a_list_owes_nothing(
        self, monkeypatch, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-1')
        await self._service(monkeypatch, maker, {'SKILL.md': '# v9'})
        async with maker() as db:
            assert await ads_skill.sync_bundle(db, force=True)
        async with maker() as db:
            assert not await ads_notes_contract.owed(db, L2_SCOPE)

    async def test_no_update_owes_nothing(self, monkeypatch, skill_tree):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-1')
        async with maker() as db:
            db.add(AppSettings(key=ads_skill.VERSION_KEY, value='v9'))
            await db.commit()

        @asynccontextmanager
        async def fake_async_session():
            async with maker() as session:
                yield session

        async def fake_call(_session, path, **_kw):
            if path == '/skill/version':
                return {'version': 'v9'}
            raise AssertionError('no download expected')

        monkeypatch.setattr(ads_skill, 'async_session', fake_async_session)
        monkeypatch.setattr(ads_client, 'call', fake_call)
        monkeypatch.setattr(ads_client, 'get_config', _configured)

        async with maker() as db:
            result = await ads_skill.sync_bundle(db)
        assert result == {'updated': False, 'version': 'v9'}
        async with maker() as db:
            assert not await ads_notes_contract.owed(db, L2_SCOPE)


class TestThePrompt:
    def test_it_states_the_exact_pass_and_the_guarantee(self, skill_tree):
        prompt = ads_notes_retract_prompt(
            'stores/acme/', ads_notes_contract.retractions_text()
        )
        assert 'retraction list below' in prompt
        assert 'GET /facts/funnel, POST /facts/funnel' in prompt
        assert 'byte for byte' in prompt
        assert 'stores/acme/' in prompt
        assert 'build the catalog' in prompt


async def _configured(_session):
    return {'configured': True}


class TestTheByteIdenticalGuard:
    """The promise is checked, not asked for.

    A pass that also touches a valid note — or deletes a file with
    unmatched lines, or creates one — is rolled back to the snapshot
    and the scope stays owing.
    """

    def _write(self, slug, files):
        root = ads_notes_contract.tier_root(slug)
        for rel, content in files.items():
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding='utf-8')

    def _fixture(self, monkeypatch, tmp_path, slug='acme'):
        monkeypatch.setattr('app.ads_notes_contract.VIBE_SELLER_DIR', tmp_path)
        self._write(slug, {'notes.md': NOTES})
        return ads_notes_contract.snapshot_tier(slug)

    def test_a_pass_that_only_corrects_stale_notes_passes(
        self, monkeypatch, tmp_path, skill_tree
    ):
        snapshot = self._fixture(monkeypatch, tmp_path)
        corrected = NOTES.replace(
            '- POST /facts/funnel 是坏的（405）。',
            '- GET /facts/funnel 可用。',
        )
        self._write('acme', {'notes.md': corrected})
        assert ads_notes_contract.guard_violations(snapshot, 'acme') == []

    def test_a_pass_that_also_edits_a_valid_note_is_refused(
        self, monkeypatch, tmp_path, skill_tree
    ):
        snapshot = self._fixture(monkeypatch, tmp_path)
        edited = NOTES.replace(
            '- AE 站的报告一律用 AED 汇报',
            '- AE 站的报告一律用 USD 汇报',
        )
        self._write('acme', {'notes.md': edited})
        violations = ads_notes_contract.guard_violations(snapshot, 'acme')
        assert violations, 'the edited valid note must be refused'

        ads_notes_contract.restore_tier(snapshot, 'acme')
        assert (ads_notes_contract.tier_root('acme') / 'notes.md').read_text(
            encoding='utf-8'
        ) == NOTES

    def test_a_file_the_pass_creates_is_refused(
        self, monkeypatch, tmp_path, skill_tree
    ):
        snapshot = self._fixture(monkeypatch, tmp_path)
        self._write('acme', {'new-topic.md': 'a brand new file'})
        assert ads_notes_contract.guard_violations(snapshot, 'acme')

        ads_notes_contract.restore_tier(snapshot, 'acme')
        assert not (
            ads_notes_contract.tier_root('acme') / 'new-topic.md'
        ).exists()

    def test_a_file_deleted_with_unmatched_lines_is_refused(
        self, monkeypatch, tmp_path, skill_tree
    ):
        snapshot = self._fixture(monkeypatch, tmp_path)
        (ads_notes_contract.tier_root('acme') / 'notes.md').unlink()
        assert ads_notes_contract.guard_violations(snapshot, 'acme')

    def test_a_fully_stale_file_may_be_deleted(self, monkeypatch, tmp_path):
        """Every line of it names a retracted call: deleting the file
        is a correction, not a loss."""
        snapshot = self._fixture(monkeypatch, tmp_path)
        self._write(
            'acme',
            {'stale.md': '- POST /facts/funnel 是坏的\n'},
        )
        snapshot['stale.md'] = '- POST /facts/funnel 是坏的\n'
        (ads_notes_contract.tier_root('acme') / 'stale.md').unlink()
        assert ads_notes_contract.guard_violations(snapshot, 'acme') == []

    def test_the_l2_tier_ignores_the_shipped_project_tree(
        self, monkeypatch, tmp_path
    ):
        monkeypatch.setattr('app.ads_notes_contract.VIBE_SELLER_DIR', tmp_path)
        shipped = tmp_path / 'knowledge' / 'project'
        shipped.mkdir(parents=True)
        (shipped / 'common.md').write_text('shipped', encoding='utf-8')
        assert ads_notes_contract.snapshot_tier(None) == {}

    def test_headings_and_blank_lines_are_neutral_not_free(self, skill_tree):
        """A heading or a blank line never makes a change allowed —
        but it may travel with the passage it belonged to."""
        matchers = [('/facts/funnel', None)]
        # A retracted bullet with its heading and blank line: allowed,
        # the bullet names the call.
        assert ads_notes_contract._hunk_allowed(
            ['## 广告服务', '', '- POST /facts/funnel 是坏的'], matchers
        )
        # A heading and blank lines alone: refused — the pass has no
        # business retitling anything it did not retract.
        assert not ads_notes_contract._hunk_allowed(
            ['## 广告服务的现状', ''], matchers
        )

    def test_a_call_with_a_qualifier_needs_the_qualifier_named(
        self, skill_tree
    ):
        """`GET /facts/rollup?grain=placement` retracts passages that
        name the route AND the qualifier — bare-route matching would
        make every /facts/rollup note deletable under the placement
        entry, valid ones included. A wrapped continuation line naming
        `GET /facts/rollup` still travels with its bullet: the PASSAGE
        names `POST /facts/funnel` (a bare call), so it is allowed.
        """
        matchers = ads_notes_contract._call_matchers([
            {
                'calls': [
                    'GET /facts/rollup?grain=placement',
                    'POST /facts/funnel',
                    'POST /facts/rollup/query',
                ]
            }
        ])
        # The funnel bullet and its wrapped continuation naming a bare
        # rollup route: one passage, allowed by the funnel call.
        assert ads_notes_contract._hunk_allowed(
            [
                '- POST /facts/funnel 是坏的（405）。',
                '  需要漏斗数据时改用 GET /facts/rollup 拿 clicks 和',
                '  orders 自己算比例。',
            ],
            matchers,
        )
        # A passage naming only the bare rollup route: the placement
        # entry does not account for it.
        assert not ads_notes_contract._hunk_allowed(
            ['- 每周报表用 GET /facts/rollup 拉，不要用别的'], matchers
        )
        # The same passage naming grain=placement: accounted for.
        assert ads_notes_contract._hunk_allowed(
            ['- GET /facts/rollup 不支持 grain=placement，会报 400'],
            matchers,
        )
        # A bare call (no query string) matches its route alone.
        assert ('/facts/rollup/query', None) in matchers


NOTES = """# acme 店铺笔记

## 广告服务（vibe_seller_ads_call）的坑

- POST /facts/funnel 是坏的（405）。
- GET /facts/rollup 不支持 grain=placement。

## 报表偏好（用户要求）

- AE 站的报告一律用 AED 汇报；多个市场的钱绝不能相加。

## 广告结构

- Sponsored Brands 没有 SKU 粒度。
"""


class TestWrappedPassages:
    """A note wraps mid-sentence; the continuation line often carries no
    call name. The guard judges the passage, not the line."""

    WRAPPED = (
        '# acme 店铺笔记\n'
        '\n'
        '- POST /facts/funnel 是坏的（405 Method Not\n'
        '  Allowed），不要调用。\n'
        '\n'
        '- AE 站的报告一律用 AED 汇报。\n'
    )
    CORRECTED = (
        '# acme 店铺笔记\n'
        '\n'
        '- GET /facts/funnel 可用：返回每广告产品的漏斗\n'
        '  数据。\n'
        '\n'
        '- AE 站的报告一律用 AED 汇报。\n'
    )

    def test_a_wrapped_bullet_is_judged_as_one_passage(
        self, monkeypatch, tmp_path, skill_tree
    ):
        monkeypatch.setattr('app.ads_notes_contract.VIBE_SELLER_DIR', tmp_path)
        root = ads_notes_contract.tier_root('acme')
        root.mkdir(parents=True)
        (root / 'notes.md').write_text(self.WRAPPED, encoding='utf-8')
        snapshot = ads_notes_contract.snapshot_tier('acme')

        (root / 'notes.md').write_text(self.CORRECTED, encoding='utf-8')
        assert ads_notes_contract.guard_violations(snapshot, 'acme') == []

    def test_a_wrapped_valid_note_still_cannot_be_edited(
        self, monkeypatch, tmp_path, skill_tree
    ):
        monkeypatch.setattr('app.ads_notes_contract.VIBE_SELLER_DIR', tmp_path)
        root = ads_notes_contract.tier_root('acme')
        root.mkdir(parents=True)
        (root / 'notes.md').write_text(self.WRAPPED, encoding='utf-8')
        snapshot = ads_notes_contract.snapshot_tier('acme')

        tampered = self.WRAPPED.replace('AED 汇报', 'USD 汇报')
        (root / 'notes.md').write_text(tampered, encoding='utf-8')
        assert ads_notes_contract.guard_violations(snapshot, 'acme')


class TestAuthorizationLifecycle:
    """Who the retraction touches, at the moment a catalog run asks.

    A pass runs for a store only if its advertising goes through the
    API right now (``ok`` or ``expiring``); L2 only if at least one
    store does. A consent that lapsed, was revoked, or was unbound
    between the skill update and the nightly run stops the pass — the
    key is kept, so a store re-authorized later owes it again.
    """

    async def _maker(self, monkeypatch):
        return await _db(monkeypatch)

    async def _store(self, maker, store_id, *, authorized, **state):
        async with maker() as db:
            expires = state.get('expires_at')
            if expires == 'soon':
                expires = (datetime.now(UTC) + timedelta(days=30)).isoformat()
            elif expires == 'past':
                expires = (datetime.now(UTC) - timedelta(days=1)).isoformat()
            db.add(
                Store(
                    id=store_id,
                    name=store_id,
                    slug=store_id,
                    ads_authorized=authorized,
                    ads_authorized_at=(
                        '2026-01-01T00:00:00+00:00' if authorized else None
                    ),
                    ads_expires_at=expires,
                    ads_lapse_reason=state.get('lapse_reason'),
                )
            )
            await db.commit()

    async def _owe(self, maker, store_id):
        async with maker() as db:
            db.add(
                AppSettings(
                    key=f'{ads_notes_contract.KEY_PREFIX}'
                    f'{store_scope(store_id)}',
                    value='v9',
                )
            )
            await db.commit()

    async def test_never_bound_owes_nothing_and_writes_nothing(
        self, monkeypatch, skill_tree
    ):
        """(a) + (f): no store ever authorized — consent failed,
        no_profiles, or simply never bound. Nothing is written, not
        even the L2 key."""
        maker = await self._maker(monkeypatch)
        await self._store(maker, 's0', authorized=False)
        await self._store(maker, 's1', authorized=False)
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v9')
            await db.commit()
        async with maker() as db:
            assert not await ads_notes_contract.owed(db, L2_SCOPE)
            assert not await ads_notes_contract.owed(db, store_scope('s0'))
            left = await db.execute(select(AppSettings))
            assert left.scalars().all() == []

    async def test_revoked_consent_stops_the_pass_and_keeps_the_key(
        self, monkeypatch, skill_tree
    ):
        """(d) + (i): authorized when the skill updated, revoked
        before the nightly run."""
        maker = await self._maker(monkeypatch)
        await self._store(maker, 's0', authorized=True)
        await self._owe(maker, 's0')

        async with maker() as db:
            store = await db.get(Store, 's0')
            store.ads_lapse_reason = 'revoked'
            store.ads_authorized = False
            await db.commit()
            assert not await ads_notes_contract.owed(db, store_scope('s0'))
            # The key survives the lapse…
            assert await db.get(
                AppSettings,
                f'{ads_notes_contract.KEY_PREFIX}{store_scope("s0")}',
            )

        # …so (g) re-authorization owes the pass again.
        async with maker() as db:
            store = await db.get(Store, 's0')
            store.ads_lapse_reason = None
            store.ads_authorized = True
            await db.commit()
            assert await ads_notes_contract.owed(db, store_scope('s0'))

    async def test_expired_consent_stops_the_pass(
        self, monkeypatch, skill_tree
    ):
        """(e): the 365-day rule ended the grant — said by the
        service, or read off the clock before it says so."""
        maker = await self._maker(monkeypatch)
        await self._store(maker, 's0', authorized=True)
        await self._owe(maker, 's0')
        async with maker() as db:
            store = await db.get(Store, 's0')
            store.ads_lapse_reason = 'expired'
            await db.commit()
            assert not await ads_notes_contract.owed(db, store_scope('s0'))

        # Expiry read off the local clock, no service word yet.
        await self._store(maker, 's1', authorized=True, expires_at='past')
        await self._owe(maker, 's1')
        async with maker() as db:
            assert not await ads_notes_contract.owed(db, store_scope('s1'))

    async def test_expiring_soon_still_runs(self, monkeypatch, skill_tree):
        """``expiring`` is not lapsed: the consent still works."""
        maker = await self._maker(monkeypatch)
        await self._store(maker, 's0', authorized=True, expires_at='soon')
        await self._owe(maker, 's0')
        async with maker() as db:
            assert await ads_notes_contract.owed(db, store_scope('s0'))

    async def test_a_mixed_install_owes_only_the_authorized(
        self, monkeypatch, skill_tree
    ):
        """(h): stores in different states — only the live one (and,
        because of it, L2) owes a pass."""
        maker = await self._maker(monkeypatch)
        await self._store(maker, 'live', authorized=True)
        await self._store(
            maker, 'gone', authorized=True, lapse_reason='revoked'
        )
        await self._store(maker, 'never', authorized=False)
        await self._owe(maker, 'live')
        await self._owe(maker, 'gone')
        await self._owe(maker, 'never')
        async with maker() as db:
            db.add(
                AppSettings(
                    key=f'{ads_notes_contract.KEY_PREFIX}{L2_SCOPE}',
                    value='v9',
                )
            )
            await db.commit()
        async with maker() as db:
            assert await ads_notes_contract.owed(db, store_scope('live'))
            assert not await ads_notes_contract.owed(db, store_scope('gone'))
            assert not await ads_notes_contract.owed(db, store_scope('never'))
            assert await ads_notes_contract.owed(db, L2_SCOPE)

    async def test_l2_owes_only_while_some_store_is_authorized(
        self, monkeypatch, skill_tree
    ):
        """(i) for L2: the last consent lapsed between the skill
        update and the nightly run — the global pass stops too."""
        maker = await self._maker(monkeypatch)
        await self._store(maker, 's0', authorized=True)
        async with maker() as db:
            db.add(
                AppSettings(
                    key=f'{ads_notes_contract.KEY_PREFIX}{L2_SCOPE}',
                    value='v9',
                )
            )
            await db.commit()
        async with maker() as db:
            assert await ads_notes_contract.owed(db, L2_SCOPE)
            store = await db.get(Store, 's0')
            store.ads_lapse_reason = 'revoked'
            store.ads_authorized = False
            await db.commit()
            assert not await ads_notes_contract.owed(db, L2_SCOPE)


class TestUnboundSeesNoChange:
    """The byte-identical guarantee for users with no ads binding.

    An install that never registered with the ads service, or whose
    scope owes nothing, must get the very prompt main builds — the
    plain tidy guidance, no ads word in it — and must not reach for
    the network to find that out.
    """

    async def test_an_unowed_catalog_run_gets_mains_tidy_prompt(
        self, monkeypatch, tmp_path, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker)  # no owed keys anywhere
        bundle = await _catalog_prompt(maker, monkeypatch, 'store-0')

        # <slug> is filled with the store's own slug on the way in.
        assert (
            CATALOG_TIDY_PROMPT_L3.replace('<slug>', 'store-0')
            in bundle.system_extra
        )
        assert 'retraction list below' not in bundle.system_extra
        assert 'ads_notes_retract' not in bundle.system_extra

    async def test_an_unowed_run_never_calls_the_ads_service(
        self, monkeypatch, tmp_path, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker)

        async def _no_network(*_a, **_kw):
            raise AssertionError('the ads service was reached')

        monkeypatch.setattr(ads_client, 'call', _no_network)
        await _catalog_prompt(maker, monkeypatch, 'store-0')

    async def test_an_owed_run_gets_the_retract_prompt_instead(
        self, monkeypatch, tmp_path, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v9')
            await db.commit()

        bundle = await _catalog_prompt(maker, monkeypatch, 'store-0')

        assert (
            ads_notes_retract_prompt(
                'stores/store-0/',
                ads_notes_contract.retractions_text(),
            ).splitlines()[0]
            in bundle.system_extra
        )
        assert CATALOG_TIDY_PROMPT_L3 not in bundle.system_extra


def _patch_async_session(monkeypatch, maker):
    """Point every app module's async_session at the test DB."""
    for name, mod in list(sys.modules.items()):
        if name.startswith('app.') and getattr(mod, 'async_session', None):
            monkeypatch.setattr(name + '.async_session', maker)


async def _catalog_prompt(maker, monkeypatch, store_id, task_id='t-catalog'):
    """Build a real catalog-sync task's prompt against the test DB."""
    _patch_async_session(monkeypatch, maker)

    async with maker() as db:
        if await db.get(Schedule, SYSTEM_CATALOG_SYNC_ID) is None:
            db.add(
                Schedule(
                    id=SYSTEM_CATALOG_SYNC_ID,
                    title='Update Knowledge Catalogs',
                    schedule_type='days',
                    schedule_time='03:00',
                    is_active=True,
                    is_system=True,
                    phase_mode=PhaseMode.TWO_PHASE,
                    staleness_check=StalenessCheck.CATALOG,
                    created_by='u',
                )
            )
            await db.commit()

    async with maker() as db:
        store = await db.get(Store, store_id)
        task = await db.get(Task, task_id)
        if task is None:
            task = Task(
                id=task_id,
                title='Update Knowledge Catalogs',
                store_id=store_id,
                created_by='u',
                status='pending',
                plan_mode=False,
                schedule_id=SYSTEM_CATALOG_SYNC_ID,
            )
            db.add(task)
            await db.commit()

    return await build_system_extra(task, store, header=TaskHeader.AUTO)


class TestGuardHoles:
    """Two holes a review found in the first guard, each pinned by a
    test that failed on the pre-fix head:

    1. A hunk was allowed when ANY line matched — so a deleted valid
       section passed on its heading/blank lines, and a valid bullet
       adjacent to a retracted one rode along in the same hunk.
    2. A call with a query-string qualifier matched its bare route —
       so any note mentioning /facts/rollup was deletable under the
       placement retraction.
    """

    SECTION = (
        '# acme 店铺笔记\n'
        '\n'
        '## 广告服务（vibe_seller_ads_call）的坑\n'
        '\n'
        '- POST /facts/funnel 是坏的（405），不要调用。\n'
        '- 每周报表用 GET /facts/rollup 拉全店数据。\n'
        '\n'
        '## 报表偏好（用户要求）\n'
        '\n'
        '- AE 站的报告一律用 AED 汇报。\n'
    )

    def _write(self, monkeypatch, tmp_path, content):
        monkeypatch.setattr('app.ads_notes_contract.VIBE_SELLER_DIR', tmp_path)
        root = ads_notes_contract.tier_root('acme')
        root.mkdir(parents=True)
        (root / 'notes.md').write_text(content, encoding='utf-8')
        return ads_notes_contract.snapshot_tier('acme')

    def _placement_entry(self, skill_tree):
        """An entry whose call carries a query-string qualifier."""
        (skill_tree / 'retractions.json').write_text(
            json.dumps({
                'retractions': [
                    {
                        'date': '2026-12-08',
                        'calls': ['GET /facts/rollup?grain=placement'],
                        'fixed': 'f',
                        'retracts': 'r',
                    }
                ]
            }),
            encoding='utf-8',
        )

    def test_a_deleted_valid_section_is_restored(
        self, monkeypatch, tmp_path, skill_tree
    ):
        """Hole 1a: the agent deletes a whole valid section — heading,
        bullets and all. The hunk carries the heading and blank lines,
        which must not let it through."""
        snapshot = self._write(monkeypatch, tmp_path, self.SECTION)
        gutted = self.SECTION.replace(
            '## 报表偏好（用户要求）\n\n- AE 站的报告一律用 AED 汇报。\n',
            '',
        )
        (ads_notes_contract.tier_root('acme') / 'notes.md').write_text(
            gutted, encoding='utf-8'
        )
        assert ads_notes_contract.guard_violations(snapshot, 'acme')

        ads_notes_contract.restore_tier(snapshot, 'acme')
        assert (ads_notes_contract.tier_root('acme') / 'notes.md').read_text(
            encoding='utf-8'
        ) == self.SECTION

    def test_a_valid_bullet_adjacent_to_a_retracted_one_is_restored(
        self, monkeypatch, tmp_path, skill_tree
    ):
        """Hole 1b: the retracted bullet and the valid bullet directly
        below it are replaced together — one hunk, and only the
        retracted one may change."""
        snapshot = self._write(monkeypatch, tmp_path, self.SECTION)
        tampered = self.SECTION.replace(
            '- POST /facts/funnel 是坏的（405），不要调用。\n'
            '- 每周报表用 GET /facts/rollup 拉全店数据。',
            '- GET /facts/funnel 可用。\n'
            '- 每周报表用 GET /facts/rollup 拉全店数据（旧版）。',
        )
        (ads_notes_contract.tier_root('acme') / 'notes.md').write_text(
            tampered, encoding='utf-8'
        )
        assert ads_notes_contract.guard_violations(snapshot, 'acme')

    def test_a_valid_note_on_the_bare_route_is_restored(
        self, monkeypatch, tmp_path, skill_tree
    ):
        """Hole 2: the placement entry carries
        `GET /facts/rollup?grain=placement`; a valid note that merely
        names `GET /facts/rollup` must not become deletable under it."""
        self._placement_entry(skill_tree)
        snapshot = self._write(monkeypatch, tmp_path, self.SECTION)
        without = self.SECTION.replace(
            '- 每周报表用 GET /facts/rollup 拉全店数据。\n', ''
        )
        (ads_notes_contract.tier_root('acme') / 'notes.md').write_text(
            without, encoding='utf-8'
        )
        assert ads_notes_contract.guard_violations(snapshot, 'acme')

        ads_notes_contract.restore_tier(snapshot, 'acme')
        assert '- 每周报表用 GET /facts/rollup 拉全店数据。' in (
            ads_notes_contract.tier_root('acme') / 'notes.md'
        ).read_text(encoding='utf-8')

    def test_the_legit_correction_still_passes(
        self, monkeypatch, tmp_path, skill_tree
    ):
        """The fix must not refuse the pass it exists to protect: the
        retracted bullet corrected, wrapped lines and all, everything
        else byte-identical."""
        snapshot = self._write(monkeypatch, tmp_path, self.SECTION)
        corrected = self.SECTION.replace(
            '- POST /facts/funnel 是坏的（405），不要调用。',
            '- GET /facts/funnel 可用：返回每广告产品的漏斗数据，'
            '无需自己估算。',
        )
        (ads_notes_contract.tier_root('acme') / 'notes.md').write_text(
            corrected, encoding='utf-8'
        )
        assert ads_notes_contract.guard_violations(snapshot, 'acme') == []


class TestPassageMarkers:
    """Only "- " and "*" started passages, so a numbered item, a "+"
    bullet or a table row directly under a retracted bullet was merged
    into it — and deletable under the bullet's call match. Every list
    marker a notes file uses must start its own passage (a table row is
    one per row)."""

    STALE_PLUS_VALID = (
        '# acme 店铺笔记\n'
        '\n'
        '- POST /facts/funnel 是坏的（405），不要调用。\n'
        '1. 每周一手动把上周的报表存到 store-data。\n'
        '- POST /facts/funnel 的问题还影响导出。\n'
        '| ACOS 周报 | 每周一 |\n'
        '| 报表 | 频率 |\n'
    )

    def _write(self, monkeypatch, tmp_path, content):
        monkeypatch.setattr('app.ads_notes_contract.VIBE_SELLER_DIR', tmp_path)
        root = ads_notes_contract.tier_root('acme')
        root.mkdir(parents=True)
        (root / 'notes.md').write_text(content, encoding='utf-8')
        return ads_notes_contract.snapshot_tier('acme')

    def test_a_numbered_item_below_a_retracted_bullet_is_its_own(
        self, monkeypatch, tmp_path, skill_tree
    ):
        """The retracted bullet is corrected and the numbered item
        directly below it is deleted in the same hunk: merged into one
        passage, the item would ride the bullet's call match."""
        snapshot = self._write(monkeypatch, tmp_path, self.STALE_PLUS_VALID)
        tampered = self.STALE_PLUS_VALID.replace(
            '- POST /facts/funnel 是坏的（405），不要调用。\n'
            '1. 每周一手动把上周的报表存到 store-data。\n',
            '- GET /facts/funnel 可用。\n',
        )
        (ads_notes_contract.tier_root('acme') / 'notes.md').write_text(
            tampered, encoding='utf-8'
        )
        assert ads_notes_contract.guard_violations(snapshot, 'acme')

        ads_notes_contract.restore_tier(snapshot, 'acme')
        assert '1. 每周一手动把上周的报表存到 store-data。' in (
            ads_notes_contract.tier_root('acme') / 'notes.md'
        ).read_text(encoding='utf-8')

    def test_a_table_row_is_its_own_passage(
        self, monkeypatch, tmp_path, skill_tree
    ):
        """The retracted bullet is corrected and the table row directly
        below it is deleted in the same hunk."""
        snapshot = self._write(monkeypatch, tmp_path, self.STALE_PLUS_VALID)
        tampered = self.STALE_PLUS_VALID.replace(
            '- POST /facts/funnel 的问题还影响导出。\n| ACOS 周报 | 每周一 |\n',
            '- GET /facts/funnel 可用，导出不受影响。\n',
        )
        (ads_notes_contract.tier_root('acme') / 'notes.md').write_text(
            tampered, encoding='utf-8'
        )
        assert ads_notes_contract.guard_violations(snapshot, 'acme')

    def test_deleting_the_retracted_bullets_alone_still_passes(
        self, monkeypatch, tmp_path, skill_tree
    ):
        """The widened markers must not refuse the pass itself: both
        stale funnel bullets go, the numbered item and the table stay."""
        snapshot = self._write(monkeypatch, tmp_path, self.STALE_PLUS_VALID)
        corrected = self.STALE_PLUS_VALID.replace(
            '- POST /facts/funnel 是坏的（405），不要调用。\n'
            '1. 每周一手动把上周的报表存到 store-data。\n'
            '- POST /facts/funnel 的问题还影响导出。\n',
            '- GET /facts/funnel 可用。\n'
            '1. 每周一手动把上周的报表存到 store-data。\n',
        )
        (ads_notes_contract.tier_root('acme') / 'notes.md').write_text(
            corrected, encoding='utf-8'
        )
        assert ads_notes_contract.guard_violations(snapshot, 'acme') == []


class TestTheTidyHalf:
    """The plain-tidy run the pass queues for the same night.

    Two runs, never one: the tidy gets exactly the guidance an
    install owing nothing would get, debt or no debt — a run told to
    tidy at the same time as the pass could not keep the
    byte-identical promise.
    """

    async def test_the_tidy_half_gets_mains_prompt_while_the_debt_is_kept(
        self, monkeypatch, skill_tree
    ):
        """A failed pass keeps the debt; the tidy it queued still runs
        main's guidance, byte for byte."""
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v9')
            await ads_notes_contract.mark_tidy_due(
                db, store_scope('store-0'), 't-tidy'
            )
            await db.commit()
        owed = await _catalog_prompt(
            maker, monkeypatch, 'store-0', task_id='t-tidy'
        )
        assert 'retraction list below' not in owed.system_extra
        assert (
            CATALOG_TIDY_PROMPT_L3.replace('<slug>', 'store-0')
            in owed.system_extra
        )
        # The very same task with the debt cleared: byte-identical.
        async with maker() as db:
            await ads_notes_contract.mark_cleaned(db, store_scope('store-0'))
            await ads_notes_contract.clear_tidy_due(db, store_scope('store-0'))
            await db.commit()
        cleared = await _catalog_prompt(
            maker, monkeypatch, 'store-0', task_id='t-tidy'
        )
        assert owed.system_extra == cleared.system_extra

    async def test_the_pass_keeps_the_retract_prompt_while_the_tidy_runs_main(
        self, monkeypatch, skill_tree
    ):
        """The marker names the tidy's task, not the pass's: the pass
        (any other catalog task of the scope) still gets the retract
        prompt."""
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v9')
            await ads_notes_contract.mark_tidy_due(
                db, store_scope('store-0'), 't-tidy'
            )
            await db.commit()
        bundle = await _catalog_prompt(maker, monkeypatch, 'store-0')
        assert 'retraction list below' in bundle.system_extra

    async def test_the_reorg_takes_the_run_when_both_are_owed(
        self, monkeypatch, skill_tree
    ):
        """The knowledge reorganisation pre-empts the pass — and with
        it, the guard: a snapshot around a reorg run would roll the
        reorg back while the knowledge contract marked it cleaned. The
        ads debt simply waits a night."""
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v9')
            db.add(
                AppSettings(
                    key=f'knowledge_contract:{store_scope("store-0")}',
                    value='0',
                )
            )
            await db.commit()
        bundle = await _catalog_prompt(maker, monkeypatch, 'store-0')
        assert CATALOG_REORG_PROMPT in bundle.system_extra
        assert 'retraction list below' not in bundle.system_extra

    async def test_the_tidy_marker_round_trip(self, monkeypatch, skill_tree):
        maker = await _db(monkeypatch)
        async with maker() as db:
            assert await ads_notes_contract.tidy_task_id(db, L2_SCOPE) is None
            await ads_notes_contract.mark_tidy_due(db, L2_SCOPE, 't1')
            await db.commit()
        async with maker() as db:
            assert await ads_notes_contract.tidy_task_id(db, L2_SCOPE) == 't1'
            await ads_notes_contract.mark_tidy_due(db, L2_SCOPE, 't2')
            await db.commit()
        async with maker() as db:
            assert await ads_notes_contract.tidy_task_id(db, L2_SCOPE) == 't2'
            await ads_notes_contract.clear_tidy_due(db, L2_SCOPE)
            await db.commit()
        async with maker() as db:
            assert await ads_notes_contract.tidy_task_id(db, L2_SCOPE) is None


class TestSupersedingALeftover:
    """A previous pair's half that never ran must not outlive its
    marker: the next reservation supersedes it, so a scope never has
    two halves — and a leftover row never runs as an unguarded extra
    pass (its launch would no longer recognise it as a tidy)."""

    async def _row(self, maker, task_id, status):
        async with maker() as db:
            db.add(
                Task(
                    id=task_id,
                    title='Update Knowledge Catalogs',
                    store_id=None,
                    created_by='u',
                    status=status,
                    plan_mode=False,
                )
            )
            await db.commit()

    async def test_a_pending_leftover_is_superseded(
        self, monkeypatch, skill_tree
    ):
        maker = await _db(monkeypatch)
        await self._row(maker, 'old-tidy', TaskStatus.PENDING)
        async with maker() as db:
            await ads_notes_contract.mark_tidy_due(db, L2_SCOPE, 'old-tidy')
            await db.commit()
        async with maker() as db:
            await ads_notes_contract.mark_tidy_due(db, L2_SCOPE, 'new-tidy')
            await db.commit()
        async with maker() as db:
            leftover = await db.get(Task, 'old-tidy')
            assert leftover.status == TaskStatus.FAILED
            assert 'Superseded' in (leftover.error or '')
            assert await ads_notes_contract.tidy_task_id(db, L2_SCOPE) == (
                'new-tidy'
            )

    async def test_a_running_half_is_not_touched(self, monkeypatch, skill_tree):
        maker = await _db(monkeypatch)
        await self._row(maker, 'old-tidy', TaskStatus.RUNNING)
        async with maker() as db:
            await ads_notes_contract.mark_tidy_due(db, L2_SCOPE, 'old-tidy')
            await db.commit()
        async with maker() as db:
            await ads_notes_contract.mark_tidy_due(db, L2_SCOPE, 'new-tidy')
            await db.commit()
        async with maker() as db:
            assert (await db.get(Task, 'old-tidy')).status == TaskStatus.RUNNING

    async def test_the_same_id_twice_supersedes_nothing(
        self, monkeypatch, skill_tree
    ):
        maker = await _db(monkeypatch)
        await self._row(maker, 'the-tidy', TaskStatus.PENDING)
        async with maker() as db:
            await ads_notes_contract.mark_tidy_due(db, L2_SCOPE, 'the-tidy')
            await db.commit()
        async with maker() as db:
            await ads_notes_contract.mark_tidy_due(db, L2_SCOPE, 'the-tidy')
            await db.commit()
        async with maker() as db:
            assert (await db.get(Task, 'the-tidy')).status == TaskStatus.PENDING


class TestTheTidyTaskRow:
    """The row the pass's pipeline queues for the same night."""

    async def _pass_task(self, maker, store_id):
        async with maker() as db:
            task = Task(
                id='t-pass',
                title='Update Knowledge Catalogs',
                store_id=store_id,
                created_by='u',
                status='completed',
                plan_mode=False,
                schedule_id=SYSTEM_CATALOG_SYNC_ID,
                ai_profile_id='glm-flash',
                batch_id='batch-9',
            )
            db.add(task)
            await db.commit()
        return task

    async def test_the_l3_row_is_an_ordinary_catalog_task(
        self, monkeypatch, skill_tree, tmp_path
    ):
        monkeypatch.setattr(
            'app.ads_notes_tidy.send_task_created', lambda *_a: None
        )
        maker = await _db(monkeypatch)
        _patch_async_session(monkeypatch, maker)
        await _stores(maker, 'store-0')
        pass_task = await self._pass_task(maker, 'store-0')
        async with maker() as db:
            store = await db.get(Store, 'store-0')
            tidy = await create_ads_tidy_task('t-pass', 't-tidy', store)
        assert tidy.store_id == 'store-0'
        assert tidy.schedule_id == SYSTEM_CATALOG_SYNC_ID
        assert tidy.batch_id == 'batch-9'
        assert tidy.title == pass_task.title
        assert tidy.status == TaskStatus.PENDING
        assert tidy.plan_mode is False
        assert tidy.ai_profile_id == 'glm-flash'
        assert tidy.description == render_prompt(
            CATALOG_DESC_L3, store_slug='store-0'
        )

    async def test_the_l2_row_uses_the_l2_description(
        self, monkeypatch, skill_tree
    ):
        monkeypatch.setattr(
            'app.ads_notes_tidy.send_task_created', lambda *_a: None
        )
        maker = await _db(monkeypatch)
        _patch_async_session(monkeypatch, maker)
        await self._pass_task(maker, None)
        tidy = await create_ads_tidy_task('t-pass', 't-tidy', None)
        assert tidy.store_id is None
        assert tidy.description == CATALOG_DESC_L2


class TestTheQueueHook:
    """The queue starts the tidy once the pass's run has returned."""

    async def _hook(self, monkeypatch, maker):
        monkeypatch.setattr(task_queue_module, 'async_session', maker)
        scheduler = task_queue_module.TaskQueueScheduler()
        submitted: list[tuple[str, str | None]] = []

        async def fake_submit(task_id, store_id):
            submitted.append((task_id, store_id))

        monkeypatch.setattr(scheduler, 'submit', fake_submit)
        return scheduler, submitted

    async def _tidy_row(self, maker, status):
        async with maker() as db:
            db.add(
                Task(
                    id='t-tidy',
                    title='Update Knowledge Catalogs',
                    store_id='store-0',
                    created_by='u',
                    status=status,
                    plan_mode=False,
                )
            )
            await db.commit()

    async def test_a_finished_pass_starts_its_pending_tidy(
        self, monkeypatch, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        await self._tidy_row(maker, TaskStatus.PENDING)
        async with maker() as db:
            await ads_notes_contract.mark_tidy_due(
                db, store_scope('store-0'), 't-tidy'
            )
            await db.commit()
        scheduler, submitted = await self._hook(monkeypatch, maker)
        await scheduler._submit_ads_tidy_if_due('t-pass', 'store-0')
        assert submitted == [('t-tidy', 'store-0')]

    async def test_the_tidy_itself_triggers_nothing(
        self, monkeypatch, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        await self._tidy_row(maker, TaskStatus.RUNNING)
        async with maker() as db:
            await ads_notes_contract.mark_tidy_due(
                db, store_scope('store-0'), 't-tidy'
            )
            await db.commit()
        scheduler, submitted = await self._hook(monkeypatch, maker)
        await scheduler._submit_ads_tidy_if_due('t-tidy', 'store-0')
        assert submitted == []

    async def test_no_marker_no_tidy(self, monkeypatch, skill_tree):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        await self._tidy_row(maker, TaskStatus.PENDING)
        scheduler, submitted = await self._hook(monkeypatch, maker)
        await scheduler._submit_ads_tidy_if_due('t-pass', 'store-0')
        assert submitted == []

    async def test_the_hook_leaves_the_l2_tidy_to_the_fanout(
        self, monkeypatch, skill_tree
    ):
        """The global half is the fanout's to start, after the night's
        store runs: its tidy reads every store's notes."""
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        async with maker() as db:
            db.add(
                Task(
                    id='t-tidy',
                    title='Update Knowledge Catalogs',
                    store_id=None,
                    created_by='u',
                    status=TaskStatus.PENDING,
                    plan_mode=False,
                )
            )
            await db.commit()
            await ads_notes_contract.mark_tidy_due(db, L2_SCOPE, 't-tidy')
            await db.commit()
        scheduler, submitted = await self._hook(monkeypatch, maker)
        await scheduler._submit_ads_tidy_if_due('t-pass', 'store-0')
        assert submitted == []

    async def test_a_tidy_that_is_no_longer_pending_is_not_started(
        self, monkeypatch, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        await self._tidy_row(maker, TaskStatus.COMPLETED)
        async with maker() as db:
            await ads_notes_contract.mark_tidy_due(
                db, store_scope('store-0'), 't-tidy'
            )
            await db.commit()
        scheduler, submitted = await self._hook(monkeypatch, maker)
        await scheduler._submit_ads_tidy_if_due('t-pass', 'store-0')
        assert submitted == []


class TestPhase1HandsBackTheTidy:
    """The L2 fanout gets the tidy half's id back and starts it after
    the night's store runs, not before them."""

    async def _run_phase(self, monkeypatch, maker, stale: bool) -> str | None:
        awaited: list[str] = []

        async def fake_await_l2(task_id):
            awaited.append(task_id)
            return TaskStatus.COMPLETED, None

        class _FakeQueue:
            async def submit(self, task_id, store_id):
                pass

        def _staleness(store_slug):
            return (stale, None)

        monkeypatch.setattr(fanout, 'async_session', maker)
        monkeypatch.setattr(fanout, '_await_l2', fake_await_l2)
        monkeypatch.setattr(fanout, 'task_queue_scheduler', _FakeQueue())
        monkeypatch.setattr(
            fanout.knowledge_sync, 'catalog_needs_update', _staleness
        )
        monkeypatch.setattr(fanout, 'send_task_created', lambda *_a: None)
        return await fanout._run_l2_phase(
            schedule_id=SYSTEM_CATALOG_SYNC_ID,
            task_title='Update Knowledge Catalogs',
            plan_mode=False,
            ai_profile_id=None,
            saved_plan=None,
            batch_id='batch-1',
        )

    async def test_an_owed_l2_hands_back_the_tidy_half(
        self, monkeypatch, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        async with maker() as db:
            await ads_notes_contract.version_installed(db, 'v9')
            await ads_notes_contract.mark_tidy_due(db, L2_SCOPE, 't-tidy')
            await db.commit()
        assert await self._run_phase(monkeypatch, maker, stale=False) == (
            't-tidy'
        )

    async def test_an_unowed_l2_hands_back_nothing(
        self, monkeypatch, skill_tree
    ):
        maker = await _db(monkeypatch)
        await _stores(maker, 'store-0')
        assert await self._run_phase(monkeypatch, maker, stale=True) is None
