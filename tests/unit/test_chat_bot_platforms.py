"""Unit tests for the chat-bot platform registry.

Covers, per platform:
- detect_platform: accepts the 6 real host shapes, rejects every URL
  trick (cleartext, look-alike hosts, query-string mentions, userinfo,
  odd ports, wrong paths).
- DingTalk and Feishu signing against an INDEPENDENT reference
  implementation written from the official formulas inside this file —
  never by calling the code under test — plus a guard that the two
  algorithms produce different values for the same input.
- Payload shapes per platform x msgtype via httpx.MockTransport,
  DingTalk title derivation, Slack escaping, Slack's plain-text `ok`
  vs `invalid_payload`, Feishu `code` vs `StatusCode`.
- The size pre-check failing BEFORE any network call.
- The secret-leak guard: a transport error must not echo the URL, the
  token, or the signing secret.
- Each platform's own security settings (options + whether one is
  required) and the single rule that resolves them
  (``resolve_security``) — DingTalk owes at least one, Feishu owes
  none, WeCom/Slack offer nothing.
"""

import base64
import hashlib
import hmac
import json
from urllib.parse import parse_qs, quote_plus, unquote_plus, urlsplit

import httpx
import pytest

from app.notifiers import dingtalk, feishu, slack, wecom
import app.notifiers.base as base_mod
from app.notifiers.base import (
    PLATFORMS,
    SECURITY_LABELS,
    Platform,
    detect_platform,
    ensure_keyword,
    join_security_mode,
    mask_webhook_url,
    platform_for_url,
    resolve_security,
    split_security_mode,
)

pytestmark = pytest.mark.unit

WECOM_URL = 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abcdefgh1234'
DINGTALK_URL = 'https://oapi.dingtalk.com/robot/send?access_token=tok1234abcd'
FEISHU_URL = 'https://open.feishu.cn/open-apis/bot/v2/hook/hook-tok-9876'
LARK_URL = 'https://open.larksuite.com/open-apis/bot/v2/hook/hook-tok-9876'
SLACK_URL = 'https://hooks.slack.com/services/T000/B000/xxxxxxxxxxxx'
SLACK_GOV_URL = 'https://hooks.slack-gov.com/services/T000/B000/xxxx9876abcd'


# ── detect_platform ─────────────────────────────────


class TestDetectPlatform:
    def test_accepts_six_real_host_shapes(self):
        assert detect_platform(WECOM_URL) == 'wecom'
        assert detect_platform(DINGTALK_URL) == 'dingtalk'
        assert detect_platform(FEISHU_URL) == 'feishu'
        assert detect_platform(LARK_URL) == 'feishu'
        assert detect_platform(SLACK_URL) == 'slack'
        assert detect_platform(SLACK_GOV_URL) == 'slack'

    def test_https_default_port_443_is_accepted(self):
        assert (
            detect_platform(
                'https://oapi.dingtalk.com:443/robot/send?access_token=x'
            )
            == 'dingtalk'
        )

    def test_rejects_cleartext_to_real_host(self):
        assert (
            detect_platform(
                'http://oapi.dingtalk.com/robot/send?access_token=x'
            )
            is None
        )
        assert detect_platform('http://hooks.slack.com/services/T/B/x') is None

    def test_rejects_lookalike_subdomain(self):
        assert (
            detect_platform(
                'https://oapi.dingtalk.com.evil.com/robot/send?access_token=x'
            )
            is None
        )
        assert (
            detect_platform(
                'https://evil-qyapi.weixin.qq.com/cgi-bin/webhook/send?key=x'
            )
            is None
        )

    def test_rejects_platform_host_in_query_only(self):
        assert detect_platform('https://evil.com/?u=oapi.dingtalk.com') is None
        assert (
            detect_platform(
                'https://evil.com/redirect?to=https%3A%2F%2Fhooks.slack.com'
            )
            is None
        )

    def test_rejects_userinfo_tricks(self):
        # The real host is evil.com; the platform host is only the
        # username.
        assert (
            detect_platform(
                'https://oapi.dingtalk.com@evil.com/robot/send?access_token=x'
            )
            is None
        )
        assert (
            detect_platform(
                'https://hooks.slack.com:secret@evil.com/services/T/B/x'
            )
            is None
        )

    def test_rejects_non_default_port(self):
        assert (
            detect_platform(
                'https://oapi.dingtalk.com:8443/robot/send?access_token=x'
            )
            is None
        )

    def test_rejects_wrong_path_on_right_host(self):
        assert detect_platform('https://oapi.dingtalk.com/other') is None
        assert detect_platform('https://qyapi.weixin.qq.com/evil') is None

    def test_rejects_garbage(self):
        assert detect_platform('') is None
        assert detect_platform('not a url') is None
        assert detect_platform('ftp://oapi.dingtalk.com/robot/send') is None
        assert detect_platform('https://evil.com') is None

    def test_loopback_rejected_without_the_flag(self, monkeypatch):
        """Production never accepts loopback webhook URLs.

        A webhook secret may only ever go to a real platform host over
        https; loopback (plain http included) is a test-only hatch
        behind VIBE_ALLOW_LOOPBACK_WEBHOOKS, OFF by default.
        """
        monkeypatch.delenv('VIBE_ALLOW_LOOPBACK_WEBHOOKS', raising=False)
        assert (
            detect_platform(
                'http://127.0.0.1:9999/cgi-bin/webhook/send?key=stub'
            )
            is None
        )
        assert detect_platform('http://localhost/cgi-bin/webhook/send') is None
        assert (
            detect_platform('http://[::1]:9999/cgi-bin/webhook/send?key=x')
            is None
        )
        # https loopback is not a platform host either.
        assert (
            detect_platform('https://127.0.0.1:9999/cgi-bin/webhook/send')
            is None
        )

    def test_loopback_allowed_only_with_the_flag(self, monkeypatch):
        """With the flag, a STRICT loopback check applies.

        The host must BE a loopback address (ipaddress) or the exact
        name `localhost` — never a string prefix. `127.evil.com` and
        `127.0.0.1.nip.io` both start with "127." and both resolve to
        arbitrary internet hosts; accepting them would post the
        webhook secret in cleartext to an attacker-chosen machine.
        """
        monkeypatch.setenv('VIBE_ALLOW_LOOPBACK_WEBHOOKS', '1')

        # Real loopback addresses — 127.0.0.0/8, ::1, localhost.
        assert (
            detect_platform(
                'http://127.0.0.1:9999/cgi-bin/webhook/send?key=stub'
            )
            == 'wecom'
        )
        assert (
            detect_platform(
                'http://127.44.0.9:9999/cgi-bin/webhook/send?key=stub'
            )
            == 'wecom'
        )
        assert (
            detect_platform('http://localhost:9999/robot/send?access_token=s')
            == 'dingtalk'
        )
        assert (
            detect_platform('http://[::1]:9999/cgi-bin/webhook/send?key=x')
            == 'wecom'
        )
        # A loopback URL with an unknown path is still rejected.
        assert detect_platform('http://127.0.0.1:9999/nope') is None

        # Look-alike names that merely START with a loopback prefix.
        assert (
            detect_platform('http://127.evil.com/cgi-bin/webhook/send?key=x')
            is None
        )
        assert (
            detect_platform(
                'http://127.0.0.1.nip.io/cgi-bin/webhook/send?key=x'
            )
            is None
        )
        assert (
            detect_platform(
                'http://localhost.evil.com/cgi-bin/webhook/send?key=x'
            )
            is None
        )
        # And loopback does not open the door to other hosts.
        assert detect_platform('http://10.0.0.5:9999/robot/send') is None

    def test_platform_for_url_returns_spec(self):
        plat = platform_for_url(SLACK_URL)
        assert plat is not None
        assert plat.name == 'slack'
        assert plat.uses_secret is False


# ── Signing (independent reference implementations) ─


def _reference_dingtalk_sign(secret: str, timestamp: str) -> str:
    """Reference written from DingTalk's documented formula.

    key = secret, message = "<ts>\\n<secret>", HMAC-SHA256, base64,
    then URL-encode.
    """
    string_to_sign = f'{timestamp}\n{secret}'
    digest = hmac.new(
        secret.encode(), string_to_sign.encode(), hashlib.sha256
    ).digest()
    return quote_plus(base64.b64encode(digest))


def _reference_feishu_sign(secret: str, timestamp: str) -> str:
    """Reference written from Feishu's documented formula.

    key = "<ts>\\n<secret>", message = b"", HMAC-SHA256, base64, NOT
    URL-encoded.
    """
    string_to_sign = f'{timestamp}\n{secret}'
    digest = hmac.new(string_to_sign.encode(), b'', hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


class TestDingTalkSign:
    def test_matches_reference(self):
        assert dingtalk.sign('SECtest', '1700000000000') == (
            _reference_dingtalk_sign('SECtest', '1700000000000')
        )

    def test_sign_is_url_encoded_and_lands_in_query(self):
        url = dingtalk.signed_url(DINGTALK_URL, 'SECtest', '1700000000000')
        raw_query = urlsplit(url).query
        assert 'timestamp=1700000000000' in raw_query
        # The sign value is URL-ENCODED into the query string — compare
        # against the raw query (parse_qs would unquote it back).
        sign_value = dingtalk.sign('SECtest', '1700000000000')
        assert f'sign={sign_value}' in raw_query
        # And it is a percent-encoded form of the base64 digest.
        decoded = unquote_plus(sign_value)
        assert (
            decoded
            == base64.b64encode(
                hmac.new(
                    b'SECtest', b'1700000000000\nSECtest', hashlib.sha256
                ).digest()
            ).decode()
        )

    def test_unsigned_when_no_secret(self):
        assert dingtalk.signed_url(DINGTALK_URL, None) == DINGTALK_URL
        assert dingtalk.signed_url(DINGTALK_URL, '') == DINGTALK_URL

    def test_different_timestamps_different_signs(self):
        assert dingtalk.sign('SECtest', '1700000000000') != (
            dingtalk.sign('SECtest', '1700000000001')
        )


class TestFeishuSign:
    def test_matches_reference(self):
        assert feishu.sign('SECtest', '1700000000') == (
            _reference_feishu_sign('SECtest', '1700000000')
        )

    def test_sign_lands_in_body_not_url(self):
        payload = feishu.build_payload('hello', 'text', 'SECtest', '1700000000')
        assert payload['timestamp'] == '1700000000'
        assert payload['sign'] == _reference_feishu_sign(
            'SECtest', '1700000000'
        )
        # NOT in the URL: the sender posts to the bare webhook URL.
        assert 'sign' not in FEISHU_URL
        assert 'timestamp' not in FEISHU_URL

    def test_unsigned_when_no_secret(self):
        payload = feishu.build_payload('hello', 'text', None)
        assert 'sign' not in payload
        assert 'timestamp' not in payload

    def test_algorithms_differ_for_same_input(self):
        """Guard against someone "unifying" the two signing schemes.

        DingTalk signs milliseconds with the secret as key; Feishu signs
        seconds with "<ts>\\n<secret>" as key and an empty message.
        For any fixed (ts, secret) pair the outputs must differ.
        """
        assert dingtalk.sign('SECtest', '1700000000000') != feishu.sign(
            'SECtest', '1700000000000'
        )
        assert _reference_dingtalk_sign('SECtest', '1700000000000') != (
            _reference_feishu_sign('SECtest', '1700000000000')
        )


# ── Payload shapes via mock transport ───────────────


def _transport(handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


def _capture(captured: list, response_json=None, status=200, text=None):
    """Build a MockTransport handler that records the request."""

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if text is not None:
            return httpx.Response(status, text=text)
        return httpx.Response(status, json=response_json or {})

    return handler


def _patch_transport(monkeypatch, transport):
    """Route base.post through the mock transport."""

    async def _fake_post(url, **kwargs):
        client = httpx.AsyncClient(transport=transport, timeout=10)
        try:
            resp = await client.post(
                url,
                json=kwargs.get('json_payload'),
                content=kwargs.get('content'),
                headers=kwargs.get('headers'),
            )
            return resp, ''
        finally:
            await client.aclose()

    monkeypatch.setattr('app.notifiers.base.post', _fake_post)


class TestWecomPayloads:
    async def test_text_shape(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch, _transport(_capture(captured, {'errcode': 0}))
        )
        ok, msg = await wecom.send_message(WECOM_URL, None, 'hi')
        assert ok is True
        body = json.loads(captured[0].read())
        assert body == {'msgtype': 'text', 'text': {'content': 'hi'}}

    async def test_markdown_shape(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch, _transport(_capture(captured, {'errcode': 0}))
        )
        ok, _ = await wecom.send_message(
            WECOM_URL, None, '# h', msgtype='markdown'
        )
        assert ok is True
        body = json.loads(captured[0].read())
        assert body == {
            'msgtype': 'markdown',
            'markdown': {'content': '# h'},
        }

    async def test_errcode_error_surfaced(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(
                _capture(captured, {'errcode': 93000, 'errmsg': 'invalid url'})
            ),
        )
        ok, msg = await wecom.send_message(WECOM_URL, None, 'hi')
        assert ok is False
        assert 'invalid url' in msg


class TestWecomFileSend:
    """``send_file_webhook`` must post to the CONFIGURED webhook URL.

    The upload and the send share the webhook credential: the endpoints
    are derived from the stored URL's origin, never hard-coded to the
    production host. A bot pointed anywhere else (the loopback e2e
    stub, a future mirror) must see BOTH requests — rebuilding the
    production URL from ``key=`` would post the webhook secret to a
    host the user did not choose.
    """

    def _patch_client(self, monkeypatch, captured):
        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            if 'upload_media' in request.url.path:
                return httpx.Response(
                    200,
                    json={
                        'errcode': 0,
                        'errmsg': 'ok',
                        'type': 'file',
                        'media_id': 'MEDIA1',
                        'created_at': '1700000000',
                    },
                )
            return httpx.Response(200, json={'errcode': 0, 'errmsg': 'ok'})

        transport = httpx.MockTransport(handler)
        real = httpx.AsyncClient

        def factory(*args, **kwargs):
            return real(transport=transport, timeout=10)

        monkeypatch.setattr('app.notifiers.wecom.httpx', httpx)
        monkeypatch.setattr(httpx, 'AsyncClient', factory)

    async def test_upload_and_send_use_configured_origin(
        self, monkeypatch, tmp_path
    ):
        captured = []
        self._patch_client(monkeypatch, captured)
        f = tmp_path / 'report.txt'
        f.write_text('hello file\n', encoding='utf-8')
        url = 'http://localhost:17892/cgi-bin/webhook/send?key=okkey'

        ok, msg = await wecom.send_file_webhook(url, str(f))

        assert (ok, msg) == (True, '')
        assert len(captured) == 2
        upload, send = captured
        assert str(upload.url) == (
            'http://localhost:17892/cgi-bin/webhook/upload_media'
            '?key=okkey&type=file'
        )
        assert str(send.url) == url
        body = send.read().decode()
        assert json.loads(body) == {
            'msgtype': 'file',
            'file': {'media_id': 'MEDIA1'},
        }

    async def test_missing_key_is_refused(self):
        ok, msg = await wecom.send_file_webhook(
            'http://localhost:17892/cgi-bin/webhook/send', 'x'
        )
        assert ok is False
        assert 'key=' in msg


class TestDingtalkPayloads:
    async def test_text_shape(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch, _transport(_capture(captured, {'errcode': 0}))
        )
        ok, _ = await dingtalk.send_message(DINGTALK_URL, None, 'hi')
        assert ok is True
        body = json.loads(captured[0].read())
        assert body == {'msgtype': 'text', 'text': {'content': 'hi'}}

    async def test_markdown_requires_title(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch, _transport(_capture(captured, {'errcode': 0}))
        )
        content = '## Daily report\n- item'
        ok, _ = await dingtalk.send_message(
            DINGTALK_URL, None, content, msgtype='markdown'
        )
        assert ok is True
        body = json.loads(captured[0].read())
        assert body['markdown']['title'] == 'Daily report'
        assert body['markdown']['text'] == content

    async def test_secret_signs_the_query(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch, _transport(_capture(captured, {'errcode': 0}))
        )
        ok, _ = await dingtalk.send_message(DINGTALK_URL, 'SECtest', 'hi')
        assert ok is True
        query = parse_qs(urlsplit(str(captured[0].url)).query)
        assert 'timestamp' in query
        assert 'sign' in query
        assert query['access_token'] == ['tok1234abcd']

    async def test_security_error_surfaces_errmsg(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(
                _capture(
                    captured,
                    {
                        'errcode': 310000,
                        'errmsg': 'sign not match... keyword not in content',
                    },
                )
            ),
        )
        ok, msg = await dingtalk.send_message(DINGTALK_URL, 'SECtest', 'hi')
        assert ok is False
        assert 'sign not match' in msg

    async def test_http_400_surfaces_json_body(self, monkeypatch):
        """A 4xx whose body is JSON carries the platform's own error —
        surface that, not a bare status line."""
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(
                _capture(
                    captured,
                    status=400,
                    response_json={
                        'errcode': 310000,
                        'errmsg': 'ip address not in whitelist',
                    },
                )
            ),
        )
        ok, msg = await dingtalk.send_message(DINGTALK_URL, None, 'hi')
        assert ok is False
        assert 'whitelist' in msg

    async def test_http_500_non_json_falls_back(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(_capture(captured, status=502, text='Bad gateway')),
        )
        ok, msg = await dingtalk.send_message(DINGTALK_URL, None, 'hi')
        assert ok is False
        assert 'HTTP 502' in msg


class TestFeishuPayloads:
    async def test_text_shape(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(_capture(captured, {'code': 0, 'msg': 'success'})),
        )
        ok, _ = await feishu.send_message(FEISHU_URL, None, 'hi')
        assert ok is True
        body = json.loads(captured[0].read())
        assert body == {'msg_type': 'text', 'content': {'text': 'hi'}}

    async def test_markdown_is_interactive_card(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(_capture(captured, {'code': 0, 'msg': 'success'})),
        )
        ok, _ = await feishu.send_message(
            FEISHU_URL, None, '# h', msgtype='markdown'
        )
        assert ok is True
        body = json.loads(captured[0].read())
        assert body['msg_type'] == 'interactive'
        assert body['card']['schema'] == '2.0'
        assert body['card']['body']['elements'] == [
            {'tag': 'markdown', 'content': '# h'}
        ]

    async def test_secret_in_body_not_url(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(_capture(captured, {'code': 0, 'msg': 'success'})),
        )
        ok, _ = await feishu.send_message(FEISHU_URL, 'SECtest', 'hi')
        assert ok is True
        sent = captured[0]
        body = json.loads(sent.read())
        assert 'timestamp' in body
        assert 'sign' in body
        # The bare webhook URL — no sign/timestamp query was added.
        assert urlsplit(str(sent.url)).query == ''

    async def test_code_vs_statuscode_success(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(_capture(captured, {'StatusCode': 0})),
        )
        ok, msg = await feishu.send_message(FEISHU_URL, None, 'hi')
        assert ok is True
        assert msg == ''

    async def test_error_code_surfaced(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(
                _capture(captured, {'code': 19021, 'msg': 'sign match fail'})
            ),
        )
        ok, msg = await feishu.send_message(FEISHU_URL, 'SECtest', 'hi')
        assert ok is False
        assert 'sign match fail' in msg

    async def test_http_4xx_surfaces_json_body(self, monkeypatch):
        """Feishu answers sign/keyword/IP failures with an HTTP 4xx
        whose JSON body carries the real code/msg — surface that."""
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(
                _capture(
                    captured,
                    status=400,
                    response_json={'code': 19024, 'msg': 'Key word Not Found'},
                )
            ),
        )
        ok, msg = await feishu.send_message(FEISHU_URL, 'SECtest', 'hi')
        assert ok is False
        assert 'Key word Not Found' in msg

    async def test_http_4xx_non_json_falls_back(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(_capture(captured, status=403, text='Forbidden')),
        )
        ok, msg = await feishu.send_message(FEISHU_URL, None, 'hi')
        assert ok is False
        assert 'HTTP 403' in msg


class TestSlackPayloads:
    async def test_text_escapes_markup(self, monkeypatch):
        captured = []
        _patch_transport(monkeypatch, _transport(_capture(captured, text='ok')))
        ok, _ = await slack.send_message(SLACK_URL, None, 'a & b <c> d')
        assert ok is True
        body = json.loads(captured[0].read())
        assert body == {'text': 'a &amp; b &lt;c&gt; d'}

    async def test_markdown_uses_markdown_block(self, monkeypatch):
        captured = []
        _patch_transport(monkeypatch, _transport(_capture(captured, text='ok')))
        content = '# Head\n**bold** and [link](https://x.test)'
        ok, _ = await slack.send_message(
            SLACK_URL, None, content, msgtype='markdown'
        )
        assert ok is True
        body = json.loads(captured[0].read())
        assert body['blocks'] == [{'type': 'markdown', 'text': content}]
        assert body['text']

    async def test_ok_is_plain_text_not_json(self, monkeypatch):
        captured = []
        _patch_transport(monkeypatch, _transport(_capture(captured, text='ok')))
        ok, msg = await slack.send_message(SLACK_URL, None, 'hi')
        assert ok is True
        assert msg == ''

    async def test_invalid_payload_error_surfaced(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(_capture(captured, status=400, text='invalid_payload')),
        )
        ok, msg = await slack.send_message(SLACK_URL, None, 'hi')
        assert ok is False
        assert msg == 'invalid_payload'

    async def test_markdown_block_falls_back_to_mrkdwn(self, monkeypatch):
        """If Slack rejects the markdown block, retry as converted text."""
        captured = []
        calls = {'n': 0}

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            calls['n'] += 1
            if calls['n'] == 1:
                return httpx.Response(400, text='invalid_blocks')
            return httpx.Response(200, text='ok')

        _patch_transport(monkeypatch, _transport(handler))
        ok, msg = await slack.send_message(
            SLACK_URL, None, '# Head\n**bold**', msgtype='markdown'
        )
        assert ok is True
        assert msg == ''
        assert len(captured) == 2
        second = json.loads(captured[1].read())
        assert second['text'] == '*Head*\n*bold*'


class TestDingTalkTitle:
    def test_first_heading_line_stripped(self):
        assert dingtalk.derive_title('## Daily report\nbody') == (
            'Daily report'
        )

    def test_skips_blank_lines(self):
        assert dingtalk.derive_title('\n\n  # Title\nbody') == 'Title'

    def test_truncated_to_64(self):
        assert len(dingtalk.derive_title('x' * 100)) == 64

    def test_fallback_when_empty(self):
        assert dingtalk.derive_title('') == 'Vibe Seller'
        assert dingtalk.derive_title('\n \n') == 'Vibe Seller'


class TestSizePreCheck:
    """Oversized content must fail BEFORE any network call."""

    CASES = [
        ('wecom', wecom.send_message, WECOM_URL, 2048, 'bytes'),
        ('dingtalk', dingtalk.send_message, DINGTALK_URL, 20000, 'bytes'),
        ('feishu', feishu.send_message, FEISHU_URL, 20000, 'bytes'),
        ('slack', slack.send_message, SLACK_URL, 40000, 'chars'),
    ]

    @pytest.mark.parametrize(
        'name,fn,url,limit,unit', CASES, ids=[c[0] for c in CASES]
    )
    async def test_oversized_makes_no_network_call(
        self, monkeypatch, name, fn, url, limit, unit
    ):
        def _boom(*a, **kw):
            raise AssertionError('network must not be reached')

        monkeypatch.setattr('app.notifiers.base.post', _boom)
        content = 'x' * (limit + 1)
        ok, msg = await fn(url, None, content)
        assert ok is False
        assert 'split it into several messages' in msg
        assert str(limit) in msg

    async def test_slack_markdown_limit_is_tighter(self, monkeypatch):
        def _boom(*a, **kw):
            raise AssertionError('network must not be reached')

        monkeypatch.setattr('app.notifiers.base.post', _boom)
        # 12001 chars: fine for text, over the markdown-block limit.
        content = 'x' * 12001
        ok, _ = await slack.send_message(
            SLACK_URL, None, content, msgtype='markdown'
        )
        assert ok is False

    async def test_wecom_text_cap_is_2048_bytes(self, monkeypatch):
        """WeCom's TEXT cap is 2048 bytes (官方 消息推送配置说明,
        文本类型 content "最长不超过2048个字节") — NOT the 4096 that
        applies to markdown. A 3000-byte text must be refused locally,
        with the real number in the message."""

        def _boom(*a, **kw):
            raise AssertionError('network must not be reached')

        monkeypatch.setattr('app.notifiers.base.post', _boom)
        ok, msg = await wecom.send_message(WECOM_URL, None, 'x' * 3000)
        assert ok is False
        assert '2048' in msg

    async def test_wecom_markdown_cap_stays_4096(self, monkeypatch):
        """markdown content is allowed up to 4096 bytes (官方: markdown
        content "最长不超过4096个字节") — 3000 bytes must go through."""
        captured = []
        _patch_transport(
            monkeypatch, _transport(_capture(captured, {'errcode': 0}))
        )
        ok, msg = await wecom.send_message(
            WECOM_URL, None, 'x' * 3000, msgtype='markdown'
        )
        assert (ok, msg) == (True, '')
        assert captured

    async def test_wecom_text_over_cap_names_2048(self, monkeypatch):
        def _boom(*a, **kw):
            raise AssertionError('network must not be reached')

        monkeypatch.setattr('app.notifiers.base.post', _boom)
        ok, msg = await wecom.send_message(WECOM_URL, None, 'x' * 5000)
        assert ok is False
        assert '2048' in msg
        assert '4096' not in msg


class TestSizeUnitIsHonoured:
    """The size check must measure in the platform's OWN unit.

    Slack's limits are CHARACTERS (its markdown-block cap is 12,000
    characters), while WeCom/DingTalk/Feishu limits are BYTES. A
    Chinese character is 3 UTF-8 bytes, so measuring Slack's content in
    bytes refuses a Chinese markdown message at ~4,000 characters
    instead of 12,000 — with an error that says "12000 chars".
    """

    async def test_slack_accepts_5000_chinese_chars(self, monkeypatch):
        """5,000 Chinese chars = 15,000 bytes but only 5,000 chars —
        inside Slack's 12,000-character markdown limit."""
        captured = []
        _patch_transport(monkeypatch, _transport(_capture(captured, text='ok')))
        content = '中' * 5000
        ok, msg = await slack.send_message(
            SLACK_URL, None, content, msgtype='markdown'
        )
        assert ok is True, msg
        assert len(captured) == 1, 'the message must actually be sent'
        body = json.loads(captured[0].read())
        assert body['blocks'][0]['text'] == content

    async def test_slack_refuses_12001_ascii_chars_offline(self, monkeypatch):
        def _boom(*a, **kw):
            raise AssertionError('network must not be reached')

        monkeypatch.setattr('app.notifiers.base.post', _boom)
        content = 'x' * 12001
        ok, msg = await slack.send_message(
            SLACK_URL, None, content, msgtype='markdown'
        )
        assert ok is False
        assert '12000 chars' in msg
        assert 'message is 12001' in msg

    async def test_dingtalk_still_counts_bytes(self, monkeypatch):
        """DingTalk's limit really is bytes: 7,000 Chinese chars =
        21,000 bytes > 20,000 → refused."""

        def _boom(*a, **kw):
            raise AssertionError('network must not be reached')

        monkeypatch.setattr('app.notifiers.base.post', _boom)
        content = '中' * 7000
        ok, msg = await dingtalk.send_message(DINGTALK_URL, None, content)
        assert ok is False
        assert 'split it into several messages' in msg
        assert '20000 bytes' in msg
        assert 'message is 21000' in msg

    async def test_dingtalk_accepts_6000_chinese_chars(self, monkeypatch):
        """6,000 Chinese chars = 18,000 bytes < 20,000 → sent."""
        captured = []
        _patch_transport(
            monkeypatch, _transport(_capture(captured, {'errcode': 0}))
        )
        content = '中' * 6000
        ok, msg = await dingtalk.send_message(DINGTALK_URL, None, content)
        assert ok is True, msg
        assert len(captured) == 1

    def test_unknown_unit_is_rejected(self):
        """A platform that declares a unit the checker cannot measure
        must fail loudly, not silently measure the wrong thing."""
        plat = Platform(
            name='x',
            label='X',
            hosts=('x.test',),
            path_prefix='/x',
            security_options=(),
            supports_file=False,
            max_message=10,
            limit_unit='furlongs',
            doc_url='https://x.test',
        )
        with pytest.raises(ValueError):
            base_mod.size_error(plat, 'x' * 11)


class TestSecretLeakGuard:
    """A transport failure must never echo URL, token, or secret."""

    SECRET = 'SECsigningsecret999'

    @pytest.mark.parametrize(
        'name,fn,url',
        [
            ('wecom', wecom.send_message, WECOM_URL),
            ('dingtalk', dingtalk.send_message, DINGTALK_URL),
            ('feishu', feishu.send_message, FEISHU_URL),
            ('slack', slack.send_message, SLACK_URL),
        ],
    )
    async def test_connect_error_does_not_leak(
        self, monkeypatch, name, fn, url
    ):
        # Break the TRANSPORT, not base.post — the catch-and-sanitize
        # behavior under test lives inside base.post, so that function
        # must run for real. httpx exception strings embed the request
        # URL, which is exactly the leak this test pins.
        async def _raise(*a, **kw):
            raise httpx.ConnectError(f'cannot connect to {url}')

        monkeypatch.setattr(httpx.AsyncClient, 'post', _raise)
        ok, msg = await fn(url, self.SECRET, 'hi')
        assert ok is False
        assert url not in msg
        assert 'abcdefgh1234' not in msg
        assert 'tok1234abcd' not in msg
        assert 'hook-tok-9876' not in msg
        assert 'xxxxxxxxxxxx' not in msg
        assert self.SECRET not in msg


class TestMasking:
    def test_wecom_masks_key(self):
        masked = mask_webhook_url(WECOM_URL, 'wecom')
        assert masked == 'https://qyapi.weixin.qq.com/...****1234'
        assert 'abcdefgh' not in masked

    def test_dingtalk_masks_access_token(self):
        masked = mask_webhook_url(DINGTALK_URL, 'dingtalk')
        assert masked == 'https://oapi.dingtalk.com/...****abcd'
        assert 'tok1234' not in masked

    def test_feishu_masks_path_token(self):
        masked = mask_webhook_url(FEISHU_URL, 'feishu')
        assert masked == 'https://open.feishu.cn/...****9876'
        assert 'hook-tok' not in masked

    def test_slack_masks_path_token(self):
        masked = mask_webhook_url(SLACK_URL, 'slack')
        assert masked == 'https://hooks.slack.com/...****xxxx'
        assert '/services/T000/B000' not in masked

    def test_short_secret_shows_no_tail(self):
        url = 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=ab'
        assert mask_webhook_url(url, 'wecom') == (
            'https://qyapi.weixin.qq.com/...'
        )

    def test_url_without_host_shows_placeholder(self):
        # urlsplit does not raise for 'not a url'; the host becomes a
        # placeholder and nothing of the input is echoed back.
        masked = mask_webhook_url('not a url', 'wecom')
        assert masked == 'https://***/...'
        assert 'not a url' not in masked

    def test_unparseable_url_falls_back(self):
        # A URL urlsplit itself rejects ('http://[') → total fallback.
        assert mask_webhook_url('http://[', 'wecom') == '***'


class TestRegistryMetadata:
    def test_every_platform_registers_a_sender(self):
        # Importing app.notifiers (the package __init__) loads all four
        # platform modules; each sets Platform.send.
        for name, plat in PLATFORMS.items():
            assert plat.send is not None, name

    def test_file_support_matrix(self):
        assert PLATFORMS['wecom'].supports_file is True
        assert PLATFORMS['dingtalk'].supports_file is False
        assert PLATFORMS['feishu'].supports_file is False
        assert PLATFORMS['slack'].supports_file is False

    def test_secret_support_matrix(self):
        assert PLATFORMS['wecom'].uses_secret is False
        assert PLATFORMS['slack'].uses_secret is False
        assert PLATFORMS['dingtalk'].uses_secret is True
        assert PLATFORMS['feishu'].uses_secret is True


class TestEnsureKeyword:
    """Keyword security (DingTalk 自定义关键词 / Feishu 关键词).

    The server guarantees every outgoing message contains the bot's
    configured keyword: appended at the end (after a blank line) only
    when not already present, so the real content still leads the
    notification/preview.
    """

    def test_appended_when_missing(self):
        assert ensure_keyword('daily report', 'SALES') == (
            'daily report\n\nSALES'
        )

    def test_appended_after_trailing_whitespace(self):
        assert ensure_keyword('report  \n', 'SALES') == ('report\n\nSALES')

    def test_untouched_when_already_present(self):
        assert ensure_keyword('SALES daily report', 'SALES') == (
            'SALES daily report'
        )
        assert ensure_keyword('daily SALES report', 'SALES') == (
            'daily SALES report'
        )

    def test_untouched_when_keyword_empty_or_none(self):
        assert ensure_keyword('report', '') == 'report'
        assert ensure_keyword('report', None) == 'report'

    def test_appended_keyword_is_counted_by_size_check(self):
        """The append happens BEFORE the size pre-check, so a message
        that fits only without the keyword must be refused offline."""
        limit = PLATFORMS['dingtalk'].max_message
        keyword = 'SALES'
        content = 'x' * (limit - 1)  # fits alone, not with the keyword
        assert len(ensure_keyword(content, keyword).encode()) > limit

    async def test_dispatch_refuses_without_network(self):
        def _boom(*a, **kw):
            raise AssertionError('network must not be reached')

        orig = base_mod.post
        base_mod.post = _boom
        try:
            limit = PLATFORMS['dingtalk'].max_message
            keyword = 'SALES'
            content = 'x' * (limit - 1)
            ok, msg = await base_mod.send_message(
                'dingtalk', DINGTALK_URL, None, content, keyword=keyword
            )
        finally:
            base_mod.post = orig
        assert ok is False
        assert 'split it into several messages' in msg

    async def test_dingtalk_text_carries_keyword(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch, _transport(_capture(captured, {'errcode': 0}))
        )
        ok, _ = await base_mod.send_message(
            'dingtalk', DINGTALK_URL, None, 'hello team', keyword='SALES'
        )
        assert ok is True
        body = json.loads(captured[0].read())
        assert body['text']['content'] == 'hello team\n\nSALES'

    async def test_dingtalk_markdown_carries_keyword(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch, _transport(_capture(captured, {'errcode': 0}))
        )
        ok, _ = await base_mod.send_message(
            'dingtalk',
            DINGTALK_URL,
            None,
            '## Daily\n- item',
            msgtype='markdown',
            keyword='SALES',
        )
        assert ok is True
        body = json.loads(captured[0].read())
        # Title still comes from the FIRST line — the keyword append
        # must not change it.
        assert body['markdown']['title'] == 'Daily'
        assert body['markdown']['text'] == '## Daily\n- item\n\nSALES'

    async def test_feishu_text_carries_keyword(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(_capture(captured, {'code': 0, 'msg': 'success'})),
        )
        ok, _ = await base_mod.send_message(
            'feishu', FEISHU_URL, None, 'hello team', keyword='SALES'
        )
        assert ok is True
        body = json.loads(captured[0].read())
        assert body['content']['text'] == 'hello team\n\nSALES'

    async def test_feishu_card_carries_keyword(self, monkeypatch):
        captured = []
        _patch_transport(
            monkeypatch,
            _transport(_capture(captured, {'code': 0, 'msg': 'success'})),
        )
        ok, _ = await base_mod.send_message(
            'feishu',
            FEISHU_URL,
            None,
            '## Daily\n- item',
            msgtype='markdown',
            keyword='SALES',
        )
        assert ok is True
        body = json.loads(captured[0].read())
        assert body['card']['body']['elements'][0]['content'] == (
            '## Daily\n- item\n\nSALES'
        )

    async def test_content_already_containing_keyword_untouched(
        self, monkeypatch
    ):
        captured = []
        _patch_transport(
            monkeypatch, _transport(_capture(captured, {'errcode': 0}))
        )
        ok, _ = await base_mod.send_message(
            'dingtalk', DINGTALK_URL, None, 'SALES wins', keyword='SALES'
        )
        assert ok is True
        body = json.loads(captured[0].read())
        assert body['text']['content'] == 'SALES wins'


class TestKeywordSupportMatrix:
    def test_only_dingtalk_and_feishu_use_keywords(self):
        assert PLATFORMS['dingtalk'].uses_keyword is True
        assert PLATFORMS['feishu'].uses_keyword is True
        assert PLATFORMS['wecom'].uses_keyword is False
        assert PLATFORMS['slack'].uses_keyword is False


# ── Security settings ───────────────────────────────


class TestSecurityDescriptor:
    """What each platform's OWN docs say about its bot security
    settings — the registry is the only place that answer is written
    down, and the form renders from it (see
    tests/workflow/test_wf_chat_bots.py for the served shape).

    Sources, checked 2026-11-13:
      * DingTalk 自定义机器人安全设置 — offers 自定义关键词 / 加签 /
        IP 地址（段）; the robot is created only after 安全设置 has at
        least one of them ("安全设置（至少选择一种）" in the create
        flow), so ``security_required`` is True.
        https://open.dingtalk.com/document/robots/customize-robot-security-settings
      * Feishu Custom bot usage guide — offers custom keywords, IP
        whitelist and signature; "you can set one or more methods" and
        "We strongly recommend adding security settings", so a bot with
        none still sends: False.
        https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot
      * WeCom 群机器人 and Slack incoming webhooks authenticate with
        the webhook URL alone: no options.
    """

    def test_dingtalk_offers_three_and_requires_one(self):
        plat = PLATFORMS['dingtalk']
        assert plat.security_options == ('sign', 'keyword', 'ip')
        assert plat.security_required is True

    def test_feishu_offers_the_same_three_but_requires_none(self):
        plat = PLATFORMS['feishu']
        assert plat.security_options == ('sign', 'keyword', 'ip')
        assert plat.security_required is False

    @pytest.mark.parametrize('name', ['wecom', 'slack'])
    def test_url_only_platforms_offer_nothing(self, name):
        plat = PLATFORMS[name]
        assert plat.security_options == ()
        assert plat.security_required is False

    def test_the_shorthand_flags_are_the_options(self):
        """uses_secret / uses_keyword cannot drift from the registry —
        they ARE the options, so nothing can offer a field with no
        setting behind it."""
        for plat in PLATFORMS.values():
            assert plat.uses_secret is ('sign' in plat.security_options)
            assert plat.uses_keyword is ('keyword' in plat.security_options)

    def test_every_offered_option_is_named(self):
        for plat in PLATFORMS.values():
            for option in plat.security_options:
                assert option in SECURITY_LABELS, (plat.name, option)


class TestSecurityModeCodec:
    def test_split_tolerates_space_and_repeats(self):
        assert split_security_mode(' sign , keyword,sign ') == (
            'sign',
            'keyword',
        )

    @pytest.mark.parametrize('raw', [None, '', '  ', ',,'])
    def test_split_of_empty_is_nothing(self, raw):
        assert split_security_mode(raw) == ()

    def test_join_is_registry_ordered(self):
        plat = PLATFORMS['dingtalk']
        assert join_security_mode(plat, ['keyword', 'sign']) == 'sign,keyword'
        assert join_security_mode(plat, []) is None
        assert join_security_mode(plat, set()) is None

    def test_join_keeps_an_option_the_platform_does_not_offer(self):
        """A value the registry cannot order is kept visible, never
        silently dropped on its way to storage."""
        plat = PLATFORMS['dingtalk']
        assert join_security_mode(plat, ['sign', 'carrier-pigeon']) == (
            'sign,carrier-pigeon'
        )


class TestResolveSecurity:
    """The one rule that decides what a bot's settings mean.

    ``authoritative=True`` is the form (it names its settings); False
    is a caller that only touches the fields.
    """

    DING = PLATFORMS['dingtalk']
    FEISHU = PLATFORMS['feishu']
    WECOM = PLATFORMS['wecom']

    # ── what DingTalk requires ──────────────────────

    def test_dingtalk_refuses_a_bot_with_nothing(self):
        state = resolve_security(self.DING, None, None, None)
        assert state.error
        assert 'at least one security setting' in state.error
        # …and the message names the choices, in the platform's order.
        assert '加签' in state.error
        assert '自定义关键词' in state.error
        assert 'IP 地址段' in state.error

    def test_ip_mode_needs_no_field_and_is_the_whole_point(self):
        """The reason the mode is stored: an IP-whitelisted bot has no
        secret and no keyword ON PURPOSE, and must not look like a bot
        whose settings were forgotten."""
        state = resolve_security(
            self.DING, 'ip', None, None, authoritative=True
        )
        assert state.error == ''
        assert state.mode == 'ip'
        assert state.secret is None
        assert state.keyword is None

    @pytest.mark.parametrize(
        'option,missing', [('sign', 'secret'), ('keyword', 'keyword')]
    )
    def test_a_named_setting_without_its_field_is_refused(
        self, option, missing
    ):
        state = resolve_security(
            self.DING, option, None, None, authoritative=True
        )
        assert state.error
        assert missing in state.error

    def test_sign_mode_with_a_secret_is_stored_as_sign(self):
        state = resolve_security(self.DING, 'sign', 'SECabc', None)
        assert state.mode == 'sign'
        assert state.secret == 'SECabc'

    def test_fields_decide_when_the_caller_names_nothing(self):
        """An API client that knows nothing about modes still gets a
        coherent row — the mode is read off what it sent."""
        assert resolve_security(self.DING, None, 'SECabc', None).mode == 'sign'
        assert resolve_security(self.DING, None, None, 'SALES').mode == (
            'keyword'
        )
        assert (
            resolve_security(self.DING, None, 'SECabc', 'SALES').mode
            == 'sign,keyword'
        )

    # ── what Feishu allows ──────────────────────────

    def test_feishu_accepts_a_bot_with_no_security_at_all(self):
        state = resolve_security(self.FEISHU, None, None, None)
        assert state.error == ''
        assert state.mode is None

    def test_feishu_allows_several_settings_at_once(self):
        """Its guide says "you can set one or more methods"."""
        state = resolve_security(self.FEISHU, 'sign,keyword', 'SEC', 'K')
        assert state.mode == 'sign,keyword'
        assert (state.secret, state.keyword) == ('SEC', 'K')

    # ── switching a setting off ─────────────────────

    def test_a_named_mode_clears_the_fields_it_does_not_name(self):
        state = resolve_security(
            self.DING, 'keyword', 'SECstale', 'SALES', authoritative=True
        )
        assert state.mode == 'keyword'
        assert state.secret is None
        assert state.keyword == 'SALES'

    def test_an_unnamed_mode_keeps_every_filled_field(self):
        state = resolve_security(
            self.DING, 'sign', 'SECkeep', 'SALES', authoritative=False
        )
        assert state.mode == 'sign,keyword'
        assert (state.secret, state.keyword) == ('SECkeep', 'SALES')

    # ── platforms with no settings ──────────────────

    @pytest.mark.parametrize('field', ['secret', 'keyword'])
    def test_url_only_platform_refuses_a_field(self, field):
        args = {'secret': None, 'keyword': None, field: 'x'}
        state = resolve_security(self.WECOM, None, **args)
        assert state.error
        assert 'do not use' in state.error

    def test_url_only_platform_refuses_a_named_mode(self):
        state = resolve_security(self.WECOM, 'sign', None, None)
        assert state.error
        assert 'no security settings' in state.error

    def test_an_option_the_platform_does_not_offer_is_refused(self):
        plat = Platform(
            name='odd',
            label='Odd',
            hosts=('odd.test',),
            path_prefix='/x',
            security_options=('keyword',),
            supports_file=False,
            max_message=10,
            limit_unit='bytes',
            doc_url='https://odd.test',
        )
        state = resolve_security(plat, 'keyword,sign', None, 'K')
        assert state.error
        assert 'Unknown security setting' in state.error
        assert 'offers: keyword' in state.error

    def test_whitespace_and_blanks_are_stripped(self):
        state = resolve_security(self.DING, 'sign', '  SECabc  ', '   ')
        assert state.mode == 'sign'
        assert (state.secret, state.keyword) == ('SECabc', None)
