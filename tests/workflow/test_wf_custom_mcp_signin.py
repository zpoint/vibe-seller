"""Custom MCP servers that need a browser sign-in (OAuth), end to end.

The vendor is ``tests/e2e/fake_mcp_server.py`` with ``oauth=True``: a
real HTTP server with rotating, single-use refresh tokens. The browser
is an httpx client that follows the vendor's "Allow" link back to the
app's own callback. Covered:

- adding one: the save says ``sign_in_required``, the sign-in saves it,
  no response or DB column shows a token;
- refused, reused, unknown and timed-out sign-ins save nothing;
- from another device (not loopback) it is refused with its own code;
- a task gets a command, never a token; a token still good is not
  renewed; one that is due, or that the vendor dropped early, is;
- many agents at one expiry renew ONCE; servers do not wait for or
  affect each other;
- only a REFUSED grant is "expired": an outage is not;
- the bar, the prompt and the launch follow the expiry; signing in
  again heals it; the daily job renews an unused server.
"""

import asyncio
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import select, update

from app import custom_mcp_signin as signin
from app.custom_mcp import (
    helper_command,
    load_launch_servers,
    load_sign_ins,
    seal,
    sign_in_note,
    unseal,
)
from app.custom_mcp_oauth import GrantOver, OAuthError
from app.models.custom_mcp_server import CustomMcpServer
from app.sync import jobs as sync_jobs
from tests.e2e import fake_mcp_server as fake
from tests.workflow import test_wf_api_tokens

_mint = test_wf_api_tokens._mint  # noqa: PLC2701 — shared mint helper

pytestmark = pytest.mark.workflow

URL = '/api/custom-mcp-servers'
LOCAL = {'host': '127.0.0.1:7777'}


@pytest.fixture
def vendor():
    server = fake.serve(oauth=True)
    yield server
    server.shutdown()


@pytest.fixture
def vendor2():
    server = fake.serve(oauth=True)
    yield server
    server.shutdown()


@pytest.fixture(autouse=True)
def _clean():
    yield
    signin._flows.clear()
    signin._locks.clear()
    signin._handed.clear()


def paste(server) -> dict:
    """What such a vendor publishes: an address, no key."""
    return {'mcpServers': {'widgets': {'url': fake.url_of(server)}}}


async def begin(client, server, name='widgets', **extra):
    return await client.post(
        f'{URL}/sign-in',
        json={'config': paste(server), 'name': name, **extra},
        headers=LOCAL,
    )


async def browse(client, url: str, *, allow: bool = True):
    """Open the vendor's page, click, and come back to the app."""
    async with httpx.AsyncClient(trust_env=False) as browser:
        page = await browser.get(url)
        link = re.search(
            rf'id="{"allow" if allow else "deny"}" href="([^"]+)"', page.text
        ).group(1)
        origin = '{0.scheme}://{0.netloc}'.format(urlparse(url))
        back = await browser.get(origin + link.replace('&amp;', '&'))
    assert back.status_code == 302, back.text
    where = urlparse(back.headers['location'])
    assert where.path == f'{URL}/sign-in/callback'
    return await client.get(f'{where.path}?{where.query}', headers=LOCAL)


async def sign_in(client, server, name='widgets') -> dict:
    started = await begin(client, server, name)
    assert started.status_code == 200, started.text
    page = await browse(client, started.json()['url'])
    assert page.status_code == 200, page.text
    rows = (await client.get(URL)).json()
    return next(r for r in rows if r['name'] == name)


@pytest.fixture
def grants(override_async_session):
    """Read and edit the stored grant of a server."""

    class Grants:
        async def row(self, sid):
            async with override_async_session() as db:
                return await db.get(CustomMcpServer, sid)

        async def get(self, sid):
            return unseal((await self.row(sid)).oauth_enc)

        async def edit(self, sid, **changes):
            grant = {**await self.get(sid), **changes}
            async with override_async_session() as db:
                await db.execute(
                    update(CustomMcpServer)
                    .where(CustomMcpServer.id == sid)
                    .values(oauth_enc=seal(grant))
                )
                await db.commit()

        async def lapse(self, sid):
            """Its stated hour is over."""
            await self.edit(
                sid,
                obtained_at=time.time() - 3700,
                expires_at=time.time() - 100,
            )

    return Grants()


class TestSigningIn:
    async def test_the_save_asks_for_a_sign_in_which_then_saves_it(
        self, admin_client, vendor, override_async_session
    ):
        r = await admin_client.post(
            URL, json={'config': paste(vendor), 'name': '示例ERP'}
        )
        assert r.status_code == 400
        assert r.json()['detail']['code'] == 'sign_in_required'
        assert r.json()['detail']['label'] == '示例ERP'
        assert (await admin_client.get(URL)).json() == []

        started = (await begin(admin_client, vendor, '示例ERP')).json()
        query = parse_qs(urlparse(started['url']).query)
        assert query['scope'] == ['widgets:read widgets:write']
        assert query['resource'] == [fake.url_of(vendor)]
        flow = f'{URL}/sign-in/{started["flow_id"]}'
        assert (await admin_client.get(flow)).json()['status'] == 'pending'
        page = await browse(admin_client, started['url'])
        assert page.status_code == 200
        done = (await admin_client.get(flow)).json()
        assert done['status'] == 'done'
        assert done['test']['tool_count'] == 1

        (row,) = (await admin_client.get(URL)).json()
        assert row['label'] == '示例ERP'
        assert row['signed_in'] is True and row['expired'] is False
        test = await admin_client.post(f'{URL}/{row["id"]}/test')
        assert test.json()['ok'] is True, test.text
        # No token in a response or in the clear in the DB.
        async with override_async_session() as db:
            stored = (await db.execute(select(CustomMcpServer))).scalar_one()
        for token in [*vendor.oauth.access, *vendor.oauth.refresh_tokens]:
            assert token not in json.dumps(done) + json.dumps(row)
            assert token not in stored.oauth_enc + stored.config_enc

    async def test_the_last_page_speaks_the_ui_language(
        self, admin_client, vendor
    ):
        r = await admin_client.post(
            f'{URL}/sign-in?lang=zh',
            json={'config': paste(vendor), 'name': 'widgets'},
            headers=LOCAL,
        )
        page = await browse(admin_client, r.json()['url'])
        assert '授权完成' in page.text

    async def test_two_services_of_one_vendor_are_two_servers(
        self, admin_client, vendor, vendor2
    ):
        """Same domain, so the same derived key: the link decides."""
        for server, name in ((vendor, '示例ERP'), (vendor2, '示例广告')):
            r = await begin(admin_client, server, name)
            assert r.status_code == 200, r.text
            assert (await browse(admin_client, r.json()['url'])).is_success
        rows = (await admin_client.get(URL)).json()
        assert {r['label']: r['url'] for r in rows} == {
            '示例ERP': fake.url_of(vendor),
            '示例广告': fake.url_of(vendor2),
        }
        again = await begin(admin_client, vendor, '另一个名字')
        assert again.status_code == 409
        assert again.json()['detail']['labels'] == ['示例ERP']

    async def test_denied_saves_nothing_and_says_so(self, admin_client, vendor):
        started = (await begin(admin_client, vendor)).json()
        page = await browse(admin_client, started['url'], allow=False)
        assert page.status_code == 400
        flow = await admin_client.get(f'{URL}/sign-in/{started["flow_id"]}')
        assert flow.json()['status'] == 'failed'
        assert flow.json()['reason'] == 'denied'
        assert (await admin_client.get(URL)).json() == []

    async def test_a_state_works_once_and_only_if_we_made_it(
        self, admin_client, vendor
    ):
        started = (await begin(admin_client, vendor)).json()
        state = parse_qs(urlparse(started['url']).query)['state'][0]
        back = f'{URL}/sign-in/callback'
        r = await admin_client.get(back, params={'state': 'x', 'code': '<b>'})
        assert r.status_code == 400 and '<b>' not in r.text
        assert (await browse(admin_client, started['url'])).status_code == 200
        r = await admin_client.get(back, params={'state': state, 'code': 'c'})
        assert r.status_code == 400
        assert len((await admin_client.get(URL)).json()) == 1

    async def test_a_sign_in_left_open_times_out(
        self, admin_client, vendor, monkeypatch
    ):
        started = (await begin(admin_client, vendor)).json()
        monkeypatch.setattr(signin, 'FLOW_TTL_S', -1)
        assert (await browse(admin_client, started['url'])).status_code == 400
        flow = await admin_client.get(f'{URL}/sign-in/{started["flow_id"]}')
        assert flow.json()['reason'] == 'timeout'

    async def test_from_another_device_it_is_refused(
        self, admin_client, vendor
    ):
        r = await admin_client.post(
            f'{URL}/sign-in',
            json={'config': paste(vendor), 'name': 'widgets'},
            headers={'host': '192.0.2.10:7777'},
        )
        assert r.status_code == 400
        assert r.json()['detail']['code'] == 'sign_in_local_only'
        assert vendor.oauth.clients == {}

    async def test_a_wrong_key_is_not_turned_into_a_sign_in(
        self, admin_client, vendor
    ):
        config = {
            'url': fake.url_of(vendor),
            'headers': {'Authorization': 'Bearer wrong'},
        }
        r = await admin_client.post(URL, json={'config': config})
        assert r.json()['detail']['code'] == 'connect_failed'
        assert r.json()['detail']['reason'] == 'unauthorized'

    async def test_a_vendor_we_cannot_register_with(self, admin_client, vendor):
        vendor.oauth.registration = False
        r = await admin_client.post(URL, json={'config': paste(vendor)})
        assert r.json()['detail']['code'] == 'connect_failed'
        assert r.json()['detail']['reason'] == 'unsupported'

    async def test_who_may_sign_in(
        self, admin_client, member_client, unauthed_client, vendor
    ):
        row = await sign_in(admin_client, vendor)
        assert (await begin(member_client, vendor)).status_code == 403
        again = f'{URL}/{row["id"]}/sign-in'
        r = await member_client.post(again, headers=LOCAL)
        assert r.status_code == 403
        # The token itself is for running tasks, not even for an admin.
        r = await admin_client.get(f'{URL}/{row["id"]}/headers')
        assert r.status_code == 403
        minted = await _mint(admin_client, 'leaked')
        bearer = {'Authorization': f'Bearer {minted["token"]}', **LOCAL}
        for path in (f'{URL}/sign-in', again):
            r = await unauthed_client.post(
                path, json={'config': paste(vendor)}, headers=bearer
            )
            assert r.status_code == 403, path


class TestRenewal:
    async def test_a_good_token_is_not_renewed(self, admin_client, vendor):
        row = await sign_in(admin_client, vendor)
        first = await signin.access_token(row['id'], task_id='a')
        assert await signin.access_token(row['id'], task_id='b') == first
        assert vendor.oauth.renewals() == 0

    async def test_agents_at_one_expiry_renew_once(
        self, admin_client, vendor, grants
    ):
        row = await sign_in(admin_client, vendor)
        await grants.lapse(row['id'])
        vendor.oauth.token_delay = 0.2
        tokens = await asyncio.gather(
            *(
                signin.access_token(row['id'], task_id=f't{i}')
                for i in range(20)
            )
        )
        assert len(set(tokens)) == 1
        assert vendor.oauth.valid(tokens[0])
        assert vendor.oauth.renewals() == 1

    async def test_the_daily_job_and_tasks_do_not_collide(
        self, admin_client, vendor, grants
    ):
        row = await sign_in(admin_client, vendor)
        await grants.lapse(row['id'])
        vendor.oauth.token_delay = 0.1
        await asyncio.gather(
            signin.renew_all(),
            *(signin.access_token(row['id'], task_id=str(i)) for i in range(5)),
        )
        now = await signin.access_token(row['id'])
        assert vendor.oauth.valid(now)
        assert (await grants.row(row['id'])).oauth_expired is False

    async def test_a_token_dropped_early_is_replaced_for_every_task(
        self, admin_client, vendor
    ):
        """The vendor refuses a token whose hour is not over: the task
        asks again, which is how we learn it."""
        row = await sign_in(admin_client, vendor)
        old = {t: await signin.access_token(row['id'], task_id=t) for t in 'ab'}
        vendor.oauth.drop_access()
        new = [await signin.access_token(row['id'], task_id=t) for t in 'ab']
        assert new[0] == new[1] != old['a']
        assert vendor.oauth.valid(new[0])
        assert vendor.oauth.renewals() == 1

    async def test_a_task_that_restarts_ends_nobodys_token(
        self, admin_client, vendor
    ):
        """It asks again too, but the vendor still takes the token."""
        row = await sign_in(admin_client, vendor)
        first = await signin.access_token(row['id'], task_id='a')
        assert await signin.access_token(row['id'], task_id='a') == first
        assert vendor.oauth.renewals() == 0

    async def test_a_caller_that_leaves_does_not_lose_the_grant(
        self, admin_client, vendor, grants
    ):
        row = await sign_in(admin_client, vendor)
        await grants.lapse(row['id'])
        vendor.oauth.token_delay = 0.3
        asking = asyncio.create_task(signin.access_token(row['id']))
        await asyncio.sleep(0.1)
        asking.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asking
        assert vendor.oauth.valid(await signin.access_token(row['id']))
        assert vendor.oauth.renewals() == 1

    async def test_an_outage_is_not_an_expiry(
        self, admin_client, vendor, grants
    ):
        row = await sign_in(admin_client, vendor)
        vendor.oauth.token_status = 503
        # Still good for a while: the old token keeps serving.
        assert 'widgets' in await signin.renew_all()
        assert await signin.access_token(row['id'])
        # Its hour is over: this call fails, the sign-in does not.
        await grants.lapse(row['id'])
        with pytest.raises(OAuthError) as e:
            await signin.access_token(row['id'])
        assert not isinstance(e.value, GrantOver)
        assert (await grants.row(row['id'])).oauth_expired is False
        vendor.oauth.token_status = None
        assert vendor.oauth.valid(await signin.access_token(row['id']))

    async def test_the_daily_job_renews_a_server_nobody_uses(
        self, admin_client, vendor
    ):
        await sign_in(admin_client, vendor)
        (job,) = [
            j
            for j in sync_jobs.core_jobs()
            if j.name == sync_jobs.MCP_SIGN_INS_JOB
        ]
        assert await job.when() is True
        result = await job.run(None)
        assert result.detail == {'widgets': 'renewed'}
        assert vendor.oauth.renewals() == 1

    async def test_no_refresh_token_works_until_the_hour_is_over(
        self, admin_client, vendor, grants
    ):
        vendor.oauth.gives_refresh = False
        row = await sign_in(admin_client, vendor)
        for _ in range(3):
            assert await signin.access_token(row['id'], task_id='a')
        await grants.lapse(row['id'])
        with pytest.raises(GrantOver):
            await signin.access_token(row['id'])
        assert (await grants.row(row['id'])).oauth_expired is True


class TestExpiry:
    async def test_one_expires_the_others_go_on_until_signed_in_again(
        self, admin_client, member_client, vendor, vendor2, grants
    ):
        key_server = fake.serve()
        try:
            await admin_client.post(
                URL,
                json={'config': fake.http_config(key_server), 'name': 'keyed'},
            )
        finally:
            key_server.shutdown()
        gone = await sign_in(admin_client, vendor, 'gone')
        await sign_in(admin_client, vendor2, 'live')
        vendor.oauth.revoke()
        test = await admin_client.post(f'{URL}/{gone["id"]}/test')
        assert test.json()['reason'] == 'expired'

        listed = (await admin_client.get(URL)).json()
        assert [(r['name'], r['expired']) for r in listed] == [
            ('gone', True),
            ('keyed', False),
            ('live', False),
        ]
        assert set(await load_launch_servers('t')) == {'keyed', 'live'}
        note = sign_in_note(await load_sign_ins())
        assert 'expired: "gone"' in note and '"live"' in note

        bar = f'{URL}/attention'
        assert (await admin_client.get(bar)).json()['items'] == [
            {'key': 'gone', 'title': 'gone'}
        ]
        assert (await member_client.get(bar)).json()['items'] == []
        await admin_client.patch(f'{URL}/{gone["id"]}', json={'enabled': False})
        assert (await admin_client.get(bar)).json()['items'] == []
        await admin_client.patch(f'{URL}/{gone["id"]}', json={'enabled': True})

        r = await admin_client.post(
            f'{URL}/{gone["id"]}/sign-in', headers=LOCAL
        )
        assert (await browse(admin_client, r.json()['url'])).status_code == 200
        rows = (await admin_client.get(URL)).json()
        assert not any(row['expired'] for row in rows)
        assert next(x for x in rows if x['name'] == 'gone')['id'] == gone['id']
        assert (await admin_client.get(bar)).json()['items'] == []
        assert 'gone' in await load_launch_servers('t')

    async def test_replacing_it_with_a_key_ends_the_sign_in(
        self, admin_client, vendor
    ):
        await sign_in(admin_client, vendor)
        keyed = fake.serve()
        try:
            r = await admin_client.post(
                URL,
                json={
                    'config': fake.http_config(keyed),
                    'name': 'widgets',
                    'replace': True,
                },
            )
        finally:
            keyed.shutdown()
        assert r.status_code == 201, r.text
        assert r.json()[0]['signed_in'] is False
        assert 'headersHelper' not in (await load_launch_servers())['widgets']


async def test_a_launch_holds_a_command_and_no_token(admin_client, vendor):
    row = await sign_in(admin_client, vendor)
    config = (await load_launch_servers('task-1'))['widgets']
    assert set(config) == {'type', 'url', 'headersHelper'}
    assert row['id'] in config['headersHelper']
    assert 'task-1' in config['headersHelper']
    text = json.dumps(config)
    for token in [*vendor.oauth.access, *vendor.oauth.refresh_tokens]:
        assert token not in text


def test_the_command_prints_the_header_and_ignores_a_proxy():
    """The real script, as a shell runs it, against a stand-in app."""
    seen = []

    class App(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append((self.path, self.headers['Authorization']))
            ok = 'good' in self.path
            body = b'{"Authorization": "Bearer now"}' if ok else b'expired'
            self.send_response(200 if ok else 409)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    app = http.server.ThreadingHTTPServer(('127.0.0.1', 0), App)
    threading.Thread(target=app.serve_forever, daemon=True).start()
    env = {
        **os.environ,
        'VIBE_MCP_SIGNIN_URL': f'http://127.0.0.1:{app.server_address[1]}/m',
        'VIBE_MCP_SIGNIN_TOKEN': 'bot',
        'http_proxy': 'http://127.0.0.1:9',
        'HTTP_PROXY': 'http://127.0.0.1:9',
    }
    try:
        good, gone = (
            subprocess.run(
                helper_command(sid, 'task-1'),
                shell=True,
                env=env,
                capture_output=True,
                text=True,
                encoding='utf-8',
                timeout=30,
                check=False,
            )
            for sid in ('good', 'gone')
        )
    finally:
        app.shutdown()
    assert json.loads(good.stdout) == {'Authorization': 'Bearer now'}
    assert seen[0] == ('/m/good/headers?task=task-1', 'Bearer bot')
    assert gone.returncode == 1 and 'expired' in gone.stderr
    assert sys.executable in helper_command('x', 'y')
