"""Ziniao's login-check refusals are typed NEEDS_HUMAN_LOGIN.

Ziniao answers ``startBrowser`` with statusCode -10003 and
「当前登录的账号要求进行二步验证」 while the account waits for a
second-factor check. That used to leave the backend as a bare
RuntimeError, which the start route answered as an untyped 500 the
agent improvised around. The per-store stopBrowser + retry still runs
first (in-layer recovery, unchanged); what it gives up with is typed.
"""

from unittest import mock

import pytest

from app.browser import ziniao as zmod
from app.browser.inject.errors import NeedsHumanLogin
from app.browser.ziniao import ZiniaoBackend, needs_human_login

pytestmark = pytest.mark.unit

_2FA = {
    'action': 'startBrowser',
    'statusCode': -10003,
    'err': '当前登录的账号要求进行二步验证',
}


class TestClassifier:
    def test_two_step_verification_is_needs_human_login(self):
        exc = needs_human_login(_2FA)
        assert isinstance(exc, NeedsHumanLogin)
        assert exc.code == 'NEEDS_HUMAN_LOGIN'
        assert '二步验证' in str(exc)

    @pytest.mark.parametrize(
        'result',
        [
            {'statusCode': -10003, 'err': '当前登录的账号要求进行二次验证'},
            {'statusCode': -10003, 'err': '系统检测到您在新终端登录'},
            {'statusCode': -10013, 'err': '需要设备认证'},
            # The status alone says device authentication, whatever
            # the text.
            {'statusCode': '-10013', 'err': ''},
        ],
    )
    def test_other_login_checks(self, result):
        assert needs_human_login(result)

    @pytest.mark.parametrize(
        'result',
        [
            None,
            {'statusCode': -10003, 'err': '未开通WebDriver权限'},
            # -10003 refusals that say 验证 without naming the login
            # check: not a person's job, so not this card.
            {'statusCode': -10003, 'err': '账号或密码验证失败'},
            {'statusCode': -10003, 'err': '公司名称验证失败'},
            {'statusCode': -1, 'message': 'browser already running'},
        ],
    )
    def test_other_refusals_are_not(self, result):
        # -10003 is reused for unrelated refusals: those stay untyped
        # here (the start route types them BROWSER_START_FAILED).
        assert needs_human_login(result) is None


async def test_start_raises_typed_after_the_in_layer_retry(tmp_path):
    calls = []

    async def connect(port, data, timeout):
        calls.append(data['action'])
        if data['action'] == 'stopBrowser':
            return {'statusCode': '0'}, '127.0.0.1'
        return dict(_2FA), '127.0.0.1'

    cfg = {
        'company': 'fake-company',
        'username': 'fake-user',
        'password': 'fake-password',
        'socket_port': 16851,
        'browser_oauth': 'fake-oauth',
        'proxy_port': 9222,
        'store_slug': 'fake-store',
    }
    with (
        mock.patch.object(zmod, 'update_ziniao_core', new=mock.AsyncMock()),
        mock.patch.object(
            zmod, 'try_connect_ziniao', new=mock.AsyncMock(side_effect=connect)
        ),
        mock.patch.object(ZiniaoBackend, 'stop', new=mock.AsyncMock()),
    ):
        with pytest.raises(NeedsHumanLogin) as ei:
            await ZiniaoBackend().start(cfg)
    assert ei.value.code == 'NEEDS_HUMAN_LOGIN'
    # The per-store recovery ran first, unchanged: start, stop, start.
    assert calls == ['startBrowser', 'stopBrowser', 'startBrowser']
    # Credentials never ride the error text.
    assert 'fake-password' not in str(ei.value)
