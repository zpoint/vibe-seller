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
            r'authentication failed|failed to authenticate'
            r'|invalid.*api.?key|incorrect.*api.?key|unauthorized',
            re.IGNORECASE,
        ),
        'auth_failed',
    ),
    (
        re.compile(
            r'billing|insufficient.?credit|insufficient.?balance'
            r'|insufficient.?quota|credit balance is too low'
            r'|out of credit|usage.?limit|余额不足|欠费',
            re.IGNORECASE,
        ),
        'billing_error',
    ),
    (
        re.compile(r'overloaded|over.?capacity', re.IGNORECASE),
        'overloaded',
    ),
    (
        re.compile(
            r'context.?window|context.?length|prompt is too long'
            r'|maximum context|too many tokens',
            re.IGNORECASE,
        ),
        'context_limit',
    ),
]

# What the CLI reports for an API error it does not recognise. The
# first such event decides a run's category while it streams; when the
# run ends, the final error text usually says more (observed: "unknown"
# over "API Error: 400 … context window exceeds limit"), so
# :func:`terminal_error_category` lets the text decide over these.
_GENERIC_CATEGORIES = frozenset({'unknown', 'server_error'})

_HTTP_STATUS_RE = re.compile(r'API Error:\s*(\d{3})\b')

# HTTP statuses whose meaning is unambiguous whatever the provider's
# body says. Providers word the same condition differently ("Insufficient
# Balance", "insufficient credits", "Your credit balance is too low"),
# so the status decides first for :func:`categorize_error_text`.
_STATUS_CATEGORIES = {
    401: 'auth_failed',
    402: 'billing_error',
    429: 'rate_limit',
    500: 'server_error',
    502: 'server_error',
    503: 'server_error',
    504: 'server_error',
    529: 'overloaded',
}


#: A provider saying the account itself has nothing left.
_SPENT_RE = re.compile(
    r'insufficient.?(credit|balance|quota)|credit balance is too low'
    r'|out of credit|余额不足|欠费',
    re.IGNORECASE,
)


def http_status_from_text(text: str | None) -> int | None:
    """The HTTP status in a CLI ``API Error: <code> …`` line, if any.

    Telemetry sends this number, never the text around it."""
    m = _HTTP_STATUS_RE.search(text or '')
    return int(m.group(1)) if m else None


def categorize_error_text(text: str) -> str | None:
    """Categorize error from raw text using fallback regex patterns.

    Returns a category string or None if no pattern matches.
    """
    if not text:
        return None
    status = http_status_from_text(text)
    # A spent quota or balance also answers 429; waiting does not help.
    if status == 429 and _SPENT_RE.search(text):
        return 'billing_error'
    if status in _STATUS_CATEGORIES:
        return _STATUS_CATEGORIES[status]
    for pattern, category in FALLBACK_PATTERNS:
        if pattern.search(text):
            return category
    return None


# The CLI's result lines for credential failures — captured live
# 2026-12-02, CLI 2.1.334. The not-logged-in shape is one exact line.
# The rejected-key shape EMBEDS the provider's own 401 message
# (captured: "Failed to authenticate. API Error: 401 <provider
# message>"; against api.anthropic.com itself, "API Error: 401
# Invalid API key · Please run /login"), so it is matched by its
# fixed CLI prefixes — safe because callers gate on the CLI's
# STRUCTURED error signals (the event's ``error`` field / the result
# event's ``is_error``) BEFORE consulting this, and a legitimate
# agent answer never carries those signals. An answer that merely
# starts like one ("Not logged in to Seller Central yet — …") is
# never eaten.
NOT_LOGGED_IN_MARKER = 'Not logged in · Please run /login'
_KEY_REJECTION_PREFIXES = (
    'Failed to authenticate. API Error: 401',
    'API Error: 401 Invalid API key',
)

# Category for the not-logged-in marker: "set up AI" is the fix, not
# "check a key" — there may be no key at all.
NOT_LOGGED_IN_CATEGORY = 'claude_not_logged_in'


def is_credential_error_result(text: str | None) -> bool:
    """True for one of the CLI's credential-failure result lines.

    Exact full-line match for the not-logged-in shape; the fixed CLI
    prefixes for the rejected-key shape (the rest of that line is the
    provider's own message). Such a line is not a deliverable: it must
    not become a conversation card or the task's stored result — the
    error banner (keyed by the terminal category) already says what to
    do. The text itself stays captured on the session, where the
    terminal category is decided from it.
    """
    if not text:
        return False
    stripped = text.strip()
    if stripped == NOT_LOGGED_IN_MARKER:
        return True
    return stripped.startswith(_KEY_REJECTION_PREFIXES)


def terminal_error_category(
    current: str | None,
    result_text: str | None,
    *,
    fatal_error: bool = False,
) -> str | None:
    """The category a failed run's error should carry.

    ``current`` is what stream events already derived (e.g.
    ``auth_failed`` from an ``authentication_failed`` error event);
    ``result_text`` is the CLI's final result. The CLI's exact
    not-logged-in result line is the MORE specific diagnosis — no
    usable native Claude credential — so it decides the category
    whether or not an event already set one, unless the run was ended
    by our own credential-rejection stop (``fatal_error``: a key the
    provider really did reject twice, which is "wrong key", not "no
    login"). Otherwise ``current`` stands, and with no category from
    events the text fallback (``categorize_error_text``) decides as
    before. The match is the exact full line — a result that merely
    starts like it is a legitimate answer, not this diagnosis.
    """
    if not fatal_error and (result_text or '').strip() == (
        NOT_LOGGED_IN_MARKER
    ):
        return NOT_LOGGED_IN_CATEGORY
    if current and current not in _GENERIC_CATEGORIES:
        return current
    return categorize_error_text(result_text or '') or current


class LaunchError(RuntimeError):
    """A launch-phase prerequisite could not be prepared at all.

    Raised by the agent-launch path (shared agent venv cannot be
    created — see ``app.workspace.manager``) and caught by the task
    pipeline's error handler, which records ``category`` as the task's
    ``error_category`` so the frontend renders the localized
    ``tasks.error_env_prepare_failed`` sentence. Distinct from a
    stream/agent failure: the model was never contacted."""

    category = 'env_prepare_failed'


def launch_error_category(exc: BaseException) -> str:
    """The category of a run that failed before its agent ever ran.

    The model was never contacted, so the cause is this machine: the
    agent CLI or ``uv`` missing, or the task workspace not preparable.
    A typed :class:`LaunchError` keeps its own category.
    """
    category = getattr(exc, 'category', None)
    if category:
        return category
    if isinstance(exc, FileNotFoundError):
        missing = str(exc.filename or exc).lower()
        if 'claude' in missing:
            return 'launch_cli_missing'
        if re.search(r'(^|[/\\])uv(\.exe)?$', missing) or "'uv'" in str(exc):
            return 'launch_uv_missing'
    return 'launch_failed'
