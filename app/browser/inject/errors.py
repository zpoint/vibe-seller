"""Typed, actionable errors for inject-driven browser backends.

Each carries a stable ``code`` and a vendor-neutral ``hint`` so the
operator sees exactly what to do (log in vs fix the store vs restart
the client) instead of one generic failure. The classifier in the task
layer surfaces these verbatim.

This taxonomy is shared by every vendor adapter. Product names never
appear here: a vendor that needs product-specific guidance passes its
own message to the constructor (``StoreUnavailable`` carries the
vendor's own error text), and vendor display names / docs anchors come
from the vendor's spec, not from these hints.
"""


class InjectError(RuntimeError):
    """Base for inject-backend failures with an operator-facing code."""

    code = 'INJECT_ERROR'
    hint = ''

    def __init__(self, message: str = ''):
        super().__init__(message or self.hint or self.code)


class ClientNotRunning(InjectError):
    code = 'CLIENT_NOT_RUNNING'
    hint = 'Start the browser client, or check its install path.'


class LoginRequired(InjectError):
    """The client is logged out and could not be logged in.

    The vendor's own auto-login with stored credentials (when it has
    them) has already run inside the browser layer; this is what is
    left when it did not take. A step only a person can pass (2FA,
    device approval) is :class:`NeedsHumanLogin` instead.
    """

    code = 'LOGIN_REQUIRED'
    hint = 'Log into the client on this machine, then retry / refresh.'


class AccountMismatch(InjectError):
    """The client is logged into a different account than the saved one.

    Never resolved automatically: logging someone out of their session
    is the operator's decision. The constructor message names the
    account (the vendor adapter fills in what the client reports).
    """

    code = 'ACCOUNT_MISMATCH'
    hint = (
        'The client is logged into a different account than the saved '
        'credentials. Log out in the client, or re-save the matching '
        'credentials, then retry.'
    )


class ApiNotEnabled(InjectError):
    """The client ships a local API but it is switched off.

    The #1 support case for vendors that gate their local API behind a
    client setting (most vendors ship it disabled by default).
    """

    code = 'API_NOT_ENABLED'
    hint = (
        'The local API of the client is switched off. Enable it in '
        'its settings (look for API / 自动化 / local API), then retry.'
    )


class PlanRequired(InjectError):
    """The client's local API requires a paid plan."""

    code = 'PLAN_REQUIRED'
    hint = (
        'The local API of the client requires a paid plan. Upgrade '
        'the account (or pick a plan that includes API access), then '
        'retry.'
    )


class StoreNotFound(InjectError):
    code = 'STORE_NOT_FOUND'
    hint = 'Check the store name, or that it is visible to this login.'


class StoreUnavailable(InjectError):
    """The store exists for this login but cannot be opened.

    Carries the vendor's own message in the constructor (e.g. no device
    bound to the store, the store is expired/disabled in the vendor
    client). The vendor adapter appends its product-specific fix hint;
    the class stays vendor-neutral.
    """

    code = 'STORE_UNAVAILABLE'
    hint = 'The store exists but cannot be opened; the message says why.'


class UnsupportedKernel(InjectError):
    """The env runs a non-Chromium kernel the backend cannot drive.

    Firefox-kernel envs expose no CDP endpoint, so they cannot be
    driven by the inject engine. The surfaced text carries this
    class's stable ``code`` (see ``__str__``) so the UI can link the
    docs section for it by token, not by translatable prose.
    """

    code = 'UNSUPPORTED_KERNEL'
    hint = (
        'This store does not use a Chrome (Chromium) kernel; switch '
        'its kernel to Chrome in the client. See the browsers guide.'
    )

    def __str__(self) -> str:
        # The task-error text is what the UI matches docs links
        # against; prose is vendor-supplied and translated, so the
        # stable taxonomy CODE rides along instead. Only this class
        # carries the token — existing errors read exactly as before.
        return f'[{self.code}] {super().__str__()}'


class CdpUnreachable(InjectError):
    code = 'CDP_UNREACHABLE'
    hint = 'Retry; if it persists the client version may need adapting.'


class UnsupportedPlatform(InjectError):
    code = 'UNSUPPORTED_PLATFORM'
    hint = 'This backend is Windows-only (incl. WSL on Windows).'


class NeedsHumanLogin(InjectError):
    """The client's account login asks for a check automation can't pass.

    Login two-step verification, a new-device check or device
    authentication: no stored credential, no retry and no manual
    sign-in in between gets an automated start through it (a person
    signing in and verifying by hand was tried; the next automated
    start was refused the same way). The account's admin turns the
    check off for that account. Raised once, by the backend that saw
    the vendor's answer; the vendor's own words ride in the message.
    """

    code = 'NEEDS_HUMAN_LOGIN'
    hint = (
        "The browser client account's login asks for a verification "
        'step (two-step verification / new device) that automation '
        "cannot pass. The account's admin must turn that check off for "
        'this account; then retry the task.'
    )


class BrowserStartFailed(InjectError):
    """A start failure the vendor gave no finer type for.

    The browser layer's own recovery (per-store stop + retry, client
    relaunch, bounded busy waits) has already run and given up; the
    message carries what it last saw. Typed so the agent never reads a
    bare ``HTTP 500`` it could improvise around.
    """

    code = 'BROWSER_START_FAILED'
    hint = (
        'The store browser could not be started; the message says why. '
        'Fix it on this machine, then retry the task.'
    )


class BrowserBusy(InjectError):
    """Another launch held the store's browser for every bounded wait.

    Only ever raised for the caller's LAST attempt: before that, busy
    is the wrapper's in-layer retry (503), not a failure.
    """

    code = 'BROWSER_BUSY'
    hint = (
        'Another browser launch (or the client starting up) kept the '
        'store busy for the whole wait. Retry the task in a minute; if '
        'it keeps happening, restart the browser client.'
    )


# ── Terminality policy (consumed by the task layer) ────────────────
#
# A store-browser start the browser layer gave up on ENDS the task:
# the server records the typed code and message on the task, stops
# the agent and ends the task FAILED, so the failure card and its docs
# link render and the agent never gets a turn to work around a
# browser it does not have (incident 97db66d2: a bare HTTP 500 made
# an agent SSH into a production machine; an untyped 2FA refusal made
# one sleep-retry, swap to another browser session and run
# diagnostics).
#
# Recovery stays INSIDE the browser layer, bounded, exactly as before:
# per-store stop + retry, client relaunch, the wrapper's busy re-POSTs
# and its ONE retry of a TRANSIENT code. Only the caller's LAST
# attempt turns a transient or busy answer into the end of the task.
TRANSIENT_CODES = frozenset({
    'CLIENT_NOT_RUNNING',
    'CDP_UNREACHABLE',
})


def is_terminal(exc: 'InjectError', *, final: bool = False) -> bool:
    """Does this start failure end the task?

    Every failure does, except a TRANSIENT code on an attempt the
    caller will still retry (``final`` False) — the client may just be
    coming up. ``final`` is the wrapper's word that this was its last
    attempt.
    """
    if exc.code in TRANSIENT_CODES:
        return final
    return True
