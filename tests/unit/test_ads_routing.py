"""Which ads skill a task gets.

Decided before the agent sees anything, which is the point: a task that
carried both skills would leave the agent to pick between "drive the
console" and "call the API". (Which of a store's data a call reads is
the ads service's to resolve, from the store the client names.)
"""

import pytest

from app import ads_routing as routing
from app.ads_routing import (
    API_SKILL,
    BROWSER_SKILL,
    skills_to_exclude,
    storeless_exclusions,
)

pytestmark = pytest.mark.unit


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


class TestRoutingWhenTheStoreCannotBeRead:
    """Never both skills: that would leave the choice of path to the agent."""

    async def test_a_lookup_failure_gives_the_browser_skill_only(
        self, monkeypatch
    ):
        def broken_session():
            raise RuntimeError('database is locked')

        monkeypatch.setattr(routing, 'async_session', broken_session)
        excluded = await routing.task_exclusions('t-1', no_store=False)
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


class TestStorelessRoutingAtLaunch:
    """The launch-side question for a no-store task: is any store bound?"""

    async def test_a_bound_store_somewhere_reads_both(self, monkeypatch):
        monkeypatch.setattr(
            routing, 'async_session', lambda: _Session(bound=True)
        )
        assert await routing.task_exclusions('t-2', no_store=True) == set()

    async def test_no_bound_store_keeps_the_api_skill_out(self, monkeypatch):
        monkeypatch.setattr(
            routing, 'async_session', lambda: _Session(bound=False)
        )
        assert await routing.task_exclusions('t-3', no_store=True) == {
            API_SKILL
        }

    async def test_a_lookup_failure_reads_as_not_bound(self, monkeypatch):
        def broken_session():
            raise RuntimeError('database is locked')

        monkeypatch.setattr(routing, 'async_session', broken_session)
        assert await routing.task_exclusions('t-4', no_store=True) == {
            API_SKILL
        }
