"""Unit tests for the web-access poll's answer encoding."""

import pytest

from app.routers.web_access_poll import (
    ANSWER_NO,
    ANSWER_YES_NOT_WILLING,
    ANSWER_YES_UNKNOWN,
    ANSWER_YES_WILLING,
    canonical_answer,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ('wants', 'pay', 'expected'),
    [
        (False, None, ANSWER_NO),
        (False, True, ANSWER_NO),
        (False, False, ANSWER_NO),
        (True, True, ANSWER_YES_WILLING),
        (True, False, ANSWER_YES_NOT_WILLING),
        (True, None, ANSWER_YES_UNKNOWN),
    ],
)
def test_canonical_answer(wants, pay, expected):
    assert canonical_answer(wants, pay) == expected
