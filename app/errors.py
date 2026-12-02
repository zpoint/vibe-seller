"""Error category constants for task failures."""

import re

# Claude Code stream-json error types → our categories.
# Keys are the raw `error` strings from assistant/system events.
STREAM_ERROR_MAP = {
    'rate_limit': 'rate_limit',
    'authentication_failed': 'auth_failed',
    'billing_error': 'billing_error',
    'invalid_request': 'invalid_request',
    'server_error': 'server_error',
    'max_output_tokens': 'max_tokens',
    'overloaded': 'overloaded',
    'unknown': 'unknown',
}

# Fallback regex patterns — last resort when no structured error
# is available from stream-json events.
# Each tuple: (compiled_regex, category)
FALLBACK_PATTERNS = [
    (
        re.compile(r'rate.?limit|too many request', re.IGNORECASE),
        'rate_limit',
    ),
    (
        re.compile(
            r'authentication failed|invalid.*api.?key|unauthorized',
            re.IGNORECASE,
        ),
        'auth_failed',
    ),
    (
        re.compile(
            r'billing|insufficient.?credit|usage.?limit',
            re.IGNORECASE,
        ),
        'billing_error',
    ),
    (
        re.compile(r'overloaded|over.?capacity', re.IGNORECASE),
        'overloaded',
    ),
]


def categorize_error_text(text: str) -> str | None:
    """Categorize error from raw text using fallback regex patterns.

    Returns a category string or None if no pattern matches.
    """
    if not text:
        return None
    for pattern, category in FALLBACK_PATTERNS:
        if pattern.search(text):
            return category
    return None


# The CLI's stable result marker when a native-Claude run had no usable
# credential at all (no login, and the profile/env key was rejected or
# absent). Its own advice ("Please run /login") is aimed at terminal
# users and makes no sense inside the app, so this marker maps to our
# own category and sentence instead of the generic auth failure.
NOT_LOGGED_IN_MARKER = 'Not logged in'

# Category for the marker above: "set up AI" is the fix, not "check a
# key" — there may be no key at all.
NOT_LOGGED_IN_CATEGORY = 'claude_not_logged_in'


def terminal_error_category(
    current: str | None,
    result_text: str | None,
    *,
    fatal_error: bool = False,
) -> str | None:
    """The category a failed run's error should carry.

    ``current`` is what stream events already derived (e.g.
    ``auth_failed`` from an ``authentication_failed`` error event);
    ``result_text`` is the CLI's final result. The not-logged-in marker
    in the result is the MORE specific diagnosis — no usable native
    Claude credential — so it overrides the generic category, unless
    the run was ended by our own credential-rejection stop
    (``fatal_error``: a key the provider really did reject twice, which
    is "wrong key", not "no login"). With no category from events, the
    text fallback (``categorize_error_text``) decides as before.
    """
    if current:
        if not fatal_error and (result_text or '').startswith(
            NOT_LOGGED_IN_MARKER
        ):
            return NOT_LOGGED_IN_CATEGORY
        return current
    return categorize_error_text(result_text or '')
