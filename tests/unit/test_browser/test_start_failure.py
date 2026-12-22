"""The terminal-browser-start-failure contract's policy layer.

What decides whether a failed store-browser start ends the task
(``app/browser/inject/errors.py``) and what the task layer records /
answers (``app/browser/start_failure.py``). The wrapper's own line and
retry are executed for real in ``test_wrapper_start_failure.py``; the
route → task transition against a live app is
``tests/workflow/test_wf_browser_start_failure.py``.
"""

import pytest

from app.browser.inject.errors import (
    TRANSIENT_CODES,
    AccountMismatch,
    ApiNotEnabled,
    BrowserBusy,
    BrowserStartFailed,
    CdpUnreachable,
    ClientNotRunning,
    InjectError,
    LoginRequired,
    NeedsHumanLogin,
    PlanRequired,
    StoreNotFound,
    StoreUnavailable,
    UnsupportedKernel,
    is_terminal,
)
from app.browser.start_failure import (
    category_for,
    error_body,
    typed_error_text,
)

pytestmark = pytest.mark.unit

# Every start failure ends the task once the browser layer gave up:
# the task ends FAILED and the agent stops (only a person can fix it).
TERMINAL = [
    UnsupportedKernel('kernel reports Firefox'),
    StoreUnavailable('no device bound'),
    StoreNotFound('missing'),
    PlanRequired('api needs a plan'),
    ApiNotEnabled('api off'),
    AccountMismatch('different account'),
    LoginRequired('stayed logged out'),
    NeedsHumanLogin('needs 2FA'),
    BrowserStartFailed('client refused'),
    BrowserBusy('lock held'),
    InjectError('mystery failure'),
]

# TRANSIENT: in-layer, one wrapper retry; terminal only on the final
# attempt.
TRANSIENT = [ClientNotRunning(), CdpUnreachable('no answer')]


class TestIsTerminal:
    @pytest.mark.parametrize('exc', TERMINAL, ids=lambda e: e.code)
    def test_every_non_transient_failure_is_terminal(self, exc):
        assert is_terminal(exc)
        assert is_terminal(exc, final=True)

    @pytest.mark.parametrize('exc', TRANSIENT, ids=lambda e: e.code)
    def test_transient_codes_wait_for_the_final_attempt(self, exc):
        assert not is_terminal(exc)
        assert is_terminal(exc, final=True)

    def test_transient_code_set_matches_the_contract(self):
        assert TRANSIENT_CODES == frozenset(exc.code for exc in TRANSIENT)


class TestTaskLayerShapes:
    def test_error_body_carries_code_message_hint(self):
        exc = UnsupportedKernel('this kernel reports Firefox/100')
        body = error_body(exc)
        assert body['code'] == 'UNSUPPORTED_KERNEL'
        assert 'Firefox/100' in body['message']
        assert body['hint']  # the operator-facing hint always present

    def test_typed_error_text_prefixes_the_code(self):
        assert (
            typed_error_text(StoreNotFound('gone')) == '[STORE_NOT_FOUND] gone'
        )

    def test_typed_error_text_never_double_prefixes(self):
        # UnsupportedKernel prefixes its own code in __str__ (what the
        # UI's docs mapping keys on) — the task layer must not wrap it
        # again.
        text = typed_error_text(UnsupportedKernel('kernel is Firefox'))
        assert text.count('[UNSUPPORTED_KERNEL]') == 1
        assert text.startswith('[UNSUPPORTED_KERNEL]')

    def test_category_is_the_snake_cased_code(self):
        assert category_for(UnsupportedKernel()) == 'unsupported_kernel'
        assert category_for(AccountMismatch()) == 'account_mismatch'


class TestNewCodes:
    def test_needs_human_login_shape(self):
        exc = NeedsHumanLogin('account asks for 2FA')
        assert category_for(exc) == 'needs_human_login'
        assert typed_error_text(exc) == (
            '[NEEDS_HUMAN_LOGIN] account asks for 2FA'
        )
        assert error_body(exc)['hint']

    def test_untyped_failure_category(self):
        assert category_for(BrowserStartFailed('x')) == 'browser_start_failed'
        assert category_for(BrowserBusy('x')) == 'browser_busy'
