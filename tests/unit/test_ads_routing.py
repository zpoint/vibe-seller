"""Which ads skill a task gets, and how a store key is resolved.

Both are decided before the agent sees anything, which is the point: a
task that carried both skills would leave the agent to pick between
"drive the console" and "call the API", and a store key guessed from a
store with two marketplaces reports one market's spend as another's.
"""

import pytest

from app.ads_client import AdsServiceError, resolve_store_key, store_keys
from app.ads_routing import (
    API_SKILL,
    BROWSER_SKILL,
    skills_to_exclude,
    storeless_exclusions,
)
from app.ai import claude_backend_manager as manager

pytestmark = pytest.mark.unit


class _Store:
    def __init__(self, keys: str, name: str = 'acme'):
        self.ads_store_keys = keys
        self.name = name


class TestSkillRouting:
    def test_authorized_store_drops_the_browser_skill(self):
        assert skills_to_exclude([True]) == {BROWSER_SKILL}

    def test_unauthorized_store_drops_the_api_skill(self):
        assert skills_to_exclude([False]) == {API_SKILL}

    def test_no_store_keeps_the_browser_skill(self):
        """A no-store task still has the store-less web browser."""
        assert skills_to_exclude([]) == {API_SKILL}

    def test_a_mixed_task_keeps_both(self):
        """Real mid-migration case, and a reason to prefer sub-tasks.

        With both present the union of their exit gates applies, and the
        browser skill's gates ask an API-path result to prove it read a
        page it never opened.
        """
        assert skills_to_exclude([True, False]) == set()

    def test_all_authorized_across_several_stores(self):
        assert skills_to_exclude([True, True, True]) == {BROWSER_SKILL}


class TestStorelessRouting:
    """A planner or orchestrator may READ both skills while any store is
    bound — it writes for bound stores and unbound ones alike — and its
    CALLS are refused elsewhere (tool_call_guards), in every mode."""

    def test_any_store_bound_reads_both(self):
        assert storeless_exclusions(True) == set()

    def test_no_store_bound_keeps_the_api_skill_out(self):
        assert storeless_exclusions(False) == {API_SKILL}

    def test_the_browser_skill_is_never_excluded(self):
        """Either answer keeps the console manual readable."""
        for any_bound in (True, False):
            assert BROWSER_SKILL not in storeless_exclusions(any_bound)


class TestStoreKeys:
    def test_missing_or_broken_json_reads_as_unbound(self):
        assert store_keys(_Store('')) == {}
        assert store_keys(_Store('not json')) == {}

    def test_single_marketplace_needs_no_name(self):
        store = _Store('{"SA": "sk_one"}')
        assert resolve_store_key(store, None) == 'sk_one'

    def test_several_marketplaces_refuse_to_guess(self):
        """Guessing is how one market's spend is filed under another."""
        store = _Store('{"SA": "sk_sa", "AE": "sk_ae"}')
        with pytest.raises(AdsServiceError) as exc:
            resolve_store_key(store, None)
        message = str(exc.value)
        assert 'SA' in message and 'AE' in message

    def test_named_marketplace_selects(self):
        store = _Store('{"SA": "sk_sa", "AE": "sk_ae"}')
        assert resolve_store_key(store, 'ae') == 'sk_ae'

    def test_unknown_marketplace_lists_what_is_authorized(self):
        store = _Store('{"SA": "sk_sa"}')
        with pytest.raises(AdsServiceError) as exc:
            resolve_store_key(store, 'US')
        assert 'SA' in str(exc.value)

    def test_unbound_store_says_where_to_fix_it(self):
        with pytest.raises(AdsServiceError) as exc:
            resolve_store_key(_Store('{}'), None)
        assert 'Settings' in str(exc.value)


class TestRoutingWhenTheStoreCannotBeRead:
    """Never both skills: that would leave the choice of path to the agent."""

    async def test_a_lookup_failure_gives_the_browser_skill_only(
        self, monkeypatch
    ):
        def broken_session():
            raise RuntimeError('database is locked')

        monkeypatch.setattr(manager, 'async_session', broken_session)
        excluded = await manager._ads_skill_exclusions('t-1', no_store=False)
        assert excluded == {API_SKILL}


class _Row:
    """The one row ``_any_store_bound`` asks for (present or absent)."""

    def __init__(self, present: bool):
        self._present = present

    def first(self):
        return ('a-store',) if self._present else None


class _Session:
    """The slice of ``async_session()`` the routing reads."""

    def __init__(self, *, bound: bool):
        self._bound = bound

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def execute(self, _query):
        return _Row(self._bound)


class TestStorelessRoutingInTheManager:
    """The launch-side question for a no-store task: is any store bound?"""

    async def test_a_bound_store_somewhere_reads_both(self, monkeypatch):
        monkeypatch.setattr(
            manager, 'async_session', lambda: _Session(bound=True)
        )
        assert await manager._ads_skill_exclusions('t-2', no_store=True) == (
            set()
        )

    async def test_no_bound_store_keeps_the_api_skill_out(self, monkeypatch):
        monkeypatch.setattr(
            manager, 'async_session', lambda: _Session(bound=False)
        )
        assert await manager._ads_skill_exclusions('t-3', no_store=True) == {
            API_SKILL
        }

    async def test_a_lookup_failure_reads_as_not_bound(self, monkeypatch):
        def broken_session():
            raise RuntimeError('database is locked')

        monkeypatch.setattr(manager, 'async_session', broken_session)
        assert await manager._ads_skill_exclusions('t-4', no_store=True) == {
            API_SKILL
        }
