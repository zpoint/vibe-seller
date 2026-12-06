"""A failed run's category says what actually went wrong.

- A run whose agent never started failed on this machine (the CLI or
  ``uv`` missing, the workspace not preparable): it gets a launch
  category, not ``unhandled_exception``.
- The CLI labels an API error it does not recognise ``unknown`` while
  streaming; the final error text usually says more (observed:
  ``unknown`` over "API Error: 400 … context window exceeds limit").
- Telemetry carries the HTTP status as a number, never the text.
"""

import pytest

from app.errors import (
    LaunchError,
    http_status_from_text,
    launch_error_category,
    terminal_error_category,
)

pytestmark = pytest.mark.unit


def test_a_missing_agent_cli_is_named():
    e = FileNotFoundError(2, 'No such file or directory', 'claude')
    assert launch_error_category(e) == 'launch_cli_missing'


def test_a_missing_uv_is_named():
    e = FileNotFoundError(2, 'No such file or directory', '/usr/local/bin/uv')
    assert launch_error_category(e) == 'launch_uv_missing'


def test_a_typed_launch_error_keeps_its_category():
    assert launch_error_category(LaunchError('venv')) == 'env_prepare_failed'


def test_anything_else_before_launch_is_a_launch_failure():
    assert launch_error_category(PermissionError('denied')) == 'launch_failed'


def test_the_final_text_decides_over_a_generic_label():
    text = 'API Error: 400 invalid params, context window exceeds limit'
    assert terminal_error_category('unknown', text) == 'context_limit'
    assert terminal_error_category('server_error', text) == 'context_limit'


def test_a_specific_label_stands():
    text = 'API Error: 400 context window exceeds limit'
    assert terminal_error_category('rate_limit', text) == 'rate_limit'


def test_a_generic_label_stays_when_the_text_says_nothing_more():
    assert terminal_error_category('unknown', 'something odd') == 'unknown'


def test_http_status_is_read_from_the_cli_line():
    assert http_status_from_text('API Error: 529 overloaded') == 529
    assert http_status_from_text('the page said Error 404') is None
    assert http_status_from_text(None) is None
