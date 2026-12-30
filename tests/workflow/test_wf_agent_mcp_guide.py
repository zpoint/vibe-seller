"""Workflow tests for the self-guiding tools: ``guide``,
``get_started`` (E7 goldens), ``integration`` and ``ads_api`` (E8
``needs_user_action`` shapes).

Same pattern as ``test_wf_agent_mcp_ops.py``: real HTTP → the real
MCP endpoint → the real REST route handlers → the real DB. The
network edges are faked at the route's own import site (the ads
service client, the CLI download), and the WeCom login runs against
a stand-in CLI binary installed into the test home — the real login
machinery (runner, parser, QR discovery) with none of WeCom.
"""

from datetime import UTC, datetime, timedelta
import os
from unittest import mock

import pytest
from sqlalchemy import select

from app.agent_mcp.playbooks import MIRROR_DIR
from app.cli_integrations import paths
from app.models.chat_bot import ChatBot
from app.models.email_account import EmailAccount
from app.models.store import Store
from app.models.user import User
from tests.e2e.wecom_standin import install_executable
from tests.workflow.test_wf_agent_mcp import call_tool, rpc

pytestmark = pytest.mark.workflow

WECOM_VERSION = '1.3.4'

#: A 1×1 PNG — the smallest image ``image_block`` will show.
_ONE_PX_PNG = bytes.fromhex(
    '89504e470d0a1a0a0000000d4948445200000001000000010806000000'
    '1f15c4890000000d49444154789c626001000000ffff030000060005'
    '57bfabd40000000049454e44ae426082'
)

#: A stand-in wecom-cli that can SIGN IN: ``auth init`` prints the
#: scan-page link, says the QR was saved, writes it, then waits for
#: the scan. ``auth show`` says signed out (the honest state for a
#: login test).
_LOGIN_CLI = f"""#!/usr/bin/env python3
import sys, time
from pathlib import Path
QR_DELAY_S = 0
args = sys.argv[1:]
if args[:1] in (['--version'], ['-V']):
    print('wecom-cli {WECOM_VERSION} (workflow stand-in)', flush=True)
elif args[:2] == ['auth', 'show']:
    print('Status: signed out', flush=True)
elif args[:2] == ['auth', 'init']:
    # flush: the runner parses stdout as it arrives; block buffering
    # would hold these lines until the 300 s sleep ends.
    print(
        'Open https://work.weixin.qq.com/ca/EXAMPLE to scan',
        flush=True,
    )
    time.sleep(QR_DELAY_S)
    Path('qr.png').write_bytes(bytes.fromhex('{_ONE_PX_PNG.hex()}'))
    print('QR code saved to qr.png', flush=True)
    time.sleep(300)
else:
    print(json.dumps({{'errcode': 0}}), flush=True)
"""


@pytest.fixture
def qr_delay_s():
    """How long after its link the stand-in saves the QR."""
    return 0


@pytest.fixture
def login_cli_home(tmp_path, qr_delay_s):
    """The test vibe home with a sign-in-capable stand-in wecom-cli."""
    home = tmp_path / 'home'
    vdir = paths.version_dir('wecom', WECOM_VERSION, home)
    vdir.mkdir(parents=True, exist_ok=True)
    script = tmp_path / 'wecom-cli'
    script.write_text(
        _LOGIN_CLI.replace('QR_DELAY_S = 0', f'QR_DELAY_S = {qr_delay_s}'),
        encoding='utf-8',
    )
    install_executable(script, vdir / paths.exe_name('wecom-cli'))
    paths.write_manifest(
        'wecom', {'version': WECOM_VERSION, 'source': 'workflow'}, home
    )
    # The route resolves the home itself; point the whole app at the
    # temporary one for this test.
    with (
        mock.patch.dict(os.environ, {'VIBE_HOME': str(home)}),
        mock.patch('app.cli_integrations.paths.vibe_home', return_value=home),
    ):
        yield home


async def _create_store(client, name='Store A', backend='chrome') -> Store:
    r = await client.post(
        '/api/stores', json={'name': name, 'browser_backend': backend}
    )
    assert r.status_code == 200, r.text
    return r.json()


async def _set_ads(
    override_async_session,
    store_id,
    *,
    authorized,
    expires_days=None,
    lapse=None,
):
    """Fixture-style setup: the binding state the ads sync would have
    written (the tool under test READS it via ads_auth_state)."""
    async with override_async_session() as db:
        store = await db.get(Store, store_id)
        store.ads_authorized = authorized
        store.ads_authorized_at = (
            datetime.now(UTC).isoformat() if authorized else None
        )
        store.ads_expires_at = (
            (
                datetime.now(UTC) + timedelta(days=expires_days or 300)
            ).isoformat()
            if authorized
            else None
        )
        store.ads_lapse_reason = lapse
        await db.commit()


def _intent(result, name) -> dict:
    return next(i for i in result['ready_for'] if i['intent'] == name)


# ── guide ─────────────────────────────────────────────


class TestGuide:
    async def test_no_topic_lists_every_topic(self, admin_client):
        result, _ = await call_tool(admin_client, 'guide', {})
        topics = {t['topic'] for t in result['topics']}
        assert 'ads' in topics and 'troubleshooting' in topics
        assert all(t['summary'] for t in result['topics'])
        assert result['version']

    async def test_topic_serves_the_mirrored_file(self, admin_client):
        result, _ = await call_tool(admin_client, 'guide', {'topic': 'ads'})
        assert result['content'] == (
            MIRROR_DIR / 'references' / 'ads.md'
        ).read_text(encoding='utf-8')

    async def test_unknown_topic_is_refused_not_fatal(self, admin_client):
        # A stale client enum must not 500 — it is answered as a tool
        # error naming how to list the real topics. (The schema enum
        # rejects unknown values first; probe the handler directly for
        # the belt behind it.)
        r = await rpc(
            admin_client,
            'tools/call',
            {'name': 'guide', 'arguments': {'topic': 'no-such-topic'}},
        )
        assert r.status_code == 200
        assert r.json()['result']['isError'] is True


# ── get_started (E7 goldens) ─────────────────────────


class TestGetStarted:
    async def test_f0_fresh_install(self, admin_client):
        """F0: admin + AI profile, nothing else. Every intent names
        its gap and the offer to close it."""
        result, _ = await call_tool(admin_client, 'get_started', {})
        assert result['user']['role'] == 'admin'
        assert result['user']['plan_mode_default'] is False
        assert result['stores'] == []
        assert result['email']['accounts'] == []
        assert {c['key'] for c in result['workplace_clis']} == {
            'wecom',
            'feishu',
            'dingtalk',
            'gws',
        }
        assert all(not c['installed'] for c in result['workplace_clis'])
        download = _intent(result, 'download_reports')
        assert download['ready'] is False
        assert download['missing'] == ['a store']
        assert 'ask_user' in download['next_step']
        ads = _intent(result, 'ads_via_api')
        assert ads['ready'] is False
        assert 'Ads API binding' in ads['missing']
        digest = _intent(result, 'email_digest_to_chat')
        assert digest['ready'] is False
        assert 'an email account' in digest['missing']
        assert 'a chat destination' in digest['missing']

    async def test_f1_one_store(self, admin_client, override_async_session):
        """F1: a store exists → report/store work is ready; the Ads
        API intent still offers the binding. The platforms/countries
        columns are JSON TEXT on the row — get_started must decode
        them to real lists (a real upgrade run once saw
        ``"[\"amazon\"]"``)."""
        store = await _create_store(admin_client, 'Store A')
        async with override_async_session() as db:
            row = await db.get(Store, store['id'])
            row.platforms = '["amazon"]'
            row.countries = '["US"]'
            await db.commit()
        result, _ = await call_tool(admin_client, 'get_started', {})
        store = result['stores'][0]
        assert store['name'] == 'Store A'
        assert store['browser_backend'] == 'chrome'
        assert store['platforms'] == ['amazon']
        assert store['countries'] == ['US']
        assert store['ads_api'] == 'not_bound'
        assert _intent(result, 'download_reports')['ready'] is True
        assert _intent(result, 'ads_via_browser')['ready'] is True
        ads = _intent(result, 'ads_via_api')
        assert ads['ready'] is False
        assert 'ask_user' in ads['next_step']

    async def test_store_columns_decode_tolerantly(
        self, admin_client, override_async_session
    ):
        """A fresh store's columns are the model defaults ('[]'), and
        a hand-mangled row must not fail the whole answer."""
        created = await _create_store(admin_client, 'Store B')
        async with override_async_session() as db:
            row = await db.get(Store, created['id'])
            row.platforms = 'not json'
            row.countries = '{"not": "a list"}'
            await db.commit()
        result, _ = await call_tool(admin_client, 'get_started', {})
        store = next(s for s in result['stores'] if s['name'] == 'Store B')
        assert store['platforms'] == []
        assert store['countries'] == []

    async def test_f3_store_bound(self, admin_client, override_async_session):
        store = await _create_store(admin_client, 'Store A')
        await _set_ads(override_async_session, store['id'], authorized=True)
        result, _ = await call_tool(admin_client, 'get_started', {})
        assert result['stores'][0]['ads_api'] == 'bound'
        assert _intent(result, 'ads_via_api')['ready'] is True

    async def test_f5_dead_grant(self, admin_client, override_async_session):
        store = await _create_store(admin_client, 'Store A')
        await _set_ads(
            override_async_session,
            store['id'],
            authorized=True,
            lapse='expired',
        )
        result, _ = await call_tool(admin_client, 'get_started', {})
        assert result['stores'][0]['ads_api'] == 'needs_renewal'
        ads = _intent(result, 'ads_via_api')
        assert ads['ready'] is False
        assert 'ask_user' in ads['next_step']

    async def test_f4_mail_and_chat(self, admin_client, override_async_session):
        """F4: an email account and a chat bot → the digest intent is
        ready without a store."""
        async with override_async_session() as db:
            owner = (
                (await db.execute(select(User).where(User.role == 'admin')))
                .scalars()
                .first()
            )
            db.add(
                EmailAccount(
                    email='ops@example.com',
                    imap_host='imap.example.com',
                    imap_port=993,
                    encrypted_password='x',
                    created_by=owner.id,
                )
            )
            db.add(
                ChatBot(
                    name='运营群',
                    platform='wecom',
                    webhook_url='https://qyapi.example/hook',
                    created_by=owner.id,
                )
            )
            await db.commit()
        result, _ = await call_tool(admin_client, 'get_started', {})
        assert result['email']['accounts'][0]['address'] == ('ops@example.com')
        assert result['chat_bots'][0]['platform'] == 'wecom'
        assert _intent(result, 'email_digest_to_chat')['ready'] is True

    async def test_member_sees_no_binding_state(self, member_client):
        """The ads settings table is admin-only; so is the fact."""
        await _create_store(member_client, 'Store A')
        result, _ = await call_tool(member_client, 'get_started', {})
        assert result['stores'][0]['ads_api'] is None
        ads = _intent(result, 'ads_via_api')
        assert ads['ready'] is False
        assert 'admin' in ads['missing'][0]


# ── integration (E8) ─────────────────────────────────


class TestIntegration:
    async def test_status_lists_every_platform(self, admin_client):
        result, _ = await call_tool(
            admin_client, 'integration', {'action': 'status'}
        )
        assert {c['key'] for c in result['integrations']} == {
            'wecom',
            'feishu',
            'dingtalk',
            'gws',
        }

    async def test_unknown_key_is_refused(self, admin_client):
        result, _ = await call_tool(
            admin_client,
            'integration',
            {'action': 'status', 'platform': 'slack'},
        )
        assert 'error' in result
        assert 'wecom' in result['error']

    async def test_retired_key_argument_still_names_the_platform(
        self, admin_client
    ):
        """The platform argument was served as ``key`` until this
        release: a client on a cached schema still gets that
        platform's card, and a note naming the current argument."""
        result, envelope = await call_tool(
            admin_client, 'integration', {'action': 'status', 'key': 'gws'}
        )
        assert envelope['isError'] is False, result
        assert [c['key'] for c in result['integrations']] == ['gws']
        assert 'key is now called platform; send platform' in result['notes']

    async def test_install_calls_the_manager(
        self, admin_client, login_cli_home
    ):
        with mock.patch(
            'app.routers.cli_integrations.manager.install',
            new=mock.AsyncMock(return_value={'version': '9.9.9'}),
        ) as install:
            result, _ = await call_tool(
                admin_client,
                'integration',
                {'action': 'install', 'platform': 'wecom'},
            )
        assert install.await_count == 1
        assert result['ok'] is True
        assert result['version'] == '9.9.9'
        assert 'login' in result['note']

    async def test_login_returns_needs_user_action_with_qr(
        self, admin_client, login_cli_home
    ):
        """E8: the QR login shape — kind, ask_user, then, and the QR
        itself as an MCP image block."""
        text, envelope = await call_tool(
            admin_client,
            'integration',
            {'action': 'login', 'platform': 'wecom'},
        )
        assert envelope['isError'] is False
        action = text['needs_user_action']
        assert action['kind'] == 'scan_qr'
        assert action['url'].startswith('https://work.weixin.qq.com/')
        assert action['ask_user']
        assert action['then'] == {
            'tool': 'integration',
            'args': {'action': 'login_status', 'platform': 'wecom'},
        }
        # The QR rides along as an image block the model can look at.
        assert [c for c in envelope['content'] if c['type'] == 'image'], (
            envelope['content']
        )

        status, _ = await call_tool(
            admin_client,
            'integration',
            {'action': 'login_status', 'platform': 'wecom'},
        )
        assert status['login']['qr'] is True

    @pytest.mark.parametrize('qr_delay_s', [0.5])
    async def test_login_waits_for_a_qr_saved_after_the_link(
        self, admin_client, login_cli_home
    ):
        text, envelope = await call_tool(
            admin_client,
            'integration',
            {'action': 'login', 'platform': 'wecom'},
        )
        assert text['needs_user_action']['kind'] == 'scan_qr'
        assert [c for c in envelope['content'] if c['type'] == 'image'], (
            envelope['content']
        )

    async def test_paste_without_a_login_is_refused(
        self, admin_client, login_cli_home
    ):
        result, _ = await call_tool(
            admin_client,
            'integration',
            {'action': 'paste', 'platform': 'wecom', 'address': 'https://x'},
        )
        assert 'error' in result

    async def test_enable_and_disable_call_the_manager(
        self, admin_client, login_cli_home
    ):
        with (
            mock.patch(
                'app.routers.cli_integrations.manager.enable',
                new=mock.AsyncMock(return_value={}),
            ),
            mock.patch(
                'app.routers.cli_integrations.manager.disable',
                new=mock.AsyncMock(return_value={}),
            ),
        ):
            enabled, _ = await call_tool(
                admin_client,
                'integration',
                {'action': 'enable', 'platform': 'wecom'},
            )
            disabled, _ = await call_tool(
                admin_client,
                'integration',
                {'action': 'disable', 'platform': 'wecom'},
            )
        assert enabled['ok'] is True
        assert disabled['ok'] is True


# ── ads_api (E8) ─────────────────────────────────────


class TestAdsApi:
    async def test_status_names_the_store(self, admin_client):
        store = await _create_store(admin_client, 'Store A')
        result, _ = await call_tool(
            admin_client, 'ads_api', {'action': 'status'}
        )
        assert result['stores'][0] == {
            'store_id': store['id'],
            'name': 'Store A',
            'ads_api': 'not_bound',
            'expires_at': None,
            'days_left': None,
        }

    async def test_unknown_store_is_refused_with_the_known_list(
        self, admin_client
    ):
        await _create_store(admin_client, 'Store A')
        result, _ = await call_tool(
            admin_client,
            'ads_api',
            {'action': 'authorize', 'store_id': 'nope'},
        )
        assert 'error' in result
        assert 'Store A' in result['error']

    async def test_authorize_returns_needs_user_action(self, admin_client):
        """E8: the consent shape. A Chrome store's link opens in the
        user's browser (open_url); an anti-detect store's must open in
        the STORE's browser (approve_in_browser)."""
        store = await _create_store(admin_client, 'Store A')
        with (
            mock.patch(
                'app.routers.ads.ads_stores.refresh',
                new=mock.AsyncMock(return_value=[]),
            ),
            mock.patch(
                'app.routers.ads.ads_client.auth_url',
                new=mock.AsyncMock(
                    return_value={
                        'url': 'https://listwizard.example/consent?x=1',
                        'expires_in': 1800,
                    }
                ),
            ),
            mock.patch(
                'app.routers.ads.ads_consent.begin',
                new=mock.AsyncMock(return_value=None),
            ),
        ):
            result, _ = await call_tool(
                admin_client,
                'ads_api',
                {'action': 'authorize', 'store_id': store['id']},
            )
        action = result['needs_user_action']
        assert action['kind'] == 'open_url'
        assert action['url'] == 'https://listwizard.example/consent?x=1'
        assert action['ask_user']
        assert action['then'] == {
            'tool': 'ads_api',
            'args': {'action': 'status'},
        }

    async def test_authorize_on_antidetect_store_wants_the_store_browser(
        self, admin_client, override_async_session
    ):
        store = await _create_store(admin_client, 'Store A')
        async with override_async_session() as db:
            row = await db.get(Store, store['id'])
            row.browser_backend = 'ziniao'
            await db.commit()
        with (
            mock.patch(
                'app.routers.ads.ads_stores.refresh',
                new=mock.AsyncMock(return_value=[]),
            ),
            mock.patch(
                'app.routers.ads.ads_client.auth_url',
                new=mock.AsyncMock(
                    return_value={
                        'url': 'https://listwizard.example/consent?x=1',
                        'expires_in': 1800,
                    }
                ),
            ),
            mock.patch(
                'app.routers.ads.ads_consent.begin',
                new=mock.AsyncMock(return_value=None),
            ),
        ):
            result, _ = await call_tool(
                admin_client,
                'ads_api',
                {'action': 'authorize', 'store_id': store['id']},
            )
        assert result['needs_user_action']['kind'] == 'approve_in_browser'

    async def test_open_consent_sync_and_unbind_call_the_routes(
        self, admin_client, override_async_session
    ):
        store = await _create_store(admin_client, 'Store A')
        await _set_ads(override_async_session, store['id'], authorized=True)
        with mock.patch(
            'app.routers.ads.ads_consent_tab.open_tab',
            new=mock.AsyncMock(return_value='opened'),
        ):
            opened, _ = await call_tool(
                admin_client,
                'ads_api',
                {'action': 'open_consent', 'store_id': store['id']},
            )
        assert opened['status'] == 'opened'
        assert 'poll' in opened['note']

        with mock.patch(
            'app.routers.ads.ads_stores.refresh',
            new=mock.AsyncMock(return_value=[]),
        ):
            synced, _ = await call_tool(
                admin_client, 'ads_api', {'action': 'sync'}
            )
        # The route answers with the service's rows plus the local
        # auth summary (keyed by store id, ads_auth_state's shape).
        assert synced['stores'] == []
        assert synced['auth'][store['id']]['state'] == 'ok'

        with mock.patch(
            'app.routers.ads.ads_client.unbind',
            new=mock.AsyncMock(return_value={'ok': True}),
        ):
            unbound, _ = await call_tool(
                admin_client,
                'ads_api',
                {'action': 'unbind', 'store_id': store['id']},
            )
        assert unbound['ok'] is True
        assert 'browser' in unbound['note']
