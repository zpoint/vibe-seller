"""Reading Ziniao's answers, and the requests sent to it.

Ziniao's local API answers every request with a ``statusCode`` and an
``err`` text; these helpers turn the answers that need a person into
typed failures, and give each request its own ``requestId``.
"""

import uuid

from app.browser.inject.errors import BrowserStartFailed, NeedsHumanLogin

# Ziniao's answers that mean "this account's login asks for a check
# automation cannot pass": login two-step verification (statusCode
# -10003, 「当前登录的账号要求进行二步验证」, 二次验证 in other builds),
# the new-device check (「新终端登录」) and device authentication
# (statusCode -10013, 「需要设备认证」). Matched on these exact phrases,
# never on 验证 alone: Ziniao reuses -10003 for other refusals (WebDriver
# not enabled, wrong company name — see routers/ziniao_accounts.py),
# some of which also say 验证.
_HUMAN_LOGIN_PHRASES = ('二步验证', '二次验证', '新终端登录', '需要设备认证')
_DEVICE_AUTH_STATUS = '-10013'


def with_request_id(data: dict) -> dict:
    """``data`` with a fresh ``requestId``.

    Ziniao asks for a globally unique ``requestId`` on every request, so
    a retry never re-sends the id of the request it retries.
    """
    return {**data, 'requestId': str(uuid.uuid4())}


def answer_status(result: dict | None) -> str:
    return (
        'no answer' if not result else f'statusCode {result.get("statusCode")}'
    )


def leftover_window_failure(result: dict | None) -> BrowserStartFailed:
    """This store's old window is still open and could not be closed."""
    return BrowserStartFailed(
        f"This store's Ziniao window from an earlier run is still open, "
        f'Ziniao cannot take it over (startBrowser answered '
        f'{answer_status(result)}), and it could not be closed automatically. '
        f"Close this store's Ziniao window by hand (or quit Ziniao "
        f'completely), then retry the task. Other stores are unaffected.'
    )


def needs_human_login(result: dict | None) -> NeedsHumanLogin | None:
    """The typed failure when Ziniao's login asks for a check.

    None for every other answer (those stay this module's untyped
    failures, which the start route types generically).
    """
    if not result:
        return None
    err = str(result.get('err') or '').strip()
    status = str(result.get('statusCode'))
    if status != _DEVICE_AUTH_STATUS and not any(
        phrase in err for phrase in _HUMAN_LOGIN_PHRASES
    ):
        return None
    return NeedsHumanLogin(
        f'Ziniao account login asks for a verification step that '
        f'automation cannot pass (statusCode {result.get("statusCode")}): '
        f'{err}'
    )
