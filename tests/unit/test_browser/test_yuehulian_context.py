"""Yuehulian is routed through the anti-detect prompt path (like ziniao),
but the ziniao-SBP-specific credential/OTP auto-fill is NOT applied — a
yuehulian store env is cookie-persisted, so telling the agent to wait for
auto-fill would be wrong. Each assertion pairs with a twist.
"""

import pytest

from app.browser.base import is_antidetect
from app.models.store import Store
from app.task_runner_context import build_store_context

pytestmark = pytest.mark.unit


def test_is_antidetect_covers_ziniao_and_yuehulian_only():
    assert is_antidetect('ziniao')
    assert is_antidetect('yuehulian')
    assert not is_antidetect('chrome')
    assert not is_antidetect('winchrome')
    assert not is_antidetect('web')


def _store(backend: str) -> Store:
    return Store(
        id='store-1',
        name='Alpha',
        slug='alpha',
        browser_backend=backend,
        browser_config='{}',
        platforms='["amazon"]',
        countries='["US"]',
        browser_oauth=None,
    )


def test_yuehulian_gets_antidetect_dual_browser_context():
    ctx = build_store_context(_store('yuehulian'))
    assert '## BROWSER' in ctx
    assert '## Browser Routing Rules' in ctx
    assert (
        'browser-use --session alpha-aux' in ctx or '--session alpha-aux' in ctx
    )


def test_yuehulian_omits_ziniao_autofill():
    # Auto-fill is ziniao SBP-specific; yuehulian envs are cookie-persisted.
    ctx = build_store_context(_store('yuehulian'))
    assert 'ziniao-browser.md' not in ctx


def test_ziniao_twist_still_has_autofill_and_dual_browser():
    ctx = build_store_context(_store('ziniao'))
    assert 'ziniao-browser.md' in ctx
    assert '## Browser Routing Rules' in ctx


def test_chrome_twist_is_not_antidetect():
    ctx = build_store_context(_store('chrome'))
    assert '## Browser Routing Rules' not in ctx
    assert 'ziniao-browser.md' not in ctx
