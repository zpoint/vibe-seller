"""Unit tests for the task-failure category taxonomy (app/errors.py).

``terminal_error_category`` is the single decision the agent stream's
end-of-run block makes: which category does a failed run carry? The
CLI's own "Not logged in" result is the specific diagnosis for a
native-Claude run with no usable credential — it must override the
generic ``auth_failed`` the 401 error event set, EXCEPT when our own
credential-rejection stop ended the run (that shape really is "wrong
key").
"""

import pytest

from app.errors import terminal_error_category

pytestmark = pytest.mark.unit

# The CLI's stable result marker (33 chars, also cited in
# app/ai/profiles.py): its own advice ("run /login") is aimed at
# terminal users, so the category carries our sentence instead.
NOT_LOGGED_IN = 'Not logged in · Please run /login'


def test_marker_overrides_generic_auth_category():
    assert (
        terminal_error_category('auth_failed', NOT_LOGGED_IN)
        == 'claude_not_logged_in'
    )


def test_prose_starting_like_the_marker_is_not_the_diagnosis():
    # An agent answer ("Not logged in to Seller Central yet — …") is a
    # legitimate result, not the CLI's credential-error line: only the
    # exact full line maps to the category.
    assert (
        terminal_error_category(
            'auth_failed', 'Not logged in to Seller Central yet, retry later'
        )
        == 'auth_failed'
    )
    # Prose about an invalid key falls to the legacy text fallback —
    # auth-shaped, yes, but never the not-logged-in category.
    assert (
        terminal_error_category(None, 'Invalid API key for the ERP')
        == 'auth_failed'
    )


def test_marker_does_not_override_credential_rejection_stop():
    # _on_credential_rejected (a key the provider rejected twice) keeps
    # auth_failed: that shape really is "wrong key".
    assert (
        terminal_error_category('auth_failed', NOT_LOGGED_IN, fatal_error=True)
        == 'auth_failed'
    )


def test_events_category_kept_for_other_results():
    assert (
        terminal_error_category('auth_failed', 'Overloaded capacity')
        == 'auth_failed'
    )


def test_no_category_falls_back_to_text_patterns():
    assert terminal_error_category(None, 'rate limit hit') == 'rate_limit'


def test_no_category_and_no_match_stays_none():
    assert terminal_error_category(None, 'a mystery failure') is None


def test_empty_inputs_are_safe():
    assert terminal_error_category(None, None) is None
    assert terminal_error_category('auth_failed', None) == 'auth_failed'
    assert terminal_error_category(None, '') is None
